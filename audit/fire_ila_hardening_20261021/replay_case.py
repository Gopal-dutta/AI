"""Offline replay of ONE stored Fire case through the CURRENT code. Read-only on real storage.

    venv\\Scripts\\python.exe audit\\fire_ila_04508_rootcause\\replay_case.py CASE OUT_DIR

The case (uploads, doc repo, field cache, OCR cache) is COPIED into a temp sandbox; every path
env var points there; providers, Sarvam and sockets are poisoned (an attempted call is recorded
and raises); the relevance stage keeps the stored verdicts. Then the REAL prefetch runs for the
Fire department (no narrative), the SAVED narrative asset (read-only) is laid over its fields, and
the generation path's Fire steps run: the read-path guard, _apply_fmt, compose_fire_ila, DOCX + PDF.
Writes OUT/{model.json, report_data.json, builder_handover.json, attempts.json, *.docx, *.pdf}.
"""
import copy
import glob
import json
import os
import shutil
import socket
import sys
import tempfile
import time

ROOT = r"D:\New_2.0"
CASE, OUT = sys.argv[1], os.path.abspath(sys.argv[2])
os.makedirs(OUT, exist_ok=True)
sys.path.insert(0, ROOT)
os.chdir(ROOT)
sys.stdout.reconfigure(encoding="utf-8")
ATTEMPTS = []


def boom(*a, **k):
    ATTEMPTS.append({"edge": "network/provider", "args": str(a)[:120]})
    raise RuntimeError("network / provider call attempted (offline replay)")


socket.socket.connect = boom
socket.create_connection = boom

# real storage that must not change
WATCH = ([os.path.join(ROOT, "storage", "doc_repo", CASE + ".json"),
          os.path.join(ROOT, "storage", "llm_ledger", CASE + ".jsonl"),
          os.path.join(ROOT, "storage", "credit_spend.json")]
         + glob.glob(os.path.join(ROOT, "storage", "uploads", CASE, "**"), recursive=True))
before = {p: os.path.getmtime(p) for p in WATCH if os.path.isfile(p)}

tmp = tempfile.mkdtemp(prefix="replay_" + CASE[-5:] + "_")
up = os.path.join(tmp, "uploads", CASE)
shutil.copytree(os.path.join(ROOT, "storage", "uploads", CASE), up)
shutil.rmtree(os.path.join(up, "reports"), ignore_errors=True)
meta_p = os.path.join(up, ".ingestion_meta.json")
meta = json.load(open(meta_p, encoding="utf-8"))
saved_pf = (meta.get("report_prefetches") or {}).get("fire") or {}
meta.pop("report_prefetch", None)
meta.pop("report_prefetches", None)
json.dump(meta, open(meta_p, "w", encoding="utf-8"))
for sub in ("doc_repo", "field_cache", "reports_out", "ocr_cache", "ledger"):
    os.makedirs(os.path.join(tmp, sub), exist_ok=True)
shutil.copy2(os.path.join(ROOT, "storage", "doc_repo", CASE + ".json"), os.path.join(tmp, "doc_repo"))
for p in glob.glob(os.path.join(ROOT, "storage", "field_cache", CASE + "*.json")):
    shutil.copy2(p, os.path.join(tmp, "field_cache"))
for p in glob.glob(os.path.join(ROOT, "storage", "ocr_cache", "*.json")):
    shutil.copy2(p, os.path.join(tmp, "ocr_cache"))

import backend.env_loader as EL  # noqa: E402
EL.load_project_env()                                   # model / OCR settings as configured
EL.load_project_env = lambda *a, **k: None              # never reclaim the sandbox paths
for k, v in (("UPLOAD_DIR", os.path.join(tmp, "uploads")), ("DOC_REPO_DIR", os.path.join(tmp, "doc_repo")),
             ("FIELD_CACHE_DIR", os.path.join(tmp, "field_cache")),
             ("REPORTS_DIR", os.path.join(tmp, "reports_out")),
             ("OCR_CACHE_DIR", os.path.join(tmp, "ocr_cache")), ("USE_REPO_PIPELINE", "true")):
    os.environ[k] = v
