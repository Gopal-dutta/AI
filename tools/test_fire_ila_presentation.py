"""tools/test_fire_ila_presentation.py -- the Fire ILA PRESENTATION and evidence-role
rules, offline (zero network / provider calls).

  P1  Claim Details: the date rows, AFFECTED ITEMS, then LOSS CLAIMED and PROVISION
      AMOUNT only; LOSS CLAIMED is the case record's estimated loss (2026-10-22) --
      never a document's figure, the gross / assessed loss or the reserve; with no
      estimate in the case record, the supported formal claim (named for review),
      else the red slot (a scanned-only or unreconciled bill never prints); a
      surveyor's figure prints as typed; PROVISION AMOUNT is never computed
  P2  Insured's Claim: ONE amount sentence (estimate, else formal claim wording,
      else the pending status), nothing enumerated
  P3  Excess: no recorded-provisions inventory row; an undecided excess says so;
      the inventory is held internally (provenance: presentation_excluded)
  P4  Sum Insured: the policy's printed total, never a sum counting a total twice
  P5  structured affected items: one row per source entry (two of one name stay
      two), the source's group headings with the verification status, a missing
      quantity is blank (never 1), a status is never a specification, the recorded
      condition labelled as recorded, other documents' condition attributed,
      review issues visible
  P6  the claim bill's arithmetic (exact decimals, written vs recalculated, nothing
      replaced)
  P7  API values: kept in their fields and printed, never overwritten by a
      documentary reading (both kept, the conflict named); the original API
      payload file untouched by GET / generation / rendering; the survey date
      printed without an appended explanation; the intimation date is never an
      appointment mail's date
  P8  locations: a documentary incident site that differs from the case record's
      place of loss keeps both, the analysis is qualified; an address the case
      record copies is never 'the incident site matches'
  P9  STATUS: the ONE standard LOR sentence, its date from the record or the red slot
  P10 the Fire narrative rules (non-receipt, accidental conclusion, damage detail,
      'the same day', inspection site) -- and the same text untouched outside the
      Fire ILA
  P11 the real path: Builder == report model == DOCX == PDF for the claim rows and
      the items table; DOCX table values are not justified, item rows never split
"""
from __future__ import annotations

if __name__ == '__main__':
    if __package__:
        from ._test_workspace import contain_legacy_test
    else:
        from _test_workspace import contain_legacy_test
    contain_legacy_test(__file__, __name__)


import copy
import hashlib
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for _p in (str(ROOT), str(ROOT / "tools"), str(ROOT / "frontend")):
    if _p not in sys.path:
        sys.path.insert(0, _p)
sys.stdout.reconfigure(encoding="utf-8")

from tools import _report_quality_fixture as FX  # noqa: E402

TMP = FX.tmpdir("fire_ila_presentation_")
FX.offline(TMP)

from backend.api import report as R  # noqa: E402
from backend.rag import repo_fill as RF  # noqa: E402
from backend.rag import affected_items as AI  # noqa: E402
from backend.rag import narrative_guard as NG  # noqa: E402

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
    except Exception as e:                          # a crash is a failure, never a pass
        import traceback
        traceback.print_exc()
        ok(False, "%s crashed: %s: %s" % (title, type(e).__name__, e))


flat = FX.flat


def model(prov_over=None, drop=(), **over):
    f = copy.deepcopy(FX.FIRE_FIELDS)
    for k in drop:
        f.pop(k, None)
    f.update(over)
    p = copy.deepcopy(FX.FIRE_PROV)
    p.update(prov_over or {})
    return R.compose_fire_ila({"raw_fields": R._apply_fmt(f), "field_provenance": p})


def sec(m, key):
    return next((s for s in m["sections"] if s and s.get("key") == key), None)


def rows(m, key="claim_details"):
    return [(r["label"], r["value"]) for r in sec(m, key)["rows"]]


def claim(m):
    return dict(rows(m))


def paras(m, key):
    return " ".join(sec(m, key).get("paras") or [])


def prov_entries(m, field):
    return [e for e in m.get("provenance") or [] if e.get("field") == field]


