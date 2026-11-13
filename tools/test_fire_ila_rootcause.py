"""tools/test_fire_ila_rootcause.py -- the root-cause pass of 2026-10-15, offline, synthetic.

Zero provider / network calls; no real case, insurer or insured. One section per defect
class the real-case diagnosis traced to ClaimBrain code (this pass's local audit folder):

  A  AFFECTED ITEMS: a damage list's own state words ('Bend', 'Leaked', 'Tilted', 'Burn')
     link a row to the loss; an inventory 'Pipe Bend' / 'Burner' / 'Smoke Detector' never;
     the equipment a list's damaged parts sit under is their GROUP PARENT (no duplicate
     row, no 'not affected' note); two equipment groups keep every component, a missing
     quantity stays blank; a condition that states no condition prints marked [unclear];
     one item spelled two ways is a review issue (an inflection is not); a cell starts
     with a capital.
  B  SUM INSURED: a text layer that glues 'TotalSumInsured' is still the total row, never
     an insured item; a real two-item schedule still reads; a schedule of its total only
     prints as such ('only a total Sum Insured ... for the N locations'), never as an item.
  C  SCHEDULE READERS: property scope restrictions ('Warranted that T&D lines are not
     covered'), the location statement + area clause, co-insurance shares, hypothecation
     banks -- from the schedule only, never the standard wording.
  D  EXCESS: equal figures with a different scope are two provisions; the schedule's
     unscoped deductible keeps REQUIRES_CONFIRMATION beside a wording clause judged
     not applicable, and the EXCESS row prints the selected provision AND it with
     'which of them applies ... requires confirmation' -- never the lower one alone;
     identical wording still inherits its decision.
  E  PERIL: the SFSP named perils (impact ...) are perils; oil leakage is not water
     damage; the documented peril outranks the case record's in the guard; a case-record
     'FIRE' against a documented vehicle impact is a FACT_CONFLICT; the loss brief labels
     the case record's cause as a display value.
  F  OCR RELIABILITY: a raster transcription nothing corroborates (or that misreads the
     insured's own name) is unreliable; its survey location never prints and is named to
     the surveyor; a survey at the documented incident site is never 'not the place of loss'.
  G  DOCUMENT NAMES: an OCR misreading of a usual document name prints under its name;
     contrasting names never swap.
  H  STATEMENT INTRODUCTION: met + recorded / several attendees / obtained / no maker /
     a second statement; never a contact person, never a pronoun, never a source-script
     name; the three old printed lines are gone; the review state and FINAL gate stay.
  I  STATEMENT REVIEW HINTS: a registration with no valid state code, one code read twice,
     a number that counts nothing.
  J  NARRATIVE GUARD (Fire): a proper name only an unreliable transcription writes goes;
     OUR observation needs our survey record; one attribution, never two.
  K  POLICY TYPE: 'SFSP' displays as the product's name, no false type conflict.
  L  COST VIEW: the latest run and an unknown-cost attempt counted apart (never $0).
"""

if __name__ == '__main__':
    if __package__:
        from ._test_workspace import contain_legacy_test
    else:
        from _test_workspace import contain_legacy_test
    contain_legacy_test(__file__, __name__)

import json
import os
import re
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "frontend"))
sys.stdout.reconfigure(encoding="utf-8")

import _report_quality_fixture as FX                    # noqa: E402

TMP = FX.tmpdir("fire_rootcause_")
FX.offline(TMP)
from backend.api import report as R                      # noqa: E402
from backend.rag import (affected_items as AI, evidence_reconcile as ER,  # noqa: E402
                         material_projection as MP, narrative_guard as NG, policy_particulars as PP,
                         repo_fill as RF, statement_fidelity as SF)
from backend.rag.source_roles import property_evidence    # noqa: E402

CHECKS, FAILS = 0, []


def ok(cond, msg):
    global CHECKS
    CHECKS += 1
    print(("  ok   " if cond else "  FAIL ") + msg)
    if not cond:
        FAILS.append(msg)


def rel(row, doc=None):
    return property_evidence(row, doc or {})["relationship"]


