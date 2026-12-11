"""Fire ILA post-integration regressions (2026-11-21), offline, synthetic, zero network.

D1  a ready prefetch written by an earlier derivation algorithm is 'changed' evidence: the
    Builder's open re-derives the facts once (mode 'open'); a current one is left alone; the
    versioned place keys are dropped from a stale read, never served as current.
D2  'our survey record' by ROLE and CONTENT (repo_fill.survey_record_role): a survey note the
    classifier left GENERAL still supplies the survey site (and the place-of-loss / survey-site
    separation); another party's record (a policy-typed earlier loss advice, an OEM / repairer
    service report, another surveyor's report) never does; the chronology compares an untyped
    record and skips only a positive other-party one.
D3  a surveyor-typed Observations section prints AS TYPED -- numbering, bullets, punctuation,
    blank lines -- through Builder -> save (the REAL overrides router, isolated DB) -> reopen ->
    generation -> DOCX + PDF; generated points keep the numbered form.
S   the standard PREAMBLE / PROVISION 'physical inspection' wording is kept and, without our
    survey record, raises a CRITICAL release item (FINAL waits); a typed section is the
    surveyor's own.
"""
from __future__ import annotations

import copy
import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))
try:
    from tools._test_workspace import contain_legacy_test
except ImportError:
    from _test_workspace import contain_legacy_test
contain_legacy_test(__file__, __name__)
sys.stdout.reconfigure(encoding="utf-8")

TMP = tempfile.mkdtemp(prefix="postint_")
import _report_quality_fixture as FX  # noqa: E402

FX.offline(TMP)
from backend.rag import repo_fill as RF  # noqa: E402
from backend.rag import derived_version as DV  # noqa: E402
from backend.api import report as R  # noqa: E402

CHECKS = {"n": 0, "failed": 0}


def run_coro(c):
    """Drive an endpoint coroutine without an event loop (the offline poison refuses the
    loop's local socketpair); the endpoints awaited here never suspend."""
    try:
        c.send(None)
    except StopIteration as e:
        return e.value
    raise RuntimeError("endpoint suspended")


def ok(cond, msg):
    CHECKS["n"] += 1
    if not cond:
        CHECKS["failed"] += 1
        print("FAIL", msg)


# ── D1 ─────────────────────────────────────────────────────────────────────────
import backend.rag.ingestion as ING  # noqa: E402
_saved_ing = (ING.active_documents, ING.inactive_documents)
ING.active_documents = lambda sid: [{"name": "a.pdf", "sha256": "1" * 64}]
ING.inactive_documents = lambda sid: []
inv = ING.inventory_of(ING.active_documents("x"))
cur = {"status": "ready", "evidence_inventory": inv,
       "fields": {DV.STAMP_KEY: DV.current_version(), "insured": "M/s. Synthetic Ltd."}}
old = copy.deepcopy(cur)
old["fields"][DV.STAMP_KEY] = "2026-10-22.fire1"
ok(R.evidence_state("x", cur)["status"] == "current" and "derivation" not in R.evidence_state("x", cur),
   "D1 a current stamp over the same documents is current (no re-derive)")
st = R.evidence_state("x", old)
ok(st["status"] == "changed" and st["derivation"] == {"stale": True, "held": "2026-10-22.fire1",
                                                      "current": DV.current_version()},
   "D1 an older stamp is changed evidence, with the reason: %r" % st)
ok(not any(st["changes"].values()), "D1 a version-only change names no document as changed")
nostamp = copy.deepcopy(cur)
nostamp["fields"].pop(DV.STAMP_KEY)
ok(R.evidence_state("x", nostamp)["status"] == "changed", "D1 an unstamped ready state is stale")
running = dict(old, status="running")
ok("derivation" not in R.evidence_state("x", running), "D1 a run in progress is never flagged")
ok("derivation" not in R.evidence_state("x", {"status": "ready", "evidence_inventory": inv, "fields": {}}),
   "D1 an empty field set is not a derived state")
ING.active_documents, ING.inactive_documents = _saved_ing
ok(DV.DERIVED_VERSION != "2026-10-22.fire1", "D1 the derivation version moved with the final corrections")
f, n = DV.drop_stale({DV.STAMP_KEY: "2026-10-22.fire1", "fire_loss_location": "A", "fire_survey_location": "B",
                      "insured": "M/s. X Ltd."})