def index(repo):
    """The repo's per-field index exactly as doc_repo.build_repo writes it (every
    document's extracted fields, source-tagged, with the document's source roles)."""
    from backend.rag.source_roles import classify_source_roles
    texts = {}
    for d, _p, t in NG.passages_from_bundle(repo.get("_cache_bundle") or ""):
        texts[d] = texts.get(d, "") + "\n" + t
    by_field = {}
    for fn, doc in repo["documents"].items():
        doc.setdefault("source_roles", classify_source_roles(texts.get(fn, "")))
        for k, v in (doc.get("fields") or {}).items():
            by_field.setdefault(k, []).append({"value": v, "source": fn,
                                               "pages": (doc.get("field_pages") or {}).get(k, ""),
                                               "source_roles": doc["source_roles"],
                                               "fact_status": "RECORDED_IN_DOCUMENT",
                                               "doc_type": doc.get("doc_type")})
    repo["by_field"] = by_field
    repo["doc_types"] = {fn: d.get("doc_type") for fn, d in repo["documents"].items()}
    return repo


# ═══ P1 Claim Details ═════════════════════════════════════════════════════════
def p1():
    m = model()
    labels = [lbl for lbl, _ in rows(m)]
    ok(labels == ["DATE OF LOSS", "DATE OF INTIMATION TO US", "DATE OF SURVEY", "PLACE OF LOSS",
                  "CAUSE OF LOSS", "AFFECTED ITEMS", "LOSS CLAIMED", "PROVISION AMOUNT"],
       "P1 the Claim Details rows, ending LOSS CLAIMED then PROVISION AMOUNT: %s" % labels)
    for bad in ("ESTIMATED LOSS (AS INTIMATED)", "INITIAL ESTIMATE (DOCUMENTARY)", "REPAIRER'S ESTIMATE",
                "REPAIRER’S ESTIMATE", "EXCESS PROVISIONS RECORDED IN THE POLICY"):
        ok(bad not in json.dumps([r for s in m["sections"] if s and s.get("kind") == "table"
                                  for r in s["rows"]], ensure_ascii=False),
           "P1 no %s row" % bad)
    c = claim(m)
    # 2026-10-22: LOSS CLAIMED is the case record's estimated loss (API estimatedLoss ->
    # md_intimated_loss), exactly as the case record states it
    ok(c["LOSS CLAIMED"] == "Rs. 10,40,00,000",
       "P1 LOSS CLAIMED is the case record's estimated loss: %r" % c["LOSS CLAIMED"])
    ok(c["PROVISION AMOUNT"] == R.FIRE_USER_FILL, "P1 PROVISION AMOUNT stays the surveyor's")
    # gross / assessed loss, the reserve, a documentary estimate or a quotation never stands in
    m2 = model(gross_loss="6,21,550", final_assessed_loss="4,30,221", preliminary_reserve="5,00,000",
               initial_estimate="9,74,135", repair_estimate="2,10,000")
    c2 = claim(m2)
    ok(c2["LOSS CLAIMED"] == "Rs. 10,40,00,000"
       and not any(x in c2["LOSS CLAIMED"] for x in ("6,21,550", "4,30,221", "5,00,000", "9,74,135", "2,10,000")),
       "P1 neither the gross / assessed loss, the reserve, a documentary estimate nor a quotation stands in")
    ok(c2["PROVISION AMOUNT"] == R.FIRE_USER_FILL, "P1 the provision is never calculated from them")
    ok(any(e.get("deterministic_or_llm") == "presentation_excluded" for e in m2["provenance"]
           if "estimate" in str(e.get("field")).lower()),
       "P1 the documentary estimate rows stay in the provenance as presentation_excluded")
    m3 = model(documents_requested=json.dumps(["Claim bill with item-wise amounts", "Fire brigade report"]))
    ok(claim(m3)["LOSS CLAIMED"] == "Rs. 10,40,00,000", "P1 a claim bill requested: the estimate still stands")
    m4 = model({"claim_bill_amount": {"source": "repo:qz-claim-bill.pdf"}}, claim_bill_amount="7,29,585")
    ok(claim(m4)["LOSS CLAIMED"] == "Rs. 10,40,00,000"
       and any(e["field"].startswith("Formal claim (retained") and "7,29,585" in str(e["value"])
               for e in m4["provenance"]),
       "P1 a document's formal claim never replaces the case record's estimate; it is retained")
    # the case record holds no estimated loss: the supported formal claim stands (named for
    # review), else the red slot -- never a scanned-only or unreconciled figure
    noest = dict(drop=("md_intimated_loss",))
    m4b = model({"claim_bill_amount": {"source": "repo:qz-claim-bill.pdf"}}, claim_bill_amount="7,29,585", **noest)
    ok(claim(m4b)["LOSS CLAIMED"] == "Rs. 7,29,585"
       and "LOSS_CLAIMED_REVIEW" in m4b["values"].get("_narrative_consistency", ""),
       "P1 no estimate in the case record: the formal claim figure, named for review")
    disc = json.dumps({"status": "ARITHMETIC_DISCREPANCY", "document": "qz-claim-bill.pdf"})
    m5 = model({"claim_bill_amount": {"source": "repo:qz-claim-bill.pdf"}}, claim_bill_amount="7,29,585",
               _claim_bill_check=disc, **noest)
    ok(claim(m5)["LOSS CLAIMED"] == R.FIRE_USER_FILL,
       "P1 no estimate and a bill whose arithmetic does not reconcile: the red slot, no figure")
    m6 = model({"claim_bill_amount": {"source": "manual"}}, claim_bill_amount="7,30,000", _claim_bill_check=disc,
               **noest)
    ok(claim(m6)["LOSS CLAIMED"] == "Rs. 7,30,000", "P1 the surveyor's own figure prints as typed")
    m7 = model({"claim_bill_amount": {"source": "repo:qz-claim-bill.pdf"}},
               claim_bill_amount="Requires confirmation", **noest)
    ok(claim(m7)["LOSS CLAIMED"] == R.FIRE_USER_FILL, "P1 no estimate, a scanned-only claim figure: the red slot")
    ok(claim(model(**noest))["LOSS CLAIMED"] == R.FIRE_USER_FILL, "P1 neither on record: the red slot")
    ok(claim(model(provision_amount="1,00,000", fire_provision_amount="1,00,000"))["PROVISION AMOUNT"]
       == "Rs. 1,00,000", "P1 a provision the surveyor entered prints")


