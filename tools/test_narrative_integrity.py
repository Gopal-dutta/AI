"""Post-real-test narrative integrity -- generic, synthetic, offline, zero network.

The narrative of a controlled real run printed 'We inspected the subject container
bearing No.' and '<site code>, CFS near the office premises; ...' -- fragments the evidence
guard itself produced. Shapes reproduced here (tools/_container_case_fixture.py):
  N1  ONE abbreviation-safe sentence splitter ('No.', 'Ltd.', 'M/s.', 'Rs.', initials)
  N2  a fact inside an OCR paragraph that also holds an address is still evidence;
      a term inside a short postal-address line (a letterhead) is still not
  N3  "documents ... were NOT provided" / "would be provided by email" is never read
      as a receipt; a positive receipt of a requested document still is
  N4  a sentence whose referent was removed goes too; a sentence with its own
      antecedent stays
  N5  an attribution to a document that does not record the claim names the one
      that does; a correct or ambiguous attribution is left as written
  N6  an amount read only from a scanned page is never stated as fact; a
      corroborated one is
  N7  an outlier event date (one document against two) is never stated; a disputed
      one (no corroboration) neither; the corroborated date stays
  N8  a superseded identifier reading is replaced, a disputed one never prints
  N9  the generation's removals travel with the asset and stay named on every read
      (the REAL generation -> GET path, offline)
  N10 photographs only when the report carries them
Every section is exception-safe: run against older code it reports each failure.
"""
from __future__ import annotations

if __name__ == '__main__':
    if __package__:
        from ._test_workspace import contain_legacy_test
    else:
        from _test_workspace import contain_legacy_test
    contain_legacy_test(__file__, __name__)


import copy
import json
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

TMP = tempfile.mkdtemp(prefix="narrative_integrity_")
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

STATE = {}


def _ev():
    """The guard's evidence for the fixture case, after the REAL exact-fill."""
    if "ev" not in STATE:
        from backend.rag import narrative_guard as NG
        from backend.rag.repo_fill import _schedule_docs
        repo, f, p = CC.filled("fire")
        STATE.update(repo=repo, fields=f, prov=p,
                     ev=NG.evidence_for(repo, f, _schedule_docs(repo), p), perils=NG.perils_of(f))
    return STATE["ev"]


def guard(text, section_key="fire_observations"):
    from backend.rag import narrative_guard as NG
    ev = _ev()
    return NG.guard_text(text, ev, STATE["perils"], section_key)


def removed(recs):
    return [r for r in recs if r.get("status") == "removed" or r.get("trimmed")]


# ═══ N1 splitter ════════════════════════════════════════════════════════════
def n1():
    from backend.rag.report_text import split_sentences as S
    from backend.rag import narrative_guard as NG
    s = ("We inspected the container bearing No. QZXU 6042151, Size-40ft., standing inside the "
         "Qzz Freight Station Ltd. QPZ, CFS near the office. The front was repaired.")
    ok(S(s) == [s[:s.index(" The front")], "The front was repaired."],
       "N1 'No.' and 'Ltd.' never end a sentence; a real full stop does")
    ok(S("Mr. A. Kumar met M/s. Qzz Traders. Rs. 500 was paid.") ==
       ["Mr. A. Kumar met M/s. Qzz Traders.", "Rs. 500 was paid."],
       "N1 honorifics, initials, M/s. and Rs. are not sentence ends")
    ok(NG._sentences(s) == S(s), "N1 the guard reads sentences through the ONE splitter")
    ok(S("The damaged pumps were 12 Nos. The rest were safe.") ==
       ["The damaged pumps were 12 Nos.", "The rest were safe."],
       "N1c a quantity's 'Nos.' after a number ends its sentence")
    from backend.rag.repo_narrative import fire_cause_guard
    t, gone = fire_cause_guard("The pump bearing No. QZ-77 had seized. A short circuit started the fire.",
                               "pump seized", close_open=False)
    ok("bearing No. QZ-77 had seized" in t and len(gone) == 1,
       "N1 the cause guard removes whole sentences, never cuts after 'No.'")


