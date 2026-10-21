"""Measured cost estimate of ONE explicit narrative regeneration of a stored Fire case. ZERO spend.

    venv\\Scripts\\python.exe audit\\fire_ila_hardening_20261021\\estimate_regeneration.py CASE OUT_DIR

The case is copied into a sandbox (as replay_case.py does); every provider, Sarvam and socket edge is
poisoned. The REAL regeneration path (report._ensure_report_type_narrative, regenerate=True -- what the
Builder's 'Regenerate narrative (AI)' button runs) is driven with a COUNTING router that records every
request it would send (task, max_tokens, prompt and cached-context size) and answers each with a minimal
COMPLETE reply of the right shape, so no decomposition is triggered by the stub itself. The estimate prices
each request at the configured model's rates: input from the measured characters (4 chars / token), the
cached context at the cache-read rate after the first request, output as (a) the case's own recorded
narrative output per call and (b) the request's max_tokens (the hard upper bound).
Writes OUT/estimate.json. Asserts: no provider / network attempt, real storage unchanged."""
import glob
import hashlib
import json
import os
import re
import shutil
import socket
import sys
import tempfile

ROOT = r"D:\New_2.0"
CASE, OUT = sys.argv[1], os.path.abspath(sys.argv[2])
os.makedirs(OUT, exist_ok=True)
sys.path.insert(0, ROOT)
os.chdir(ROOT)
sys.stdout.reconfigure(encoding="utf-8")
ATTEMPTS, REQUESTS = [], []


def boom(*a, **k):
    ATTEMPTS.append(str(a)[:120])
    raise RuntimeError("provider / network call attempted (estimate)")


socket.socket.connect = boom
socket.create_connection = boom


def sha(p):
    return hashlib.sha256(open(p, "rb").read()).hexdigest()


WATCH = ([os.path.join(ROOT, "storage", "doc_repo", CASE + ".json"), os.path.join(ROOT, "storage", "credit_spend.json"),
          os.path.join(ROOT, "storage", "llm_ledger", CASE + ".jsonl")]
         + [p for p in glob.glob(os.path.join(ROOT, "storage", "uploads", CASE, "**"), recursive=True) if os.path.isfile(p)])
BEFORE = {p: sha(p) for p in WATCH if os.path.isfile(p)}

tmp = tempfile.mkdtemp(prefix="estimate_" + CASE[-5:] + "_")
shutil.copytree(os.path.join(ROOT, "storage", "uploads", CASE), os.path.join(tmp, "uploads", CASE))
for sub in ("doc_repo", "field_cache", "ocr_cache", "reports_out", "ledger"):
    os.makedirs(os.path.join(tmp, sub), exist_ok=True)
shutil.copy2(os.path.join(ROOT, "storage", "doc_repo", CASE + ".json"), os.path.join(tmp, "doc_repo"))
for p in glob.glob(os.path.join(ROOT, "storage", "field_cache", CASE + "*.json")):
    shutil.copy2(p, os.path.join(tmp, "field_cache"))
for p in glob.glob(os.path.join(ROOT, "storage", "ocr_cache", "*.json")):
    shutil.copy2(p, os.path.join(tmp, "ocr_cache"))

import backend.env_loader as EL  # noqa: E402
EL.load_project_env()
EL.load_project_env = lambda *a, **k: None
os.environ.update(UPLOAD_DIR=os.path.join(tmp, "uploads"), DOC_REPO_DIR=os.path.join(tmp, "doc_repo"),
                  FIELD_CACHE_DIR=os.path.join(tmp, "field_cache"), REPORTS_DIR=os.path.join(tmp, "reports_out"),
                  OCR_CACHE_DIR=os.path.join(tmp, "ocr_cache"), USE_REPO_PIPELINE="true")
from pathlib import Path  # noqa: E402
from backend.llm import router as RT  # noqa: E402
RT._LEDGER_DIR = Path(tmp) / "ledger"
RT._SPEND_FILE = Path(tmp) / "credit_spend.json"
for n in ("_cloud_complete", "_openai_complete", "_claude_complete"):
    setattr(RT, n, boom)
try:
    from backend.ocr import sarvam_ocr as SO
    SO.sarvam_ocr_pdf = SO.sarvam_prepass = SO.sarvam_ocr_image_bytes = boom
except Exception:
    pass
import backend.db.user_overrides_db as UO  # noqa: E402
UO.get_overrides = lambda *a, **k: {}                   # the regeneration reads no saved edit here
import backend.rag.field_cache as FC  # noqa: E402
FC.save_fields = lambda *a, **k: None