# ═══ P2 Insured's Claim ═══════════════════════════════════════════════════════
SENT = re.compile(r"^The insured has intimated an estimated loss of Rs\. [\d,]+ towards the affected items "
                  r"mentioned above\.$")


def p2():
    m = model()
    t = paras(m, "insured_claim")
    ok(SENT.match(t) and "10,40,00,000" in t, "P2 one sentence, the estimate as intimated: %r" % t)
    many = "\n".join("• Item %02d — %d Nos. (burnt)" % (i, i) for i in range(1, 31))
    t30 = paras(model(affected_items_specification=many), "insured_claim")
    ok(SENT.match(t30) and "Item 0" not in t30, "P2 thirty affected items: nothing enumerated")
    t_bill = paras(model({"claim_bill_amount": {"source": "repo:qz-claim-bill.pdf"}}, drop=("md_intimated_loss",),
                         claim_bill_amount="7,29,585"), "insured_claim")
    ok(t_bill == "The insured has lodged a formal claim of Rs. 7,29,585 towards the affected items mentioned "
                 "above.", "P2 no estimate, a formal claim: labelled as the claim: %r" % t_bill)
    t_none = paras(model(drop=("md_intimated_loss",)), "insured_claim")
    ok("not yet been established" in t_none and "Rs." not in t_none,
       "P2 neither: the pending status, no invented amount")
    ok(SENT.match(paras(model(_api_estimate_note="x", fire_claimed_contents=json.dumps(
        [{"description": "Batteries 6 x 25,500", "amount": "1,53,000"}])), "insured_claim")),
       "P2 claimed contents are never appended (held for assessment)")


# ═══ P3 Excess ════════════════════════════════════════════════════════════════
def p3():
    inv = "• Material Damage: 5% of claim amount subject to minimum Rs. 10,000\n• Earthquake: 5% of Sum Insured"
    m = model({"policy_excess_inventory": {"source": "repo:policy"}}, fire_excess_rows="[]",
              policy_excess_inventory=inv)
    pol = dict(rows(m, "policy_particulars"))
    ok("EXCESS PROVISIONS RECORDED IN THE POLICY" not in pol, "P3 no recorded-provisions inventory row")
    ok(pol.get("EXCESS") == R.FIRE_EXCESS_UNDECIDED, "P3 an undecided excess says so: %r" % pol.get("EXCESS"))
    ok(any(e.get("deterministic_or_llm") == "presentation_excluded" and "Earthquake" in str(e.get("value"))
           for e in m["provenance"]), "P3 every recorded provision held internally (presentation_excluded)")
    mc = model(_fact_conflicts="FACT_CONFLICT: cause of loss (peril) - the case record (API) states 'FLOOD' "
                               "while the claim documents record 'fire' - the peril requires confirmation")
    ex = dict(rows(mc, "policy_particulars")).get("EXCESS") or ""
    ok(ex.endswith(R.FIRE_EXCESS_CONDITIONAL), "P3 under a peril conflict the applicable excess is conditional")


