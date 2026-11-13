"""Post-real-test source reconciliation -- generic, synthetic, offline, zero network.

The same fact read differently by the claim documents of a controlled real run
(tools/_container_case_fixture.py; nothing names the real case):
  R1  ISO 6346 container numbers; a valid OCR misreading exists (the check digit
      alone cannot reject it -- corroboration does)
  R2  identifiers: corroborated reading used, a reading failing its format replaced,
      a well-formed different reading disputed; two different objects stay two;
      no corroboration -> nothing printed, never a guess
  R3  vehicle registrations
  R4  event dates: arrival / destuffing read from labels and clauses, a PLANNED
      date never an event, an outlier vs a dispute
  R5  amounts read only from a scanned page require confirmation; digital page /
      case record / another document corroborate; a surveyor's value is theirs
  R6  the survey site is not "another place" for a landmark or an OCR variant; a
      repairer's address still is
  R7  an incident NOTICE is never testimony; a first-person statement still goes
      through the fidelity gate; a surveyor's statement is untouched
  R8  a document a text only LISTS is not the text's role
  R9  the case record's reference outranks a document's OCR reference (header,
      file name, workspace) and the difference is a surveyor note
  R10 the affected-item name stated once (an OCR spelling variant is the same item)
  R11 roman-numeral office numbers keep their case
  R12 report profile: a claim type no format covers is CONFIRMATION_REQUIRED and
      nothing billed runs at upload; FIRE / MARINE / ENGINEERING resolve
  R13 END TO END (the real narrative -> Builder -> generation -> DOCX + PDF path):
      every fix in the client artefacts, Builder == DOCX == PDF, zero network
Every section is exception-safe: run against older code it reports each failure.
"""
from __future__ import annotations

if __name__ == '__main__':
    if __package__:
        from ._test_workspace import contain_legacy_test
    else:
        from _test_workspace import contain_legacy_test
    contain_legacy_test(__file__, __name__)


import json
import os
import sys
import tempfile
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for _p in (str(ROOT), str(ROOT / "tools"), str(ROOT / "frontend")):
    if _p not in sys.path:
        sys.path.insert(0, _p)
sys.stdout.reconfigure(encoding="utf-8")

import _report_quality_fixture as FX                     # noqa: E402

TMP = tempfile.mkdtemp(prefix="source_reconcile_")
FX.offline(TMP)
import backend.llm.router as _RT                          # noqa: E402


def _forbid_provider(*_a, **_k):
    raise RuntimeError("provider call attempted in an offline suite")


_RT._cloud_complete = _forbid_provider
CHECKS, FAILS = 0, []


def ok(cond, msg):
    global CHECKS
    CHECKS += 1
    print(("  ok   " if cond else "  FAIL ") + msg)
    if not cond:
        FAILS.append(msg)


def section(title, fn):
    print("\n" + title)
    try:
        fn()
    except Exception as e:
        ok(False, "%s raised %s: %s" % (title, type(e).__name__, e))
        traceback.print_exc()


import _container_case_fixture as CC                     # noqa: E402


# ═══ R1 ISO 6346 ════════════════════════════════════════════════════════════
def r1():
    from backend.rag.evidence_reconcile import iso6346_valid as V
    ok(V(CC.CONTAINER) and V("CSQU3054383") and not V("CSQU3054384"), "R1 the check digit is computed")
    ok(not V(CC.CONTAINER_OCR_BAD), "R1 a 5-letter / 6-digit OCR reading fails the format")
    ok(V(CC.iso_valid_variant(CC.CONTAINER)),
       "R1 a misreading can still pass the check digit: corroboration has to decide")


