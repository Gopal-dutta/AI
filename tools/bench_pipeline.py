"""tools/bench_pipeline.py — MOCKED pipeline cost measurement. Zero provider cost.

Runs the REAL prefetch pipeline over a REAL case with a COUNTING STUB router in
place of the provider, so the call counts, the prompt sizes and the cached-prefix
sizes are MEASURED rather than guessed.

    venv\\Scripts\\python.exe tools\\bench_pipeline.py AKG_DL_26-27_03843

What is real:   the documents, the OCR cache, the classification, the windowing,
                the plan, the field pipeline, the narrative job selection, and
                every decision about WHICH calls to make and WHAT to send.
What is mocked: the provider's answers (fixed, deterministic) and the business
                lookup (no network).

Token figures are ESTIMATED from character counts (the same ~4 chars/token the
Case Orchestrator uses for planning) and are labelled ESTIMATED everywhere. They
are for BEFORE/AFTER comparison of this pipeline against itself — they are not
provider usage. Real usage comes from GET /api/llm/stats after a real run.

The case is COPIED to a temp directory first: the real case's uploads, doc repo,
field cache and generated reports are never written to.
"""
from __future__ import annotations

import glob
import io
import json
import os
import shutil
import sys
import tempfile
import time

sys.stdout.reconfigure(encoding="utf-8")
_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

CHARS_PER_TOKEN = 4.0


def _forbid_provider():
    """This harness runs the REAL pipeline, so the provider entry points are
    poisoned: replacing get_router() is not enough on its own — anything that
    reaches a provider another way must raise here rather than spend."""
    from backend.llm import router as RT

    def _boom(*a, **k):
        raise AssertionError(
            "a REAL provider call was attempted — this harness must be offline")

    RT._cloud_complete = _boom
    RT._openai_complete = _boom
    RT._claude_complete = _boom
    import backend.rag.embedding_factory as EF
    EF._OpenAIEmbedding._call = _boom


def _stage() -> str:
    """The pipeline function that asked for this call: the innermost backend
    frame outside the router (so a stage is named, not just an operation)."""
    import inspect
    for fr in inspect.stack()[3:]:
        mod = fr.frame.f_globals.get("__name__", "")
        if mod.startswith("backend.") and mod != "backend.llm.router":
            return "%s.%s" % (mod.rsplit(".", 1)[-1], fr.function)
    return "?"