# ═══ P4 Sum Insured ═══════════════════════════════════════════════════════════
def p4():
    m = model()
    pol = dict(rows(m, "policy_particulars"))
    ok(pol.get("TOTAL SUM INSURED") == "Rs. 13,60,00,000", "P4 the policy's own printed total")
    si = json.loads(FX.FIRE_FIELDS["fire_si_rows"])
    si.append(dict(si[0], description="TOTAL SUM INSURED", amount="13,60,00,000", sl_no="8"))
    m2 = model(fire_si_rows=json.dumps(si))
    txt = json.dumps(m2["sections"], ensure_ascii=False)
    ok("27,20,00,000" not in txt and dict(rows(m2, "policy_particulars")).get("TOTAL SUM INSURED")
       == "Rs. 13,60,00,000", "P4 a printed total row is never added to its components (no 27.2 Cr)")
    # 2026-10-23: PROVISION AMOUNT is the ONE standard reserve sentence -- the Sum Insured
    # is stated in POLICY PARTICULARS (above), never repeated there
    ok(paras(m, "provision") == R.FIRE_PROVISION_TEXT.format(amount="Rs. " + R._FIRE_SLOT)
       and "13,60,00,000" not in paras(m, "provision"),
       "P4 the provision paragraph never repeats the Sum Insured: %r" % paras(m, "provision"))


# ═══ P5 structured affected items ═════════════════════════════════════════════
LIST_DOC = "qz-stock-statement.pdf"


def _item_repo():
    rows_ = [
        {"category": "Godown stock", "item": "E. Rikshaw", "specification": "Model QZ-1",
         "quantity": "1", "unit": "PC", "condition": "Burnt (not physically verified)"},
        {"category": "Godown stock", "item": "E. Rikshaw", "specification": "Model QZ-2",
         "quantity": "1", "unit": "PC", "condition": "Burnt (not physically verified)"},
        {"category": "Godown stock", "item": "Battery 12V", "specification": "",
         "quantity": "", "unit": "", "condition": "Burnt (not physically verified)"},
        {"category": "Electrical fittings", "item": "Wire clip", "specification": "25A.",
         "quantity": "30", "unit": "pcs", "condition": "damaged"},
    ]
    return index({"documents": {LIST_DOC: {"doc_type": "CLAIM_FORM", "fields": {"item_quantities": rows_},
                                     "field_pages": {"item_quantities": "1"}},
                          "qz-jir.pdf": {"doc_type": "JIR", "fields": {"item_quantities": [
                              {"item": "Battery 12V", "condition": "casing melted and burnt at the terminals"}]}}},
            "_cache_bundle": ""})