# ── A  affected items ───────────────────────────────────────────────────────
print("A  affected items")
LIST = [
    {"item": "Pump Set", "specification": "75 kW, Sr No 77001", "category": None, "condition": None},
    {"item": "Impeller", "quantity": "1", "category": "Pump Set 75 kW Sr No 77001 Damage Parts", "condition": "Bend"},
    {"item": "oil Leaked (All)", "category": "Pump Set 75 kW Sr No 77001 Damage Parts"},
    {"item": "Motor Set", "specification": "40 kW, Sr No 77002", "category": None},
    {"item": "Oil Leaked (All)", "category": "Motor Set 40 kW Sr No 77002"},
    {"item": "Terminal Box", "quantity": "1", "category": "Motor Set 40 kW Sr No 77002", "condition": "Bend"},
    {"item": "Fan Cowl", "quantity": "1", "category": "Motor Set 40 kW Sr No 77002", "condition": "Range"},
    {"item": "Breather", "quantity": "1", "category": "Motor Set 40 kW Sr No 77002", "condition": "Damage"},
    {"item": "Brether", "quantity": "1", "category": "Motor Set 40 kW Sr No 77002", "condition": "Damage"},
]
DOC = {"doc_type": "GENERAL", "fields": {"item_quantities": LIST}}
ok(rel(LIST[5], DOC) == "DAMAGED_PROPERTY", "A1 a row whose own condition is 'Bend' is damaged property")
ok(rel(LIST[4], DOC) == "DAMAGED_PROPERTY", "A2 'Oil Leaked' (the name states the damage) is damaged property")
ok(all(rel({"item": "Panel", "condition": c}) == "DAMAGED_PROPERTY" for c in ("Tilted", "Burn", "Leakage", "Fell down")),
   "A3 tilted / burn / leakage / fell down are damage states")
ok(all(rel({"item": n}) == "REFERENCE_ONLY" for n in ("Pipe Bend", "Gas Burner", "Smoke Detector")),
   "A4 an inventory 'Pipe Bend' / 'Gas Burner' / 'Smoke Detector' is never damaged property")
ok(rel({"item": "Battery", "condition": "Good condition"}) == "UNAFFECTED_PROPERTY"
   and rel({"item": "Tank", "condition": "No leakage"}) == "UNAFFECTED_PROPERTY",
   "A5 'Good condition' / 'No leakage' are unaffected")
ok(rel(LIST[0], DOC) == "GROUP_PARENT" and rel(LIST[3], DOC) == "GROUP_PARENT",
   "A6 the equipment its damaged parts are listed under is their GROUP PARENT")
ok(rel({"item": "Pump Set", "specification": "75 kW"}, {"fields": {"item_quantities": [
    {"item": "Spare", "category": "Pump Set 75 kW stock", "condition": "intact"}]}}) == "REFERENCE_ONLY",
   "A7 a parent of intact stock is not a group parent")
repo_a = {"documents": {"list.jpg": DOC}}
notes = []
_f = {}
MP.project(repo_a, _f, {})
ok("records Pump Set" not in str(_f.get("_coverage_notes") or "")
   and "records Motor Set" not in str(_f.get("_coverage_notes") or ""),
   "A8 a group parent gets no PROPERTY_NOT_AFFECTED note: %r" % str(_f.get("_coverage_notes") or "")[:160])
src_rows = [dict(r, group=r.get("category") or "", row_id="list.jpg#%d" % i) for i, r in enumerate(LIST)
            if rel(r, DOC) == "DAMAGED_PROPERTY"]
rows = AI.mark_unclear(AI.rows_from_source(src_rows))
items = [r["item"] for r in rows]
ok(items == ["Impeller", "Oil Leaked (All)", "Oil Leaked (All)", "Terminal Box", "Fan Cowl", "Breather", "Brether"],
   "A9 both groups keep every component, in source order, none merged: %s" % items)
ok(rows[1]["quantity"] == "" and rows[3]["quantity"] == "1", "A10 a missing quantity stays blank, never '1'")
ok(rows[4]["condition"] == "Range [unclear]" and rows[5]["condition"] == "Damage",
   "A11 a condition that states no condition prints marked [unclear]; a real one does not")
