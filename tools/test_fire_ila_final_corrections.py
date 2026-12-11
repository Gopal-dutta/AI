"""tools/test_fire_ila_final_corrections.py -- the Fire ILA final-correction rules, offline.

Synthetic fixtures only (no case literal); zero provider / network calls.

  A  POLICY TOTALS: two printed totals that disagree (a schedule row 'As per Annexure ...' and
     an annexure's own 'Total Sum Insured') are a conflict -- none chosen, none summed, one
     FACT_CONFLICT note; a LIMIT line never counts as a schedule item.
  B  SUM INSURED TABLE: an annexure's own rows beside the schedule row that refers to it are
     its components, never added to it.
  C  PLACE: an area inside the premises ('Utilities Area, Near ETP') is never another place;
     an unreliable transcription's one-letter misreading of a reliable reading is that
     reading; the model prose is corrected beside the word it follows, a surveyor's text
     never.
  D  STATEMENT: an e-mail (its own From / Sent / To header, no testimony title, no first-
     person account) is correspondence, never a written statement.
  E  TIMES: '9:10:00 AM' is never read as '10:00 AM'.
  F  PURVIEW CAUSE: document lead-ins removed, a policy wording cited keeps its document.
  G  EQUIPMENT ROLES: an original part reported defective, a conversion / replacement part
     supplied for the repair and a part recorded sound elsewhere are told apart; nothing is
     removed or counted twice.
  H  DATE FIELDS: an address / description is never printed as a date.
  I  ORDER AMOUNTS: a purchase / work order's own totals are an amount role of their own.
  J  PHOTOGRAPHS: exact duplicate, near-identical frame and damaged image file flagged,
     nothing removed; ordinary different photographs pass.
  K  MB commissioning after the date of loss is the return to service, never a cover note.
  L  INSURER OFFICE: a document identifier label is never an address; 'you are hereby
     deputed' is an appointment; a separator line is no address line.
  M  SERVER NOTES: a posted / DB-saved copy of the surveyor notes never replaces the current.
"""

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
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))
sys.stdout.reconfigure(encoding="utf-8")

import _report_quality_fixture as FX                    # noqa: E402

TMP = FX.tmpdir("fire_final_corr_")
FX.offline(TMP)
from backend.api import report as R                      # noqa: E402
from backend.rag import policy_particulars as PP         # noqa: E402
from backend.rag import repo_fill as RF                  # noqa: E402
from backend.rag import statement_fidelity as SF         # noqa: E402
from backend.rag import fire_ila_contract as C           # noqa: E402
from backend.rag import narrative_guard as NG            # noqa: E402
from backend.rag import photo_check as PC                # noqa: E402
from backend.rag import party_resolver as PR             # noqa: E402

CHECKS, FAILS = 0, []


def check(ok, detail):
    global CHECKS
    CHECKS += 1
    if not ok:
        FAILS.append(detail)
        print("FAIL", detail, flush=True)


# ── A: printed totals ─────────────────────────────────────────────────────────────
pages = [(2, "S. No. Description Total Sum Insured (Rs.) 1 As per Annexure 'C' 50,000,000.00"),
         (9, "RISK LOCATIONS SUM INSURED 1 Plot 4, Ring Road 1666666 2 Shed 9, Canal Road 1666666 "
             "TOTAL SUM INSURED 5000000")]
tots = PP.printed_totals_si(pages)
check([t["amount"] for t in tots] == [5000000], "A1 the annexure's labelled total read (%r)" % tots)
doc = {"fields": {"policy_structure": {"sum_insured_rows": [
    {"description": "As per Annexure 'C'", "amount": "50,000,000.00", "value_kind": "main_si"},
    {"description": "Plot 4, Ring Road", "amount": "1666666", "value_kind": "main_si"}]}}}
refs = PP.reference_si_rows(doc)
check([r["amount"] for r in refs] == [50000000], "A2 the schedule row referring to an annexure (%r)" % refs)
pp = {"primary": {"policy_no": "P-1", "total_si_conflict": [dict(refs[0], document="p.pdf"),
                                                            dict(tots[0], document="p.pdf")]}}
note = PP.total_si_conflict_note(pp)
check(note.startswith("FACT_CONFLICT: total sum insured") and "5,00,00,000" in note and "50,00,000" in note
      and ";" not in note, "A3 one FACT_CONFLICT line naming both totals")
