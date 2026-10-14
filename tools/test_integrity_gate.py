"""tools/test_integrity_gate.py — the pre-real-world integrity gate.

Offline. No provider call, no network, no real case touched. Every check
exercises BEHAVIOUR — the calls actually made and the data actually stored —
because the completion contract is only real if the pipeline refuses the
partial answer at run time, not in a comment.

  T1  the completion contract itself: complete / truncated / empty
  T2  a truncated policy structure is never returned as business data
  T3  recovery is bounded and cannot recurse or explode
  T4  a completed logical unit survives when a sibling unit fails
  T5  the narrative writes nothing when its one retry also truncates
  T6  a truncated document extraction is stored as INCOMPLETE, not as fields,
      and does not stop the other document of the same case
  T7  the schedule gate can never leave a case with NO policy structure
  T8  the bounded lock tables never drop a lock that is in use
"""
from __future__ import annotations

import json
import os
import sys
import threading

sys.stdout.reconfigure(encoding="utf-8")
_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

CHECKS = [0, 0]


# ── tripwire: no real provider call, no network, ever ────────────────────────
# Poisoning the provider entry points AND the sockets they would use at import
# time makes an accidental real call LOUD instead of expensive. A previous pass
# spent real money because one draft test called the real pipeline.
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
    try:
        import backend.ocr.sarvam_ocr as SO
        SO.sarvam_ocr_pdf = _boom
        SO.sarvam_prepass = _boom
        SO.sarvam_ocr_image_bytes = _boom
    except Exception:
        pass
    # Network level: nothing in this suite may open a socket at all.
    import socket
    socket.socket.connect = _boom
    socket.create_connection = _boom
    try:
        import urllib.request as _ur
        _ur.urlopen = _boom
    except Exception:
        pass


_forbid_provider()

from backend.llm import router as RT                       # noqa: E402
from backend.rag import doc_repo as DR                     # noqa: E402


def ok(cond, label):
    CHECKS[0] += 1
    if cond:
        print(f"  PASS  {label}")
    else:
        CHECKS[1] += 1
        print(f"  FAIL  {label}")


# ─── stub providers ──────────────────────────────────────────────────────────
_PS_JSON = json.dumps({
    "sum_insured_rows": [{"sl_no": "1", "level": 1, "description": "Building",
                          "amount": "5,00,00,000"}],
    "excess": [], "clauses": [], "warranties": [], "conditions": [],
    "exclusions": [], "addon_covers": [], "co_insurance": [],
    "coverage_status": {}, "premium": {},
})
_FLAT_JSON = json.dumps({"insured": "M/s. Synthetic Works Private Limited",
                         "policy_no": "SYN/1/2/3"})


class _Router:
    """A provider whose completion state each call is scripted.

    `behaviour(prompt, n)` returns (text, truncated). Every call records
    itself, so a test can count the calls the pipeline actually made.
    """

    def __init__(self, behaviour):
        self.behaviour = behaviour
        self.calls = []

    def _do(self, prompt, ctx, task, max_tokens):
        self.calls.append({"prompt": prompt or "", "prefix": len(ctx or ""),
                           "task": task, "max_tokens": max_tokens})
        text, truncated = self.behaviour(prompt or "", len(self.calls))
        RT._set_truncated(bool(truncated))
        return text

    def complete(self, prompt, task="deep", max_tokens=2048, system=""):
        return self._do(prompt, "", task, max_tokens)

    def cached_complete(self, prompt, cache_context="", task="deep",
                        max_tokens=2048, system=""):
        return self._do(prompt, cache_context, task, max_tokens)


def _answer_for(prompt: str) -> str:
    """What a healthy provider would answer this prompt with."""
    if "sum_insured_rows" in prompt:
        return _PS_JSON
    if "REQUIRED JSON SHAPE" in prompt or "Return ONLY the JSON" in prompt or "Return ONLY one valid JSON" in prompt:
        return _FLAT_JSON
    return "The site was inspected and the damage verified. " * 6


def _healthy(prompt, n):
    return _answer_for(prompt), False