def p5():
    repo = _item_repo()
    picked = RF.pick_loss_item_list(repo)
    ok(picked and picked[1] == LIST_DOC, "P5 the claim list is the loss list")
    fields = {RF.AFFECTED_ITEMS_STRUCTURED_KEY: LIST_DOC}
    src = RF._fire_source_item_rows(repo, fields, {})
    ok([r["item"] for r in src] == ["E. Rikshaw", "E. Rikshaw", "Battery 12V", "Wire clip"],
       "P5 one row per source entry, two of one name stay two: %s" % [r["item"] for r in src])
    ok(len({r["row_id"] for r in src}) == 4, "P5 each row keeps its own identity")
    ok(src[0]["verification_status"] == "NOT_PHYSICALLY_VERIFIED" and "verified" not in src[0]["condition"],
       "P5 the verification status is read from the record, never left in the condition")
    # 2026-10-22: another document's DISTINCT condition of the same item joins the cell
    # plainly; which document records it stays on the row (condition_sources), never printed
    ok(src[2]["condition"].lower().startswith("burnt")
       and "casing melted and burnt at the terminals" in src[2]["condition"].lower()
       and "as recorded in" not in src[2]["condition"]
       and any(s["document"] == "the joint inspection report" for s in src[2]["condition_sources"]),
       "P5 another document's condition of the same item, its source kept internally: %r" % src[2]["condition"])
    m = model(**{RF.FIRE_ITEM_SOURCE_KEY: json.dumps(src, ensure_ascii=False)})
    t = next(r for r in sec(m, "claim_details")["rows"] if r["label"] == "AFFECTED ITEMS").get("items_table")
    ok(t is not None, "P5 the affected items print as a table")
    groups = [b["group"] for b in t["body"] if "group" in b]
    ok(groups == ["Godown stock — not physically verified", "Electrical fittings"],
       "P5 the source's group headings, with the status the rows carry: %s" % groups)
    cells = [b["cells"] for b in t["body"] if "cells" in b]
    ok([c[1] for c in cells] == ["E. Rikshaw", "E. Rikshaw", "Battery 12V", "Wire clip"],
       "P5 'E. Rikshaw' is an item, never an ordered-list marker")
    hdr = t["headers"]
    qi = hdr.index("Quantity / Extent")
    ok(cells[2][qi] in ("—", "") and cells[0][qi] == "1 Pcs" and cells[3][qi] == "30 Pcs",
       "P5 quantities as recorded (unit named once), a missing one never '1': %s" % [c[qi] for c in cells])
    si_ = hdr.index("Specification / Particulars")
    ok(cells[3][si_] == "25A." and all("verified" not in c[si_] for c in cells),
       "P5 a specification is never a status, '25A.' kept as recorded")
    ok(AI.RECORDED_CONDITION_HEADER in hdr, "P5 the condition column says 'as recorded'")
    issues = AI.validate_rows([{"item": "Godown stock", "quantity": "Godown stock — not physically verified"},
                               {"item": "£ Rikshaw", "quantity": "1"},
                               {"item": "Clip", "specification": "not verified", "quantity": "2"}])
    ok([i["code"] for i in issues] == ["QUANTITY_CELL_INVALID", "ITEM_READING_UNCERTAIN", "STATUS_IN_SPECIFICATION"],
       "P5 review issues are named, nothing dropped: %s" % [i["code"] for i in issues])
    # a manual value of the list stops the structured path; a layout-only autosave does not
    prov = {"affected_items_specification": {"source": "manual", "original_value": "• A — 1 No."}}
    ok(RF._fire_source_item_rows(repo, dict(fields, affected_items_specification="• A — 1 No."), prov) == src,
       "P5 a layout-only autosave of the list is not the surveyor's reading")
    prov2 = {"affected_items_specification": {"source": "manual", "original_value": "• A — 1 No."}}
    ok(RF._fire_source_item_rows(repo, dict(fields, affected_items_specification="• B — 2 Nos."), prov2) == [],
       "P5 a real edit of the list is the surveyor's (the structured rows step aside)")


# ═══ P6 claim bill arithmetic ═════════════════════════════════════════════════
def p6():
    bill = "qz-claim-bill.pdf"
    lines = [{"description": "Battery 6 x 25500", "amount": "15300"},
             {"description": "Charger 2 x 1250.25", "amount": "2500.50"},
             {"description": "Wiring", "amount": "1000"}]
    bundle = ("===== DOCUMENT: %s (TYPE: CLAIM_FORM) =====\n[p1]\nBattery 6 x 25500 15300\n"
              "Charger 2 x 1250.25 2500.50\nWiring 1000\nTotal 171500.50\n" % bill)
    repo = index({"documents": {bill: {"doc_type": "CLAIM_FORM", "fields": {"claimed_contents": lines,
                                                                            "claim_bill_amount": "171500.50"}}},
                  "_cache_bundle": bundle})
    chk = RF.claim_bill_check(repo, {})
    ok(chk.get("status") == "ARITHMETIC_DISCREPANCY", "P6 a line whose qty x rate disagrees -> discrepancy")
    l1 = chk["lines"][0]
    ok(l1["recalculated"] == "153000" and l1["written_amount"] == "15300" and l1["line_consistent"] is False,
       "P6 the written line kept beside its recalculation (153000 vs 15300)")
    l2 = chk["lines"][1]
    ok(l2["recalculated"] == "2500.50" and l2["line_consistent"] is True, "P6 exact decimals (2 x 1250.25)")
    g = chk["groups"][0]
    ok(g["recalculated_sum"] == "18800.50" and g["written_totals"] == ["171500.50"]
       and g["differences"] == ["152700.00"], "P6 written total vs recalculated sum, the difference named")
    note = RF._claim_bill_note(chk)
    ok(note.startswith("CLAIM_BILL_ARITHMETIC:") and ";" not in note, "P6 one tagged surveyor line")
    ok(chk["verified"] is False and chk["stated_claim_amount"] == "171500.50",
       "P6 arithmetic is never verification; the stated figure kept as written")
    good = [{"description": "Battery 6 x 25500", "amount": "153000"}, {"description": "Wiring", "amount": "1000"}]
    repo2 = index({"documents": {bill: {"doc_type": "CLAIM_FORM", "fields": {"claimed_contents": good,
                                                                             "claim_bill_amount": "154000"}}},
                   "_cache_bundle": ("===== DOCUMENT: %s (TYPE: CLAIM_FORM) =====\n[p1]\nBattery 6 x 25500 "
                                     "153000\nWiring 1000\nTotal 154000\n" % bill)})
    ok(RF.claim_bill_check(repo2, {}).get("status") == "ARITHMETIC_CONSISTENT", "P6 a bill that adds up")