check(PP.total_si_conflict_note({"primary": {"total_si_conflict": [refs[0]]}}) == "", "A4 one total is no conflict")
check(bool(PP._LIMIT_ROW_RE.search("Third Party Liability covered upto 10% of SI"))
      and bool(PP._LIMIT_ROW_RE.search("Limit of indemnity any one accident"))
      and not PP._LIMIT_ROW_RE.search("Plant and Machinery"), "A5 a limit line is never a schedule item")

# ── B: Sum Insured table ──────────────────────────────────────────────────────────
rows = [{"description": "As per Annexure 'C'", "amount": "50,000,000.00", "section": "MB POLICY", "level": 1},
        {"description": "Plot 4, Ring Road", "amount": "1666666", "section": "RISK LOCATIONS", "level": 1}]
check(RF.fire_si_counted(rows) == [True, False] and RF.fire_si_total(rows) == 50000000,
      "B1 annexure row is a component of the referring schedule row")
plain = [{"description": "Building", "amount": "1,00,000", "section": "Fire", "level": 1},
         {"description": "Stock", "amount": "2,00,000", "section": "Fire", "level": 1}]
check(RF.fire_si_total(plain) == 300000, "B2 ordinary rows still add up")

# ── C: place ──────────────────────────────────────────────────────────────────────
check(RF.is_sublocation("Utilities Area, Near ETP") and RF.is_sublocation("Boiler house")
      and not RF.is_sublocation("Plot 12, Sector 5") and not RF.is_sublocation("Phillips Road, Kanpur"),
      "C1 an area inside the premises vs an address")
check(RF._place_variant("Utilities Area, Near FTP", "Utilities Area, Near ETP")
      and not RF._place_variant("Unit 1 store", "Unit 2 store")
      and not RF._place_variant("Shed A", "Godown B"), "C2 one misread letter of one word, never a number")
n = ("FIRE_LOCATION_VARIANT: a.pdf reads the place of loss as 'Store, Near FTP' - an unreliable transcription "
     "of the reading 'Store, Near ETP' (b.pdf), which is used - verify against the source")
check(RF.location_variants(n) == [("Store, Near FTP", "Store, Near ETP")], "C3 the variant note parsed")
f = {"_coverage_notes": n, "fire_circumstances": "The pump failed in the store, near FTP, at night.",
     "fire_observations": "• The store near FTP was inspected."}
p = {"fire_observations": {"source": "manual"}}
R._fire_location_variants(f, p)
check("near ETP" in f["fire_circumstances"] and "FTP" not in f["fire_circumstances"],
      "C4 model prose corrected beside its word")
check("near FTP" in f["fire_observations"], "C5 the surveyor's own text never touched")
R._fire_location_variants(f, p)
check(f["fire_circumstances"].count("ETP") == 1, "C6 idempotent")
repo = {"documents": {
    "a.pdf": {"doc_type": "JIR", "fields": {"location_of_loss": "Store, Near FTP", "transcription_quality": "garbled"}},
    "b.pdf": {"doc_type": "INTIMATION", "fields": {"location_of_loss": "Store, Near ETP"}}}}
repo["by_field"] = {"location_of_loss": [
    {"value": "Store, Near FTP", "source": "a.pdf", "doc_type": "JIR"},
    {"value": "Store, Near ETP", "source": "b.pdf", "doc_type": "INTIMATION"}]}
inc = RF.incident_locations(repo)
check(all(r["value"] == "Store, Near ETP" for r in inc), "C7 incident reading of the unreliable copy is the reliable one (%r)" % inc)

# ── D: statement vs e-mail ────────────────────────────────────────────────────────
mail = ("From Clerk A <a@x.com>\nDate Fri 2026-07-31 15:30\nTo Broker B\nCc C\n\nDear Ma'am,\nPlease find "
        "the details below.\n- Location: Store\n- Loss Estimate: Attached\nRegards")
check(SF.statement_source_role(mail) == "correspondence", "D1 an e-mail is correspondence")
emailed = ("From: Guard\nSent: 1 Jan\nTo: Office\nSubject: my statement\nI was on duty at the gate. I saw smoke "
           "and I called the supervisor.")
check(SF.statement_source_role(emailed) == "", "D2 a first-person account sent by e-mail may still be a statement")
check(SF.statement_source_role("Statement of Ram\nI was on duty and I saw the fire.") == "", "D3 a statement stays one")

# ── E: times ──────────────────────────────────────────────────────────────────────
m = RF._FIRE_TIME_IN_TEXT.search("11-06-2026 9:10:00 AM")
check(m and m.group(0).strip() == "9:10:00 AM", "E1 the whole clock time, never '10:00 AM' (%r)" % (m and m.group(0)))
check(NG._times_in("failure at 9:10:00 AM") == [(9, 10)], "E2 the guard reads one time (%r)" % NG._times_in("failure at 9:10:00 AM"))