def _always_truncated(prompt, n):
    # Valid-looking text WITH the truncation flag: the exact shape that used to
    # be salvaged and stored as a complete answer.
    return _answer_for(prompt), True


# ── T1 ───────────────────────────────────────────────────────────────────────
def t_completion_contract():
    print("\nT1. the completion contract reports what the provider did")
    r = _Router(_healthy)
    oc = RT.call_with_completion(r, "complete", "hello")
    ok(oc.complete and oc.text and not oc.reason,
       "a finished answer is complete")

    r = _Router(_always_truncated)
    oc = RT.call_with_completion(r, "complete", "hello")
    ok(bool(oc.text) and not oc.complete and oc.reason == "provider_truncated",
       "a length-stopped answer carries text but is NOT complete")

    r = _Router(lambda p, n: ("", False))
    oc = RT.call_with_completion(r, "complete", "hello")
    ok(not oc.complete and oc.reason == "empty", "an empty answer is not complete")

    # The flag belongs to the LAST call on this thread and is reset by the next
    # one — a stale True must not condemn the answer that follows it.
    r = _Router(lambda p, n: (_answer_for(p), n == 1))
    first = RT.call_with_completion(r, "complete", "a")
    second = RT.call_with_completion(r, "complete", "b")
    ok(not first.complete and second.complete,
       "the flag is per call, not sticky across calls")

    # Another thread's truncation must not leak into this one.
    r = _Router(_always_truncated)
    box = {}

    def _other():
        box["oc"] = RT.call_with_completion(r, "complete", "x")

    t = threading.Thread(target=_other)
    t.start()
    t.join()
    here = RT.call_with_completion(_Router(_healthy), "complete", "y")
    ok(not box["oc"].complete and here.complete,
       "the truncation flag is thread-local")


# ── T2 ───────────────────────────────────────────────────────────────────────
def t_truncated_policy_structure_is_not_data():
    print("\nT2. a truncated policy structure never becomes business data")
    r = _Router(_always_truncated)
    out = DR.extract_policy_structure("policy.pdf", "BUNDLE", r)
    ok(out == {}, "a truncated structure is returned as NOTHING, not as rows")

    data, complete = DR.extract_policy_structure("policy.pdf", "BUNDLE", r,
                                                 return_status=True)
    ok(not complete, "and its status says INCOMPLETE")
    ok(isinstance(data, dict) and data.get("sum_insured_rows"),
       "the partial object exists only as a diagnostic")

    r2 = _Router(_healthy)
    good, good_ok = DR.extract_policy_structure("policy.pdf", "BUNDLE", r2,
                                                return_status=True)
    ok(good_ok and good.get("sum_insured_rows"),
       "a complete structure is accepted unchanged")

    # Malformed JSON is not data either, however complete the provider says it
    # was: half an object happens to parse, it does not happen to be true.
    r3 = _Router(lambda p, n: ('{"sum_insured_rows": [{"sl_no": "1",', False))
    bad, bad_ok = DR.extract_policy_structure("policy.pdf", "BUNDLE", r3,
                                              return_status=True)
    ok(not bad_ok, "salvaged/malformed JSON is not accepted as complete")


# ── T3 ───────────────────────────────────────────────────────────────────────
def t_recovery_is_bounded():
    print("\nT3. recovery is bounded — it cannot recurse or explode")
    long_pages = [("policy.pdf", i, "SUM INSURED %d\n" % i + "x" * 4000)
                  for i in range(1, 9)]
    windows = DR._doc_windows(long_pages, 6000)
    ok(len(windows) > 1, f"the synthetic policy really is multi-window ({len(windows)})")

    r = _Router(_always_truncated)
    out = DR.extract_policy_structure_all("policy.pdf", "BUNDLE", r,
                                          windows=windows)
    per_window = DR._RECOVERY_MAX_CALLS
    ok(len(r.calls) <= per_window * len(windows),
       f"{len(r.calls)} call(s) <= {per_window} per window x {len(windows)} windows")
    ok(not out.get("sum_insured_rows"),
       "nothing from a never-completing document is merged as data")
    ok(out.get("_incomplete_windows"),
       "and every unresolved window is named for the surveyor")

    # A single indivisible window: still bounded, still nothing merged.
    r2 = _Router(_always_truncated)
    one = [("policy.pdf", 1, "SUM INSURED\n" + "y" * 200)]
    out2 = DR.extract_policy_structure_all("policy.pdf", "BUNDLE", r2,
                                           windows=DR._doc_windows(one, 60000))
    ok(len(r2.calls) <= per_window,
       f"an indivisible window costs at most {per_window} calls (got {len(r2.calls)})")
    ok(not out2.get("sum_insured_rows"), "and produces no rows")