ok(rows[1]["item"].startswith("Oil"), "A12 a cell starts with a capital ('oil Leaked' -> 'Oil Leaked')")
iss = AI.validate_rows(rows)
ok(any(i["code"] == "READING_UNCLEAR" for i in iss) and any(i["code"] == "ITEM_SPELLING_VARIANT" for i in iss),
   "A13 the unclear reading and the two spellings are Builder review issues")
ok(not [i for i in AI.validate_rows(AI.rows_from_source([{"item": "Battery"}, {"item": "Batteries"}]))
        if i["code"] == "ITEM_SPELLING_VARIANT"], "A14 an inflection (Battery / Batteries) is not a variant")
flag = AI.mark_unclear(AI.rows_from_source([{"item": "Fim Damage", "reading_uncertain": ["Fim"]}]))
ok(flag[0]["item"] == "Fim Damage [unclear]", "A15 a word the extraction flagged as a misreading prints marked")
tb = AI.table(rows)
ok([b["group"] for b in tb["body"] if "group" in b] == ["Pump Set 75 kW Sr No 77001 Damage Parts",
                                                        "Motor Set 40 kW Sr No 77002"],
   "A16 group headings are full-width group rows")

# ── B  sum insured geometry ─────────────────────────────────────────────────
print("B  sum insured")
from reportlab.lib.pagesizes import A4                     # noqa: E402
from reportlab.pdfgen import canvas                        # noqa: E402


def _pdf(path, lines):
    """Labels drawn left-aligned, figures right-aligned at x (as a schedule prints them)."""
    c = canvas.Canvas(path, pagesize=A4)
    for y, parts in lines:
        for x, t in parts:
            (c.drawRightString if re.match(r"^[\d,.]+$", t) else c.drawString)(x, y, t)
    c.save()


glued = os.path.join(TMP, "glued.pdf")
_pdf(glued, [(700, [(45, "Description"), (470, "SumInsured(Rs)")]),
             (680, [(45, "TotalSumInsured"), (540, "12,34,56,789.00")]),
             (660, [(45, "PremiumDetails"), (230, "Amount(Currency)"), (320, "PremiumDetails")]),
             (640, [(45, "NetFirePremium(A)"), (300, "1,00,000.00")])])
ok(PP.schedule_item_rows(glued, 123456789) == {}, "B1 a glued 'TotalSumInsured' row is the total, never an item")
two = os.path.join(TMP, "two.pdf")
_pdf(two, [(700, [(45, "Building"), (540, "10,00,000")]), (680, [(45, "Stock in trade"), (540, "5,00,000")]),
           (660, [(45, "Total Sum Insured"), (540, "15,00,000")])])
got = PP.schedule_item_rows(two, 1500000)
ok([r["description"] for r in got.get("rows", [])] == ["Building", "Stock in trade"],
   "B2 a real two-item schedule still reads: %s" % got)
ok(bool(PP._TOTAL_ROW_RE.match("TOTALSUMINSURED")) and not PP._TOTAL_ROW_RE.match("Totally insured stock"),
   "B3 an upper-case glued total is the total; 'Totally ...' is not")

# ── C  schedule readers ─────────────────────────────────────────────────────
print("C  schedule readers")
SCHED = ("POLICY SCHEDULE Coinsurance Details Own Share: 60% & Qzx General Insurance Company Limited.-North "
         "Branch: 30% & Qzy General Insurance Company Limited-West: 10% Policy Status Issued "
         "Subject to clauses Clauses - Agreed Bank Clause. Warranties- FEA Warranty, Warranted that "
         "Qz lines are not covered under this policy. Risk location- Total 12 No. of locations covered "
         "details as per attached annexure. The entire town area under the QZ jurisdiction- Covered basis the "
         "SI and location details given. Bank Hypothecation Details:- 1. Qzx Bank Limited, Address- 1 Road. "
         "2. Qzz Bank Limited, Address- 2 Road.")