# ═══ N2 address rule ════════════════════════════════════════════════════════
def n2():
    from backend.rag import narrative_guard as NG
    s = ("We observed the damaged container standing separately inside the Qzz Freight Station Ltd. "
         "QPZ, CFS near the office premises.")
    out, recs = guard(s, "fire_nature_extent")
    ok(out == s and not removed(recs),
       "N2 a fact recorded inside an OCR paragraph that also holds an address is evidence")
    ev2 = NG.Evidence([("JIR", 1, "14A Factory Road, C Block Basement, Near Qzz Hospital, Ring Road, "
                                  "Qzz City 110029\nThe shop is on the first floor.")])
    ok(NG._check("The shop is located in the basement.", ev2, set(), "x") is not None,
       "N2c a term found only in a postal-address line (letterhead) is still not evidence")


# ═══ N3 document status ═════════════════════════════════════════════════════
def n3():
    s = ("The requested documents, namely the purchase invoice of the container, contract copy with the "
         "owner and the estimate of loss, were not provided during the physical inspection. The insured's "
         "representative informed that they would be provided by email.")
    out, recs = guard(s)
    ok(out == s and not removed(recs), "N3 'were not provided' / 'would be provided' states non-receipt: kept")
    out2, recs2 = guard("The purchase invoice of the container was provided during the survey.")
    ok(not out2 and any("DOCUMENT_STATUS_UNSUPPORTED" in str(r.get("reason")) for r in recs2),
       "N3c a requested document stated as RECEIVED is still removed")


# ═══ N4 dangling sentences ══════════════════════════════════════════════════
def n4():
    s = ("The purchase invoice of the container was provided during the survey. They would be "
         "verified by the insurer.")
    out, recs = guard(s)
    ok(not out and any("DEPENDS_ON_REMOVED_SENTENCE" in str(r.get("reason")) for r in recs),
       "N4 a sentence whose referent was removed goes with it")
    s2 = ("The purchase invoice of the container was provided during the survey. The CFS staff stated "
          "that they had moved the container separately.")
    out2, _r2 = guard(s2)
    ok(out2.startswith("The CFS staff stated"),
       "N4c a sentence with its own antecedent (a plural noun before 'they') stays")
    from backend.rag import narrative_guard as NG
    ok(not NG._dangling("We inspected the said container on site.", "The container was received at the yard.")
       and NG._dangling("We inspected the said container on site.", "The truck hit the gate."),
       "N4c 'the said <noun>' keeps its referent when the kept text names the noun; else it dangles")
    s3 = ("The container was received at the yard. The purchase invoice of the container was provided "
          "during the survey. The said container was then moved separately.")
    out3, recs3 = guard(s3)
    ok("The said container was then moved separately." in out3
       and not any("DEPENDS_ON_REMOVED_SENTENCE" in str(r.get("reason")) for r in recs3),
       "N4c ... the guard keeps it after a removal: valid text is never damaged by the rule")
    ok(NG._fragment("We inspected the subject container bearing No.") and
       not NG._fragment("The lights were switched on."),
       "N4 a sentence ending on 'No.' is a fragment; an ordinary ending is not")
    ok(not NG._fragment("Fire extinguishers installed at the site were 6 Nos.")
       and not NG._fragment("No casualty.") and NG._fragment("The cable was supplied by M/s."),
       "N4c a quantity ('6 Nos.') and a short sentence are never fragments; a missing value is")
    out5, _r5 = guard("No casualty was reported. Fire extinguishers installed at the site were 6 Nos.")
    ok(out5 == "No casualty was reported. Fire extinguishers installed at the site were 6 Nos.",
       "N4c ... and the guard keeps them")


# ═══ N5 attribution ═════════════════════════════════════════════════════════
def n5():
    s = ("The LCL cargo inside the container was destuffed, and as recorded in the "
         "Destuffing Tally Report, all cargo items were found intact.")
    out, recs = guard(s)
    ok("as recorded in the incident note, all cargo items were found intact" in out,
       "N5 the claim is attributed to the document that records it: %r" % out[-90:])
    ok(any("ATTRIBUTION_CORRECTED" in str(r.get("reason")) for r in recs), "N5 the correction is recorded")
    s2 = "As recorded in the incident note, all cargo inside the container was found intact."
    out2, recs2 = guard(s2)
    ok(out2 == s2 and not any("ATTRIBUTION" in str(r.get("reason")) for r in recs2),
       "N5c a correct attribution is left as written")