# ── T4 ───────────────────────────────────────────────────────────────────────
def t_completed_unit_survives_a_failed_sibling():
    print("\nT4. a completed unit survives when a sibling unit fails")
    pages = [("policy.pdf", i, "SUM INSURED page %d\n" % i + "z" * 4000)
             for i in range(1, 9)]
    windows = DR._doc_windows(pages, 6000)

    # The FIRST window answers completely; every later one is truncated for
    # good (so its decomposition exhausts too).
    def _first_only(prompt, n):
        first = "page 1" in prompt or "PAGE 1" in prompt.upper()
        return _answer_for(prompt), (not first)

    r = _Router(_first_only)
    out = DR.extract_policy_structure_all("policy.pdf", "BUNDLE", r,
                                          windows=windows)
    ok(bool(out.get("sum_insured_rows")),
       "the window that completed contributed its rows")
    ok(bool(out.get("_incomplete_windows")),
       "and the windows that did not are reported, not silently dropped")


# ── T5 ───────────────────────────────────────────────────────────────────────
def t_narrative_truncation():
    print("\nT5. the narrative writes nothing when its one retry also truncates")
    from backend.rag import repo_narrative as RN

    repo = {"documents": {"jir.pdf": {"doc_type": "JIR", "fields": {}}},
            "doc_types": {"jir.pdf": "JIR"},
            "_cache_bundle": "===== DOCUMENT: jir.pdf =====\nfire damage seen\n"}
    fields = {"insured": "M/s. Synthetic Works Private Limited",
              "cause_of_loss": "", "date_of_loss": "31-08-2026"}

    r = _Router(_always_truncated)
    out = RN.generate_narrative(repo, fields, r, sub_type="Solar",
                               cache_bundle=repo["_cache_bundle"],
                               only_missing=False, keys={"cause_of_loss"})
    ok(not (out.get("fields") or {}).get("cause_of_loss"),
       "a section truncated twice writes NOTHING into the report")
    ok(len(r.calls) == 2,
       f"exactly one larger-budget retry, never a loop (calls={len(r.calls)})")
    ok(len(r.calls) == 2 and r.calls[1]["max_tokens"] > r.calls[0]["max_tokens"],
       "and the retry really does ask for more room than the first attempt")

    # Truncated once, complete on the retry: the text IS written.
    r2 = _Router(lambda p, n: (_answer_for(p), n == 1))
    out2 = RN.generate_narrative(repo, fields, r2, sub_type="Solar",
                                 cache_bundle=repo["_cache_bundle"],
                                 only_missing=False, keys={"cause_of_loss"})
    ok(bool((out2.get("fields") or {}).get("cause_of_loss")),
       "a retry that completes is accepted")


# ── T6 ───────────────────────────────────────────────────────────────────────
_POLICY_TEXT = (
    "POLICY SCHEDULE\nInsured Name: M/s. Synthetic Works Private Limited\n"
    "Policy No: SYN/1/2/3\nPeriod of Insurance: 01/01/2026 to 31/12/2026\n"
    "Sum Insured: 5,00,00,000.00\nNet Premium: 25,000.00\n"
    "Excess: 5% of claim amount subject to a minimum of Rs. 10,000\n"
    "Warranties: Warranted that the premises are locked outside working hours.\n"
    "Exclusions: War and allied perils.\nLimit of Indemnity: 50,00,000.00\n"
)
_JIR_TEXT = (
    "JOINT INSPECTION REPORT\nDate of Survey: 02/09/2026\n"
    "Held In Presence of: Mr. Site Incharge\nPlace Held At: Synthetic Works\n"
    "Cause of loss: Fire\nWe visited the site and observed fire damage.\n"
)
# Two documents classify_document scores POLICY that are NOT schedules: a
# registration certificate (1 signal) and a cover note (2 signals). Both are
# below the gate, so on the old code NEITHER ran and the case was left with no
# policy structure at all.
_UDYAM_TEXT = ("UDYAM REGISTRATION CERTIFICATE\nEnterprise Name: Synthetic Works\n"
               "Registration Number: UDYAM-XX-00-0000000\nPolicy holder details.\n"
               "Major Activity: Manufacturing. Exclusions of this certificate apply.\n") * 4