ok("fire_loss_location" not in f and "fire_survey_location" not in f and f.get("insured") == "M/s. X Ltd."
   and DV.STALE_NOTE in f.get("_coverage_notes", ""),
   "D1 a stale read drops the re-read places, keeps a non-derived value, names why")
f2, n2 = DV.drop_stale({DV.STAMP_KEY: DV.current_version(), "fire_loss_location": "A"})
ok(n2 == 0 and f2["fire_loss_location"] == "A", "D1 a current read is untouched")

# the refresh endpoint re-derives a stale ready state in mode 'open' (never 'reextract')
_calls = []


class _BG:
    def add_task(self, fn, *a, **k):
        _calls.append(a)


class _Pipe:
    def __init__(self, *_a, **_k):
        pass

    def get_report_prefetch(self, *_a, **_k):
        return copy.deepcopy(old)

    def set_report_prefetch(self, *_a, **_k):
        pass


_saved_pipe, _saved_ev, _saved_prof = ING.IngestionPipeline, R.evidence_state, R._profile_or_409
ING.IngestionPipeline = _Pipe
R._profile_or_409 = lambda sid, d, t, s: ("Fire", "ILA", "Fire")
R.evidence_state = lambda sid, pf: {"status": "changed", "changes": {}, "derivation": {"stale": True}}
out = R.refresh_prefetch("x", _BG(), department="Fire", report_type="ILA", sub_type="Fire")
ok(out.get("started") and _calls and _calls[-1][-1] == "open",
   "D1 a stale ready state is re-derived once in mode 'open' (no paid narrative): %r" % (_calls[-1:],))
R.evidence_state = lambda sid, pf: {"status": "current", "changes": {}}
_calls.clear()
out = R.refresh_prefetch("x", _BG(), department="Fire", report_type="ILA", sub_type="Fire")
ok(out.get("started") is False and not _calls, "D1 a current ready state starts nothing")
ING.IngestionPipeline, R.evidence_state, R._profile_or_409 = _saved_pipe, _saved_ev, _saved_prof

# ── D2 ─────────────────────────────────────────────────────────────────────────
ok(RF.survey_record_role("JIR") == "ours" and RF.survey_record_role("MOM") == "ours",
   "D2 a JIR / minutes is our record")
ok(RF.survey_record_role("GENERAL", "Physically verified the damaged panels during our visit.") == "ours",
   "D2 a GENERAL document recording our verification is ours, by content")
ok(RF.survey_record_role("GENERAL", "Site note: survey held at the workshop.") == "unknown",
   "D2 a GENERAL note with no signal is unknown (its survey site is still read)")
ok(RF.survey_record_role("POLICY", "Interim Loss Advice. Survey held at site on 28/10/2026.") == "other",
   "D2 a policy-typed document (an earlier firm's loss advice) is never ours")
ok(RF.survey_record_role("GENERAL", "SERVICE REPORT. Service engineer attended the breakdown call.") == "other",
   "D2 an OEM / repairer service report is another party's inspection")
ok(RF.survey_record_role("GENERAL", "Preliminary Survey Report by Delta Surveyors & Loss Assessors.") == "other",
   "D2 another surveyor's report is not ours")
ok(RF.survey_record_role("GENERAL", "Immediate Loss Advice issued by AKG Insurance Surveyors.") == "unknown",
   "D2 our own firm's loss advice is not another party's")
ok(RF.survey_record_role("STATEMENT", "We physically verified ... during our visit") == "other",
   "D2 a statement's words never make it our survey record")
ok(RF.survey_record_role("", "") == "unknown", "D2 nothing known is unknown")

WORKSHOP = "Vega Rewinding Works, Shed 7, Canal Road, Rohtak 124001"
LOSS_AT = "Unit 4, Industrial Estate, Hisar 125005"


def _loc(doc_type, text):
    note = "note_a.pdf"
    repo = {"documents": {note: {"doc_type": doc_type, "fields": {"location_of_loss": LOSS_AT,
                                                                   "place_held_at": WORKSHOP}}},
            "by_field": {"location_of_loss": [{"value": LOSS_AT, "source": note, "pages": "1",
                                               "doc_type": doc_type}],
                         "place_held_at": [{"value": WORKSHOP, "source": note, "pages": "1",
                                            "doc_type": doc_type}]},
            "_cache_bundle": "===== DOCUMENT: %s (TYPE: %s) =====\n[p1]\n%s\n" % (note, doc_type, text),
            "_profile": "fire"}
    fields = {"location_of_loss": WORKSHOP.rsplit(" ", 1)[0]}
    prov = {"location_of_loss": {"source": "website_api"}}
    RF.fill_fire_fields(repo, fields, prov)
    return fields


