"""The 04518 final live-findings repair -- generic, synthetic, offline, zero network.

Nothing here names the real case. One section per finding of the controlled run:
  R  Regarding: cause never the affected item, never "due to due to", the contract's
     policy type (Fire, Flood, Burglary, Machinery Breakdown, Wind, Solar)
  H  a section body never repeats its renderer's heading (Fire + Engineering)
  D  one client date style, dd-mm-yyyy, outside the quoted statement
  A  addresses: extraction artefacts out, readable casing, content kept (Fire + Engineering)
  C  Insured's Claim never enumerates the inventory (2 / 18 / 30 items)
  P  every SUPPORTED / ATTRIBUTED claim carries an internal source; DERIVED its basis
  S  an unverified statement supports nothing; the JIR's own record is cited instead
  O  OCR-garbled specifications never print as confident facts
The real saved 04518 state is checked in test_fire_04518_regression.py (PART B).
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
import re
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for _p in (str(ROOT), str(ROOT / "tools"), str(ROOT / "frontend")):
    if _p not in sys.path:
        sys.path.insert(0, _p)
sys.stdout.reconfigure(encoding="utf-8")

import _report_quality_fixture as FX                     # noqa: E402

TMP = tempfile.mkdtemp(prefix="livefind_")
FX.offline(TMP)

CHECKS, FAILS = 0, []


def ok(cond, msg):
    global CHECKS
    CHECKS += 1
    print(("  ok   " if cond else "  FAIL ") + msg)
    if not cond:
        FAILS.append(msg)


from backend.api import report as R                       # noqa: E402
from backend.rag import report_text as RT                 # noqa: E402
from backend.rag import affected_items as AI              # noqa: E402
from backend.rag import narrative_guard as NG             # noqa: E402
from backend.rag import policy_particulars as PP          # noqa: E402
from backend.rag import statement_fidelity as SF          # noqa: E402

# ═══ R Regarding ═════════════════════════════════════════════════════════════
print("\nR. Regarding: distinct facts, no duplication, the contract's policy type")


def _pp(product):
    return PP.dumps({"primary": {"policy_type": product, "source_document": "schedule.pdf"},
                     "related": []}) if product else ""


CASES = (  # (peril, cause_short, contaminated item, rows category, real item, api type, contract)
    ("fire", "Due to fire", "Due to fire.", "Damaged Stock", "", "Bharat Laghu Udyam Suraksha",
     "Standard Fire and Special Perils Policy"),
    ("flood", "Due to flood", "Due to flood.", "Damaged Stock", "", "Bharat Sookshma Udyam Suraksha",
     "Flexi Commercial Property Guard Policy"),
    ("burglary", "Burglary", "BURGLARY", "Stolen Goods", "", "Other", "Burglary Insurance Policy"),
    ("machinery breakdown", "Machinery breakdown", "", "", "IGBT module of converter",
     "Machinery Breakdown Policy", ""),
    ("wind", "Due to storm", "", "", "Wind Turbine Blade", "Industrial All Risk", ""),
    ("solar", "Owing to hailstorm", "", "", "Solar PV Modules", "Other",
     "Contractors All Risk Policy"),
)
for peril, cshort, item, cat, real, api, contract in CASES:
    rows = [{"item": "Item %d" % i, "category": cat} for i in range(3)] if cat else []
    raw = {"cause_of_loss_short": cshort, "affected_item_name": item or real,
           "md_intimated_loss": "9,00,000", "date_of_loss": "01/10/2026",
           "type_of_policy": api, "policy_no": "POL/123/2026",
           AI.ROWS_KEY: AI.dumps(rows), PP.PARTICULARS_KEY: _pp(contract)}
    t = R._compose_regarding_v2(raw, "")
    low = t.lower()
    ok("due to due to" not in low and "owing to owing to" not in low and "due to owing to" not in low,
       f"R {peril}: no duplicated connective -- {t[:110]}")
    ok(not __import__("re").search(r"loss/damage to (?:due|owing|burglary|flood|fire)\b", low),
       f"R {peril}: the cause is never the damaged property")
    if real:
        ok(f"loss/damage to {real.lower()}" in low, f"R {peril}: the real affected item leads")
    elif cat:
        ok(f"loss/damage to {AI._s(cat).split()[-1].lower()}" in low,
           f"R {peril}: the affected property's category stands in for a cause-as-item")
    ok(f"<b>{R._smart_caps(contract or api, True)} and Policy Number POL/123/2026</b>" in t,
       f"R {peril}: policy type = {'the contract' if contract else 'the case record'}")
    ok("01-10-2026" in t, f"R {peril}: date of loss dd-mm-yyyy")
    ok(t.count(". ") <= 2 and t.endswith("</b>."), f"R {peril}: two sentences, one bold span")
ok(R._compose_regarding_v2({"cause_of_loss_short": "Due to flood", "affected_item_name": "Due to flood."}, "")
   .startswith("This subject claim pertains to loss/damage, which reportedly sustained damage due to flood"),
   "R no item, no category: the clause is simply absent (nothing invented)")
for x, y in (("Due to flood.", True), ("FLOOD", True), ("Fire damage", True), ("Stock", False),
             ("Inverter-3", False), ("Theft of DC cable", False), ("Solar Modules", False)):
    ok(RT.is_cause_phrase(x) == y, f"R is_cause_phrase({x!r}) == {y}")
spec = R._compose_affected_items({"affected_item_name": "Due to flood.",
                                  "affected_items_specification": "• Atta — 125 kg"}, False)
ok("flood" not in spec.lower() and "Atta" in spec, "R Engineering item cell: a cause never prefixes the items")

# ═══ H Section headings ══════════════════════════════════════════════════════
print("\nH. Section-body heading leakage")
for key, body, want in (
        ("fire_pp_cause", "# CAUSE OF LOSS The insured stated that water entered.",
         "The insured stated that water entered."),
        ("cause_of_loss", "CAUSE OF LOSS\nThe generator tripped.", "The generator tripped."),
        ("about_the_insured", "About the Insured: The insured is a trader.", "The insured is a trader."),
        ("about_the_insured", "ABOUT THE INSURED The insured is a trader.", "The insured is a trader."),
        ("fire_observations", "OBSERVATIONS & FINDINGS\n• We inspected.", "• We inspected."),
        ("observation_and_findings", "**Observations and Findings**: We inspected.", "We inspected."),
        ("ila_occurrence", "## Occurrence of Loss & Observation\n- The WTG tripped.", "- The WTG tripped."),
        ("fire_circumstances", "Circumstances of the loss - The shop flooded.", "The shop flooded.")):
    ok(RT.strip_heading_for(key, body) == want, f"H {key}: leading heading stripped ({body[:30]!r})")
for key, body in (("cause_of_loss", "Cause of loss is attributed to a converter fault."),
                  ("about_the_insured", "About the insured company little is known."),
                  ("fire_observations", "Observations of the site show water marks."),
                  ("fire_pp_cause", "The cause of loss is flood.")):
    ok(RT.strip_heading_for(key, body) == body, f"H {key}: the same words inside a body are kept")
ok(RT.strip_heading_for("fire_pp_cause", RT.strip_heading_for("fire_pp_cause", "# CAUSE OF LOSS x y"))
   == "x y", "H idempotent")

# Fire through the real path
_NARR = copy.deepcopy(FX.FIRE_NARRATIVE)        # the scripted provider's answers
FX.FIRE_NARRATIVE["fire_pp_cause"] = "# CAUSE OF LOSS " + _NARR["fire_pp_cause"]
FX.FIRE_NARRATIVE["fire_observations"] = "OBSERVATIONS & FINDINGS\n" + _NARR["fire_observations"]
fc = FX.fire_case()
fc["fields"]["about_the_insured"] = "ABOUT THE INSURED The insured runs a showroom."
H = FX.Harness(fc, "SYN_LIVEFIND_FIRE")
H.prepare_narrative()
hf = H.handed()
rep = H.generate(dict(hf))
docx, pdf = H.render(rep)
dtx, ptx = FX.flat(FX.docx_text(docx)), FX.flat(FX.pdf_text(pdf))
ok("# CAUSE" not in dtx and "CAUSE OF LOSS The" not in dtx and "CAUSE OF LOSS The" not in ptx,
   "H Fire: no leaked Cause of Loss heading (DOCX + PDF)")
_about = next(s for s in rep["fire_ila"]["sections"] if s.get("key") == "about")
ok(_about["paras"][0].startswith("The insured runs a showroom") and dtx.count("ABOUT THE INSURED") == 1,
   "H Fire: About the Insured body without its heading (heading printed once)")
ok(dtx.count("OBSERVATIONS & FINDINGS") == ptx.count("OBSERVATIONS & FINDINGS") == 1,
   "H Fire: Observations heading printed once")
FX.FIRE_NARRATIVE.update(_NARR)
ok(not str(hf.get("fire_pp_cause") or "").lstrip().startswith("#")
   and not str(hf.get("about_the_insured") or "").upper().startswith("ABOUT THE INSURED"),
   "H Fire: the Builder is handed the same clean bodies (SCREEN == REPORT)")

# Engineering through the real path
ec = FX.eng_case()
ec["fields"]["about_the_insured"] = "About the Insured: Synthetic Windpower Ltd. operates a 21 MW wind farm."
ec["fields"]["location_of_loss"] = "WTG NO. 07, -, VILLAGE TESTPUR,, KUTCH-WEST, GUJARAT, 370001"
ec["fields"]["insured"] = "M/s. Synthetic Windpower Ltd.\nSURVEY NO. 12, -, VILLAGE TESTPUR, KUTCH, GUJARAT"
ec["fields"]["affected_item_name"] = "Due to converter failure."
ec["fields"]["cause_of_loss_short"] = "Due to converter failure"
EH = FX.Harness(ec, "SYN_LIVEFIND_ENG")
EH.prepare_narrative()
ehf = EH.handed()
erep = EH.generate(dict(ehf))
edocx, epdf = EH.render(erep)
edt, ept = FX.flat(FX.docx_text(edocx)), FX.flat(FX.pdf_text(epdf))
ok("About the Insured:" not in edt and str(ehf.get("about_the_insured")).startswith("Synthetic Windpower"),
   "H Engineering: About the Insured body without its heading (Builder + DOCX)")
ok("About the Insured:" not in ept, "H Engineering: ... (PDF)")
ok("due to due to" not in edt.lower() and "loss/damage to Due" not in edt and "Due to converter failure." not in edt,
   "R Engineering report: Regarding / item cell never carry the cause as the item")

# ═══ D Dates ═════════════════════════════════════════════════════════════════
print("\nD. One client date style")
f = R._report_style_fields({
    "fire_circumstances": "Flood between 01/10/2026 and 2026-10-02; noticed 01-10-2026 at 06:00.",
    "ila_occurrence": "- The WTG tripped on 12/09/2026 (model SG-2100/10/01X, serial 2026/10/01-A).",
    "fire_eyewitness": "On 01/10/2026 at night water came.",
    "policy_no": "OG-27-8024-4056-00003637", "insurer_claim_no": "OC/27/10/2026/1"})
ok("01-10-2026" in f["fire_circumstances"] and "02-10-2026" in f["fire_circumstances"]
   and "/" not in f["fire_circumstances"], "D 01/10/2026, 2026-10-02, 01-10-2026 -> dd-mm-yyyy")
ok("12-09-2026" in f["ila_occurrence"] and "SG-2100/10/01X" in f["ila_occurrence"],
   "D Engineering prose date fixed, a model number untouched")
ok(f["fire_eyewitness"] == "On 01/10/2026 at night water came.", "D the quoted statement is untouched")
ok(f["policy_no"] == "OG-27-8024-4056-00003637" and f["insurer_claim_no"] == "OC/27/10/2026/1",
   "D identifiers untouched")
ok(f["fire_circumstances"] == R._report_style_fields(dict(f))["fire_circumstances"], "D idempotent")
ok("/10/2026" not in dtx and "/10/2026" not in ptx, "D Fire report prints no dd/mm/yyyy")

# ═══ A Addresses ═════════════════════════════════════════════════════════════
print("\nA. Address cleaning and casing")
for a, b in (("NARAYANPUR, BLOCK-TARAIYA, -, NARAYANPUR, SARAN, BIHAR, 841401",
              "NARAYANPUR, BLOCK-TARAIYA, NARAYANPUR, SARAN, BIHAR, 841401"),
             ("-, Plot 7,, Sector 5 ,  Noida - 201301,", "Plot 7, Sector 5, Noida - 201301"),
             ("At Village X, Block- Y, Dist. Z", "At Village X, Block-Y, Dist. Z"),
             ("12/4, M.G. Road, Opp. SBI, Pune 411001", "12/4, M.G. Road, Opp. SBI, Pune 411001"),
             ("Unit-II, A-12, GIDC\nVapi 396195", "Unit-II, A-12, GIDC\nVapi 396195")):
    ok(RT.clean_address(a) == b, f"A clean_address({a[:34]!r})")
ok(R._smart_caps("NARAYANPUR, BLOCK-TARAIYA, SARAN, BIHAR, 841401")
   == "Narayanpur, Block-Taraiya, Saran, Bihar, 841401", "A casing: hyphenated words per part, PIN kept")
ok(R._smart_caps("PLOT A-12, NH-48, GSTIN 24ABCDE1234F1Z5") == "Plot A-12, NH-48, GSTIN 24ABCDE1234F1Z5",
   "A casing: building ids, road numbers and GSTIN kept")
ok(R._smart_caps("Sector 5, Noida") == "Sector 5, Noida", "A casing: mixed case never changed")
ok(R._fire_addr("NARAYANPUR, BLOCK-TARAIYA, -, SARAN, BIHAR, 841401")
   == "Narayanpur, Block-Taraiya, Saran, Bihar, 841401", "A Fire place / risk location")
ok(RT.canonical_party("Sudha Devi\nNARAYANPUR, -, SARAN, BIHAR, 841401")
   == "Sudha Devi\nNARAYANPUR, SARAN, BIHAR, 841401", "A insured / insurer address lines (both departments)")
ok("Village Testpur, Kutch-West" in edt and ", -," not in edt and ",," not in edt,
   "A Engineering location of loss: no '-,' and readable casing")
ok(", -," not in ept and "Survey No. 12, Village Testpur" in edt, "A Engineering insured address cleaned")

# ═══ C Insured's Claim ═══════════════════════════════════════════════════════
print("\nC. Insured's Claim never enumerates the inventory")
for n in (2, 18, 30):
    rows = [{"item": "Grocery item %02d" % i, "quantity": "%d kg" % (i + 1), "category": "Damaged Stock"}
            for i in range(n)]
    # the scripted provider's semantic answer lists every damaged item (the live shape)
    FX.FIRE_NARRATIVE["fire_semantic"] = dict(_NARR["fire_semantic"], property_match={
        "insured_category": "Stock", "damaged_items": ", ".join(r["item"] for r in rows),
        "comes_under_definition": "yes", "excluded_items": ""})
    fc = FX.fire_case()
    H = FX.Harness(fc, "SYN_LIVEFIND_C%d" % n)
    H.prepare_narrative()
    hf = H.handed()
    rep = H.generate(dict(hf, **{AI.ROWS_KEY: AI.dumps(rows)}))
    claim = " ".join(next(s for s in rep["fire_ila"]["sections"] if s.get("key") == "insured_claim")["paras"])
    named = sum(1 for r in rows if r["item"] in claim)
    # 2026-10-14 (Fire ILA pass): ONE concise amount sentence -- no item names,
    # specifications, quantities or schedule appended, however few items there are
    # (it used to name up to _AFFECTED_NAMES_MAX items)
    ok(named == 0 and re.fullmatch(r"The insured has intimated an estimated loss of Rs\. [\d,]+ towards "
                                   r"the affected items mentioned above\.", claim),
       f"C {n} items: one amount sentence, nothing enumerated -- {claim[:120]}")
    ok("Rs." in claim and "estimated loss" in claim, f"C {n} items: the estimated amount is kept")
    table = next(r for s in rep["fire_ila"]["sections"] if s.get("key") == "claim_details"
                 for r in s.get("rows") or [] if r.get("label") == "AFFECTED ITEMS").get("items_table")
    ok(table and len([b for b in table["body"] if "cells" in b]) == n, f"C {n} items: every item in the table")

# ═══ P Provenance ════════════════════════════════════════════════════════════
print("\nP. Narrative support provenance")
ev = NG.Evidence([("JIR.pdf", 2, "Water entered on 01/10/2026; water level 2 ft. Noticed at 06:00 AM."),
                  ("Intimation.pdf", 1, "Claim for Rs. 9,00,000.")],
                 values=["Estimated loss 9,00,000", "Survey on 06-10-2026"],
                 quantities=[(30, "kg"), (125, "kg")])
for claim, doc in (("Water entered on 01-10-2026.", "JIR.pdf"),
                   ("The level was about 2 ft.", "JIR.pdf"),
                   ("The loss was first noticed at 06:00 AM.", "JIR.pdf"),
                   ("The survey was held on 06-10-2026.", "case record")):
    r = NG.assess(claim, ev, {"flood"}, "fire_circumstances")
    ok(r["support_type"] == "SUPPORTED" and r["source_document"] == doc and r["source_excerpt"],
       f"P '{claim[:34]}' -> {doc} with an excerpt")
r = NG.assess("A total of 155 kg was affected.", ev, {"flood"}, "fire_observations")
ok(r["support_type"] == "DERIVED" and r["derivation"]["basis"] and "30 kg" in r["derivation"]["source_facts"],
   "P DERIVED keeps its calculation basis and source facts")
ev2 = NG.Evidence([("JIR.pdf", 1, "Flood water entered the shop.")], values=[])
NG._PHYSICAL_RE.search("")                     # (module loaded)
r = NG.assess("Stock was elevated on pallets.", NG.Evidence([("JIR.pdf", 1, "stock elevated on pallets")]),
              {"flood"}, "fire_observations")
ok(r["support_type"] == "SUPPORTED" and r["source_document"] == "JIR.pdf", "P a physical term carries its passage")
fake = NG.Evidence([("JIR.pdf", 1, "Flood water entered the shop.")], values=["7 nos"])
fake.numbers |= {77.0}                          # a figure the evidence 'has' but nobody can locate
r = NG.assess("We counted 77 cartons.", fake, {"flood"}, "fire_observations")
ok(r["support_type"] == NG.INSUFFICIENT and r["source_document"] is None,
   "P a SUPPORTED claim with no locatable evidence is marked insufficient, never given a file")
txt, recs = NG.guard_text("Water entered on 01-10-2026. The level was about 2 ft. The shop is old.",
                          ev, {"flood"}, "fire_circumstances")
mat = [c for s in recs for c in s.get("claims") or [] if c["support_type"] in ("SUPPORTED", "ATTRIBUTED_TESTIMONY")]
ok(mat and all(c["source_document"] and c["source_excerpt"] for c in mat),
   "P REPORT CLAIM -> NON-EMPTY INTERNAL SUPPORT SOURCE (every material kept claim)")
ok(NG.SUPPORT_KEY not in dtx and "source_excerpt" not in dtx and "source_excerpt" not in ptx,
   "P provenance never printed")

# ═══ S Statement gate ════════════════════════════════════════════════════════
print("\nS. What a statement on record supports outside the quote")
# 2026-10-14 (statement contract fire-stmt-2, spec section 6): a COMPLETE statement on
# record -- verified, or a draft awaiting its translation review -- may be used
# ATTRIBUTED in other sections; its own pages are never claim evidence, an
# unattributed fact still needs a claim document. A statement known to be
# INCOMPLETE supports nothing: a sentence citing it is re-attributed to the claim
# document that records the fact, or removed. (Under the earlier contract every
# unverified statement was treated as the incomplete one is now.)
STMT, JIR = "Statement.pdf", "JIR.pdf"


def _repo(jir_text, stmt_text):
    return {"documents": {STMT: {"doc_type": "GENERAL"}, JIR: {"doc_type": "JIR"}},
            "_cache_bundle": "===== DOCUMENT: %s (TYPE: JIR) =====\n[p1]\n%s\n"
                             "===== DOCUMENT: %s (TYPE: GENERAL) =====\n[p1]\n%s\n" % (
                                 JIR, jir_text, STMT, stmt_text)}


def _fields(state, text):
    rec = {"source_document": STMT, "source_pages": "1", "translation_english": text,
           "fidelity": {"status": SF.VERIFIED if state == "verified" else SF.REQUIRES}}
    if state == "incomplete":
        rec.update(completeness=SF.INCOMPLETE, missing_pages=[2])
    elif state == "draft":
        # 2026-10-15: a draft supports attributed summaries only while its source
        # coverage is ESTABLISHED; an older record that never accounted for it
        # ("unaccounted") supports nothing, like an incomplete one
        rec.update(completeness=SF.COMPLETE)
    return {"fire_statement": json.dumps(rec), "fire_eyewitness": text}


SAME = "Flood water entered the godown on 01/10/2026 to a depth of 2 ft."
SENT = "According to the insured's statement recorded during the survey, flood water entered the godown on 01-10-2026 to a depth of 2 ft."
for name, state, jir, stmt, expect in (
        ("incomplete + JIR", "incomplete", SAME, SAME, "jir"),
        ("incomplete only", "incomplete", "Joint inspection held.", SAME, "removed"),
        ("unaccounted + JIR", "unaccounted", SAME, SAME, "jir"),
        ("unaccounted only", "unaccounted", "Joint inspection held.", SAME, "removed"),
        ("draft only", "draft", "Joint inspection held.", SAME, "kept"),
        ("draft + JIR", "draft", SAME, SAME, "kept"),
        ("verified only", "verified", "Joint inspection held.", SAME, "kept"),
        ("verified + JIR", "verified", SAME, SAME, "kept")):
    fl = _fields(state, stmt)
    ev = NG.evidence_for(_repo(jir, stmt), fl, prov={})
    out, recs = NG.guard_text(SENT, ev, {"flood"}, "fire_observations")
    if expect == "jir":
        ok(out.startswith("As recorded in the joint inspection report, flood water entered")
           and "statement" not in out.lower(), f"S {name}: re-attributed to the JIR -- {out[:70]}")
        ok(any(c["source_document"] == JIR for s in recs for c in s.get("claims") or []),
           f"S {name}: its support is the JIR, never the statement")
    elif expect == "removed":
        ok(out == "" and any(str(s.get("reason", "")).startswith(NG.UNVERIFIED) for s in recs),
           f"S {name}: the sentence goes ({NG.UNVERIFIED})")
    else:
        ok(out == SENT, f"S {name}: an attributed sentence citing the statement on record is kept")
    plain, _ = NG.guard_text("Flood water entered the godown to a depth of 2 ft on 01-10-2026.",
                             ev, {"flood"}, "fire_observations")
    ok(bool(plain) == (jir == SAME), f"S {name}: an UNattributed fact needs a claim document, "
                                     f"never the statement's own pages")
    ok(ev.statement_pending == (state in ("incomplete", "unaccounted")),
       f"S {name}: statement_pending = {state in ('incomplete', 'unaccounted')}")
BARE = "The insured stated that water reached the godown to a depth of 2 ft."
ev = NG.evidence_for(_repo(SAME, SAME), _fields("incomplete", SAME), prov={})
out, recs = NG.guard_text(BARE, ev, {"flood"}, "fire_observations")
ok(out.startswith("As recorded in the joint inspection report, water reached")
   and "insured stated" not in out.lower()
   and any(str(s.get("reason") or "").startswith(NG.REATTRIBUTED) for s in recs),
   "S bare fact of an incomplete statement is re-attributed to the JIR")
ev = NG.evidence_for(_repo("Joint inspection held.", SAME), _fields("incomplete", SAME), prov={})
out, recs = NG.guard_text(BARE, ev, {"flood"}, "fire_observations")
ok(out == "" and any(str(s.get("reason") or "").startswith(NG.UNVERIFIED) for s in recs),
   "S bare fact only an incomplete statement gives is removed")
for state in ("draft", "verified"):
    ev = NG.evidence_for(_repo("Joint inspection held.", SAME), _fields(state, SAME), prov={})
    out, _ = NG.guard_text(BARE, ev, {"flood"}, "fire_observations")
    ok(out == BARE, f"S bare {state} statement attribution remains admissible")
BASIS = ("Based on the water marks observed at the site, the statement recorded and the condition of "
         "the stock, the loss appears to be accidental.")
out, _ = NG.guard_text(BASIS, NG.evidence_for(_repo(SAME, SAME), _fields("incomplete", SAME), prov={}),
                       {"flood"}, "fire_pp_cause")
ok(out == "Based on the water marks observed at the site and the condition of the stock, the loss "
          "appears to be accidental.", "S incomplete: the statement is dropped from a stated basis")
for state in ("draft", "verified"):
    out, _ = NG.guard_text(BASIS, NG.evidence_for(_repo(SAME, SAME), _fields(state, SAME), prov={}),
                           {"flood"}, "fire_pp_cause")
    ok(out == BASIS, f"S {state}: the statement stays in the stated basis")
ev = NG.evidence_for(_repo("x", SAME), _fields("incomplete", SAME), prov={})
ok(not ev.testimony and all(d != STMT for d, _, _ in ev.passages),
   "S incomplete: no testimony, no statement passage")
ev = NG.evidence_for(_repo("x", SAME), _fields("draft", SAME), prov={})
ok(ev.testimony and all(d != STMT for d, _, _ in ev.passages),
   "S draft: attributable testimony, never a claim-evidence passage")
ev = NG.evidence_for(_repo("x", SAME), _fields("incomplete", SAME), prov={"fire_eyewitness": {"source": "manual"}})
ok(not ev.testimony and ev.statement_pending,
   "S the surveyor typing over an incomplete statement is no approval: it still supports nothing")

# ═══ O OCR specifications ════════════════════════════════════════════════════
print("\nO. OCR-garbled specifications")
for s, noisy in (("@ S RS x 60 pouch", True), ("Q 10 RS x 24", True), ("O SRS", True),
                 ("025 RS x 15", True), ("O 2 RS", True), ("@ 5 RS x 60 pouch", False),
                 ("500g pouch", False), ("Type S 400 kW", False), ("Phase A, 11 kV", False),
                 ("SCADA SRS module", False), ("Rs. 250 per pc", False)):
    ok(AI.spec_is_ocr_noise(s) == noisy, f"O {s!r} noise={noisy}")
rows = AI.rows_from_text("Damaged Stock\n• Red chilli powder (@ S RS x 60 pouch) — 28 p.k.t\n"
                         "• Dhaniya powder (@ 5 RS x 60 pouch) — 12 p.k.t\n• Atta — 125 kg")
ok(rows[0]["item"] == "Red chilli powder" and rows[0]["specification"] == ""
   and rows[0]["requires_confirmation"] and rows[0]["specification_unverified"] == "@ S RS x 60 pouch",
   "O garbage spec -> '' + requires_confirmation, the read kept internally, item name kept")
t = AI.table(rows)
cells = [b["cells"] for b in t["body"] if "cells" in b]
ok(t["headers"] == ["S. No.", "Affected Item", "Specification / Particulars", "Quantity / Extent"]
   and cells[0][2] == "—" and cells[1][2] == "@ 5 RS x 60 pouch" and cells[2][2] == "—",
   "O the full-width table keeps its columns; a missing spec prints '—'")
t2 = AI.table(AI.rows_from_text("• Rusk (Q 10 RS x 24) — 2 p.k.t\n• Namkeen (O SRS) — 1 Bag"))
ok(t2["headers"] == ["S. No.", "Affected Item", "Quantity / Extent"], "O every spec absent -> no Specification column")
t3 = AI.table(AI.rows_from_text("• Rusk (500g)\n• Namkeen (1 kg)"))
ok("Quantity / Extent" not in t3["headers"] and all(c != "1 No." for b in t3["body"] for c in b.get("cells", [])),
   "O quantity missing -> no Quantity column, nothing invented")
ok("@ S RS" not in json.dumps(AI.table(rows)), "O raw OCR garbage never reaches a printed cell")

print("\nlive findings: %d checks, %d failed" % (CHECKS, len(FAILS)))
sys.exit(1 if FAILS else 0)