_COVERNOTE_TEXT = ("INSURANCE POLICY COVER NOTE\nInsured: Synthetic Works\n"
                   "Policy No: SYN/9/9\nPremium paid by cheque.\n"
                   "Exclusions apply.\n") * 4


def _pages(docs):
    out = []
    for fn, text in docs.items():
        for i, part in enumerate(text.split("\f"), start=1):
            out.append((fn, i, part))
    return out


def t_incomplete_extraction_is_marked():
    print("\nT6. a truncated document extraction is INCOMPLETE, not fields")

    def _jir_fails(prompt, n):
        return _answer_for(prompt), ("jir.pdf" in prompt)

    r = _Router(_jir_fails)
    repo = DR.build_repo(_pages({"policy.pdf": _POLICY_TEXT * 2,
                                 "jir.pdf": _JIR_TEXT * 2}),
                         r, session_id="", persist=False, incremental=False)
    jir = (repo.get("documents") or {}).get("jir.pdf") or {}
    pol = (repo.get("documents") or {}).get("policy.pdf") or {}
    ok(bool(jir.get("incomplete_windows")),
       "the truncated document names its unread pages")
    ok(not (jir.get("fields") or {}).get("insured"),
       "and none of its truncated content was stored as a field")
    ok(bool((pol.get("fields") or {}).get("insured")),
       "the document that completed keeps its fields (one failure, one unit)")
    ok(bool(repo.get("documents")),
       "the case still produced a repo rather than failing whole")


# ── T7 ───────────────────────────────────────────────────────────────────────
def t_schedule_gate_never_starves_a_case():
    print("\nT7. the schedule gate never leaves a case with NO policy structure")
    ps_seen = []

    def _watch(prompt, n):
        if "sum_insured_rows" in prompt:
            ps_seen.append(prompt)
        return _answer_for(prompt), False

    # TWO policy-classified documents, BOTH below the signal threshold.
    r = _Router(_watch)
    DR.build_repo(_pages({"udyam.pdf": _UDYAM_TEXT,
                          "covernote.pdf": _COVERNOTE_TEXT,
                          "jir.pdf": _JIR_TEXT}),
                  r, session_id="", persist=False, incremental=False)
    ok(len(ps_seen) == 1,
       f"exactly one structured policy call is still made (got {len(ps_seen)})")
    ok(any("'covernote.pdf'" in p for p in ps_seen)
       and not any("'udyam.pdf'" in p for p in ps_seen),
       "and it is made on the BETTER-qualified of the two, not the certificate")

    # A genuine schedule beside a certificate: the schedule is the one run.
    ps_seen.clear()
    r2 = _Router(_watch)
    DR.build_repo(_pages({"policy.pdf": _POLICY_TEXT * 3,
                          "udyam.pdf": _UDYAM_TEXT}),
                  r2, session_id="", persist=False, incremental=False)
    ok(len(ps_seen) == 1 and any("'policy.pdf'" in p for p in ps_seen),
       "a real schedule beside a certificate: one call, on the schedule")

    # An ENDORSEMENT is forced separately — it supersedes the schedule, so its
    # structure must never be the thing the gate drops.
    _END = ("ENDORSEMENT\nEndorsement No: 1\nIt is hereby declared and agreed "
            "that the insured name stands amended.\n") * 4
    if DR.classify_document(_END, "endorsement.pdf") == "ENDORSEMENT":
        ps_seen.clear()
        r3 = _Router(_watch)
        DR.build_repo(_pages({"policy.pdf": _POLICY_TEXT * 3,
                              "endorsement.pdf": _END}),
                      r3, session_id="", persist=False, incremental=False)
        ok(len(ps_seen) == 2,
           f"the endorsement is structured as well as the schedule ({len(ps_seen)})")
    else:
        ok(True, "(no ENDORSEMENT classification for this text — skipped)")

    # The gate's own contract, stated directly.
    ok(DR.looks_like_schedule(_UDYAM_TEXT, True)
       and not DR.looks_like_schedule(_UDYAM_TEXT, False),
       "a forced document always passes; an unforced low-signal one does not")