# ═══ R2 identifiers ═════════════════════════════════════════════════════════
def r2():
    from backend.rag import evidence_reconcile as ER
    repo = CC.make_repo("fire")
    recs = [r for r in ER.identifier_readings(ER.claim_passages(repo), repo.get("_page_kinds"))
            if len(r["readings"]) > 1]
    ok(len(recs) == 1 and recs[0]["status"] == "CONFLICT" and not recs[0]["value"],
       "R2 a well-formed different reading is a rival: no count of typed documents settles the container")
    nopk = [r for r in ER.identifier_readings(ER.claim_passages(repo)) if len(r["readings"]) > 1]
    ok(nopk and nopk[0]["status"] == "CONFLICT" and not nopk[0]["value"],
       "R2 the same readings with no page provenance: a count of documents decides nothing")
    t, chg = ER.apply_identifiers("Reefer Container bearing No.- %s, Size 40ft" % CC.CONTAINER_OCR_BAD, recs)
    ok(CC.CONTAINER_OCR_BAD not in t and CC.CONTAINER not in t and chg,
       "R2 while the identifier is disputed no reading is substituted, the misreading is removed")
    fmt = [r for r in ER.identifier_readings(
        [(d, 1, "Container No: " + CC.CONTAINER) for d in "ab"] + [("c", 1, "container No. " + CC.CONTAINER_OCR_BAD)],
        {d: {"1": "ocr"} for d in "abc"}) if len(r["readings"]) > 1]
    t1, chg1 = ER.apply_identifiers("Reefer Container bearing No.- %s, Size 40ft" % CC.CONTAINER_OCR_BAD, fmt)
    ok(fmt and fmt[0]["basis"] == "FORMAT" and t1 == "Reefer Container bearing No.- %s, Size 40ft" % CC.CONTAINER
       and chg1, "R2 a structurally malformed reading (no rival) is replaced by the one valid reading")
    v = CC.iso_valid_variant(CC.CONTAINER)
    t2, _c = ER.apply_identifiers("the container bearing No. %s, Size 40ft, was hit" % v, recs)
    ok(v not in t2 and "Size 40ft, was hit" in t2, "R2 a well-formed different reading is never printed")
    notes = ER.identifier_notes(recs)
    ok(any(n.startswith("IDENTIFIER_CONFLICT") and v[4:] in n and CC.CONTAINER in n
           and CC.CONTAINER_OCR_BAD in n for n in notes)
       and any(n.startswith("IDENTIFIER_VARIANT_SUPERSEDED") for n in ER.identifier_notes(fmt)),
       "R2 every reading is a surveyor note with its document")
    two = ER.identifier_readings([("a", 1, "Container No: CSQU3054383"), ("b", 1, "container no CSQU3054383"),
                                  ("c", 1, "Container No: QZXU6042151"), ("d", 1, "container no QZXU6042151")])
    ok(len(two) == 2 and all(r["status"] == "SINGLE" for r in two),
       "R2c two different containers, each corroborated, stay two identifiers")
    none = ER.identifier_readings([("a", 1, "Container No: GSQUC 054383"), ("b", 1, "container no CSQU 3054388")])
    ok(len(none) == 1 and none[0]["status"] == "CONFLICT" and not none[0]["value"],
       "R2c no corroborated, well-formed reading: a conflict, nothing chosen")
    t3, _c = ER.apply_identifiers("container No. GSQUC 054383 was hit", none)
    ok("054383" not in t3 and "was hit" in t3, "R2c ... and no reading prints")