# ═══ P7 / P8 API values, chronology and locations ═════════════════════════════
MAIL_DOC = "qz-deputation-mail.pdf"
INC_DOC = "qz-claim-intimation.pdf"


def _evidence_repo():
    bundle = (
        "===== DOCUMENT: %s (TYPE: INTIMATION) =====\n[p1]\nFrom: claims@insurer.example\n"
        "Sent: Monday, October 5, 2026 11:32 AM\nTo: surveyor@example\nSubject: Survey\n"
        "We hereby appoint you to carry out the survey of the fire loss.\n"
        "===== DOCUMENT: %s (TYPE: CLAIM_FORM) =====\n[p1]\nFire broke out in the godown located at "
        "Qzzpur Industrial Area.\n" % (MAIL_DOC, INC_DOC))
    return index({"documents": {MAIL_DOC: {"doc_type": "INTIMATION", "fields": {}},
                          INC_DOC: {"doc_type": "CLAIM_FORM", "fields": {
                              "location_of_loss": "godown located at Qzzpur Industrial Area",
                              "cause_of_loss_short": "Fire due to short circuit"}}},
            "_cache_bundle": bundle})


def p7_p8():
    api = {"cause_of_loss_brief": "FLOOD", "location_of_loss": "Shop 4, Qzz Market, Qzznagar",
           "date_of_intimation": "04 Oct 2026", "date_of_appointment": "04 Oct 2026"}
    fields = dict(api)
    prov = {k: {"source": "website_api"} for k in api}
    RF.fire_read_evidence(_evidence_repo(), fields, prov)
    ok(all(fields[k] == v for k, v in api.items()), "P7 the API values stay in their fields")
    fc = str(fields.get("_fact_conflicts") or "")
    ok("FACT_CONFLICT: cause of loss (peril)" in fc and "'FLOOD'" in fc and "Fire due to short circuit" in fc,
       "P7 the peril the documents record is kept beside the API's, named to the surveyor")
    ok("FACT_CONFLICT: place of loss (incident site)" in fc and "Qzzpur Industrial Area" in fc,
       "P8 the documentary incident site is kept beside the API's place of loss")
    appt = json.loads(fields.get(RF.APPOINTMENT_KEY) or "[]")
    ok(appt and appt[0]["date"] == "05-10-2026" and appt[0]["document"] == MAIL_DOC,
       "P7 the appointment date is the appointing mail's own date")
    ok("APPOINTMENT_DATE_DIFFERS:" in fc and "intimation date as 04-10-2026" in fc,
       "P7 the intimation date and the appointment mail's date stay two events")
    snapshot = json.dumps(fields, sort_keys=True)
    RF.fire_read_evidence(_evidence_repo(), fields, prov)
    ok(json.dumps(fields, sort_keys=True) == snapshot, "P7 the read-time evidence is idempotent")
    # the composer: the API values print in their rows, the analysis is qualified
    raw = dict(copy.deepcopy(FX.FIRE_FIELDS), **fields)
    raw.pop("fire_loss_location", None)
    raw["date_of_survey"] = "06 Oct 2026"               # after the appointment mail
    p = dict(copy.deepcopy(FX.FIRE_PROV), **prov)
    p.pop("fire_loss_location", None)
    m = R.compose_fire_ila({"raw_fields": R._apply_fmt(raw), "field_provenance": p})
    c = claim(m)
    ok(c["CAUSE OF LOSS"].lower() == "flood" and "Qzz Market" in c["PLACE OF LOSS"],
       "P7 the Claim Details print the case record's cause and place")
    ok(c["DATE OF SURVEY"] == "06-10-2026" and "As per Instruction" not in json.dumps(m),
       "P7 the survey date prints as recorded, nothing appended")
    pre = paras(m, "preamble")
    ok("vide email dated 05-10-2026" in pre and "04-10-2026" not in pre,
       "P7 the preamble cites the appointment mail's own date, never the intimation date: %r" % pre[:160])
    m0 = R.compose_fire_ila({"raw_fields": R._apply_fmt(dict(raw, **{RF.APPOINTMENT_KEY: "[]"})),
                             "field_provenance": p})
    pre0 = paras(m0, "preamble")
    ok("vide email" not in pre0 and "04-10-2026" not in pre0,
       "P7 with no appointment mail, the case record's intimation date is not stated as an instruction date")
    pur = {x["title"]: " ".join(x["paras"]) for x in sec(m, "purview")["subsections"]}
    ok("Qzzpur Industrial Area" in pur["PLACE (RISK LOCATION)"] and "requires confirmation" in pur["PLACE (RISK LOCATION)"]
       and "which matches" not in pur["PLACE (RISK LOCATION)"],
       "P8 the place purview states both readings, the match is not concluded")
    _si = dict((r["label"], r) for r in sec(m, "policy_particulars")["rows"])["SUM INSURED"]
    ok("requires confirmation of the peril and the place of loss" in _si["table"]["header"][0]
       and _si["table"]["rows"] and "Sum Insured" not in paras(m, "provision"),
       "P7 / P8 the applicable Sum Insured is stated (its table), its applicability to this loss left open: %r"
       % _si["table"]["header"])
    # an address the case record copies into both fields is not an incident-site match
    same = model(drop=("fire_loss_location",), location_of_loss=FX.FIRE_FIELDS["fire_risk_location"])
    pp = {x["title"]: " ".join(x["paras"]) for x in sec(same, "purview")["subsections"]}["PLACE (RISK LOCATION)"]
    ok("intimated at the same address" in pp and "not separately recorded" in pp and "which matches" not in pp,
       "P8 a copied API address never 'matches the incident site'")