WORDING = "(B) GENERAL CONDITIONS 1. Expenses of any kind are not covered by this insurance."
pages = [(1, SCHED), (5, WORDING), (6, "Damage to glass is not covered under this policy.")]
sr = PP.scope_restrictions(pages)
ok([s["subject"] for s in sr] == ["Qz lines"], "C1 a schedule warranty excluding a class of property: %s" % sr)
loc = PP.location_scope(pages)
ok(loc.get("count") == 12 and "annexure" in loc.get("text", "") and loc.get("area_clause", "").startswith("The entire"),
   "C2 the location count, its annexure and the area clause: %s" % loc)
co = PP.coinsurance(pages, "Qzw General Insurance Limited\nOffice")
ok([(c["insurer"], c["share"]) for c in co] == [("Qzw General Insurance Limited", "60%"),
                                                ("Qzx General Insurance Company Limited (North Branch)", "30%"),
                                                ("Qzy General Insurance Company Limited (West)", "10%")],
   "C3 co-insurance shares, own share = the issuing insurer: %s" % co)
ok(PP.financiers(pages) == ["Qzx Bank Limited", "Qzz Bank Limited"], "C4 a numbered hypothecation list")
ok(PP.scope_restrictions([(1, "Policy schedule"), (2, WORDING)]) == [],
   "C5 the standard wording (and the pages after it) is never read for restrictions")

# ── D  excess ───────────────────────────────────────────────────────────────
print("D  excess")
SCHED_DED = "Deductibles- Excess of 5 % of each claim, subject to a minimum of INR 10,000 (Rupees Ten Thousand)."
AOG = ("The first 5% of each and every claim subject to a minimum of Rs. 10,000 in respect of each and every loss "
       "arising out of \"Act of God perils\" such as Lightning, STFI, Subsidence, Landslide and Rock slide.")
OTHER = "The first Rs. 10,000 for each and every loss arising out of other perils."
ok(not RF._same_clause(SCHED_DED, AOG, "Act of God perils"), "D1 equal figures, different scope: two provisions")
ok(RF._same_clause("1% of the claim amount subject to Minimum of INR 10,000",
                   "1% of the claim amount subject to Minimum of INR 10,000", "Terrorism - Shops"),
   "D2 the same wording (its label from the heading) is one provision")
repo_d = {"_profile": "fire", "documents": {"pol.pdf": {"doc_type": "POLICY", "fields": {"policy_structure": {
    "excess": [{"claim_type": "Act of God perils", "text": AOG}, {"claim_type": "other perils", "text": OTHER}]}},
    "excess_candidates": [{"candidate_id": "c1", "source_file": "pol.pdf", "page": 1, "condition": SCHED_DED,
                           "applicability_state": "REQUIRES_CONFIRMATION"}]}}}
sel = [{"list": "excess", "name": AOG, "wording": AOG, "claim_type": "Act of God perils", "decision": "not_applicable",
        "source_file": "pol.pdf"},
       {"list": "excess", "name": OTHER, "wording": OTHER, "claim_type": "other perils", "decision": "applicable",
        "source_file": "pol.pdf", "printed": True}]
fx = {"_policy_selection": json.dumps(sel), "fire_excess_rows": json.dumps([{"claim_type": "other perils", "text": OTHER}])}
_orig_sched = RF._schedule_docs
RF._schedule_docs = lambda repo: {"pol.pdf"}
try:
    RF.project_excess(repo_d, fx, {})
finally:
    RF._schedule_docs = _orig_sched
cands = json.loads(fx["policy_excess_candidates"])
ok(cands[0]["applicability_state"] == "REQUIRES_CONFIRMATION",
   "D3 the schedule's deductible never inherits the AOG clause's decision: %s" % cands[0]["applicability_state"])
ok("Act of God" in fx["policy_excess_inventory"], "D4 the AOG clause stays in the inventory (no figure collision)")
ok(RF.undecided_general_excess(fx, json.loads(fx["fire_excess_rows"])) == [SCHED_DED],
   "D5 the undecided, unscoped schedule deductible is named beside the selected provision")