# ═══ N6 scanned amounts ═════════════════════════════════════════════════════
def n6():
    s = ("The insured's representative informed us that a service engineer had verbally assessed that the "
         "condenser coil unit had sustained damage, with an estimated loss of approximately Rs. 1,80,000.")
    out, recs = guard(s)
    ok("1,80,000" not in out and "had sustained damage" in out,
       "N6 an amount read only from a scanned page is cut, the rest of the sentence kept")
    ok(any("AMOUNT_UNVERIFIED" in str(r.get("reason")) for r in recs), "N6 the cut is recorded")
    out2, recs2 = guard("The insured intimated a loss of Rs. 1,50,000.")
    ok("1,50,000" in out2, "N6c an amount the case record states is kept")


# ═══ N7 event dates ═════════════════════════════════════════════════════════
def n7():
    out, recs = guard("The container had arrived by truck to Qzz CFS on 08-09-2026 at 09:30 hours.",
                      "fire_pp_cause")
    ok(out == "The container had arrived by truck to Qzz CFS."
       and any("EVENT_DATE_DISPUTED" in str(r.get("reason")) for r in recs),
       "N7 an arrival date one document states against two is never stated; the undisputed event stays: %r" % out)
    s = "The container had arrived by truck to Qzz CFS on 02-09-2026 at 10:15 hrs."
    out2, _r = guard(s, "fire_circumstances")
    ok("02-09-2026" not in out2 and "10:15" not in out2,
       "N7c ... and neither is the date two documents state: a count settles nothing")
    from backend.rag import narrative_guard as NG
    ev2 = copy.copy(_ev())
    ev2.event_conflicts = {"ARRIVAL": {"status": "DISPUTED", "value": "", "readings": [
        {"date": "08-09-2026", "docs": ["a"]}, {"date": "07-09-2026", "docs": ["b"]}]}}
    s3 = ("The incident note dated 08-09-2026 records that the container arrived at Qzz CFS on "
          "02-09-2026 at 10:15 hours and was placed alongside the warehouse area.")
    ok(not str(NG._check(s3, ev2, set(), "fire_pp_cause") or "").startswith("EVENT_DATE"),
       "N7b a document's own date ('dated ...') is never read as the event's date")
    s4 = ("The minutes dated 08-09-2026 record that the container arrived at Qzz CFS on "
          "08-09-2026 at 09:30 hours.")
    out4, _r4 = guard(s4, "fire_pp_cause")
    ok("08-09-2026 at" not in out4 and "09:30" not in out4,
       "N7b ... while the same document's outlier EVENT date is still never stated")
    from backend.rag import narrative_guard as NG
    ev = copy.copy(_ev())
    ev.event_conflicts = {"DESTUFF": {"status": "DISPUTED", "value": "", "readings": [
        {"date": "03-09-2026", "docs": ["a"]}, {"date": "05-09-2026", "docs": ["b"]}]}}
    ok(NG._check("The container was destuffed on 05-09-2026.", ev, set(), "x") is not None,
       "N7 a DISPUTED date (no corroboration) is never stated as settled")
    from backend.api import report as R
    line = R._event_dispute_line({"_event_readings": json.dumps({"DESTUFF": {
        "status": "DISPUTED", "readings": [{"date": "03-09-2026", "labels": ["tally sheet"]},
                                           {"date": "05-09-2026", "labels": ["movement record"]}]}})})
    ok("03-09-2026 (tally sheet)" in line and "05-09-2026 (movement record)" in line
       and "subject to verification" in line and ".pdf" not in line and ".jpg" not in line,
       "N7 the dispute is one deterministic observation: every date with its kind of document")