rc_dir = os.path.join(ROOT, "storage", "report_count", CASE)
rc_backup = os.path.join(tmp, "report_count_backup")
if os.path.isdir(rc_dir):
    shutil.copytree(rc_dir, rc_backup)

from pathlib import Path  # noqa: E402
from backend.llm import router as RT  # noqa: E402
RT._LEDGER_DIR = Path(tmp) / "ledger"
RT._SPEND_FILE = Path(tmp) / "credit_spend.json"
for n in ("_cloud_complete", "_openai_complete", "_claude_complete"):
    if hasattr(RT, n):
        setattr(RT, n, boom)


class NoRouter:
    def complete(self, prompt, *a, **k):
        ATTEMPTS.append({"edge": "router.complete", "op": getattr(RT._call_state, "op", ""),
                         "prompt_head": str(prompt)[:160]})
        raise RuntimeError("provider call attempted (offline replay)")

    def cached_complete(self, prompt, *a, **k):
        return self.complete(prompt)


RT.get_router = lambda: NoRouter()
try:
    import backend.rag.business_lookup as BL  # noqa: E402
    BL.lookup_insured_business = lambda name: ""
except Exception:
    pass
from backend.rag import doc_repo as DR  # noqa: E402
DR.refresh_policy_relevance = lambda *a, **k: False     # the stored verdicts stand
try:
    from backend.ocr import sarvam_ocr as SO  # noqa: E402
    SO.sarvam_ocr_pdf = boom
except Exception:
    pass

if os.environ.get("PASS2_DISABLE_KINDS"):
    # comparison run: the Fire legacy page selectors back on their file-name keywords
    import backend.rag.report_prefetch as _RPx  # noqa: E402
    _RPx._doc_kinds = lambda pages: None
from backend.rag.report_prefetch import precompute_report_assets  # noqa: E402
t0 = time.time()
pf = precompute_report_assets(CASE, None, include_observation=False, department="Fire",
                              report_type="ILA", sub_type="auto")
fields, prov = dict(pf.get("fields") or {}), dict(pf.get("field_provenance") or {})
print("prefetch", pf.get("status"), len(fields), "fields", round(time.time() - t0, 1), "s")

# the saved narrative asset (real, read-only) over the recomputed fields, as generation reuses it
asset_p = os.path.join(ROOT, "storage", "uploads", CASE, "reports", "ILA.narrative.json")
asset = json.load(open(asset_p, encoding="utf-8")) if os.path.exists(asset_p) else {}
for k, v in asset.items():
    if k.startswith("fire_") or k in ("narrative_asset", "_narrative_removed"):
        fields[k] = v
        prov[k] = {"source": "repo_narrative"}