class Counter:
    """Every provider call the run would have made."""

    def __init__(self):
        self.calls = []

    def add(self, method, task, prompt, cache_context, system, max_tokens,
            op, document, out=""):
        self.calls.append({
            "method": method, "task": task, "op": op or "?", "stage": _stage(),
            "document": document or "",
            "prompt": len(prompt or ""),
            "prefix": len(cache_context or "") + len(system or ""),
            "out": len(out or ""),                 # the stub's answer (fixture bytes, not provider output)
            "max_tokens": int(max_tokens or 0),
        })

    # Prefix billing: the FIRST call on a given prefix pays full price, every
    # later call on the same prefix pays the cached rate. This mirrors how the
    # provider bills a repeated prompt prefix and is how the orchestrator plans.
    CACHED_RATE = 0.10

    def billed_chars(self):
        seen = {}
        total = 0.0
        for c in self.calls:
            key = c["prefix"]
            n = seen.get(key, 0)
            total += c["prefix"] * (1.0 if n == 0 else self.CACHED_RATE)
            total += c["prompt"]
            seen[key] = n + 1
        return int(total)

    def report(self, label, doc_types=None, routes=None):
        print("\n" + "=" * 74)
        print(f"{label}  —  MOCKED MEASUREMENT (estimated tokens)")
        print("=" * 74)
        by_op = {}
        for c in self.calls:
            b = by_op.setdefault(c["op"], {"n": 0, "prompt": 0, "prefix": 0})
            b["n"] += 1
            b["prompt"] += c["prompt"]
            b["prefix"] += c["prefix"]
        print(f"{'operation':<16}{'calls':>7}{'prompt chars':>15}{'prefix chars':>15}")
        for op in sorted(by_op, key=lambda k: -by_op[k]["n"]):
            b = by_op[op]
            print(f"{op:<16}{b['n']:>7}{b['prompt']:>15,}{b['prefix']:>15,}")
        if os.environ.get("BENCH_DETAIL"):
            print("\n  per call:")
            for i, c in enumerate(self.calls, 1):
                print(f"   {i:>3} {c['op']:<10}{c['method']:<17}"
                      f"prompt={c['prompt']:>7,} prefix={c['prefix']:>7,} "
                      f"max_tok={c['max_tokens']:>5} {c['document'] or ''}"[:118])
        billed = self.billed_chars()
        print("-" * 74)
        print(f"{'TOTAL':<16}{len(self.calls):>7}"
              f"{sum(c['prompt'] for c in self.calls):>15,}"
              f"{sum(c['prefix'] for c in self.calls):>15,}")
        print(f"\nbilled chars (prefix cached after first use): {billed:,}")
        print(f"ESTIMATED input tokens (~{CHARS_PER_TOKEN:g} chars/token): "
              f"{int(billed / CHARS_PER_TOKEN):,}")
        by_stage, by_class = {}, {}
        for c in self.calls:
            c["cls"] = call_class(c, doc_types or {}, routes or {})
            for key, bucket in ((c["stage"], by_stage), (c["cls"], by_class)):
                b = bucket.setdefault(key, {"n": 0, "prompt": 0, "prefix": 0, "out": 0})
                b["n"] += 1
                b["prompt"] += c["prompt"]
                b["prefix"] += c["prefix"]
                b["out"] += c["out"]
        print("\n%-34s%7s%15s%15s%12s" % ("call class", "calls", "prompt chars", "prefix chars", "out chars"))
        for k in sorted(by_class):
            b = by_class[k]
            print("%-34s%7d%15s%15s%12s" % (k, b["n"], format(b["prompt"], ","), format(b["prefix"], ","),
                                             format(b["out"], ",")))
        return {"calls": len(self.calls), "billed_chars": billed,
                "by_op": by_op, "by_stage": by_stage, "by_class": by_class,
                # every call (op, stage, class, document, sizes) — a per-document before / after diff
                "call_list": [{k: c[k] for k in ("op", "stage", "cls", "document", "prompt", "prefix", "out",
                                                 "max_tokens")} for c in self.calls]}


POLICY_TYPES = ("POLICY", "ENDORSEMENT")


def call_class(c, doc_types, routes):
    """What a call IS, for a v1 / v2 before / after diff: a legacy v1 policy read (the flat menu on a
    policy document, the structured / Fire policy pass, the relevance re-judge, the legacy excess / SI
    calls), the native P8 policy read, the P9 claim-to-policy mapping, a claim-side extraction (incl. a policy-TYPED document S0 routes
    as claim evidence under v2), narrative, or other."""
    op, st, doc = c["op"], c["stage"], c["document"]
    if op == "policy_read":
        return "p8_policy_read"
    if op == "policy_mapping":
        return "p9_policy_mapping"
    if op == "policy_structure":
        return "v1_policy_structure_read"
    if op == "rejudge" or st.endswith("rejudge_policy_relevance"):
        return "v1_policy_relevance"
    if st.endswith("_ai_policy_excess"):
        return "v1_policy_excess"
    if st.endswith("_ai_extract_sum_insured"):
        return "v1_policy_si"
    if op == "extract":
        if str(doc_types.get(doc, "")).upper() in POLICY_TYPES:
            rt = routes.get(doc)
            return ("claim_extraction_policy_typed_doc" if isinstance(rt, dict) and not rt.get("read")
                    else "v1_policy_flat_menu")
        return "claim_extraction"
    if op in ("narrative", "report_narrative"):
        return "narrative"
    return "other:" + op