# ═══ P9 STATUS ════════════════════════════════════════════════════════════════
def p9():
    # 2026-10-22: STATUS is the ONE standard sentence; its only variable is the LOR date
    ok(paras(model(), "status") == R.FIRE_LOR_STATUS.format(date=R._FIRE_SLOT),
       "P9 no LOR date on record: the standard sentence with the red date slot")
    ok(paras(model(lor_date="07 Oct 2026"), "status") == R.FIRE_LOR_STATUS.format(date="07-10-2026"),
       "P9 an LOR date on record: the standard sentence with that date, nothing else")
    ok("not furnished" not in paras(model(), "status").lower(), "P9 nothing 'not furnished' without a request")


# ═══ P10 the Fire narrative rules ═════════════════════════════════════════════
def p10():
    docs = [("qz-jir.pdf", 1, "Joint inspection held on 06-10-2026 at the godown. Stock burnt. "
                              "Documents requested: stock register."),
            ("qz-mail.pdf", 1, "Loss intimated on 04-10-2026.")]
    cases = (
        ("The purchase invoices have not been furnished by the insured.", "fire_observations"),
        ("The fire appears to be accidental in nature.", "fire_pp_cause"),
        ("The batteries were charred and melted.", "fire_nature_extent"),
        ("The survey was assigned on the same day.", "fire_circumstances"),
    )
    ev_f = NG.Evidence(docs, fire_ila=True, requested=["stock register"])
    ev_o = NG.Evidence(docs, fire_ila=False, requested=["stock register"])
    for s, key in cases:
        out_f, _ = NG.guard_text(s, ev_f, {"fire"}, key)
        ok(out_f.strip() == "", "P10 Fire ILA removes: %r" % s)
    ok(NG.guard_text("The stock register has not been furnished by the insured.", ev_f, {"fire"},
                     "fire_observations")[0].strip() != "",
       "P10 a requested document recorded as not received may be stated")
    ev_site = NG.Evidence(docs + [("qz-jir.pdf", 2, "During the joint inspection the burnt stock was "
                                                  "seen.")], fire_ila=True, incident_premises={"godown"})
    out_s, _ = NG.guard_text("During the joint inspection at the godown premises, the burnt stock was seen.",
                             ev_site, {"fire"}, "fire_observations")
    ok("godown" not in out_s and "joint inspection" in out_s,
       "P10 our inspection is never placed at an incident site the documents give elsewhere: %r" % out_s)
    out_o, _ = NG.guard_text("The fire appears to be accidental in nature.", ev_o, {"fire"}, "fire_pp_cause")
    ok(out_o.strip() == "The fire appears to be accidental in nature.",
       "P10 outside the Fire ILA the Fire-only rules do not run")