# ── E  peril ────────────────────────────────────────────────────────────────
print("E  peril")
ok(NG.perils_of({"cause_of_loss_brief": "FIRE", "cause_of_loss_short": "a loaded lorry collided with the line"})
   == {"impact"}, "E1 the documented peril (impact) outranks the case record's display value")
ok(NG.perils_of({"cause_of_loss_brief": "FIRE"}) == {"fire"}, "E2 with no documented peril the case record's stands")
ok("water_damage" not in NG.perils_of({"cause_of_loss_short": "considerable oil leakage from the unit"}),
   "E3 oil leakage is a damage condition, never the water-damage peril")
ok(all(NG._PERIL_CAUSE["impact"].search(t) for t in ("the truck hit the gate", "hit by a vehicle", "collision")),
   "E4 vehicle impact wordings are the impact peril")


class _Repo(dict):
    pass


repo_e = {"documents": {"mail.pdf": {"doc_type": "INTIMATION", "fields": {
    "cause_of_loss_short": "an over-height loaded lorry got stuck beneath the line and the poles broke"}}},
    "by_field": {"cause_of_loss_short": [{"source": "mail.pdf", "doc_type": "INTIMATION",
                                          "value": "an over-height loaded lorry got stuck beneath the line"}]}}
fe = {"cause_of_loss_brief": "FIRE"}
pe = {"cause_of_loss_brief": {"source": "website_api"}}
RF.fire_read_evidence(repo_e, fe, pe)
ok("FACT_CONFLICT: cause of loss (peril)" in str(fe.get("_fact_conflicts") or ""),
   "E5 a case-record 'FIRE' against a documented vehicle impact is a peril conflict")

# ── F  OCR reliability ──────────────────────────────────────────────────────
print("F  OCR reliability")
repo_f = {"documents": {
    "minutes.jpg": {"doc_type": "MOM", "fields": {"insured": "Qzorb Supply Limited", "place_held_at": "Colony Qzorb",
                                                  "held_in_presence_of": ["Dizel Humon Qexecutive"]}},
    "mail.pdf": {"doc_type": "INTIMATION", "fields": {"insured": "Qzalpha Power Supply Limited",
                                                      "location_of_loss": "Garden Road, Qzalpha Town"}}},
    "by_field": {"place_held_at": [{"source": "minutes.jpg", "doc_type": "MOM", "value": "Colony Qzorb"}],
                 "location_of_loss": [{"source": "mail.pdf", "doc_type": "INTIMATION",
                                       "value": "Garden Road, Qzalpha Town"}]}}
api = {"insured": "Qzalpha Power Supply Limited", "location_of_loss": "Qzalpha Town"}
rr = ER.document_reliability(repo_f, api)
ok(rr["minutes.jpg"]["reliable"] is False, "F1 a transcription whose readings nothing corroborates is unreliable")
loss, survey, repair, note, src = RF._fire_locations(repo_f, dict(api), set(), api)
ok(survey == "" and "FIRE_OCR_UNCORROBORATED" in note,
   "F2 its survey location never prints and is named to the surveyor: %r / %r" % (survey, note[:90]))
ok(ER._anchor_misreading("Qzolb Power Supply Ltd list of parts", "Qzalpha Power Supply Limited") is None
   and ER._anchor_misreading("Qzalph Power Supply Ltd", "Qzalpha Power Supply Limited") == ("Qzalph", "Qzalpha"),
   "F3 a misread insured name (same first letters) is caught; another company is not")
repo_g = {"documents": {
    "jir.pdf": {"doc_type": "JIR", "fields": {"place_held_at": "Garden Road, Qzalpha Town"}},
    "mail.pdf": {"doc_type": "INTIMATION", "fields": {"location_of_loss": "Garden Road, Qzalpha Town"}}},
    "by_field": {"place_held_at": [{"source": "jir.pdf", "doc_type": "JIR", "value": "Garden Road, Qzalpha Town"}],
                 "location_of_loss": [{"source": "mail.pdf", "doc_type": "INTIMATION",
                                       "value": "Garden Road, Qzalpha Town"}]}}
_, survey_g, _, _, _ = RF._fire_locations(repo_g, {"location_of_loss": "Qzalpha Town"}, set(), api)
ok(survey_g == "", "F4 a survey at the documented incident site is never 'not the place of loss'")

