"""tools/test_optimization_pass.py — the O-pass optimizations, proven by running.

Offline. No provider call, no network, no real case touched. Every check
exercises BEHAVIOUR (calls made, bytes sent, fields produced) rather than
source text, because a token saving is only real if the pipeline actually stops
sending the bytes — and only acceptable if it still produces the same fields.

  O1  the prefetch no longer makes a call whose only output nothing reads
  O2  the structured POLICY pass runs on a schedule and not on a certificate,
      and NEVER skips a case's only policy document
  O3  the narrative bundle caps the policy's reference copy; extraction keeps
      every page, and single-pass mode keeps the bundle whole
  O4  measured values are pinned from the FULL text, so a capped bundle cannot
      cost the narrative a measurement
  O5  survey detection sees a JIR that is not a PDF (and re-reads nothing)
  O6  the per-case lock tables are bounded
"""
from __future__ import annotations

if __name__ == '__main__':
    if __package__:
        from ._test_workspace import contain_legacy_test
    else:
        from _test_workspace import contain_legacy_test
    contain_legacy_test(__file__, __name__)


import io
import json
import os
import shutil
import sys
import tempfile

sys.stdout.reconfigure(encoding="utf-8")
_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

CHECKS = [0, 0]


# ── tripwire: no real provider call, ever ────────────────────────────────────
# The first draft of the lock test called the real precompute_report_assets,
# which ran the whole pipeline against the live provider and spent real money.
# Poisoning the provider entry points at import makes that failure LOUD instead
# of expensive: a stray real call raises here rather than reaching the network.
def _forbid_provider():
    from backend.llm import router as RT

    def _boom(*a, **k):
        raise AssertionError(
            "a REAL provider call was attempted — this suite must be offline")

    RT._cloud_complete = _boom
    RT._openai_complete = _boom
    RT._claude_complete = _boom
    import backend.rag.embedding_factory as EF
    EF._OpenAIEmbedding._call = _boom


_forbid_provider()


def ok(cond, label):
    CHECKS[0] += 1
    if cond:
        print(f"  PASS  {label}")
    else:
        CHECKS[1] += 1
        print(f"  FAIL  {label}")


# ─── a real prefetch over a synthetic case, with a counting stub provider ────
_POLICY_TEXT = (
    "POLICY SCHEDULE\nInsured Name: M/s. Synthetic Works Private Limited\n"
    "Policy No: SYN/1/2/3\nPeriod of Insurance: 01/01/2026 to 31/12/2026\n"
    "Sum Insured: 5,00,00,000.00\nNet Premium: 25,000.00\n"
    "Excess: 5% of claim amount subject to a minimum of Rs. 10,000\n"
    "Warranties: Warranted that the premises are locked outside working hours.\n"
    "Exclusions: War and allied perils.\nLimit of Indemnity: 50,00,000.00\n"
) * 4
_CERT_TEXT = (
    "UDYAM REGISTRATION CERTIFICATE\nEnterprise Name: Synthetic Works\n"
    "Registration Number: UDYAM-XX-00-0000000\nDate of Incorporation: 2017\n"
    "Major Activity: Manufacturing. Exclusions of this certificate apply.\n"
) * 4
_JIR_TEXT = (
    "JOINT INSPECTION REPORT\nDate of Survey: 02/09/2026\n"
    "Held In Presence of: Mr. Site Incharge\nPlace Held At: Synthetic Works\n"
    "Survey Particulars\nCause of loss: Fire\n"
    "Observations & Findings\nWe visited the site and observed fire damage.\n"
) * 3


class _Stub:
    def __init__(self):
        self.calls = []

    def _rec(self, prompt, ctx, task, max_tokens):
        from backend.llm import router as RT
        RT._set_truncated(False)
        self.calls.append({"prompt": prompt or "", "prefix": len(ctx or ""),
                           "task": task, "max_tokens": max_tokens})
        p = prompt or ""
        if "sum_insured_rows" in p:
            return json.dumps({"sum_insured_rows": [], "excess": [],
                               "clauses": [], "warranties": [], "conditions": [],
                               "exclusions": [], "addon_covers": [],
                               "co_insurance": [], "coverage_status": {},
                               "premium": {}})
        if "REQUIRED JSON SHAPE" in p or "Return ONLY the JSON object" in p:
            return json.dumps({"insured": "M/s. Synthetic Works Private Limited",
                               "policy_no": "SYN/1/2/3",
                               "date_of_loss": "31/08/2026"})
        if "JSON array" in p:
            return "[]"
        if p.rstrip().endswith("JSON:"):
            return "{}"
        return ("The affected stock was inspected and verified against the "
                "submitted records during our survey. ") * 4

    def complete(self, prompt, task="deep", max_tokens=2048, system=""):
        return self._rec(prompt, "", task, max_tokens)

    def cached_complete(self, prompt, cache_context="", task="deep",
                        max_tokens=2048, system=""):
        return self._rec(prompt, cache_context, task, max_tokens)