# ═══ R3 vehicle registrations ═══════════════════════════════════════════════
def r3():
    from backend.rag import evidence_reconcile as ER
    pas = [("a", 1, "Truck No. WB 23 AB 1234 hit the gate"),
           ("b", 1, "vehicle no WB23AB1234"),
           ("c", 1, "trailer No. WB 28 AB 1234 was parked")]
    ocr = {d: {"1": "ocr"} for d in "abc"}
    recs = ER.identifier_readings(pas, ocr)
    rec = [r for r in recs if r["kind"] == "vehicle registration"]
    ok(rec and rec[0]["status"] == "CONFLICT" and not rec[0]["value"],
       "R3 two documents against one OCR reading: a count of documents decides nothing")
    dig = [r for r in ER.identifier_readings(pas, dict(ocr, c={"1": "digital"}))
           if r["kind"] == "vehicle registration"]
    ok(dig and dig[0]["status"] == "CONFLICT" and not dig[0]["value"]
       and any(x.get("digital") for x in dig[0]["readings"]),
       "R3c a digital page is recorded on its reading and decides nothing (it may be secondary)")
    unk = [r for r in ER.identifier_readings(pas) if r["kind"] == "vehicle registration"]
    ok(unk and unk[0]["status"] == "CONFLICT" and not unk[0]["value"],
       "R3c unknown provenance: two against one stays a conflict")
    two_each = [r for r in ER.identifier_readings(pas + [("d", 1, "lorry no WB28AB1234 at the yard")],
                                                  dict(ocr, d={"1": "ocr"}))
                if r["kind"] == "vehicle registration"]
    ok(two_each and two_each[0]["status"] == "CONFLICT",
       "R3c two independent documents on each side: a conflict, nothing chosen")
    ok(any(x["value"].replace(" ", "") == "WB28AB1234" for x in rec[0]["readings"]),
       "R3 the third reading is kept as a reading (disputed), never dropped")


# ═══ R4 event dates ═════════════════════════════════════════════════════════
def r4():
    from backend.rag import evidence_reconcile as ER
    repo = CC.make_repo("fire")
    ev = ER.event_readings(repo, ER.claim_passages(repo))
    arr = {r["date"]: r["docs"] for r in ev.get("ARRIVAL", [])}
    dst = {r["date"]: r["docs"] for r in ev.get("DESTUFF", [])}
    ok(set(arr) == {"02-09-2026", "08-09-2026"} and len(arr["02-09-2026"]) == 2,
       "R4 arrival read from labels and from the minutes' clause: %s" % arr)
    ok(set(dst) == {"03-09-2026", "05-09-2026"} and len(dst["05-09-2026"]) == 2,
       "R4 destuffing read from three documents: %s" % dst)
    ok("05-09-2026" not in [d for d, docs in dst.items() if CC.NOTE in docs and len(docs) == 1],
       "R4 the incident note's PLANNED destuffing ('DE-stuff plan as on') is not an event")
    c = ER.event_conflicts(ev)
    ok(c["ARRIVAL"]["status"] == "DISPUTED" and not c["ARRIVAL"]["value"],
       "R4 independent documents against ONE document's OCR reading: still disputed, nothing stated")
    bare = ER.event_conflicts({"ARRIVAL": [{"date": "02-09-2026", "docs": ["a", "b"]},
                                           {"date": "08-09-2026", "docs": ["c"]}]})
    ok(bare["ARRIVAL"]["status"] == "DISPUTED" and not bare["ARRIVAL"]["value"],
       "R4c two against one with no provenance: disputed, a count decides nothing")
    copies = ER.event_conflicts({"ARRIVAL": [
        {"date": "02-09-2026", "docs": ["a", "b"], "independent": 1, "weak_ocr": True},
        {"date": "08-09-2026", "docs": ["c"], "independent": 1, "weak": True, "weak_ocr": True}]})
    ok(copies["ARRIVAL"]["status"] == "DISPUTED",
       "R4c two COPIES of one document are one source: disputed")
    orig = ER.event_conflicts({"ARRIVAL": [
        {"date": "02-09-2026", "docs": ["a", "b", "x"], "independent": 3, "weak_ocr": True},
        {"date": "08-09-2026", "docs": ["c"], "independent": 1, "digital": True}]})
    ok(orig["ARRIVAL"]["status"] == "DISPUTED" and not orig["ARRIVAL"]["value"],
       "R4c a digital page against three OCR readings: disputed, digital text decides nothing")
    tie = ER.event_conflicts({"DESTUFF": [{"date": "03-09-2026", "docs": ["a"]},
                                          {"date": "05-09-2026", "docs": ["b"]}]})
    ok(tie["DESTUFF"]["status"] == "DISPUTED" and not tie["DESTUFF"]["value"],
       "R4 one against one: disputed, nothing chosen")
    ok(any(n.startswith("FACT_CONFLICT: arrival date") for n in ER.event_notes(c)),
       "R4 the conflict is a surveyor note with every reading")