saved = json.load(open(os.path.join(ROOT, "storage", "uploads", CASE, "reports", "ILA.json"), encoding="utf-8"))
from backend.api import report as R  # noqa: E402
R._guard_report_narrative(CASE, fields, prov, "ILA", "Fire")
R.fire_api_display(fields, prov)
raw = R._apply_fmt(fields)
rep = copy.deepcopy(saved["report"])
rep.update({"raw_fields": raw, "field_provenance": prov, "canonical_snapshot": None, "fire_ila": None})
model = R.compose_fire_ila(rep)
rep["fire_ila"] = model
json.dump(model, open(os.path.join(OUT, "model.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
json.dump({"raw_fields": raw, "field_provenance": prov}, open(os.path.join(OUT, "report_data.json"), "w",
          encoding="utf-8"), ensure_ascii=False, default=str)
json.dump({"before": {k: saved_pf.get("fields", {}).get(k) for k in raw},
           "after": raw}, open(os.path.join(OUT, "fields_before_after.json"), "w", encoding="utf-8"),
          ensure_ascii=False, default=str)
shown = R.fire_builder_fields(dict(raw), prov, [])
json.dump(shown, open(os.path.join(OUT, "builder_handover.json"), "w", encoding="utf-8"),
          ensure_ascii=False, indent=1, default=str)
for fn in (R._render_docx(copy.deepcopy(rep), CASE), R._render_pdf(copy.deepcopy(rep), CASE)):
    p = fn if isinstance(fn, str) else (fn or {}).get("path", "")
    if p and os.path.exists(p):
        shutil.copy2(p, OUT)
        print("rendered", os.path.basename(p))
if os.path.isdir(rc_backup):
    shutil.rmtree(rc_dir, ignore_errors=True)
    shutil.copytree(rc_backup, rc_dir)
after = {p: os.path.getmtime(p) for p in WATCH if os.path.isfile(p)}
json.dump(ATTEMPTS, open(os.path.join(OUT, "attempts.json"), "w", encoding="utf-8"), indent=1)
print("provider / network attempts:", len(ATTEMPTS))
print("real storage unchanged:", before == after)

# ── pass 2 (TASK 10A / 10B): staleness, document types, evidence package, consistency ──
from backend.rag.doc_repo import load_repo as _lr  # noqa: E402
from backend.rag.repo_fill import source_revision as _srev  # noqa: E402
_repo2 = _lr(CASE) or {}
_saved_rev = str(asset.get("source_revision") or "")
_now_rev = str(fields.get("source_revision") or _srev(_repo2, fields, prov))
_findings = json.loads(model["values"].get("_narrative_consistency") or "[]")
_pkg = json.loads(raw.get("_fire_evidence_package") or "{}")
_extra = {"saved_asset_source_revision": _saved_rev, "recomputed_source_revision": _now_rev,
          "narrative_stale_by_revision": bool(_saved_rev and _now_rev and _saved_rev != _now_rev),
          "doc_types": {k: (v or {}).get("doc_type") for k, v in (_repo2.get("documents") or {}).items()},
          "doc_type_review": _repo2.get("_doc_type_review"),
          "type_review_notes": [n for n in str(raw.get("_coverage_notes") or "").split(";")
                                if "DOCUMENT_TYPE_REVIEW" in n],
          "consistency_findings": _findings,
          "package_summary": {k: (len(v) if isinstance(v, list) else v) for k, v in _pkg.items()
                              if k != "survey"},
          "package_survey": _pkg.get("survey")}
json.dump(_extra, open(os.path.join(OUT, "pass2_checks.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
print("narrative stale by source revision:", _extra["narrative_stale_by_revision"])
print("consistency findings:", len(_findings), sorted({f["code"] for f in _findings}))

# ── pass 3 (2026-10-21 hardening): the release review, the parties, the pickers ──
_items = R.fire_review_items(CASE, shown, prov, None, [])
_sev = {}
for _i in _items:
    _sev.setdefault(_i.get("severity"), []).append(_i.get("code"))
_cmp = {k: {"saved": (saved_pf.get("fields") or {}).get(k), "now": raw.get(k)} for k in (
    "insurer", "insurer_address", "insured", "insured_address", "claim_bill_amount", "fire_statement_by",
    "fire_time_of_loss", "fire_loss_location", "fire_survey_location", "_survey_attendees_text",
    "affected_items_specification", "fire_item_rows_source", "_appointment_evidence")}
json.dump({"review_items": _items, "by_severity": _sev, "compare": _cmp,
           "party_candidates": raw.get("_party_candidates")},
          open(os.path.join(OUT, "pass3_release.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1,
          default=str)
print("release review:", {k: len(v) for k, v in _sev.items()},
      "open:", sum(1 for _i in _items if _i.get("status") == "open"))
for k, v in _cmp.items():
    if (v["saved"] or "") != (v["now"] or ""):
        print("CHANGED", k, "|", str(v["saved"])[:160], "=>", str(v["now"])[:160])