def _run_prefetch(docs: dict, case="syn_case"):
    """Run the REAL prefetch over a synthetic case. Returns (stub, payload)."""
    tmp = tempfile.mkdtemp(prefix="opt_")
    up = os.path.join(tmp, "uploads", case)
    os.makedirs(up, exist_ok=True)
    for name, text in docs.items():
        io.open(os.path.join(up, name), "w", encoding="utf-8").write(text)
    for sub in ("doc_repo", "field_cache", "reports_out"):
        os.makedirs(os.path.join(tmp, sub), exist_ok=True)

    import backend.env_loader as EL
    EL.load_project_env = lambda *a, **k: None
    saved = {k: os.environ.get(k) for k in
             ("UPLOAD_DIR", "DOC_REPO_DIR", "FIELD_CACHE_DIR", "REPORTS_DIR",
              "USE_REPO_PIPELINE")}
    os.environ.update({"UPLOAD_DIR": os.path.join(tmp, "uploads"),
                       "DOC_REPO_DIR": os.path.join(tmp, "doc_repo"),
                       "FIELD_CACHE_DIR": os.path.join(tmp, "field_cache"),
                       "REPORTS_DIR": os.path.join(tmp, "reports_out"),
                       "USE_REPO_PIPELINE": "true"})
    stub = _Stub()
    from backend.llm import router as RT
    _real_get = RT.get_router
    RT.get_router = lambda: stub
    import backend.rag.business_lookup as BL
    _real_bl = BL.lookup_insured_business
    BL.lookup_insured_business = lambda name: ""
    try:
        from backend.rag.report_prefetch import precompute_report_assets
        out = precompute_report_assets(case, None, include_observation=True,
                                       department="Engineering",
                                       report_type="ILA", sub_type="Solar")
    finally:
        RT.get_router = _real_get
        BL.lookup_insured_business = _real_bl
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        shutil.rmtree(tmp, ignore_errors=True)
        # _report_count_dir resolves against PROJECT_ROOT, not UPLOAD_DIR, so
        # the extraction-count files land in the REAL storage tree. Remove the
        # synthetic case's, so a test leaves nothing behind.
        shutil.rmtree(os.path.join(_ROOT, "storage", "report_count", case),
                      ignore_errors=True)
    return stub, out


# ── O1 ───────────────────────────────────────────────────────────────────────
def t_no_dead_regarding_call():
    print("\nO1. no provider call is made for a field nothing reads")
    stub, out = _run_prefetch({"policy.txt": _POLICY_TEXT, "jir.txt": _JIR_TEXT})
    ok(out.get("status") == "ready", "the prefetch still completes")
    dead = [c for c in stub.calls if '"regarding"' in c["prompt"]]
    ok(not dead, f"no call asks for the Regarding lead sentence (found {len(dead)})")
    ok(not (out.get("fields") or {}).get("_regarding_line"),
       "and _regarding_line is not produced")

    # The Regarding block itself is unaffected: it is composed, not generated.
    from backend.api.report import _compose_regarding_v2
    txt = _compose_regarding_v2(dict(out.get("fields") or {},
                                     type_of_policy="Fire Policy",
                                     policy_no="SYN/1/2/3"), "")
    ok("The risk was covered under" in txt,
       "the Regarding block still carries its deterministic policy sentence")


# ── O2 ───────────────────────────────────────────────────────────────────────
def t_schedule_gate():
    print("\nO2. the structured policy pass runs on a schedule, not on a certificate")
    from backend.rag.doc_repo import (looks_like_schedule, schedule_signal_count,
                                      _SCHEDULE_MIN_SIGNALS)

    ok(schedule_signal_count(_POLICY_TEXT) >= _SCHEDULE_MIN_SIGNALS,
       f"a real schedule scores {schedule_signal_count(_POLICY_TEXT)} "
       f">= {_SCHEDULE_MIN_SIGNALS}")
    ok(schedule_signal_count(_CERT_TEXT) < _SCHEDULE_MIN_SIGNALS,
       f"a registration certificate scores {schedule_signal_count(_CERT_TEXT)}")
    ok(looks_like_schedule(_POLICY_TEXT), "the schedule passes the gate")
    ok(not looks_like_schedule(_CERT_TEXT), "the certificate does not")
    # The safety property: a case's ONLY policy document is never skipped,
    # whatever it scores — bad OCR must not cost a case its policy structure.
    ok(looks_like_schedule(_CERT_TEXT, only_policy_in_case=True),
       "a case's ONLY policy-classified document always passes")

    # End to end: two POLICY-classified documents, one structured pass.
    stub, out = _run_prefetch({"policy.txt": _POLICY_TEXT,
                               "certificate.txt": _CERT_TEXT})
    ps_calls = [c for c in stub.calls if "sum_insured_rows" in c["prompt"]]
    ok(len(ps_calls) == 1,
       f"one structured policy call for two policy-ish documents (got {len(ps_calls)})")
    ok(any("POLICY SCHEDULE" in c["prompt"] or "Sum Insured" in c["prompt"]
           for c in ps_calls), "and it is the schedule that was structured")