# ═══ R5 scanned amounts ═════════════════════════════════════════════════════
def r5():
    from backend.rag import evidence_reconcile as ER
    repo, f, p = CC.filled("fire")
    ok(f.get("initial_estimate") == ER.AMOUNT_REQUIRES_CONFIRMATION,
       "R5 an estimate read only from a scanned page requires confirmation")
    ok(p["initial_estimate"].get("read_value") == "Rs. 1,80,000/-",
       "R5 the reading is kept in provenance for the surveyor")
    ok("AMOUNT_UNVERIFIED: initial_estimate read as Rs. 1,80,000/-" in str(f.get("_fact_conflicts")),
       "R5 ... and named in the reconciliation panel")
    flds = {"md_intimated_loss": "1,80,000"}
    pv = {"md_intimated_loss": {"source": "website_api"}, "initial_estimate": {"source": "repo:" + CC.MOM}}
    ok(ER.unverified_amount(repo, flds, pv, "initial_estimate", "Rs. 1,80,000/-") is None,
       "R5c the case record stating the figure corroborates it")
    r2 = dict(repo, _page_kinds=dict(repo["_page_kinds"], **{CC.MOM: {"1": "digital"}}))
    ok(ER.unverified_amount(r2, {}, {"initial_estimate": {"source": "repo:" + CC.MOM}},
                            "initial_estimate", "Rs. 1,80,000/-") is None,
       "R5c a figure from a digital page is the document's own text")
    r3 = dict(repo, _page_kinds={})
    ok(ER.unverified_amount(r3, {}, {"initial_estimate": {"source": "repo:" + CC.MOM}},
                            "initial_estimate", "Rs. 1,80,000/-") is None,
       "R5c how a page was read is unknown: nothing is claimed about it")
    from backend.rag import repo_fill as RF
    _repo = CC.make_repo("fire")
    f4, p4 = RF.fill_exact_fields(_repo, dict(CC.API_FIELDS, initial_estimate="1,80,000"),
                                  dict(CC.api_prov(), initial_estimate={"source": "manual"}))
    ok(f4.get("initial_estimate") == "1,80,000", "R5c a surveyor's own value is theirs")


# ═══ R6 survey site ═════════════════════════════════════════════════════════
def r6():
    from backend.rag import repo_fill as RF
    _repo, f, _p = CC.filled("fire")
    ok(not f.get("fire_survey_location"),
       "R6 a landmark ('near ...') and an OCR variant of the CFS code are not another place")
    repo = CC.make_repo("fire")
    repo["by_field"]["place_held_at"] = [{"value": "Qzz Repairs Pvt Ltd, Plot 5, Qzz Industrial Area, "
                                                   "Durgapur 713201", "source": CC.JIR, "doc_type": "JIR"}]
    loss, survey, _r, _n, _s = RF._fire_locations(repo, {"location_of_loss": CC.API_FIELDS["location_of_loss"]},
                                                  RF._schedule_docs(repo))
    ok(survey.startswith("Qzz Repairs"), "R6c a repairer's address in another town is still elsewhere")
    loss2, _s2, _r2, note2, _src2 = RF._fire_locations(
        repo, {"location_of_loss": repo["by_field"]["place_held_at"][0]["value"]}, RF._schedule_docs(repo))
    ok(note2.startswith("FIRE_LOSS_LOCATION:") and ";" not in note2,
       "R6 the recorded-address note is ONE line (no ';' to split it into an untagged fragment)")