f = _loc("GENERAL", "Survey note. The survey was held at " + WORKSHOP + ". Loss occurred at " + LOSS_AT + ".")
ok(f.get("fire_loss_location") == LOSS_AT, "D2 + a GENERAL survey note: the documents' place of loss, not "
   "the recorded workshop: %r" % f.get("fire_loss_location"))
ok("Vega Rewinding" in str(f.get("fire_survey_location") or ""), "D2 + its survey site kept apart")
ok("FIRE_LOSS_LOCATION" in str(f.get("_coverage_notes") or ""), "D2 + the surveyor is told why the place changed")
ok(f["location_of_loss"] == WORKSHOP.rsplit(" ", 1)[0], "D2 + the API value itself is never overwritten")
f = _loc("GENERAL", "SERVICE REPORT. Our service engineer attended at " + WORKSHOP + ".")
ok("Vega Rewinding" not in str(f.get("fire_survey_location") or ""),
   "D2 - an OEM / repairer service report's site is never our survey site")
f = _loc("POLICY", "INTERIM LOSS ADVICE by another firm. Survey held at " + WORKSHOP + ".")
ok("Vega Rewinding" not in str(f.get("fire_survey_location") or ""),
   "D2 - a policy-typed earlier loss advice never supplies our survey site")

# the chronology compares an untyped record, skips a positive other-party one
raw = {"date_of_survey": "04-11-2026",
       "_event_facts": json.dumps([{"field": "date_of_survey", "value": "28-10-2026", "source": "x.pdf",
                                    "pages": "1", "event_type": "SURVEY", "status": "RECORDED_IN_DOCUMENT"}])}
prov = {"date_of_survey": {"source": "website_api"}}
ok("date_of_survey" in R._fire_chronology_discrepancies(dict(raw), prov),
   "D2 + an untyped record's differing survey date stays a discrepancy for review")
raw_p = dict(raw, _fire_ila_document_inventory=json.dumps([{"document": "x.pdf", "doc_type": "POLICY"}]))
ok("date_of_survey" not in R._fire_chronology_discrepancies(raw_p, prov),
   "D2 - another party's (policy-typed) survey date never re-reads our survey date")
# no inventory at generation: the fact's own CONTENT roles decide
ok(RF.survey_record_role("", roles=["POLICY_CONTRACT", "SURVEY_OBSERVATION"]) == "other",
   "D2 an untyped source carrying the contract's content and no meeting record is not ours")
ok(RF.survey_record_role("", roles=["CLAIM_INTIMATION", "MEETING_RECORD"]) == "ours",
   "D2 an untyped meeting / inspection record is ours")
ok(RF.survey_record_role("", roles=["INVENTORY"]) == "unknown", "D2 other roles decide nothing")


def _chron(roles, value):
    return dict(raw, _event_facts=json.dumps([{"field": "date_of_survey", "value": value, "source": "y.pdf",
                                               "pages": "1", "event_type": "SURVEY", "source_roles": roles,
                                               "status": "RECORDED_IN_DOCUMENT"}]))


ok("date_of_survey" not in R._fire_chronology_discrepancies(_chron(["POLICY_CONTRACT", "SURVEY_OBSERVATION"],
                                                                   "28-10-2026"), prov),
   "D2 - an earlier firm's report (contract content, no meeting record) never re-reads our survey date")
ok("date_of_survey" in R._fire_chronology_discrepancies(_chron(["MEETING_RECORD"], "02-11-2026"), prov),
   "D2 + our own record giving an EARLIER survey date stays a discrepancy for review")
ok("date_of_survey" not in R._fire_chronology_discrepancies(_chron(["MEETING_RECORD"], "05-11-2026"), prov),
   "D2 + our own record's LATER date is a possible later attendance (named separately), not a re-read")
ok("date_of_survey" in R._fire_chronology_discrepancies(_chron(["INVENTORY"], "28-10-2026"), prov),
   "D2 + a record with no role signal is still compared (never silently skipped)")