_EXTRACT_JSON = json.dumps({
    "insured": "M/s. Bench Insured Private Limited\nBench Road, Bench City 700001",
    "insurer": "Bench General Insurance Company Limited\nBench Office",
    "policy_no": "BENCH/1/2/3", "policy_period": "From 01/01/2026 To 31/12/2026",
    "type_of_policy": "Standard Fire And Special Perils Policy",
    "date_of_loss": "31/08/2026", "date_of_survey": "02/09/2026",
    "location_of_loss": "Bench Road, Bench City",
    "affected_item_name": "Stock of goods and shop contents",
    "cause_of_loss_short": "Fire",
})
_PS_JSON = json.dumps({
    "sum_insured_rows": [{"sl_no": "1", "description": "Building",
                          "amount": "50,00,000.00", "level": 1,
                          "section": "SECTION I", "value_kind": "main_si",
                          "applies_to_loss": True, "relevance": "damaged"}],
    "co_insurance": [], "excess": [{"claim_type": "Fire",
                                    "text": "5% of claim amount subject to a minimum of Rs. 10,000"}],
    "clauses": [], "warranties": [], "conditions": [], "exclusions": [],
    "addon_covers": [], "coverage_status": {}, "premium": {},
})
_PROSE = ("The survey was attended at the insured premises. The affected stock "
          "was inspected and verified against the submitted records. The damage "
          "was found consistent with the reported event. ") * 3


class StubRouter:
    """Counts and answers. Never touches a provider."""

    def __init__(self, counter):
        self.c = counter

    def _answer(self, prompt):
        p = prompt or ""
        if "UNITS in this request" in p:
            # P8 policy read (POLICY_ENGINE=v2): the ECHO reader (tools/p8_echo.py) — a complete read
            # citing only the request's own printed text, so the native path runs end to end on the real
            # document and the field set is real; it never invents policy content
            import p8_echo
            return p8_echo.reply(p)
        if "===== POLICY RECORDS (event" in p:
            # P9 mapping (POLICY_ENGINE=v2): a COMPLETE reply giving every requested record its type's OPEN
            # answer — a literal test double (no judgement), so the stage runs end to end and nothing is decided
            from backend.policy_engine import mapping as MP, model as PM
            req = MP.parse_request(p) or {}
            return json.dumps({"event_id": req.get("event_id"), "records": [
                {"id": r["id"], "answer": PM.open_answer(r["type"])} for r in req.get("records") or []]})
        if "sum_insured_rows" in p or "policy structure" in p.lower():
            # One DISTINCT row per document. A stub that answered identically
            # for every policy made the merge produce duplicate rows, so the
            # run's field set depended on how many policy calls were made —
            # which would mask, or invent, a coverage change.
            import hashlib as _h
            tag = _h.md5(p[:400].encode("utf-8", "ignore")).hexdigest()[:6]
            return _PS_JSON.replace('"Building"', f'"Building {tag}"')
        if "REQUIRED JSON SHAPE" in p or "Return ONLY the JSON object" in p:
            return _EXTRACT_JSON
        if "JSON array" in p:
            return "[]"
        if p.rstrip().endswith("JSON:") or '"regarding"' in p:
            return "{}"
        return _PROSE

    def _record(self, method, prompt, cache_context, system, task, max_tokens):
        from backend.llm import router as RT
        RT._set_truncated(False)
        ans = self._answer(prompt)
        self.c.add(method, task, prompt, cache_context, system, max_tokens,
                   getattr(RT._call_state, "op", ""),
                   (getattr(RT._call_state, "detail", {}) or {}).get("document"), ans)
        return ans

    def complete(self, prompt, task="deep", max_tokens=2048, system=""):
        return self._record("complete", prompt, "", system, task, max_tokens)

    def cached_complete(self, prompt, cache_context="", task="deep",
                        max_tokens=2048, system=""):
        return self._record("cached_complete", prompt, cache_context, system,
                            task, max_tokens)