# ═══ R14 surveyor notes ═════════════════════════════════════════════════════
def r14():
    """Notes are joined and split on ';': a ';' inside one leaves an untagged
    fragment its writer no longer recognises, so it accumulates run after run."""
    import re as _re
    from backend.rag import evidence_reconcile as ER
    _repo, f, _p = CC.filled("fire")
    tag = _re.compile(r"^[A-Z][A-Z0-9_]{3,}:")
    for key in ("_fact_conflicts", "_coverage_notes", "_policy_discrepancies"):
        parts = [x.strip() for x in str(f.get(key) or "").split(";") if x.strip()]
        bad = [x[:80] for x in parts if not tag.match(x)]
        ok(parts and not bad, "R14 %s: every entry is one tagged note %s" % (key, bad or ""))
    v = CC.iso_valid_variant(CC.CONTAINER)
    recs = ER.identifier_readings([("a", 1, "Container No: " + CC.CONTAINER + " arrived at the gate"),
                                   ("b", 1, "container no " + CC.CONTAINER + " was hit by a truck"),
                                   ("c", 1, "container No. " + CC.CONTAINER_OCR_BAD),
                                   ("d", 1, "container no " + v)], {d: {"1": "ocr"} for d in "abcd"})
    notes = ER.identifier_notes(recs) + ER.event_notes({"ARRIVAL": {"status": "DISPUTED", "value": "", "readings": [
        {"date": "02-09-2026", "docs": ["a"]}, {"date": "08-09-2026", "docs": ["b"]}]}})
    notes.append(ER.interest_line({"state": "OTHERS", "object": "container",
                                   "evidence": [{"doc": "a", "excerpt": "owner; of the container"}]}))
    notes += ER.identifier_notes([r for r in ER.identifier_readings(
        [("a", 1, "Container No: " + CC.CONTAINER), ("c", 1, "container No. " + CC.CONTAINER_OCR_BAD)])
        if len(r["readings"]) > 1])
    ok({n.split(":")[0] for n in notes} >= {"IDENTIFIER_CONFLICT", "IDENTIFIER_VARIANT_SUPERSEDED", "FACT_CONFLICT"}
       and not [n for n in notes if ";" in n], "R14 every new note template is ';'-free")


# ═══ R7 statements ══════════════════════════════════════════════════════════
def r7():
    from backend.rag import statement_fidelity as SF
    repo = CC.make_repo("fire")
    fields = {"fire_statement": json.dumps(CC.STATEMENT_ANSWER), "fire_eyewitness": "x"}
    fid = SF.apply(fields, {}, repo, TMP)
    ok(fid["status"] == SF.NOT_A_STATEMENT and fields["fire_eyewitness"] == "",
       "R7 an incident notice is never quoted as testimony")
    ok(SF.statement_pages(fields) == ("", set()), "R7 ... and its pages stay claim evidence")
    ok("STATEMENT_SOURCE_NOT_A_STATEMENT" in fields.get("_coverage_notes", ""), "R7 the surveyor is told")
    fields2 = {"fire_statement": json.dumps(CC.STATEMENT_ANSWER), "fire_eyewitness": "My own words."}
    fid2 = SF.apply(fields2, {"fire_eyewitness": {"source": "manual"}}, repo, TMP)
    ok(fid2["status"] != SF.NOT_A_STATEMENT and fields2["fire_eyewitness"] == "My own words.",
       "R7c a surveyor's confirmed statement is untouched")
    first = "Statement of the watchman. I was on duty at the gate. I saw the trailer hit the container."
    ok(SF.statement_source_role(first) == "" and SF.statement_source_role("मैं गार्ड हूँ। मैंने देखा।") == "",
       "R7c a first-person statement (English or Hindi) still goes through the fidelity gate")