# ── O3 ───────────────────────────────────────────────────────────────────────
def t_narrative_bundle_caps_policy():
    print("\nO3. the narrative bundle caps the policy; extraction keeps every page")
    from backend.rag.doc_repo import _build_cache_bundle

    groups = {"policy.pdf": [("policy.pdf", i, _POLICY_TEXT) for i in range(1, 9)],
              "jir.pdf": [("jir.pdf", 1, _JIR_TEXT)]}
    types = {"policy.pdf": "POLICY", "jir.pdf": "JIR"}
    full = _build_cache_bundle(groups, doc_types=types)
    capped = _build_cache_bundle(groups, doc_types=types, policy_cap=2000)
    ok(len(capped) < len(full),
       f"the capped bundle is smaller ({len(capped):,} < {len(full):,})")
    ok(_JIR_TEXT[:60].strip() in capped,
       "the evidence documents are still carried in full")
    ok("POLICY SCHEDULE" in capped,
       "the policy's HEAD survives (About the Insured reads the occupancy there)")

    # End to end: the bundle the narrative is given is the capped one, and the
    # windows the extraction reads are NOT capped.
    stub, out = _run_prefetch({"policy.txt": _POLICY_TEXT * 8,
                               "jir.txt": _JIR_TEXT})
    narr = [c for c in stub.calls if c["prefix"] and "VERIFIED FACTS" in c["prompt"]]
    extr = [c for c in stub.calls if "REQUIRED JSON SHAPE" in c["prompt"]
            or "Extract EVERY field" in c["prompt"]]
    ok(bool(narr) and bool(extr), "both stages ran")
    if extr:
        # THE invariant: extraction reads the policy in full. Where the text
        # travels depends on the route the orchestrator picked — in the
        # windowed route it is in the request body, in the single-pass route it
        # is the (uncapped) cached bundle — so assert coverage, not the route.
        probe = "Limit of Indemnity: 50,00,000.00"
        seen = any(probe in c["prompt"] for c in extr) or \
            any(c["prefix"] >= len(_POLICY_TEXT) * 8 for c in extr)
        ok(seen, "extraction still reads the policy's own text in full")
    if narr:
        ok(max(c["prefix"] for c in narr) <= max(c["prefix"] for c in extr),
           "the narrative never carries MORE policy text than extraction does")


# ── O4 ───────────────────────────────────────────────────────────────────────
def t_measurements_pinned_from_full_text():
    print("\nO4. measured values are pinned from the FULL text, not the bundle")
    from backend.rag.doc_repo import _measured_from_full
    from backend.rag.repo_narrative import measured_facts

    body = ("Site report. " * 200 +
            "The water level was recorded at 1.5 ft above floor level. "
            + "Tail text. " * 200)
    groups = {"site.pdf": [("site.pdf", 1, body)]}
    pinned = _measured_from_full(groups)
    ok(pinned.get("water_level") == "1.5 ft",
       f"the measurement is pinned from the document ({pinned!r})")

    # A bundle that lost the middle must not lose the pinned value.
    starved = "Site report. " * 5
    ok(not measured_facts(starved).get("water_level"),
       "a starved bundle on its own carries no measurement")

    class _R:
        def cached_complete(self, prompt, cache_context="", task="deep",
                            max_tokens=2048, system=""):
            from backend.llm import router as RT
            RT._set_truncated(False)
            self.seen = prompt
            return "The water level was about 2 ft."

    r = _R()
    repo = {"documents": {"site.pdf": {"doc_type": "JIR", "fields": {}}},
            "doc_types": {"site.pdf": "JIR"}, "by_field": {},
            "_measured": pinned}
    from backend.rag.repo_narrative import generate_narrative
    generate_narrative(repo, {"insured": "M/s. T"}, r, cache_bundle=starved,
                       keys={"cause_of_loss"}, only_missing=False)
    ok("1.5 ft" in getattr(r, "seen", ""),
       "the pinned value still reaches the prompt from a starved bundle")