def run(case: str):
    src_up = os.path.join(_ROOT, "storage", "uploads", case)
    if not os.path.isdir(src_up):
        print(f"no such case on disk: {src_up}")
        return None

    tmp = tempfile.mkdtemp(prefix="bench_")
    shutil.copytree(src_up, os.path.join(tmp, "uploads", case))
    # A prefetch blob from an earlier real run would short-circuit the work
    # being measured; the documents and the API fields are what we want.
    meta = os.path.join(tmp, "uploads", case, ".ingestion_meta.json")
    if os.path.exists(meta):
        try:
            d = json.load(io.open(meta, encoding="utf-8"))
            d.pop("report_prefetch", None)
            json.dump(d, io.open(meta, "w", encoding="utf-8"))
        except Exception:
            os.remove(meta)
    for sub in ("doc_repo", "field_cache", "reports_out"):
        os.makedirs(os.path.join(tmp, sub), exist_ok=True)
    shutil.rmtree(os.path.join(tmp, "uploads", case, "reports"),
                  ignore_errors=True)

    import backend.env_loader as EL
    EL.load_project_env = lambda *a, **k: None     # .env must not reclaim the dirs
    os.environ["UPLOAD_DIR"] = os.path.join(tmp, "uploads")
    os.environ["DOC_REPO_DIR"] = os.path.join(tmp, "doc_repo")
    os.environ["FIELD_CACHE_DIR"] = os.path.join(tmp, "field_cache")
    os.environ["REPORTS_DIR"] = os.path.join(tmp, "reports_out")
    os.environ["USE_REPO_PIPELINE"] = "true"

    # _report_count_dir resolves against PROJECT_ROOT, not UPLOAD_DIR, so a
    # mocked run would append a FALSE "extraction" row to the real case's audit
    # trail. Snapshot it and put it back afterwards: this harness must leave no
    # trace in the real storage tree.
    rc_dir = os.path.join(_ROOT, "storage", "report_count", case)
    rc_backup = None
    if os.path.isdir(rc_dir):
        rc_backup = os.path.join(tmp, "report_count_backup")
        shutil.copytree(rc_dir, rc_backup)

    _forbid_provider()
    counter = Counter()
    stub = StubRouter(counter)
    from backend.llm import router as RT
    RT.get_router = lambda: stub
    import backend.rag.business_lookup as BL
    BL.lookup_insured_business = lambda name: ""   # no network

    from backend.rag.report_prefetch import precompute_report_assets
    t0 = time.time()
    out = precompute_report_assets(case, None, include_observation=True,
                                   department=os.environ.get("BENCH_DEPARTMENT", "Engineering"),
                                   report_type="ILA",
                                   sub_type="auto")
    elapsed = time.time() - t0
    print(f"\ncase {case}: status={out.get('status')} "
          f"fields={len(out.get('fields') or {})} wall={elapsed:.1f}s "
          f"(no provider latency — answers are instant stubs)")
    # the run's own repo (the temp copy): document types and the v2 routes classify every call
    doc_types, routes = {}, {}
    for _rp in glob.glob(os.path.join(tmp, "doc_repo", "*.json")):
        try:
            _repo = json.load(io.open(_rp, encoding="utf-8"))
        except Exception:
            continue
        doc_types.update(_repo.get("doc_types") or {})
        routes.update({k: (d or {}).get("policy_route") for k, d in (_repo.get("documents") or {}).items()})
    res = counter.report(f"PREFETCH · {case}", doc_types, routes)
    res["doc_types"], res["routes"] = doc_types, {k: v for k, v in routes.items() if v}
    # The quality gate: WHICH fields the run produced. An optimisation that
    # drops a key is a coverage regression however many tokens it saved, so the
    # key set is dumped for a straight before/after diff.
    keys = sorted((out.get("fields") or {}).keys())
    dump = os.environ.get("BENCH_FIELDS")
    if dump:
        io.open(dump, "w", encoding="utf-8").write("\n".join(keys) + "\n")
        print(f"field keys ({len(keys)}) written to {dump}")
    res["field_keys"] = keys
    res["wall_s"] = round(elapsed, 2)
    vals = os.environ.get("BENCH_VALUES")
    if vals:        # the whole field set, for a before / after VALUE diff
        io.open(vals, "w", encoding="utf-8").write(
            json.dumps(out.get("fields") or {}, indent=1, sort_keys=True, default=str))
    out_json = os.environ.get("BENCH_JSON")
    if out_json:
        io.open(out_json, "w", encoding="utf-8").write(json.dumps(res, indent=1, sort_keys=True))
    # Put the real extraction audit trail back exactly as it was.
    shutil.rmtree(rc_dir, ignore_errors=True)
    if rc_backup and os.path.isdir(rc_backup):
        shutil.copytree(rc_backup, rc_dir)
    shutil.rmtree(tmp, ignore_errors=True)
    return res


if __name__ == "__main__":
    cases = sys.argv[1:] or ["AKG_DL_26-27_03843"]
    for c in cases:
        run(c)