# ═══ R8 roles ═══════════════════════════════════════════════════════════════
def r8():
    from backend.rag.source_roles import classify_source_roles as C
    mom = CC.texts(CC.iso_valid_variant(CC.CONTAINER))[CC.MOM]
    ok(C(mom) == ["MEETING_RECORD"], "R8 minutes that LIST a tally / movement report / invoice: %s" % C(mom))
    tally = CC.texts(CC.CONTAINER)[CC.TALLY]
    ok({"MOVEMENT_RECORD", "CARGO_TALLY"} <= set(C(tally)), "R8c a tally sheet is a tally sheet")


# ═══ R9 case reference ══════════════════════════════════════════════════════
def r9():
    from backend.api import report as R
    rep = {"raw_fields": {"ref_no": CC.REF, "akg_ref": "AKG/QZ/26-27/09907"}, "header_overrides": {}}
    ok(R._case_ref(rep) == CC.REF, "R9 the case record's reference outranks a document's")
    ok(R._case_ref({"raw_fields": {"akg_ref": "AKG/QZ/26-27/00042"}}) == "AKG/QZ/26-27/00042",
       "R9c with no case record, the document's reference is used")
    ok(R._case_ref({"raw_fields": {"akg_ref": "AKG/QZ/26-27/00042"}, "ref_no": "QZ-CLAIM-778"})
       == "AKG/QZ/26-27/00042", "R9c the report-level claim number never outranks a case reference")
    ok(R._case_ref({"raw_fields": {"ref_no": CC.REF}, "header_overrides": {"ref_no": "AKG/QZ/26-27/01111"}})
       == "AKG/QZ/26-27/01111", "R9c a Builder header edit wins")
    _repo, f, _p = CC.filled("fire")
    ok("FACT_CONFLICT: case reference stated as " + CC.REF in str(f.get("_fact_conflicts")),
       "R9 the documents' differing references are a surveyor note")


# ═══ R10 / R11 text ═════════════════════════════════════════════════════════
def r10_r11():
    from backend.api import report as R
    ok(R._name_in_spec("Condensar Coil unit including fitment accessories of Reefer Container",
                       "• Condenser Coil unit including fitment accessories (of Reefer Container, Size 40ft)"),
       "R10 an OCR spelling variant of the item line is the same item (stated once)")
    ok(not R._name_in_spec("Theft/DC cable got Theft", "• DC Cable 4 sq mm - 500 m"),
       "R10c a claim-level name that is not the item line still leads")
    ok(R._smart_caps("QZZ BUSINESS OFFICE XIX, PHASE II") == "Qzz Business Office XIX, Phase II",
       "R11 an office / phase number in roman numerals keeps its case")
    ok(R._smart_caps("CIVIL LINES, MIX CORNER") == "Civil Lines, Mix Corner",
       "R11c ordinary words are never taken for numerals")
    import backend.rag.report_prefetch as RP
    for fn, name in ((R._fix_spacing, "render"), (RP._clean, "data write")):
        ok(fn("by vessel QZ, voyage 41207N, Model No. 3KW, Seal No.- 778AB")
           == "by vessel QZ, voyage 41207N, Model No. 3KW, Seal No.- 778AB",
           "R11b %s: a token right after an identifier label is never split into number + unit" % name)
        ok(fn("a 20MW plant, 11KV line, 5HP motor") == "a 20 MW plant, 11 KV line, 5 HP motor",
           "R11b %s: a quantity run into its unit is still spaced" % name)