# ── O5 ───────────────────────────────────────────────────────────────────────
def t_survey_detection_sees_non_pdf():
    print("\nO5. survey detection sees a JIR that is not a PDF")
    from backend.rag import report_prefetch as RP

    tmp = tempfile.mkdtemp(prefix="opt5_")
    case = "syn_survey"
    up = os.path.join(tmp, "uploads", case)
    os.makedirs(up, exist_ok=True)
    # Deliberately NOT a .pdf — the readers used to glob "*.pdf" only, so a
    # scanned JIR uploaded as an image/DOCX/TXT was invisible and the survey
    # particulars it supports were cleared as "no survey document".
    io.open(os.path.join(up, "site record.txt"), "w",
            encoding="utf-8").write(_JIR_TEXT)
    _old = os.environ.get("UPLOAD_DIR")
    os.environ["UPLOAD_DIR"] = os.path.join(tmp, "uploads")
    try:
        RP._PAGES_MEMO.clear()
        ok(RP._has_survey_document(case) is True,
           "a non-PDF survey document IS detected")
        pages = RP._get_survey_pages(case)
        ok(bool(pages) and pages[0][0] == "site record.txt",
           "and its pages are returned for survey extraction")
        texts = RP._doc_texts(case)
        ok("site record.txt" in texts and "Date of Survey" in texts["site record.txt"],
           "the shared text map covers it too")
    finally:
        if _old is None:
            os.environ.pop("UPLOAD_DIR", None)
        else:
            os.environ["UPLOAD_DIR"] = _old
        RP._PAGES_MEMO.clear()
        shutil.rmtree(tmp, ignore_errors=True)


# ── O6 ───────────────────────────────────────────────────────────────────────
def t_lock_tables_are_bounded():
    print("\nO6. the per-case lock tables are bounded")
    import threading
    from backend.rag import report_prefetch as RP
    from backend.api import report as R

    # The sweep is the only thing under test, so the WORK each entry point does
    # is stubbed out. Calling the real precompute_report_assets here would run
    # the whole pipeline against the live provider — which is exactly what this
    # test did on its first draft, and it cost real money.
    RP._PREFETCH_LOCKS.clear()
    RP._COVERAGE_NOTES.clear()
    for i in range(80):
        RP._PREFETCH_LOCKS[f"case_{i}"] = threading.Lock()
        RP._COVERAGE_NOTES[f"case_{i}"] = ["note"]
    held = threading.Lock()
    held.acquire()
    RP._PREFETCH_LOCKS["busy_case"] = held          # an in-flight case
    _real_inner = RP._precompute_report_assets
    RP._precompute_report_assets = lambda *a, **k: {"status": "stubbed"}
    try:
        RP.precompute_report_assets("case_0", None, department="Engineering")  # triggers the sweep only
        ok(len(RP._PREFETCH_LOCKS) < 80,
           f"idle case locks are dropped (now {len(RP._PREFETCH_LOCKS)})")
        ok("busy_case" in RP._PREFETCH_LOCKS,
           "a lock that is HELD is never dropped")
        ok(not RP._COVERAGE_NOTES.get("case_1"),
           "the coverage notes of a swept case go with it")
    finally:
        RP._precompute_report_assets = _real_inner
        held.release()
        RP._PREFETCH_LOCKS.clear()
        RP._COVERAGE_NOTES.clear()
        # precompute_report_assets constructs an IngestionPipeline before the
        # stub is reached, and its __init__ makedirs the case folder — which
        # GET /workspaces then lists as a real case. Leave nothing behind.
        shutil.rmtree(os.path.join(_ROOT, "storage", "uploads", "case_0"),
                      ignore_errors=True)

    R._NARRATIVE_LOCKS.clear()
    for i in range(80):
        R._NARRATIVE_LOCKS[(f"c{i}", "ILA")] = threading.Lock()
    _real_locked = R._resolve_narrative_locked
    R._resolve_narrative_locked = lambda *a, **k: None
    try:
        req = R.ReportRequest(session_id="c0", report_type="ILA")
        R._resolve_narrative(req, {}, {}, {})
        ok(len(R._NARRATIVE_LOCKS) < 80,
           f"narrative locks are bounded too (now {len(R._NARRATIVE_LOCKS)})")
    finally:
        R._resolve_narrative_locked = _real_locked
        R._NARRATIVE_LOCKS.clear()


def main():
    print("=" * 70)
    print("O-pass optimizations — offline, zero provider cost")
    print("=" * 70)
    for fn in (t_no_dead_regarding_call, t_schedule_gate,
               t_narrative_bundle_caps_policy,
               t_measurements_pinned_from_full_text,
               t_survey_detection_sees_non_pdf, t_lock_tables_are_bounded):
        try:
            fn()
        except Exception as e:
            import traceback
            CHECKS[0] += 1
            CHECKS[1] += 1
            print(f"  FAIL  {fn.__name__} raised {type(e).__name__}: {e}")
            traceback.print_exc()
    print("\n" + "=" * 70)
    print(f"{CHECKS[0]} checks, {CHECKS[1]} failed")
    print("=" * 70)
    return 1 if CHECKS[1] else 0


if __name__ == "__main__":
    sys.exit(main())