# ── D3 + S: the real path ──────────────────────────────────────────────────────
import backend.db.user_overrides_db as UO  # noqa: E402
from backend.api import overrides as OV  # noqa: E402
_orig_get = UO.get_overrides
UO._DB_PATH = os.path.join(TMP, "chat.db")
import backend.rag.field_memory as FM  # noqa: E402
FM.remember = lambda *a, **k: None          # field memory is real storage: never written here

H = FX.Harness(FX.fire_case(), "postint_case")
H.prepare_narrative()
handed = H.handed()
gen_report = H.generate(copy.deepcopy(handed))
gen_obs = gen_report["fire_ila"]["values"]["fire_observations_final"]
ok(gen_obs.lstrip().startswith("1. "), "D3 generated observations keep the numbered form: %r" % gen_obs[:60])
TYPED = ("Visit on site - see below\n"
         "a) The roof sheets were found displaced;  two purlins bent!\n"
         "\n"
         "• Stock on the rack was wet.\n"
         "Note: (as seen) the panel door was open.")
manual = copy.deepcopy(handed)
manual["fire_observations_final"] = TYPED
req = OV.OverrideSaveRequest(field_overrides={"fire_observations_final": TYPED},
                             department="Fire", report_type="ILA")
run_coro(OV.save_overrides_endpoint("postint_case", req))
got = run_coro(OV.get_overrides_endpoint("postint_case", department="Fire", report_type="ILA"))
saved = (got["overrides"].get("field_overrides") or {})
ok(saved.get("fire_observations_final") == TYPED, "D3 the save stores the typed text exactly")
reopened = copy.deepcopy(handed)
reopened.update(saved)
rep = H.generate(reopened)
v = rep["fire_ila"]["values"]["fire_observations_final"]
ok(v == TYPED, "D3 the composed value IS the typed text: %r" % v)
sec = [s for s in rep["fire_ila"]["sections"] if s["key"] == "observations"][0]
ok(sec.get("verbatim") and sec["paras"] == [TYPED], "D3 the section prints the typed text verbatim")
ok(rep["field_provenance"].get("fire_observations_final", {}).get("source") in ("manual", "user", "user_saved"),
   "D3 manual provenance recorded")
docx, pdf = H.render(rep)
dt, pt = FX.docx_text(docx), FX.pdf_text(pdf)
for ln in [x for x in TYPED.split("\n") if x.strip()]:
    ok(FX.flat(ln) in FX.flat(dt), "D3 DOCX prints the typed line verbatim: %r" % ln)
    ok(FX.flat(ln.lstrip("• ")) in FX.flat(pt), "D3 PDF prints the typed line: %r" % ln)
ok("1. Visit on site" not in dt and "1. a)" not in dt and "1. Visit on site" not in pt,
   "D3 no number is inserted in front of typed text")
import docx as _docx  # noqa: E402
paras = [p.text for p in _docx.Document(docx).paragraphs]
for t in _docx.Document(docx).tables:
    for row in t.rows:
        for c in row.cells:
            paras += [p.text for p in c.paragraphs]
i = next((k for k, x in enumerate(paras) if "two purlins bent" in x), -1)
ok(i >= 0 and paras[i + 1] == "" and "Stock on the rack" in paras[i + 2],
   "D3 the typed blank line is kept as an empty paragraph in the DOCX")
ok(pt.index("two purlins bent") < pt.index("Stock on the rack") < pt.index("panel door was open"),
   "D3 PDF keeps the typed order")
# a second reopen (save again unchanged) is stable
rep2 = H.generate(copy.deepcopy(reopened))
ok(rep2["fire_ila"]["values"]["fire_observations_final"] == TYPED, "D3 a second generation is stable")

# S: the standard wording is kept; no survey record of ours -> CRITICAL release item
vals = gen_report["fire_ila"]["values"]
findings = json.loads(vals.get("_narrative_consistency") or "[]")
pkg = json.loads(handed.get("_fire_evidence_package") or "{}")
ours = (pkg.get("survey") or {}).get("our_observation_allowed") is True and (pkg.get("survey") or {}).get("records")
pi = [x for x in findings if x.get("code") == "PHYSICAL_INSPECTION_NOT_ESTABLISHED"]
ok(ours and not pi, "S a case with our survey record (its JIR) raises no inspection item")
# the same case where the inspection record is NOT ours: typed GENERAL, no verification by us
c0 = FX.fire_case()
c0["repo"]["documents"][FX.FIRE_JIR_FILE]["doc_type"] = "GENERAL"
c0["repo"]["_cache_bundle"] = c0["repo"]["_cache_bundle"].replace(
    "%s (TYPE: JIR)" % FX.FIRE_JIR_FILE, "%s (TYPE: GENERAL)" % FX.FIRE_JIR_FILE).replace(
    "Joint inspection:", "Site record:")