# ── F: purview cause ──────────────────────────────────────────────────────────────
f = {"fire_pp_cause": "As recorded in the claim intimation, the controller failed. As per the policy wording, "
                      "breakdown is covered subject to the excess."}
C.apply(f, {}, ours_available=False)
check(f["fire_pp_cause"].startswith("It was reported that the controller failed.")
      and "As per the policy wording" in f["fire_pp_cause"], "F1 lead-in removed, policy citation kept (%r)" % f["fire_pp_cause"])

# ── G: equipment roles ────────────────────────────────────────────────────────────
repo = {"documents": {}, "by_field": {"item_quantities": [
    {"source": "mail.pdf", "value": [
        {"item": "Panel Controller", "equipment_role": "ORIGINAL_DAMAGED", "verification_status": "REPORTED"},
        {"item": "XK0901", "equipment_role": "REPLACEMENT"}, {"item": "Conversion Kit", "equipment_role": "REPLACEMENT"}]},
    {"source": "service.pdf", "value": [{"item": "Harness", "equipment_role": "UNAFFECTED", "condition": "Checked OK"}]},
    {"source": "jir.pdf", "value": [{"item": "Harness Engine", "equipment_role": "ORIGINAL_DAMAGED"},
                                    {"item": "XKO901 conversion kit with accessories", "equipment_role": "UNRESOLVED"}]},
    {"source": "repair.pdf", "value": [{"item": "engine Harnes", "equipment_role": "REPLACEMENT"},
                                       {"item": "panel controller", "equipment_role": "REPLACEMENT", "condition": "replaced"},
                                       {"item": "Adapter O Ring", "equipment_role": "REPLACEMENT"}]}]}}
st = lambda name: (RF.equipment_status(repo, {"item": name}, set()) or ("",))[0]
check(st("Panel Controller") == "Original component reported defective; replaced during repair", "G1 %r" % st("Panel Controller"))
check(st("XK0901 conversion kit with accessories").startswith("Conversion / modification component"),
      "G2 %r" % st("XK0901 conversion kit with accessories"))
check(st("Harness Engine").startswith("Condition not established") and "replaced during repair" in st("Harness Engine"),
      "G3 %r" % st("Harness Engine"))
check(st("Adapter O Ring").startswith("Associated installation component"), "G4 %r" % st("Adapter O Ring"))
check(RF.equipment_status(repo, {"item": "Roof sheets"}, set()) is None, "G5 no recorded role -> no label")
stock = {"documents": {}, "by_field": {"item_quantities": [
    {"source": "jir.pdf", "value": [{"item": "Yarn bags", "equipment_role": "ORIGINAL_DAMAGED", "verification_status": "OBSERVED"}]},
    {"source": "stock.pdf", "value": [{"item": "Yarn bags", "equipment_role": "UNAFFECTED", "condition": "safe"}]}]}}
check(RF.equipment_status(stock, {"item": "Yarn bags"}, set()) is None,
      "G6 an ordinary damage list (no part supplied for a repair) keeps its presentation; same-named sound stock elsewhere is no dispute")

# ── H: date fields ────────────────────────────────────────────────────────────────
addr = "Plot 7, Mill Road, Ludhiana - 141001, Punjab; store near gate."
check(R.not_a_date(addr) and R._fire_date(addr) == R.FIRE_USER_FILL and R._fire_dates(addr) == R.FIRE_USER_FILL,
      "H1 an address is never printed as a date")
check(not R.not_a_date("18.11.2026") and R._fire_date("2026-11-18") == "18-11-2026", "H2 dates still print")
check(all(not R.not_a_date(v) for v in ("Awaited", "June 2026", "Not stated", "")), "H3 placeholders / month-year pass")
from backend.rag import fire_evidence as FE
fnd = FE.check([], [], {"date_of_survey": addr})
check(any(x["code"] == "DATE_FIELD_INVALID" and x["severity"] == "critical" for x in fnd), "H4 CRITICAL release item")

# ── I: order amounts ──────────────────────────────────────────────────────────────
repo = {"documents": {"po.pdf": {"fields": {"key_values": {"P. O. No#": "PO/1", "Date": "01-02-26",
                                                           "Sub Total": "1,000.50", "Credit Terms": "Advance"}}},
                      "bill.pdf": {"fields": {"key_values": {"Total": "500"}}}}}