# ═══ P11 the real path: Builder == model == DOCX == PDF ═══════════════════════
def p11():
    import docx as _docx
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    case = FX.fire_case()
    case["repo"]["documents"].update(_item_repo()["documents"])
    index(case["repo"])
    case["fields"][RF.AFFECTED_ITEMS_STRUCTURED_KEY] = LIST_DOC
    sid = "zqx_fire_presentation"
    up = Path(TMP) / "uploads" / sid
    up.mkdir(parents=True, exist_ok=True)
    api = up / "_api_fields.json"
    api.write_text(json.dumps({"causeLoss": "FLOOD", "estimatedLoss": "1300000", "grossLoss": "621550",
                               "finalAssessedLoss": "430221", "caseStatus": "FINAL"}), encoding="utf-8")
    before = hashlib.sha256(api.read_bytes()).hexdigest()
    H = FX.Harness(case, sid)
    H.prepare_narrative()
    n0 = len(case["router"].calls)
    handed = H.handed()
    rep = H.generate(dict(handed))
    d, p = H.render(rep)
    d2, p2 = H.render(rep)
    ok(len(case["router"].calls) == n0, "P11 GET, generation and two downloads: zero provider calls")
    ok(hashlib.sha256(api.read_bytes()).hexdigest() == before, "P7 the original API payload file is untouched")
    m = rep["fire_ila"]
    c = claim(m)
    dt, pt = flat(FX.docx_text(d)), flat(FX.pdf_text(p))
    for name, t in (("DOCX", dt), ("PDF", pt)):
        ok("LOSS CLAIMED" in t and "PROVISION AMOUNT" in t and t.find("LOSS CLAIMED") < t.find("PROVISION AMOUNT")
           and "ESTIMATED LOSS (AS INTIMATED)" not in t and "INITIAL ESTIMATE" not in t,
           "P11 %s: LOSS CLAIMED then PROVISION AMOUNT, no estimate rows" % name)
        ok(flat(c["LOSS CLAIMED"]) in t, "P11 %s: LOSS CLAIMED as the model holds it" % name)
        ok(t.count("E. Rikshaw") >= 2 and "Godown stock — not physically verified" in t,
           "P11 %s: both entries of one name and the group heading print" % name)
        ok(flat(paras(m, "insured_claim")) in t, "P11 %s: the Insured's Claim sentence prints" % name)
    ok(json.loads(handed.get(AI.ROWS_KEY) or "[]") and [r["item"] for r in json.loads(handed[AI.ROWS_KEY])]
       == ["E. Rikshaw", "E. Rikshaw", "Battery 12V", "Wire clip"], "P11 the Builder holds the same rows")
    doc = _docx.Document(d)
    claim_tbl = next((t for t in doc.tables if any(c.text.strip() == "LOSS CLAIMED" for row in t.rows
                                                  for c in row.cells)), None)
    ok(claim_tbl is not None, "P11 DOCX: the Claim Details table")
    if claim_tbl is not None:
        just = [p_.text[:30] for row in claim_tbl.rows for c in row.cells[1:] for p_ in c.paragraphs
                if p_.text.strip() and p_.alignment == WD_ALIGN_PARAGRAPH.JUSTIFY]
        ok(not just, "P11 DOCX: table values are left aligned, never justified: %s" % just[:4])
    items = next((t for t in doc.tables if any("E. Rikshaw" in c.text for row in t.rows for c in row.cells)
                  and len(t.columns) >= 3), None)
    ok(items is not None, "P11 DOCX: the affected items table")
    if items is not None:
        from docx.oxml.ns import qn

        def _pr(r, tag):
            pr = r._tr.find(qn("w:trPr"))
            return pr is not None and pr.find(qn(tag)) is not None
        groups = [r for r in items.rows if len({id(c._tc) for c in r.cells}) == 1
                  and "verified" in r.cells[0].text or r.cells[0].text.strip() == "Electrical fittings"]
        ok(groups and all(_pr(r, "w:cantSplit") and all(p_.paragraph_format.keep_with_next
                                                         for p_ in r.cells[0].paragraphs) for r in groups),
           "P11 DOCX: a group heading never ends a page apart from its first item (%d headings)" % len(groups))
        ok(any(_pr(r, "w:tblHeader") for r in items.rows[:2]),
           "P11 DOCX: the column headings repeat on a continued page")


section("P1. Claim Details", p1)
section("P2. Insured's Claim", p2)
section("P3. Excess", p3)
section("P4. Sum Insured", p4)
section("P5. Structured affected items", p5)
section("P6. Claim bill arithmetic", p6)
section("P7 / P8. API values, chronology and locations", p7_p8)
section("P9. STATUS", p9)
section("P10. The Fire narrative rules", p10)
section("P11. The real path", p11)
ok(FX.NET["calls"] == 0, "zero network / provider calls")
print("\nfire ila presentation: %d checks, %d failed" % (CHECKS, len(FAILS)))
sys.exit(1 if FAILS else 0)