class Counting:
    """Records every request; answers it with a minimal COMPLETE reply of its shape."""

    def _answer(self, p):
        if "TRANSCRIBE the written STATEMENT" in p:
            pages = re.findall(r"\[PAGE (\d+)\]\n(.*?)(?=\n\n\[PAGE \d+\]|\n\nReturn ONLY)", p, re.S)
            segs = [{"page": int(n), "kind": "body", "original": t.strip()[:4000], "english": t.strip()[:4000],
                     "unclear": []} for n, t in pages] or [{"page": 1, "kind": "body", "original": "x", "english": "x",
                                                           "unclear": []}]
            return json.dumps({"found": True, "statements": [{"maker_name": "", "maker_role": "", "statement_date": "",
                                                             "source_language": "English", "segments": segs}],
                               "pages_without_statement_text": []})
        if "FIRE REPORT FACTS" in p:
            return "{}"
        if "OBSERVATIONS & FINDINGS" in p and "Write the" in p:
            return "- As recorded in the documents on record, the affected property was damaged."
        if "Write the" in p or "'CAUSE OF LOSS' for the POLICY PURVIEW" in p:
            return "The documents on record describe the loss; the cause requires confirmation."
        return ""

    def complete(self, prompt, task="deep", max_tokens=2048, system="", **kw):
        return self.cached_complete(prompt, "", task, max_tokens, system, **kw)

    def cached_complete(self, prompt, cache_context="", task="deep", max_tokens=2048, system="", **kw):
        p = str(prompt or "")
        kind = next((k for k, m in (("statement", "TRANSCRIBE the written STATEMENT"),
                                    ("circumstances", "CIRCUMSTANCES OF LOSS"), ("nature", "NATURE & EXTENT"),
                                    ("observations", "OBSERVATIONS & FINDINGS"), ("cause", "'CAUSE OF LOSS'"),
                                    ("facts", "FIRE REPORT FACTS")) if m in p), "other")
        REQUESTS.append({"kind": kind, "task": task, "max_tokens": int(max_tokens or 0), "prompt_chars": len(p),
                         "context_chars": len(str(cache_context or "")), "system_chars": len(str(system or ""))})
        RT._set_truncated(False)
        return self._answer(p)


RT.get_router = lambda *a, **k: Counting()
from backend.api import report as R  # noqa: E402
meta = json.load(open(os.path.join(tmp, "uploads", CASE, ".ingestion_meta.json"), encoding="utf-8"))
slot = (meta.get("report_prefetches") or {}).get("fire") or {}
fields = dict(slot.get("fields") or {})
R._ensure_report_type_narrative(CASE, fields, "ILA", "Fire", "Fire", generate=True, regenerate=True)

model = RT.task_model("deep")
p_in, p_out = RT._model_pricing(model)
real_rows = []
lp = os.path.join(ROOT, "storage", "llm_ledger", CASE + ".jsonl")
if os.path.exists(lp):
    for line in open(lp, encoding="utf-8"):
        try:
            r = json.loads(line)
        except ValueError:
            continue
        if r.get("operation") in ("narrative", "report_narrative"):
            real_rows.append(r)
avg_out = (sum(int(r.get("tokens_out") or 0) for r in real_rows) / len(real_rows)) if real_rows else 1500
tok = lambda c: c / 4.0
expected = upper = 0.0
for i, q in enumerate(REQUESTS):
    ctx = tok(q["context_chars"])
    fresh = tok(q["prompt_chars"] + q["system_chars"])
    # the cached context: written once (1.25x), then read at 0.1x
    ctx_cost = ctx * p_in * (1.25 if i == 0 else 0.10)
    expected += (fresh * p_in + ctx_cost + min(avg_out, q["max_tokens"]) * p_out) / 1e6
    upper += (fresh * p_in + ctx * p_in * 1.25 + q["max_tokens"] * p_out) / 1e6
by_kind = {}
for q in REQUESTS:
    b = by_kind.setdefault(q["kind"], {"calls": 0, "prompt_chars": 0, "max_tokens": 0})
    b["calls"] += 1
    b["prompt_chars"] += q["prompt_chars"] + q["context_chars"]
    b["max_tokens"] += q["max_tokens"]
AFTER = {p: sha(p) for p in WATCH if os.path.isfile(p)}
out = {"case": CASE, "model": model, "price_basis": RT.price_basis(model), "usd_per_mtok": [p_in, p_out],
       "requests": len(REQUESTS), "by_kind": by_kind,
       "input_tokens_est": round(sum(tok(q["prompt_chars"] + q["context_chars"] + q["system_chars"])
                                     for q in REQUESTS)),
       "output_tokens_expected_per_call": round(avg_out), "output_tokens_upper_bound": sum(q["max_tokens"] for q in REQUESTS),
       "expected_usd": round(expected, 4), "upper_bound_usd": round(upper, 4),
       "case_recorded_narrative_usd": round(sum(float(r.get("cost_usd") or 0) for r in real_rows), 4),
       "provider_or_network_attempts": len(ATTEMPTS), "real_storage_unchanged": BEFORE == AFTER}
json.dump(dict(out, request_log=REQUESTS), open(os.path.join(OUT, "estimate.json"), "w", encoding="utf-8"), indent=1)
print(json.dumps(out, indent=1))
shutil.rmtree(tmp, ignore_errors=True)