# ═══ R12 report profile ═════════════════════════════════════════════════════
def r12():
    from backend.api import upload as UP
    from backend.rag.ingestion import session_upload_dir
    states = {}
    for i, ct in enumerate(("FIRE", "MARINE CARGO", "ENGINEERING", "MISC.", "")):
        sid = "QZ_PROFILE_%d" % i
        d = session_upload_dir(sid)
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "_api_fields.json"), "w", encoding="utf-8") as fh:
            json.dump({"mapped_fields": {"_api_claim_type": ct}}, fh)
        states[ct] = (sid, UP.report_profile_state(sid))
    ok(states["FIRE"][1]["department"] == "Fire" and states["MARINE CARGO"][1]["department"] == "Marine"
       and states["ENGINEERING"][1]["department"] == "Engineering",
       "R12 a claim type a format covers resolves")
    ok(states["MISC."][1]["status"] == "CONFIRMATION_REQUIRED" and states[""][1]["status"] == "CONFIRMATION_REQUIRED"
       and not states["MISC."][1]["department"], "R12 MISC. / no claim type: CONFIRMATION_REQUIRED, no format")
    ok(UP.case_report_profile(states["MISC."][0]) == (), "R12 ... and no upload-time profile")
    from backend.api import report as R
    ok(R.get_report_profile(states["MISC."][0])["status"] == "CONFIRMATION_REQUIRED",
       "R12 the Builder can read it (GET /report/profile, a read)")
    # The REAL upload path (_run_ingestion), its ingestion / chat writes stubbed and
    # its background thread run inline: what does it start after indexing?
    import backend.rag.report_prefetch as RP
    calls, saved = [], []
    real_pre, real_pipe, real_save = RP.precompute_report_assets, UP.IngestionPipeline, UP.save_message
    real_thread = UP.threading.Thread

    class _Pipe:
        def __init__(self, *_a, **_k):
            pass

        def set_report_prefetch(self, *_a, **_k):
            pass

        def ingest_files(self, paths, progress_cb=None):
            return {"success": list(paths), "elapsed_s": 0, "chunks": 1}

    class _Inline:
        def __init__(self, target=None, daemon=None, **_k):
            self.target = target

        def start(self):
            self.target()
    RP.precompute_report_assets = lambda *a, **k: calls.append(k) or {"status": "ready"}
    UP.IngestionPipeline, UP.save_message = _Pipe, (lambda *a, **k: saved.append(a))
    UP.threading.Thread = _Inline
    os.environ.update(REPORT_PREFETCH_LAZY="false", REPORT_PREFETCH_ENABLED="true",
                      AUTO_SUMMARY_ENABLED="false")
    try:
        UP._run_ingestion(states["MISC."][0], ["a.pdf"], ["a.pdf"])
        ok(not calls, "R12 an unresolved profile runs NOTHING billed at upload")
        ok(any("choose the report format" in str(m) for m in saved),
           "R12 ... and the chat says what the surveyor has to do")
        UP._run_ingestion(states["FIRE"][0], ["a.pdf"], ["a.pdf"])
        ok(calls and calls[-1].get("department") == "Fire",
           "R12c a FIRE claim still prefetches the Fire ILA at upload")
    finally:
        RP.precompute_report_assets, UP.IngestionPipeline, UP.save_message = real_pre, real_pipe, real_save
        UP.threading.Thread = real_thread