# ── G  document names ───────────────────────────────────────────────────────
print("G  document names")
ok(RF.normalise_doc_name("List of Damage then") == "List of damaged items", "G1 an OCR misreading prints under its name")
ok(RF.normalise_doc_name("List of safe stock") == "List of safe stock" and
   RF.normalise_doc_name("Statement of accounts") == "Statement of accounts",
   "G2 contrasting / other names never swap")

# ── H  statement introduction ───────────────────────────────────────────────
print("H  statement introduction")
REC = {"speaker_name": "क्यूज़ेड", "speaker_role": "Senior Executive", "statement_date": "04-10-2026",
       "source_language": "Hindi", "translation_english": "I Qzam Rao am working as Senior Executive ..."}
MET = [{"name": "Qzam Rao", "designation": "Senior Executive", "capacity": "representative of the insured",
        "met": True, "statement_maker": True}]
i1 = SF.introduction(REC, MET, "M/s. Qzalpha Power Supply Limited", recorded=True)
ok(i1 == "During our survey, we met with Qzam Rao, Senior Executive and representative of the insured, M/s. "
         "Qzalpha Power Supply Limited, and recorded the statement, as per which the sequence of loss is quoted "
         "as under:", "H1 met and recorded: %s" % i1)
i2 = SF.introduction(REC, MET + [{"name": "Qzee Lal", "designation": "Store Keeper", "met": True}],
                     "M/s. Qzalpha Power Supply Limited", recorded=True)
ok("; and Qzee Lal, Store Keeper, and recorded the statement of Qzam Rao," in i2, "H2 several attendees, one maker")
i3 = SF.introduction(REC, [], "M/s. Qzalpha Power Supply Limited")
ok(i3 == "The written statement of Qzam Rao, Senior Executive, was obtained, as per which the sequence of loss is "
         "quoted as under:", "H3 no attendee record: the written statement 'was obtained'")
ok(SF.introduction({}, []) == "A written statement was obtained, as per which the sequence of loss is quoted as under:",
   "H4 no maker recorded: nobody named, no client-facing note about it")
ok(SF.introduction(REC, MET, "M/s. Q", recorded=True, first=False).startswith("We also recorded the statement of"),
   "H5 a second statement has its own introduction")
ok(all("क्यूज़ेड" not in x and not re.search(r"\b(?:his|her)\b", x) for x in (i1, i2, i3)),
   "H6 never a source-script name, never a guessed pronoun")
# the attendee record: met persons from the meeting record only, corroborated when unreliable
repo_h = {"documents": {
    "mom.jpg": {"doc_type": "MOM", "fields": {"held_in_presence_of": ["Dizel Humon Qexecutive"], "decisions": [
        "During our survey we met the Insured Representative. Dar Qzam Rao who showed us the site."]}},
    "mail.pdf": {"doc_type": "INTIMATION", "fields": {"insured": "Qzalpha Power Supply Limited"}}}}
fh = {"insured": "Qzalpha Power Supply Limited", "held_in_presence_of": "Qzcontact Person (99999)",
      "fire_statement": json.dumps({"contract": "fire-stmt-2", "statements": [REC]})}
ph = {"insured": {"source": "website_api"}, "held_in_presence_of": {"source": "website_api"}}
att = RF.survey_attendees(repo_h, fh, ph)
ok([(a["name"], a["designation"], a["statement_maker"]) for a in att] == [("Qzam Rao", "Senior Executive", True)],
   "H7 the met representative (garble trimmed, linked to the statement maker); never the case record's contact: %s"
   % att)
ok(RF.statement_recorded_at_survey({"date_of_survey": "2026-10-04"}, dict(att[0], statement_date="04-10-2026")),
   "H8 a statement dated on the survey day by a met person was recorded at the survey")
ok(not RF.statement_recorded_at_survey({"date_of_survey": "2026-10-04"}, {"met": False}),
   "H9 a person not met never 'recorded'")