# ═══ N8 identifiers in prose ════════════════════════════════════════════════
def n8():
    out, recs = guard("We inspected the subject Reefer Container bearing No. " + CC.CONTAINER_OCR_BAD
                      + ", Size-40ft., standing separately inside the Qzz Freight Station Ltd. QPZ, CFS "
                        "near the office premises.")
    ok(CC.CONTAINER not in out and CC.CONTAINER_OCR_BAD not in out and "standing separately" in out
       and "bearing No.," not in out,
       "N8 a disputed identifier: the misreading is removed, no rival substituted, the sentence kept")
    v = CC.iso_valid_variant(CC.CONTAINER)
    out2, _r = guard("The subject container bearing No. %s %s was damaged at the front." % (v[:4], v[4:]))
    ok(v[4:] not in out2 and "was damaged at the front" in out2,
       "N8 a disputed (well-formed, uncorroborated) reading never prints")


# ═══ N9 the real generation -> GET path ════════════════════════════════════
def n9():
    repo, f, p = CC.filled("fire")
    case = dict(fields=f, prov=p, repo=repo, department="Fire", report_type="ILA", sub_type="Fire",
                router=CC.Router())
    H = FX.Harness(case, "QZ_NI_0001")
    H.prepare_narrative()
    shown = H.handed()
    rem = json.loads(shown.get("_narrative_removed") or "[]")
    ok(any("AMOUNT_UNVERIFIED" in r.get("reason", "") for r in rem)
       and any("EVENT_DATE_DISPUTED" in r.get("reason", "") for r in rem),
       "N9 the generation's removals are stored with the asset and handed back on a read")
    ok(str(shown.get("_coverage_notes") or "").count("NARRATIVE_CLAIM_REMOVED") >= 2,
       "N9 ... and stay named to the surveyor (NARRATIVE_CLAIM_REMOVED)")
    texts = " ".join(str(shown.get(k) or "") for k in ("fire_observations", "fire_nature_extent",
                                                     "fire_circumstances", "fire_pp_cause"))
    ok(CC.CONTAINER not in texts and "Freight Station Ltd. QPZ, CFS near the office premises" in texts and
       not any(ln.strip().endswith("No.") for ln in texts.split("\n")),
       "N9 no fragment survives generation: no sentence cut after 'No.' or 'Ltd.'")
    ok(texts.count("they would be provided by email") == 1 and "were not provided" in texts,
       "N9 the documents sentence keeps its antecedent")
    second = H.handed()
    ok(second.get("_narrative_removed") == shown.get("_narrative_removed"),
       "N9 a second read finds the same record (idempotent)")
    ok(FX.NET["calls"] == 0, "N9 zero network")


# ═══ N10 photographs ════════════════════════════════════════════════════════
def n10():
    from backend.api import report as R
    from PIL import Image
    raw = {"cause_of_loss_brief": "impact damage", "affected_item_name": "condenser coil unit"}
    ok("photographs" not in R.fire_survey_acts(raw, {"photo_paths": []}, True, False),
       "N10 no photograph in the report: none is claimed")
    ph = Path(tempfile.mkdtemp(prefix="n10_")) / "p.jpg"
    Image.new("RGB", (8, 8), "white").save(ph)
    ok("took photographs evidencing the damage" in R.fire_survey_acts(raw, {"photo_paths": [str(ph)]}, True, False),
       "N10c a report carrying photographs states it")
    ok("photographs" not in R.fire_survey_acts(raw, {"photo_paths": [str(ph) + ".missing"]}, True, False),
       "N10c a path to no file is not a photograph")


section("N1. One abbreviation-safe splitter", n1)
section("N2. Address lines vs OCR paragraphs", n2)
section("N3. Document status: non-receipt is not receipt", n3)
section("N4. Dangling sentences and fragments", n4)
section("N5. Attribution to the recording document", n5)
section("N6. Amounts read only from a scanned page", n6)
section("N7. Event dates the documents state differently", n7)
section("N8. Identifiers in prose", n8)
section("N9. The real generation -> GET path", n9)
section("N10. Photographs", n10)
ok(FX.NET["calls"] == 0, "Z zero network / provider attempts")
print("\nnarrative integrity: %d checks, %d failed" % (CHECKS, len(FAILS)))
sys.exit(1 if FAILS else 0)