# ═══ R13 end to end ═════════════════════════════════════════════════════════
def r13():
    repo, f, p = CC.filled("fire")
    case = dict(fields=f, prov=p, repo=repo, department="Fire", report_type="ILA", sub_type="Fire",
                router=CC.Router())
    H = FX.Harness(case, "QZ_E2E_0001")
    H.prepare_narrative()
    shown = H.handed()
    rep = H.generate(dict(shown))
    docx, pdf = H.render(rep)
    pt, dt = FX.flat(FX.pdf_text(pdf)), FX.flat(FX.docx_text(docx))
    for name, t in (("PDF", pt), ("DOCX", dt)):
        ok(CC.CONTAINER_OCR_BAD not in t and CC.iso_valid_variant(CC.CONTAINER) not in t.replace(" ", ""),
           "R13 %s: no misread container number" % name)
        ok(CC.CONTAINER not in t.replace(" ", ""),
           "R13 %s: a disputed container number prints no reading at all" % name)
        # 2026-10-14 (Fire ILA presentation): Claim Details carries no estimate row (it
        # used to print INITIAL ESTIMATE (DOCUMENTARY) Requires confirmation); the
        # scanned-only figure still never prints, its state stays in its own field
        ok("1,80,000" not in t and "INITIAL ESTIMATE (DOCUMENTARY)" not in t,
           "R13 %s: the scanned-only estimate never prints" % name)
        ok("08-09-2026 at 09:30" not in t, "R13 %s: the outlier arrival date never prints" % name)
        ok("which is not the place of loss" not in t, "R13 %s: no false 'not the place of loss'" % name)
        ok("took photographs" not in t, "R13 %s: no photograph claimed without one" % name)
        _i = t.find("all cargo")
        ok("as recorded in the incident note, all cargo items were found intact" in t
           and "Destuffing Tally Report, all cargo" not in t, "R13 %s: the attribution is corrected (%r)" % (
               name, t[max(0, _i - 160):_i + 60] if _i >= 0 else "no 'all cargo' sentence"))
        ok("This is to inform you" not in t and "Unquote" not in t and "EYEWITNESS" not in t.upper().replace(
            "EYEWITNESS ACCOUNT", "EYEWITNESS"),
           "R13 %s: no quotation from an incident notice" % name)
        ok("limit, any one accident / any one year" in t and "declared value" in t
           and "TOTAL SUM INSURED Requires confirmation" in t,
           "R13 %s: typed recorded policy values, the total requires confirmation" % name)
        ok("To Be Filled By User" not in t.split("SUM INSURED")[1].split("EXCESS")[0],
           "R13 %s: no placeholder beside the recorded policy values" % name)
        ok("qz-0" not in t.lower(), "R13 %s: no uploaded file name prints in the client report" % name)
        # the approved Fire ILA prints no 'Excess provisions recorded in the policy' row
        ok("EXCESS PROVISIONS RECORDED IN THE POLICY" not in t,
           "R13 %s: no recorded-provisions inventory row in the Fire ILA" % name)
        ok("bearing No." not in t.replace("bearing No.- ", "").replace("bearing No. " + CC.CONTAINER, "")
           or t.count("bearing No.") == t.count("bearing No.- ") + t.count("bearing No. " + CC.CONTAINER),
           "R13 %s: no sentence ends at 'bearing No.'" % name)
    ok(os.path.basename(pdf).startswith("AKG_ILA_26-27_09901") and os.path.basename(docx).startswith(
        "AKG_ILA_26-27_09901"), "R13 the files are named after the case record's reference")
    for k in ("fire_total_sum_insured", "fire_preamble", "fire_pp_property", "fire_pp_interest",
              "fire_provision_text"):
        v = FX.flat(shown.get(k))
        ok(v and v[:80] in pt and v[:80] in dt, "R13 Builder == PDF == DOCX: %s" % k)
    raw = rep["raw_fields"]
    ok(raw.get("initial_estimate") == "Requires confirmation",
       "R13 the scanned-only estimate keeps its confirmation state internally")
    ok("Other than AOG: Rs. 25,000" in str(raw.get("policy_excess_inventory") or "")
       and "Laden Reefer Container" in str(raw.get("policy_excess_inventory") or ""),
       "R13 every recorded excess provision keeps its own category (retained internally)")
    ok(FX.NET["calls"] == 0, "R13 zero network")


section("R1. ISO 6346", r1)
section("R2. Identifiers", r2)
section("R3. Vehicle registrations", r3)
section("R4. Event dates", r4)
section("R5. Amounts read only from a scanned page", r5)
section("R6. Survey site vs place of loss", r6)
section("R7. Statement source", r7)
section("R8. Source roles", r8)
section("R9. Case reference", r9)
section("R10/R11. Item name / casing", r10_r11)
section("R12. Report profile", r12)
section("R13. End to end (Builder == DOCX == PDF)", r13)
section("R14. Surveyor notes are one tagged line each", r14)
ok(FX.NET["calls"] == 0, "Z zero network / provider attempts")
print("\nsource reconciliation: %d checks, %d failed" % (CHECKS, len(FAILS)))
sys.exit(1 if FAILS else 0)