oa = RF.order_amounts(repo)
check(len(oa) == 1 and oa[0]["order_no"] == "PO/1" and oa[0]["totals"][0]["amount"] == "1,000.50", "I1 %r" % oa)
fnd = FE.check([], [], {"md_intimated_loss": "Rs. 2,000", "_order_amounts": json.dumps(oa)})
check(any(x["code"] == "CLAIM_AMOUNT_RECONCILIATION" for x in fnd), "I2 differing order amount named for review")
fnd = FE.check([], [], {"md_intimated_loss": "Rs. 1,000.50", "_order_amounts": json.dumps(oa)})
check(not any(x["code"] == "CLAIM_AMOUNT_RECONCILIATION" for x in fnd), "I3 the same figure is no finding")

# ── J: photographs ────────────────────────────────────────────────────────────────
from PIL import Image, ImageDraw
d = tempfile.mkdtemp(dir=TMP)


def img(name, seed, damaged=False, shift=0):
    im = Image.new("RGB", (120, 200), (40 + seed * 20, 120, 160 - seed * 10))
    dr = ImageDraw.Draw(im)
    for k in range(6):
        dr.rectangle([10 + k * 15 + shift, 10 + seed * 13 % 50, 20 + k * 15 + shift, 190 - k * 9], fill=(250 - k * 30, 30 * k, 90))
    if damaged:
        dr.rectangle([0, 90, 119, 199], fill=(70, 2, 3))
    p = os.path.join(d, name)
    im.save(p, quality=92)
    return p


a, b, c = img("a.jpg", 1), img("b.jpg", 4), img("c.jpg", 2, damaged=True)
e = os.path.join(d, "e.jpg")                 # the same frame re-saved (another exposure of one view)
Image.open(a).point(lambda v: min(255, v + 4)).save(e, quality=60)
dup = os.path.join(d, "dup.jpg")
open(dup, "wb").write(open(a, "rb").read())
res = PC.check([a, b, c, dup, e])
codes = {(x["code"], tuple(x["photos"])) for x in res}
check(("PHOTO_DUPLICATE", (1, 4)) in codes, "J1 exact duplicate (%r)" % codes)
check(("PHOTO_DECODE_SUSPECT", (3,)) in codes, "J2 damaged band (%r)" % codes)
check(any(x[0] == "PHOTO_NEAR_DUPLICATE" and 5 in x[1] for x in codes), "J3 near-identical frame (%r)" % codes)
check(not any(2 in x[1] for x in codes), "J4 a different photograph is never flagged (%r)" % codes)
bad = os.path.join(d, "bad.jpg")
open(bad, "wb").write(b"\xff\xd8\xff not a jpeg")
check(any(x["code"] == "PHOTO_DECODE_SUSPECT" for x in PC.check([bad])), "J5 undecodable file")
check(os.path.isfile(a) and os.path.isfile(dup), "J6 nothing removed")

# ── K: MB commissioning ───────────────────────────────────────────────────────────
from backend.rag import engineering_domain as ED
import inspect
src = inspect.getsource(ED)
check("comm > _dol" in src, "K1 commissioning after the date of loss never raises the cover note")

# ── L: insurer office ─────────────────────────────────────────────────────────────
check(PR._ID_LABEL_RE.sub("", "Policy No: 2026017402 SIXTH FLOOR, 17 ROAD").strip() == "SIXTH FLOOR, 17 ROAD",
      "L1 an identifier label is no address")
check(PR._ID_LABEL_RE.sub("", "Claim House, 12 Road") == "Claim House, 12 Road", "L2 a building name is kept")
check(bool(PR._APPOINT_RE.search("you are hereby deputed to carry out survey"))
      and bool(RF._APPOINT_RE.search("You have been appointed to survey")), "L3 passive appointment")
txt = ("From: Officer\nSent: 3 Nov\nTo: AKG\nDear Sir, you are hereby deputed to carry out the survey.\n"
       "Regards\nOfficer\nAcme General Insurance Company Limited\n-----------------\n12 Main Road, 3rd Floor,\nDelhi-110005, India\n")
cands = PR.appointment_candidates({}, {"insurer": "Acme General Insurance Company Limited"}, {"m.pdf": txt})
check(cands and cands[0]["address"].startswith("12 Main Road"), "L4 separator line skipped (%r)" % cands)

# ── M: server-derived notes ───────────────────────────────────────────────────────
check({"_coverage_notes", "_fact_conflicts", "_order_amounts"} <= R._SERVER_DERIVED_KEYS,
      "M1 surveyor notes are server-derived")

print("\ntest_fire_ila_final_corrections: %d checks, %d failures" % (CHECKS, len(FAILS)))
raise SystemExit(1 if FAILS else 0)