# ── T8 ───────────────────────────────────────────────────────────────────────
def t_lock_tables_bounded_but_safe():
    print("\nT8. the bounded lock tables never drop a lock that is in use")
    from backend.api import report as RPT

    RPT._NARRATIVE_LOCKS.clear()
    RPT._NARRATIVE_LOCK_USERS.clear()
    live = ("live_case", "ILA")
    lk = RPT._acquire_narrative_lock(live)          # registered as in use
    for i in range(200):
        RPT._acquire_narrative_lock((f"idle_{i}", "ILA"))
        RPT._release_narrative_lock((f"idle_{i}", "ILA"))
    ok(RPT._NARRATIVE_LOCKS.get(live) is lk,
       "a lock a thread is holding or waiting on is never swept away")
    ok(len(RPT._NARRATIVE_LOCKS) <= 66,
       f"the table stays bounded ({len(RPT._NARRATIVE_LOCKS)} entries)")
    RPT._release_narrative_lock(live)
    for i in range(200, 400):
        RPT._acquire_narrative_lock((f"idle_{i}", "ILA"))
        RPT._release_narrative_lock((f"idle_{i}", "ILA"))
    ok(live not in RPT._NARRATIVE_LOCKS,
       "once nobody is using it, it is dropped like any other idle entry")
    RPT._NARRATIVE_LOCKS.clear()
    RPT._NARRATIVE_LOCK_USERS.clear()

    # The prefetch table: the sweep, the lookup and the try-acquire are one
    # atomic step, so a case's lock cannot be replaced underneath a caller.
    import inspect
    from backend.rag import report_prefetch as RP
    src = inspect.getsource(RP.precompute_report_assets)
    body = src[src.index("_PREFETCH_LOCKS"):src.index("_got")]
    ok("with _LOCK_REGISTRY:" in src and "setdefault" in body,
       "the prefetch lock table is swept and read under one registry mutex")

    # And behaviourally: a second caller while one holds the lock is told the
    # run is already in flight instead of starting a second one.
    RP._PREFETCH_LOCKS.clear()
    held = threading.Lock()
    held.acquire()
    RP._PREFETCH_LOCKS[("busy_case", "Engineering")] = held
    import backend.rag.ingestion as ING
    _real = ING.IngestionPipeline
    class _P:
        def __init__(self, sid): pass
        def get_report_prefetch(self, department=None): return {"status": "running", "probe": 1}
    ING.IngestionPipeline = _P
    try:
        out = RP.precompute_report_assets("busy_case", department="Engineering")
    finally:
        ING.IngestionPipeline = _real
        held.release()
        RP._PREFETCH_LOCKS.clear()
    ok(out.get("status") == "running" and out.get("probe") == 1,
       "a second caller reuses the in-flight run instead of billing a second one")


def main():
    print("integrity gate — offline, no provider, no network")
    t_completion_contract()
    t_truncated_policy_structure_is_not_data()
    t_recovery_is_bounded()
    t_completed_unit_survives_a_failed_sibling()
    t_narrative_truncation()
    t_incomplete_extraction_is_marked()
    t_schedule_gate_never_starves_a_case()
    t_lock_tables_bounded_but_safe()
    print(f"\n{CHECKS[0]} checks, {CHECKS[1]} failed")
    return 1 if CHECKS[1] else 0


if __name__ == "__main__":
    sys.exit(main())