H = FX.Harness(c0, "postint_case_nosurvey")
H.prepare_narrative()
r0 = copy.deepcopy(H.handed())
m0 = H.generate(r0)
f0 = json.loads(m0["fire_ila"]["values"].get("_narrative_consistency") or "[]")
pi0 = [x for x in f0 if x.get("code") == "PHYSICAL_INSPECTION_NOT_ESTABLISHED"]
prov_txt = m0["fire_ila"]["values"].get("fire_provision_text", "")
ok("physical inspection" in prov_txt, "S the standard Provision sentence is kept unchanged")
ok(pi0 and all(x["severity"] == "critical" for x in pi0) and any(x["section"] == "provision" for x in pi0),
   "S no survey record of ours -> a CRITICAL inspection item on the Provision: %r"
   % [(x["section"], x["severity"]) for x in pi0])
items = [i for i in (m0.get("release") or {}).get("review_items") or []
         if i.get("code") == "PHYSICAL_INSPECTION_NOT_ESTABLISHED"]
ok(items and all(i.get("status") != "resolved" for i in items), "S the item is an open release-review entry")
try:
    H.generate(r0, finalize=True)
    ok(False, "S a FINAL issue must wait for the inspection confirmation")
except Exception as e:
    ok(getattr(e, "status_code", None) == 409, "S FINAL refused with 409 while it is open: %r" % e)
r1 = copy.deepcopy(r0)
r1["fire_provision_text"] = "Reserve as advised by the underwriters."
m1 = H.generate(r1)
f1 = json.loads(m1["fire_ila"]["values"].get("_narrative_consistency") or "[]")
ok(not any(x.get("code") == "PHYSICAL_INSPECTION_NOT_ESTABLISHED" and x.get("section") == "provision"
           for x in f1), "S a surveyor-typed Provision is the surveyor's own (no item)")

# ── the runner: counts, empty runs, the scan race ─────────────────────────────
import run_validation as RV  # noqa: E402
import _test_workspace as TW  # noqa: E402
ok(RV.count_checks("x\n45 checks, 0 failures\n") == (45, 0, "counted"), "R 'N checks, M failures' counted")
ok(RV.count_checks("128 checks, 1 failed") == (128, 1, "counted"), "R 'N checks, M failed' counted")
ok(RV.count_checks("Fire: 93 checks passed; zero calls") == (93, 0, "counted"), "R 'N checks passed' counted")
ok(RV.count_checks("....\nRan 24 tests in 1.9s\n\nOK\n") == (24, 0, "unittest"), "R unittest OK counted")
ok(RV.count_checks("Ran 61 tests in 18s\n\nFAILED (failures=7, errors=2)\n") == (61, 9, "unittest"),
   "R unittest failures + errors counted")
ok(RV.count_checks("  PASS  a\n  PASS  b\n  FAIL  c\n") == (3, 1, "pass_lines"), "R PASS / FAIL lines counted")
ok(RV.count_checks("  PASS  a\n", whole=False) == (None, None, "summary_only"),
   "R a truncated PASS log is never a count")
ok(RV.count_checks("") == (None, None, "no_output") and RV.count_checks("   \n") == (None, None, "no_output"),
   "R an empty run is no_output (never a pass)")
_d = Path(tempfile.mkdtemp(prefix="race_"))
(_d / "kept.bin").write_bytes(b"x" * 10)
_walk, _isf = os.walk, Path.is_file
os.walk = lambda p, followlinks=False: iter([(str(_d), [], ["kept.bin", "vanished.tmp"])])
# seen by the walk and by is_file, gone by the stat: the 2026-11-21 crash
Path.is_file = lambda self: True if self.name == "vanished.tmp" else _isf(self)
try:
    ok(TW.tree_bytes(_d) == 10, "R a file deleted mid-scan is skipped, never a crash")
except Exception as e:
    ok(False, "R tree_bytes raised on a vanished file: %r" % e)
finally:
    os.walk, Path.is_file = _walk, _isf

ok(FX.NET["calls"] == 0, "zero network / provider calls")
print("%d checks, %d failed" % (CHECKS["n"], CHECKS["failed"]))
sys.exit(1 if CHECKS["failed"] else 0)