# ── I  statement review hints ───────────────────────────────────────────────
print("I  statement review hints")
hints = SF.review_hints({"translation_english": "The vehicle QZ-19-GC-1716 hit the line and two later on the basis "
                                                "of footage. Pole No - QZR/12/011 QZR/12/0/1"})
codes = [h["code"] for h in hints]
ok(codes.count("IDENTIFIER_FORMAT_UNUSUAL") == 1 and "DUPLICATE_READING" in codes and "PHRASE_POSSIBLY_MISSING" in codes,
   "I1 unusual registration, a code read twice, a number counting nothing: %s" % codes)
ok(SF.review_hints({"translation_english": "Vehicle RJ-14-AB-1234 hit the gate."}) == [],
   "I2 a valid registration raises nothing")

# ── J  narrative guard ──────────────────────────────────────────────────────
print("J  narrative guard")
ev = NG.Evidence([("mail.pdf", 1, "The incident occurred at Garden Road, Qzalpha Town; the poles broke."),
                  ("mom.jpg", 1, "We met at Lalton Colony Qzorb Railway Station.")],
                 values=["Qzalpha Town"], record_values=["Qzalpha Town"], fire_ila=True,
                 unreliable_docs={"mom.jpg"}, doc_types={"mail.pdf": "INTIMATION", "mom.jpg": "MOM"})
new, recs = NG.guard_text("The poles broke near Garden Road. The minutes record that the poles stood at "
                          "Lalton Colony Qzorb Railway Station.", ev, {"impact"}, "fire_pp_cause")
ok("Lalton" not in new and "Garden Road" in new, "J1 a name only an unreliable transcription writes goes: %r" % new)
new2, _ = NG.guard_text("Both units exhibited bent fittings, and oil leakage was evident.", ev, {"impact"},
                        "fire_observations")
ok(new2.strip() == "", "J2 OUR observation with no survey record of ours goes whole")
ev2 = NG.Evidence([("jir.pdf", 1, "Both units exhibited bent fittings and oil leakage was evident.")],
                  fire_ila=True, doc_types={"jir.pdf": "JIR"})
new3, _ = NG.guard_text("Both units exhibited bent fittings.", ev2, set(), "fire_observations")
ok("exhibited" in new3, "J3 our survey record (a JIR) supports our observation")
ok(NG._DOUBLE_ATTR_RE.sub("According to the written statement on record, ",
                          "According to the written statement on record, the statement records that X happened.")
   == "According to the written statement on record, X happened.", "J4 one attribution, never two")

# ── K  policy type ──────────────────────────────────────────────────────────
print("K  policy type")
ok(PP.expand_product("SFSP Policy") == "Standard Fire and Special Perils Policy", "K1 'SFSP' displays as the product")
ok(not PP.policy_type_conflict("SFSP", "STANDARD FIRE AND SPECIAL PERILS POLICY- OTHERS"),
   "K2 an abbreviation of the same product is no type conflict")
ok(PP.report_policy_type({"type_of_policy": "SFSP Policy"}, {}, {"type_of_policy": {"source": "website_api"}},
                         api_first=True) == "Standard Fire and Special Perils Policy",
   "K3 the Fire display uses the expansion; the case record's value is unchanged")

# ── L  cost view ────────────────────────────────────────────────────────────
print("L  cost view")
from views.report import cost as CV                     # noqa: E402
rows_l = [{"ts": 0, "cost_usd": 0.1, "operation": "extract", "model": "m"},
          {"ts": 5000, "cost_usd": 0.2, "operation": "narrative", "model": "m"},
          {"ts": 5100, "cost_status": "unknown", "operation": "narrative"}]
s = CV.summarise(CV.latest_run(rows_l))
ok(s["calls"] == 1 and abs(s["usd"] - 0.2) < 1e-9 and s["unknown"] == 1,
   "L1 the latest run's known cost, an unknown-cost attempt counted apart (never $0)")

print("\n%d checks, %d failed" % (CHECKS, len(FAILS)))
print("provider / network attempts:", FX.NET["calls"])
if FAILS or FX.NET["calls"]:
    for f in FAILS:
        print("FAILED:", f)
    sys.exit(1)
