"""Bajaj General Fire FSR -- the surveyor's review of 2026-11-03, offline, synthetic, zero network.

Every finding of the review (audit/bajaj_fsr_corrections_20261103/PLAN.md), on documents of the SHAPE
the real cases carried (Sarvam HTML table markup, a cheque leaf, a bank mandate form whose account sits
one digit per cell, a bank's sanction / renewal letter the classifier typed POLICY, a policy financier
entry broken over a line, a survey report printing its date on one page and its water mark on another)
with fictional values only.

  A  the pure rules: bank / loan / financier readings, the account's details across documents, the CC
     limit, the hypothecation clause, the generic occupancy, the documented peril, the policy period,
     the applicable excess, the stock gate, the standard wording and its slots, the voucher, the saved
     autosaves of an earlier composition, the water reading's grounding and the Circumstances opening.
  B  the REAL path (upload -> ingestion -> prefetch -> GET -> the FSR narrative -> generation -> DOCX + PDF)
     over those shapes: every corrected row printed in both files.

Run: venv\\Scripts\\python.exe tools\\test_bajaj_fsr_corrections.py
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
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for _p in (str(ROOT), str(ROOT / "tools")):
    if _p not in sys.path:
        sys.path.insert(0, _p)
sys.stdout.reconfigure(encoding="utf-8")

CHECKS, FAILS = [0], []


def check(msg, cond, detail=""):
    CHECKS[0] += 1
    print(("PASS " if cond else "FAIL ") + msg + ("" if cond or not detail else "  -- " + str(detail)[:500]))
    if not cond:
        FAILS.append(msg)


import _bajaj_fsr_fixture as BF                        # noqa: E402  (offline environment first)
from backend.rag import fire_fsr as F                  # noqa: E402
from backend.rag import fire_sections as FS            # noqa: E402
from backend.rag import repo_narrative as RN           # noqa: E402
R = BF.R
U = F.USER_FILL
ACCT = "000120004567891"

# ── documents of the real SHAPES (fictional values) ─────────────────────────
CHEQUE_HTML = ("*011223 : 3344556677889900*\n\n<table>\n<tbody>\n<tr>\n<td colspan=\"2\">CA 990011Q</td>\n</tr>\n"
               "<tr>\n<td>PAY</td>\n<td></td>\n</tr>\n<tr>\n<td>RUPEES</td>\n<td></td>\n</tr>\n"
               "<tr>\n<td>A/c No.<br/>" + ACCT + "</td>\n<td></td>\n</tr>\n"
               "<tr>\n<td>Cheque No.<br/>33001122</td>\n<td></td>\n</tr>\n"
               "<tr>\n<td>For QZETA GENERAL STORE</td>\n<td></td>\n</tr>\n"
               "<tr>\n<td>Proprietor</td>\n<td>Please SIGN ABOVE</td>\n</tr>\n</tbody>\n</table>")
MANDATE_HTML = ("## Mandate Form for Electronic Transfer of Claim Payments\n\n<table>\n<tbody>\n"
                "<tr>\n<td>Full Name:</td>\n<td colspan=\"2\">M/s QZETA GENERAL STORE</td>\n</tr>\n"
                "<tr>\n<td>Bank Name:</td>\n<td colspan=\"2\">QZPUR NATIONAL BANK</td>\n</tr>\n"
                "<tr>\n<td>Branch Name &amp; Address:</td>\n<td colspan=\"2\">STATION ROAD, QZPUR , ODISHA.</td>\n</tr>\n"
                "<tr>\n<td>Branch Tel No. &amp; Contact No:</td>\n<td colspan=\"2\"></td>\n</tr>\n"
                "<tr>\n<td>Branch IFSC Code for NEFT</td>\n<td colspan=\"2\">QZNB0771100</td>\n</tr>\n"
                "<tr>\n<td>Name of the Account Holder:<br/>(As per Bank Account)</td>\n<td colspan=\"2\">QZETA GENERAL "
                "STORE</td>\n</tr>\n<tr>\n<th>Account Type</th>\n<th>Savings</th>\n<th>Current ✓</th>\n<th>Cash Credit</th>\n"
                "</tr>\n<tr>\n<td>Account No.<br/>(as appearing in the cheque book)</td>\n<td>7711003300004455</td>\n"
                "<td></td>\n</tr>\n</tbody>\n</table>\n\nMANDATORY REQUIREMENT PLEASE ATTACH HERE Cancelled blank Cheque "
                "of your bank for ensuring accuracy of name of the bank, branch name, Account number and IFSC code.")
DIGIT_CELLS = ("<table><tr><th>Bank Name:</th><td>Qzpur Co-operative Bank, Station Road, Branch , Qzpur</td></tr>"
               "<tr><th>Branch IFSC Code for NEFT</th><td>Q | Z | C | B</td></tr>"
               "<tr><th>Account No.<br/>(as appearing in the cheque book)</th>"
               + "".join("<td>%s</td>" % d for d in "00012004567891") + "</tr></table>")      # one digit dropped
SANCTION = ("QZPUR MAIN BRANCH\n\nRef. No.\n\nSanction Date: 11/05/2026\n\n## LETTER OF SANCTION\n\nTo,\nM/s QZETA GENERAL "
            "STORE\n\nSUB: Your request for Renewal of Credit facilities\n\nAccount No. : " + ACCT + "\n\n"
            "Facility: Existing Limit ( in Rs.): Proposed Limit ( in Rs.)\nCASH CREDIT: 1000000.0: 1000000.0\n\n"
            "Yours faithfully,\nSd- Branch Head\nFor Qzpur Co-operative Bank Ltd\n\n3: BRANCH: :: QZPUR MAIN\n"
            "Details of Limits\n1: CASH CREDIT: 1000000.0: 20: EBLR + 1.95 %\nDetails of Securities\n1: HYPO OF STOCK: 1311000\n"
            "21. Cash credit limit to be utilized only for working capital purpose.")
STOCK_STMT = ("STATEMENT OF STOCK POSITION\nFrom Qzeta General Store Main Road AC No!- " + ACCT + ": TO : QZPUR "
              "CO-OPERATIVE BANK LTD Branch")
POLICY_FIN = ("POLICY SCHEDULE\nSum Insured (INR) 12,00,000.00\nPeriod of Insurance: 09-02-2026 to 08-02-2027\n"
              "Premium 2,833/-\nThis policy covers the respective rights and interests of following banks/financial "
              "institutions:- Sr. No. Financial Institute Name 1 QZPUR CO-OPERATIVE BANK LTD ( MAIN ROAD QZPUR ) LOAN "
              "A/C-" + ACCT + "\nCoverage's, Exclusions, Terms & Conditions")
POLICY_FIN2 = ("POLICY SCHEDULE\nSum Insured 30,00,000\nPeriod of Insurance: From08-DEC-2025 To 07-DEC-2030\nPremium 5,782/-\n"
               "Location 1 QZPUR NATIONAL BANK QZPUR BRANCH LOAN A/C NO-771100QZ00000011 &\n771100QZ00000022\n"
               "2. Period of Insurance")

# ═════════════════════════════════════════════════════════════════════════════
print("A  the pure rules")
ev = F.bank_evidence({"cheque.pdf": [(1, CHEQUE_HTML)]})
check("A1 a cheque LEAF in OCR table markup ('A/c No.<br/>...', PAY / RUPEES / Cheque No. / sign above): its "
      "account read exactly, its kind a cheque, its holder the 'For ... / Proprietor' line",
      [(e["reading"], e["account_number"], e["kind"]) for e in ev] == [("account", ACCT, "cancelled_cheque")]
      and ev[0]["holder"] == "QZETA GENERAL STORE", ev)
check("A1 the cheque number beside it is never the account", "33001122" not in json.dumps(
    [e["account_number"] for e in ev]), ev)
mv = F.bank_evidence({"mandate.pdf": [(1, MANDATE_HTML)]})
check("A2 a bank MANDATE FORM: the labelled bank name, the labelled branch, the account behind '(as appearing in "
      "the cheque book)', its holder behind '(As per Bank Account)' -- and its 'attach a cancelled cheque' "
      "instruction never makes it a cheque",
      len(mv) == 1 and (mv[0]["account_number"], mv[0]["bank_name"], mv[0]["branch"], mv[0]["kind"], mv[0]["holder"])
      == ("7711003300004455", "QZPUR NATIONAL BANK", "STATION ROAD, QZPUR, ODISHA", "claim_bank_details",
          "QZETA GENERAL STORE"), mv)
dv = F.bank_evidence({"gst.pdf": [(4, DIGIT_CELLS)]})
check("A3 an account printed one digit per table cell is read as the digits it prints (a dropped digit stays the "
      "document's own reading); the rest of a labelled bank-name cell is the branch hint",
      [e["account_number"] for e in dv] == ["00012004567891"] and dv[0]["bank_name"] == "Qzpur Co-operative Bank"
      and dv[0]["branch"] == "Station Road, Qzpur", dv)
sv = F.bank_evidence({"sanction.pdf": [(1, SANCTION)]}, {"sanction.pdf": "POLICY"})
check("A4 a bank's SANCTION letter the classifier typed POLICY is read by its content: the account, the bank that "
      "signs it, the branch, the credit facility's limit (first figure of each row: the existing / sanctioned "
      "limit), never the security's value ('HYPO OF STOCK') or a prose 'cash credit limit'",
      [(e["reading"], e.get("account_number"), e.get("limit")) for e in sv]
      == [("account", ACCT, None), ("facility", ACCT, "1000000"), ("facility", ACCT, "1000000")]
      and sv[0]["kind"] == "loan_document" and sv[0]["bank_name"] == "Qzpur Co-operative Bank Ltd"
      and sv[0]["branch"] in ("QZPUR MAIN BRANCH", "QZPUR MAIN"), sv)
st = F.bank_evidence({"stock.pdf": [(1, STOCK_STMT)]})
check("A5 'AC No!- <account>' on a statement to the bank is an account reading (another record: corroboration, "
      "never chosen on its own)", [(e["account_number"], e["kind"]) for e in st] == [(ACCT, "other_record")], st)
pv = F.bank_evidence({"policy.pdf": [(1, POLICY_FIN)], "policy2.pdf": [(1, POLICY_FIN2)]},
                     {"policy.pdf": "POLICY", "policy2.pdf": "POLICY"})
check("A6 a POLICY schedule is read for its FINANCIER entries alone: bank, branch (in brackets or '<place> "
      "BRANCH'), the loan account(s) -- a list broken over a line kept whole, alphanumeric loan accounts kept",
      [(e["reading"], e["bank_name"], e["branch"], e["accounts"]) for e in pv]
      == [("financier", "QZPUR CO-OPERATIVE BANK LTD", "MAIN ROAD QZPUR", [ACCT]),
          ("financier", "QZPUR NATIONAL BANK", "QZPUR BRANCH", ["771100QZ00000011", "771100QZ00000022"])], pv)
allr = ev + sv + st + dv + pv
ch = F.bank_choice(allr, "M/s. Qzeta General Store")
check("A7 the account: the cheque's (the insured's) -- its bank name and branch from the OTHER documents printing "
      "that number (the cheque prints neither); the OCR-dropped reading named, never chosen",
      ch["status"] == "selected" and ch["selected"]["account_number"] == ACCT
      and ch["selected"]["bank_name"] == "Qzpur Co-operative Bank Ltd" and ch["selected"]["branch"]
      and any(n.startswith("FSR_BANK_OTHER_ACCOUNTS") and "00012004567891" in n for n in ch["notes"]), ch)
check("A7 one name written split or run together is the same party ('QZETA GEN STORE' / 'Qzetagen Store')",
      F.same_party("QZETA GEN STORE", "Qzetagen Store") and not F.same_party("Qzeta Store", "Qzpur Traders"))
ll = F.loan_limit(allr, ACCT)
check("A8 the CC limit / loan amount: the bank's facility limit on the selected account, one figure, the facility "
      "named", ll["value"] == "Rs. 10,00,000 (Cash Credit)" and ll["documents"] == ["sanction.pdf"], ll)
enh = F.bank_evidence({"renewal.pdf": [(1, SANCTION.replace("CASH CREDIT: 1000000.0: 1000000.0",
                                                             "CASH CREDIT: 1000000.0: 1500000.0").replace(
    "1: CASH CREDIT: 1000000.0", "1: CASH CREDIT: 1500000.0"))]}, {})
le = F.loan_limit(enh, ACCT)
check("A8 a limit printed two ways (existing 10 lakh, enhanced 15 lakh) is named for the surveyor, nothing printed",
      le["value"] == "" and any(n.startswith("FSR_CC_LIMIT_CONFLICT") for n in le["notes"]), le)
check("A8 another account's facility never fills this account's limit",
      F.loan_limit([dict(sv[1], account_number="999999999999")], ACCT)["value"] == "")
hy = F.hypothecation(allr, ch["selected"])
check("A9 the hypothecation clause: '<Bank>, <Branch>; loan A/c <account>' from the policy's financier entry",
      hy["value"] == "Qzpur Co-Operative Bank Ltd, Main Road, Qzpur; loan A/c " + ACCT + "\n"
      "Qzpur National Bank, Qzpur Branch; loan A/c 771100QZ00000011 & 771100QZ00000022" and hy["source"] == "POLICY", hy)
hy2 = F.hypothecation(ev + sv, F.bank_choice(ev + sv, "Qzeta General Store")["selected"])
check("A9 no financier entry: the account the bank's credit facility is on", hy2["value"].startswith(
    "Qzpur Co-operative Bank Ltd, ") and hy2["value"].endswith("; loan A/c " + ACCT), hy2)
check("A9 no bank evidence: no clause (the surveyor's)", F.hypothecation([], {})["value"] == "")
inv = F.bank_evidence({"inv.pdf": [(1, "TAX INVOICE\nBank details for payment: Qzolar Motors, A/c No. 998877665544, "
                                       "IFSC QZCB0000999")]})
check("A10 a supplier invoice's payee account is never the insured's (another record, its holder not the insured)",
      F.bank_choice(inv, "Qzeta General Store")["status"] == "none", inv)
check("A10 a mandate's 'Account Type: ... Cash Credit' tick is no facility limit",
      not [e for e in mv if e["reading"] == "facility"])

# occupancy
gen = ("Shops-Others", "Shops - Others", "Others", "Other Shops", "Shops (Others)", "Godown/Others",
       "Shops dealing in goods otherwise not provided for", "Miscellaneous")
spec = ("Dwellings other than Co-operative Hsg So.", "Grain processing and packing unit", "Hotels", "Godown")
check("A11 a policy occupancy naming only a tariff CLASS is generic; a specific occupancy is the policy's",
      all(F.generic_occupancy(x) for x in gen) and not any(F.generic_occupancy(x) for x in spec),
      [x for x in gen if not F.generic_occupancy(x)] + [x for x in spec if F.generic_occupancy(x)])


def comp(raw, prov=None):
    return F.compose({"raw_fields": raw, "field_provenance": prov or {k: {"source": "website_api"} for k in API_KEYS},
                      "header_overrides": {}, "issue_date": "03-11-2026"})


API_KEYS = ("insured", "insurer", "insurer_claim_no", "policy_no", "type_of_policy", "policy_period", "date_of_loss",
            "date_of_intimation", "date_of_survey", "location_of_loss", "md_intimated_loss", "held_in_presence_of")
base = dict(BF.API, ref_no="SYN/FIRE/BJ/CORR", insured="M/s. Qzeta General Store", policy_period="09-02-2026 To 08-02-2027",
            date_of_loss="29-10-2026", date_of_survey="2026-10-31", cause_of_loss_brief="FLOOD",
            fire_policy_occupancy="Shops-Others",
            fire_semantic=json.dumps({"insured_business_short": "grocery shop",
                                      "property_match": {"insured_category": "Stocks",
                                                         "damaged_items": "wet grocery stock"}}),
            _fire_documented_cause="water inundation",
            fire_excess_rows=json.dumps([{"claim_type": "Standard Excess", "text": "Excess of Rs. 5,000 (Rupees Five "
                                          "Thousand) for each claim", "source_file": "policy.pdf"}]))
base[F.BANK_CANDIDATES_KEY] = json.dumps(allr)
m = comp(dict(base))
v = m["values"]
check("A12 a generic policy occupancy ('Shops-Others') prints the insured's business ('Grocery Shop'), named for "
      "the surveyor", v["occupancy"] == "Grocery Shop" and any(n.startswith("FSR_OCCUPANCY_GENERIC") for n in m["notes"]),
      (v["occupancy"], m["notes"]))
m_sp = comp(dict(base, fire_policy_occupancy="Dwellings other than Co-operative Hsg So."))
check("A12 a specific policy occupancy prints as the policy prints it",
      m_sp["values"]["occupancy"] == "Dwellings other than Co-operative Hsg So.", m_sp["values"]["occupancy"])
m_nb = comp(dict(base, fire_semantic="{}", fsr_nature_of_business="Qzeta General Store operates a hardware store at "
                                                                  "Main Road, Qzpur."))
check("A12 no semantic phrase: the business the Nature of Business states ('operates a hardware store at ...')",
      m_nb["values"]["occupancy"] == "Hardware Store", m_nb["values"]["occupancy"])
m_no = comp(dict(base, fire_semantic="{}", about_the_insured=""))
check("A12 a generic occupancy and no business on record: the policy's own wording stays (never a blank)",
      m_no["values"]["occupancy"] == "Shops-Others", m_no["values"]["occupancy"])
check("A13 the fixed rows: Surveyor Contact Person 'Akg Surveyors', Contact Number '011-26190298', the sign-off "
      "'For : Akg Surveyors'", (v["contact_person"], v["contact_number"], m["surveyor_name"])
      == ("Akg Surveyors", "011-26190298", "Akg Surveyors"))
check("A14 the appointment date is the case record's survey date (ISO from the API -> dd-mm-yyyy)",
      v["appointment_date"] == "31-10-2026", v["appointment_date"])
m_doc = comp(dict(base), dict({k: {"source": "website_api"} for k in API_KEYS}, date_of_survey={"source": "repo:JIR.pdf"}))
check("A14 a survey date a DOCUMENT supplied (no API value) is never the appointment date: the surveyor's",
      m_doc["values"]["appointment_date"] == U, m_doc["values"]["appointment_date"])
check("A15 bank rows from every document: name, exact account, branch; the CC limit from the bank's letter",
      (v["bank_name"], v["bank_account_no"], v["cc_limit"]) == ("Qzpur Co-operative Bank Ltd", ACCT,
                                                                 "Rs. 10,00,000 (Cash Credit)") and v["bank_branch"] != U, v)
check("A16 the hypothecation clause prints the policy's financier entry",
      v["hypothecation_clause"].startswith("Qzpur Co-Operative Bank Ltd, Main Road, Qzpur; loan A/c " + ACCT),
      v["hypothecation_clause"])
check("A17 Cause of Loss: the template's sentence", v["cause"] == "The insured attributed the loss to rain and "
                                                                 "flooding during a cyclone.")
check("A18 liability: 'due to water inundation at the insured risk premises during the policy period', the ONE "
      "applicable excess 'Rs. 5,000'", v["liability_comment"] == (
          "The loss is reported to be due to water inundation at the insured risk premises during the policy period. "
          "Liability and quantum remain subject to verification of covered peril, stock records, policy conditions, "
          "sum insured, salvage and applicable excess of Rs. 5,000."), v["liability_comment"])
m_out = comp(dict(base, policy_period="03-07-2025 To 02-07-2026"))
check("A18 a loss date OUTSIDE the policy period printed: 'during the policy period' is never asserted -- the "
      "surveyor's slot, named (FSR_POLICY_PERIOD_REVIEW)",
      "during the policy period" not in m_out["values"]["liability_comment"]
      and "premises %s." % U in m_out["values"]["liability_comment"]
      and any(n.startswith("FSR_POLICY_PERIOD_REVIEW") and "02-07-2026" in n for n in m_out["notes"]),
      (m_out["values"]["liability_comment"], m_out["notes"]))
pct_rows = json.dumps([{"claim_type": "AOG", "text": "Excess: 5% of claim amount subject to minimum Rs. 10,000",
                        "source_file": "policy.pdf"}])
m_pct = comp(dict(base, fire_excess_rows=pct_rows))
check("A18 a percentage excess prints as the clause states it (its minimum kept, no rupee figure invented); the "
      "dead-stock percentage is NEVER copied from the excess -- the surveyor's slot",
      m_pct["values"]["liability_comment"].endswith("applicable excess of 5% of claim amount subject to minimum "
                                                     "Rs. 10,000.")
      and m_pct["values"]["dead_stock"] == F.DEAD_STOCK_TEXT.format(pct=U),
      (m_pct["values"]["liability_comment"], m_pct["values"]["dead_stock"]))
m_dpct = comp(dict(base, fire_excess_rows=pct_rows, bfsr_dead_stock_pct="7.5"))
check("A18 the surveyor's own dead-stock percentage prints (7.5%, never the 5% excess); 'has been considered' "
      "with no Adjustment of Loss row carrying it is named (FSR_DEAD_STOCK_NOT_IN_ADJUSTMENT)",
      m_dpct["values"]["dead_stock"] == F.DEAD_STOCK_TEXT.format(pct="7.5%")
      and any(n.startswith("FSR_DEAD_STOCK_NOT_IN_ADJUSTMENT") for n in m_dpct["notes"]),
      (m_dpct["values"]["dead_stock"], m_dpct["notes"]))
m_dadj = comp(dict(base, bfsr_dead_stock_pct="7.5%", bfsr_adjustment_rows=json.dumps(
    [{"c1": "Less: dead / slow-moving stock 7.5%", "assessment": "(5,000)"}])))
check("A18 the deduction in the Adjustment of Loss: no dead-stock note",
      not any(n.startswith("FSR_DEAD_STOCK_NOT_IN_ADJUSTMENT") for n in m_dadj["notes"]), m_dadj["notes"])
m_two = comp(dict(base, fire_excess_rows=json.dumps(json.loads(pct_rows) + json.loads(base["fire_excess_rows"]))))
check("A18 two applicable excess provisions: none is picked (the surveyor's slot, FSR_EXCESS_WHICH)",
      m_two["values"]["liability_comment"].endswith("applicable excess of Rs. %s." % U)
      and any(n.startswith("FSR_EXCESS_WHICH") for n in m_two["notes"]), m_two["values"]["liability_comment"])
m_cy = comp(dict(base, _fire_documented_cause="Due to cyclone, rain water and flood"))
check("A18 the documented peril worded as recorded: 'cyclone and water inundation'",
      "due to cyclone and water inundation at" in m_cy["values"]["liability_comment"], m_cy["values"]["liability_comment"])
check("A19 dead stock: the standard allowance sentence; a fixed excess states no percentage -> the surveyor's slot",
      v["dead_stock"] == F.DEAD_STOCK_TEXT.format(pct=U), v["dead_stock"])
m_bld = comp(dict(base, fire_semantic=json.dumps({"property_match": {"insured_category": "Home Building",
                                                                     "damaged_items": "eight walls and wiring"}}),
                  fire_item_rows_source=json.dumps([{"item": "Walls", "quantity": "8"}, {"item": "Electrical wiring"}])))
check("A19 no stock among the affected property (walls, wiring of a dwelling): the dead-stock row is 'Not "
      "applicable.'", m_bld["values"]["dead_stock"] == "Not applicable.", m_bld["values"]["dead_stock"])
_open_remark = (F.REMARK_P1_INTRO + F.REMARK_P1_OPEN.format(cause="water inundation", fill=U) + "\n\n"
                + F.REMARK_P2_NET.format(net=U) + F.REMARK_P2_UNSHARED.format(fill=U))
check("A20 the remark: two paragraphs; no coverage / admissibility / shared / consent conclusion while the "
      "surveyor has recorded none -- each the surveyor's slot, named (FSR_COVERAGE_UNCONFIRMED)",
      v["overall_remark"] == _open_remark and v["overall_remark"].count(U) == 3
      and not any(w in v["overall_remark"] for w in ("admissible.", "found covered", "consent on same", "is shared"))
      and any(n.startswith("FSR_COVERAGE_UNCONFIRMED") for n in m["notes"]), v["overall_remark"])
m_net = comp(dict(base, bfsr_net_adjusted_loss="450000"))
check("A20 the remark follows the surveyor's own Net Adjusted Loss (never computed)",
      "Net Adjusted Loss assessed by us is Rs. 4,50,000." in m_net["values"]["overall_remark"]
      and m_net["values"]["overall_remark"].count(U) == 2, m_net["values"]["overall_remark"])
m_cov = comp(dict(base, bfsr_coverage_confirmed="Confirmed"))
check("A20 'Confirmed' without a documented basis is no confirmation: no admissibility conclusion",
      "admissible" not in m_cov["values"]["overall_remark"]
      and any(n.startswith("FSR_COVERAGE_UNCONFIRMED") and "basis" in n for n in m_cov["notes"]), m_cov["notes"])
m_ok = comp(dict(base, bfsr_coverage_confirmed="Confirmed", bfsr_coverage_basis="Policy wording p.4, STFI peril",
                 bfsr_net_adjusted_loss="450000", bfsr_assessment_shared_date="01-01-2000",
                 bfsr_insured_consent="Received"))
check("A20 every conclusion recorded (coverage + basis, net, shared date, consent received): the surveyor's "
      "preferred two paragraphs in full, no slot",
      m_ok["values"]["overall_remark"] == (F.REMARK_P1_INTRO + F.REMARK_P1_COVERED.format(cause="water inundation")
                                           + "\n\n" + F.REMARK_P2_NET.format(net="4,50,000")
                                           + F.REMARK_P2_SHARED.format(date="01-01-2000") + F.REMARK_P2_CONSENT)
      and not any(n.startswith(("FSR_COVERAGE_UNCONFIRMED", "FSR_CONSENT")) for n in m_ok["notes"]),
      m_ok["values"]["overall_remark"])
m_aw = comp(dict(base, bfsr_assessment_shared_date="01-01-2000", bfsr_insured_consent="Not received"))
m_nc = comp(dict(base, bfsr_assessment_shared_date="01-01-2000"))
check("A20 shared but consent not received -> 'awaited'; not recorded -> the consent slot (never asserted)",
      m_aw["values"]["overall_remark"].endswith(F.REMARK_P2_AWAITED)
      and m_nc["values"]["overall_remark"].endswith(F.REMARK_P2_CONSENT_OPEN.format(fill=U))
      and "consent on same" not in m_nc["values"]["overall_remark"],
      (m_aw["values"]["overall_remark"], m_nc["values"]["overall_remark"]))
m_fut = comp(dict(base, bfsr_assessment_shared_date="05-11-2099", bfsr_insured_consent="Received"))
m_noc = comp(dict(base, bfsr_insured_consent="Received"))
check("A20 a shared date after the report date is never printed as done (FSR_CONSENT_DATE_FUTURE); consent "
      "recorded with no shared date is not printed (FSR_CONSENT_UNSUPPORTED)",
      "05-11-2099" not in m_fut["values"]["overall_remark"] and "consent on same" not in m_fut["values"]["overall_remark"]
      and any(n.startswith("FSR_CONSENT_DATE_FUTURE") for n in m_fut["notes"])
      and "consent on same" not in m_noc["values"]["overall_remark"]
      and any(n.startswith("FSR_CONSENT_UNSUPPORTED") for n in m_noc["notes"]),
      (m_fut["values"]["overall_remark"], m_fut["notes"]))
m_ed = comp(dict(base, bfsr_overall_remark="The surveyor's own remark."))
check("A20 a remark the surveyor typed prints as typed (their approval), no coverage note",
      m_ed["values"]["overall_remark"] == "The surveyor's own remark."
      and not any(n.startswith("FSR_COVERAGE_UNCONFIRMED") for n in m_ed["notes"]), m_ed["values"]["overall_remark"])
check("A20 every slot left in the standard wording is a FINAL blocker",
      {"Our comment on Liability", "Dead Stock, Slow moving factor", "Remark on Overall Survey"}
      <= {b["field"] for b in m_out["release_blockers"]}, [b["field"] for b in m_out["release_blockers"]])
check("A21 endorsements stay the surveyor's (red slot)", v["endorsements"] == U)
m_fire = comp(dict(base, _fire_documented_cause="fire", cause_of_loss_brief="FIRE"))
check("A22 a loss the documents give another peril (fire): the cyclone-flood Cause / Remark named for the "
      "surveyor's edit, the liability names the documented peril",
      any(n.startswith("FSR_STANDARD_TEXT_REVIEW") for n in m_fire["notes"])
      and "due to fire at the insured risk premises" in m_fire["values"]["liability_comment"]
      and not any(n.startswith("FSR_STANDARD_TEXT_REVIEW") for n in m["notes"]), m_fire["notes"])
typed = comp(dict(base, bfsr_liability_comment="Liability is under review.", _fire_seed=json.dumps({})))
check("A23 an edited standard row prints as typed", typed["values"]["liability_comment"] == "Liability is under review.")
handed = F.builder_fields(dict(base), {k: {"source": "website_api"} for k in API_KEYS}, {}, "03-11-2026")
again = comp(dict(base, **{k: handed[k] for k in F.DERIVED_KEYS}, _fire_seed=handed["_fire_seed"],
                  fire_excess_rows=pct_rows))
check("A23 an untouched standard row follows the facts (the excess decided later re-fills it)",
      again["values"]["liability_comment"].endswith("5% of claim amount subject to minimum Rs. 10,000."),
      again["values"]["liability_comment"])
check("A24 the voucher prints by default: claim / policy number and the date of loss filled, the settlement amount "
      "and property left blank; 'No' leaves it out",
      m["voucher"]["include"] is True and m["voucher"]["date"] == "29-10-2026" and m["voucher"]["amount"] == ""
      and m["voucher"]["loss"] == "" and comp(dict(base, bfsr_voucher_print="No"))["voucher"]["include"] is False,
      m["voucher"])

# saved autosaves of an earlier composition
old_seed = {"bfsr_contact_person": R._fire_fp("Qzaran Mehta"), "bfsr_bank_name": R._fire_fp("Old Bank"),
            "bfsr_occupancy": R._fire_fp("Shops-Others")}
saved = {"bfsr_contact_person": "Qzaran Mehta", "bfsr_bank_name": "My Own Bank Name",
         "bfsr_occupancy": "Shops-Others", "_fire_seed": json.dumps(old_seed)}
stale = F.stale_autosaves(handed, saved)
check("A25 a saved value that is only the autosave of an EARLIER composition shows today's (with today's seed); a "
      "value the surveyor typed is never touched",
      sorted(stale) == ["_fire_seed", "bfsr_contact_person", "bfsr_occupancy"], stale)

# the water reading and the Circumstances opening
pages = [("jir.pdf", 1, "JOINT INSPECTION REPORT\nDate of survey: 31-10-2026\nPlace held at: Qzpur"),
         ("jir.pdf", 3, "Observations & Findings:\nDuring the survey visit at Insured premises\nwe inspected the "
                        "loss & found watermark\nApprox 4.5 feet. the materials were found in wet condition")]
item = {"value": "4.5", "unit": "feet", "location": "insured premises", "area": "", "basis": "water_marks",
        "reported_by": "our survey record", "date": "31-10-2026", "time": "", "status": "present",
        "document": "jir.pdf", "page": 3, "quote": "we inspected the loss & found watermark\nApprox 4.5 feet."}
old = FS.ground([dict(item)], pages)[0]
new = FS.ground([dict(item)], pages, context=FS.CONTEXT[FS.WATER_KEY])[0]
check("A26 ROOT CAUSE: the survey date printed on another page of the same report rejected the whole reading "
      "(VALUE_NOT_ON_PAGE); the reading is now grounded on its own value, the date kept",
      old["grounding"] == "VALUE_NOT_ON_PAGE" and new["grounded"] and new["date"] == "31-10-2026"
      and new["found_page"] == 3, (old, new))
nd = FS.ground([dict(item, date="15-11-2026")], pages, context=FS.CONTEXT[FS.WATER_KEY])[0]
check("A26 a context date the document never prints is dropped and named -- never a reason to lose the reading",
      nd["grounded"] and nd["date"] == "" and nd["context_dropped"] == ["date"], nd)
bad = FS.ground([dict(item, value="6")], pages, context=FS.CONTEXT[FS.WATER_KEY])[0]
check("A26 a value not on its quote's page is still refused", bad["grounding"] == "VALUE_NOT_ON_PAGE", bad)
check("A26 the Fire ILA's sections keep grounding every value on the quote's page (no context)",
      FS.CONTEXT.get(FS.CONSTRUCTION_KEY) is None and FS.CONTEXT.get(FS.NEWS_KEY) is None)
rec = json.dumps({"facts": [dict(new)]})
OPEN = "It was reported that the water level in and around the premises reached approximately"
c0 = "The insured first noticed the loss on 29-10-2026 at about 8:30 AM.\n\nThe shop was closed."
w1 = F.with_water_opening(c0, rec)
check("A27 Circumstances OPENS with the recorded water height (the model wrote none: the standard opening)",
      w1.startswith(OPEN + " 4.5 feet. The insured first noticed") and w1.endswith("The shop was closed."), w1)
own = ("The insured first noticed the loss on 29-10-2026.\n\n" + OPEN + " 4.5 feet, resulting in damage to the "
       "grocery stock. Water entered from the road.")
w2 = F.with_water_opening(own, rec)
check("A27 the model's own opening sentence wherever it stands moves to the front, never doubled",
      w2.startswith(OPEN + " 4.5 feet, resulting in damage to the grocery stock. The insured first noticed")
      and w2.count(OPEN) == 1 and "Water entered from the road." in w2, w2)
check("A27 already opening with it, no grounded reading, two different readings, or a non-numeric one: unchanged",
      F.with_water_opening(w2, rec) == w2 and F.with_water_opening(c0, json.dumps({"facts": [dict(item)]})) == c0
      and F.with_water_opening(c0, json.dumps({"facts": [dict(new), dict(new, value="3")]})) == c0
      and F.with_water_opening(c0, json.dumps({"facts": [dict(new, value="knee deep")]})) == c0)
check("A27 '1 foot', never '1 feet'", F.with_water_opening(c0, json.dumps({"facts": [dict(new, value="1", unit="ft")]}))
      .startswith(OPEN + " 1 foot."))
fsr_c = RN._p_fire_circumstances("FACTS", "Fire", RN.FIRE_FSR_DEPTH)
ila_c = RN._p_fire_circumstances("FACTS", "Fire", "ila")
check("A28 the FSR Circumstances prompt asks plain everyday English and the water opening; the Fire ILA's prompt "
      "carries neither", "plain, simple, everyday English" in fsr_c and OPEN in fsr_c
      and OPEN not in ila_c and "plain, simple, everyday English" not in ila_c)
# enclosure names by content: a title written 'INSURED Statement' (no possessive); a stock statement whose
# OCR heading stands below a bank letterhead and whose first-person wording carries the statement role
k_ins = F.document_kind("DI 01-02-2026\nINSURED Statement\nMy name is Qzeta and I am a resident of Qzpur.", "GENERAL")
LETTERHEAD = "QZ0011223344\nHCLM @ Qzpur Co-operative Bank 3/10/26\nA Qzpur Undertaking\nQzeta Corporation\n\n"
k_stock = F.document_kind(LETTERHEAD + "## STATEMENT OF STOCK POSITION\n\nFrom Qzeta General Store. We give herebelow "
                          "particulars of goods held in your name.\nGrocery Item: 5: 23: 800/-", "GENERAL",
                          ["STATEMENT_CONTENT"])
check("A29 'INSURED Statement' is the insured's statement; a stock statement's OCR heading below a letterhead "
      "names it before the first-person content role", k_ins["kind"] == "insured_statement"
      and k_stock["kind"] == "stock_statement", (k_ins, k_stock))
k_wit = F.document_kind(LETTERHEAD + "I was present at the shop when the water entered.", "GENERAL", ["STATEMENT_CONTENT"])
k_jir = F.document_kind(LETTERHEAD + "## PHOTOGRAPHS\n\nThe joint inspection was held on 01-02-2026.", "JIR")
check("A29 contrasts: a first-person account with no heading stays a statement; a survey record's own '## "
      "PHOTOGRAPHS' heading never re-types it (its classification ranks first)",
      k_wit["kind"] == "eyewitness_statement" and k_jir["kind"] == "jir", (k_wit, k_jir))
# the PIN: a plot number split like a PIN ('AND417 986') beside the real one
PLACE = "Qzeta Patna Qzpur, Khata NO-58 812 Plot NO-416 2 864 AND417 986, Qzpur QZDIST-761990 Odisha"
RISK = "At-Plot NO-416/2/1864 Khata NO-58/812 Qzeta Main Road Qzpur, Qzeta Patna, Qzdist, Odisha, 761990"
p1, p2 = F.pin_code(PLACE, RISK), F.pin_code(PLACE, "Sector 9, Elsewhere Town, Kerala, 682030")
p3 = F.pin_code(PLACE, RISK.replace("761990", "417986 761990"))
check("A30 several 6-digit readings in the place of loss: the ONE the policy risk location of the same place also "
      "prints is the PIN; a risk location elsewhere, or one printing both, leaves the surveyor's slot + the note",
      p1["value"] == "761990" and not p1["notes"] and p2["value"] == "" and p3["value"] == ""
      and any("PIN_UNRESOLVED" in n for n in p2["notes"] + p3["notes"]), (p1, p2, p3))
p4 = F.pin_code("Main Road, Qzpur, Qzdist - 761990", "Qzpur, Qzdist, Odisha, 761995")
p5 = F.pin_code("Main Road, Qzpur, Qzdist - 761990", "Main Road, Qzpur, Qzdist, Odisha, 761990")
check("A30 the place of loss's own PIN prints; a policy risk location printing ANOTHER PIN is named for the "
      "surveyor (the loss at the insured premises to confirm), the same PIN is not",
      p4["value"] == "761990" and any("PIN_DIFFERS" in n and "761995" in n for n in p4["notes"])
      and p5["value"] == "761990" and not p5["notes"], (p4, p5))
a_low = F._addr("qzeta main road, qzpur Qzdist, odisha - 761990")
a_mix = F._addr("Plot 5, Sector 18, QZ Road, Qzpur")
a_up = F._addr("AT-MAIN ROAD QZPUR, QZDIST, ODISHA")
check("A31 an address written mostly in lower case prints a capital on each lower-case word (a word with a "
      "capital kept); a mixed-case address is untouched; a shouting one keeps natural title case",
      a_low == "Qzeta Main Road, Qzpur Qzdist, Odisha - 761990" and a_mix == "Plot 5, Sector 18, QZ Road, Qzpur"
      and a_up == "At-Main Road Qzpur, Qzdist, Odisha", (a_low, a_mix, a_up))
la = F.loss_address("M/S QZETA STORES, MAIN ROAD QZPUR, QZDIST, ODISHA",
                    [("main road qzpur, qzdist, odisha - 761990", "claim form"), ("Elsewhere Village", "mail")])
check("A31 a completed place of loss is the address the conflict note names as printed (never the case record's "
      "own wording when another reading prints)", la["value"] == "main road qzpur, qzdist, odisha - 761990"
      and any("completed from claim form ('main road qzpur, qzdist, odisha - 761990')" in n for n in la["notes"]),
      la)

# ═════════════════════════════════════════════════════════════════════════════
print("\nB  the REAL path over the reviewed shapes")
import fitz                                              # noqa: E402

doc = fitz.open()
p1 = doc.new_page()
p1.insert_text((56, 72), "JOINT INSPECTION REPORT\nDate of survey: 25-07-2026\nPlace held at: " + BF.PLACE + "\n"
               "Held in presence of: Mr. Qzaran Mehta, Plant Manager\nLocation of loss: " + BF.PLACE, fontsize=10)
p2 = doc.new_page()
p2.insert_text((56, 72), "Observations & Findings:\nDuring the survey visit at Insured premises we inspected\n"
               "the loss & found watermark Approx 4.5 feet. The grocery stock was found wet.", fontsize=10)
JIR_PDF = doc.tobytes()


class Router(BF.Router):
    """The fixture's scripted provider, answering THIS case's shapes: the schedule's generic occupancy, a grocery
    business, every policy row judged to apply, the water reading on page 2 with the survey date of page 1, and
    a Circumstances answer that does not open with the water height."""

    def cached_complete(self, prompt, cache_context="", task="deep", max_tokens=2048, system="", **kw):
        p, seen = str(prompt), str(prompt) + "\n" + str(cache_context or "")

        def rec(kind, answer):
            self.calls.append(kind)
            self.requests.append((kind, p, str(cache_context or ""), max_tokens, system))
            return answer
        if p.startswith("Read the WHOLE policy schedule") or p.startswith("Read the policy schedule"):
            ps = copy.deepcopy(BF.POLICY_STRUCTURE)
            ps["facts"]["occupancy"] = "Shops-Others"
            return rec("policy_read", json.dumps(ps).replace(BF.INSURER, F.INSURER))
        if "You are re-checking which rows" in p:
            ids = re.findall(r"(?m)^(\S+) :: ", p.split("POLICY ROWS (id :: label)")[-1])
            return rec("relevance", json.dumps({"rows": [{"id": i, "applies_to_loss": True, "relevance": "applies"}
                                                         for i in ids]}))
        if "FIRE REPORT FACTS" in p:
            return rec("narrative:fire_semantic", json.dumps({
                "affected_premises": "the shop", "actual_premises_use": "being used as a grocery shop",
                "insured_business_short": "grocery shop", "loss_nature": "water damage", "occupancy_conforms": "no",
                "property_match": {"insured_category": "Stocks", "damaged_items": "wet grocery stock",
                                   "comes_under_definition": "yes", "excluded_items": ""}}))
        fsr = "FINAL SURVEY REPORT" in p
        if fsr and "'CIRCUMSTANCES OF LOSS' section" in p:
            return rec("narrative:fsr_circumstances", "Following heavy rain and a storm on the night of 19-07-2026, "
                       "flood water entered the insured's premises at Qzpur Industrial Estate, Qzpur on 20-07-2026.")
        if fsr and "'WATER LEVEL INSIDE THE PREMISES' entry" in p:
            facts = [{"value": "4.5", "unit": "feet", "location": "insured premises", "area": "", "basis": "water_marks",
                      "reported_by": "our survey record", "date": "25-07-2026", "time": "", "status": "present",
                      "document": "03-JIR.pdf", "page": 2, "quote": "found watermark Approx 4.5 feet"}] \
                if "watermark Approx 4.5 feet" in seen else []
            return rec("narrative:fsr_water_level", json.dumps({"facts": facts, "paragraphs": [
                "During our survey on 25-07-2026, a water mark of approximately 4.5 feet was found at the insured "
                "premises."] if facts else []}))
        return super().cached_complete(prompt, cache_context, task, max_tokens, system, **kw)


ROUTER = BF.use_router(Router())
sid = BF.fresh_sid("bfsr_corrections")
contents = {"02-Policy schedule.txt": BF.POLICY.replace(BF.INSURER, F.INSURER) + "\n" + POLICY_FIN.split("\n", 4)[4],
            "03-JIR.pdf": JIR_PDF, "04-Cheque.txt": CHEQUE_HTML.replace("QZETA GENERAL STORE", "QZETA AGRO PROCESSORS "
                                                                         "PVT LTD"),
            "05-Sanction letter.txt": SANCTION, "06-Mandate form.txt": MANDATE_HTML}
names = ("01-Appointment mail.txt", "02-Policy schedule.txt", "03-JIR.pdf", "04-Cheque.txt",
         "05-Sanction letter.txt", "06-Mandate form.txt")
BF.write_api(sid, insurer=F.INSURER, date_of_survey="2026-07-25")
BF.upload_docs(sid, names, contents)
BF.prepare(sid)
gen = BF.generate(sid)
gv, gm = gen["model"]["values"], gen["model"]
check("B1 zero network attempts", BF.INC.FX.NET["calls"] == 0, BF.INC.FX.NET)
check("B1 the FSR narrative asks no Cause of Loss (one deep call fewer)",
      not [c for c in ROUTER.calls if c.startswith("narrative:fsr_cause")], ROUTER.calls)
check("B2 bank rows from the cheque leaf in table markup, its bank name / branch from the sanction letter",
      (gv["bank_account_no"], gv["bank_name"]) == (ACCT, "Qzpur Co-operative Bank Ltd") and gv["bank_branch"] != U, gv)
check("B2 the CC limit from the bank's sanction letter", gv["cc_limit"] == "Rs. 10,00,000 (Cash Credit)", gv["cc_limit"])
check("B2 the hypothecation clause from the policy's financier entry",
      gv["hypothecation_clause"] == "Qzpur Co-Operative Bank Ltd, Main Road, Qzpur; loan A/c " + ACCT,
      gv["hypothecation_clause"])
check("B3 occupancy: the schedule's 'Shops-Others' -> the insured's business", gv["occupancy"] == "Grocery Shop",
      gv["occupancy"])
check("B4 the water level is picked: the reading on page 2 with the survey date of page 1 is grounded",
      "4.5 feet" in gv["water_level"] and gv["water_level"] != U, gv["water_level"])
check("B4 Circumstances opens with the recorded water height in the template's words",
      gv["circumstances"].startswith(OPEN + " 4.5 feet."), gv["circumstances"][:200])
check("B5 the fixed rows and the case record's survey date",
      (gv["contact_person"], gv["contact_number"], gv["appointment_date"], gv["cause"], gm["surveyor_name"])
      == ("Akg Surveyors", "011-26190298", "25-07-2026", F.CAUSE_TEXT, "Akg Surveyors"), gv)
check("B6 liability: the documented peril, the period, the ONE excess the policy decision found applicable",
      gv["liability_comment"] == F.LIABILITY_TEXT.format(cause="storm and water inundation",
                                                         period=" during the policy period",
                                                         excess="5% of claim amount subject to minimum Rs. 10,000"),
      gv["liability_comment"])
check("B6 dead stock: stock is affected -> the allowance sentence, its percentage the surveyor's (never the 5% "
      "applicable excess)", gv["dead_stock"] == F.DEAD_STOCK_TEXT.format(pct=U), gv["dead_stock"])
check("B7 the remark's conclusions stay the surveyor's red slots; endorsements the surveyor's",
      gv["overall_remark"].count(U) == 3 and "admissible." not in gv["overall_remark"]
      and "consent on same" not in gv["overall_remark"] and gv["endorsements"] == U, gv["overall_remark"])
for name, txt in (("DOCX", gen["docx"]), ("PDF", gen["pdf"])):
    flat = BF.FX.flat(txt)
    check("B8 %s prints every corrected row" % name, all(BF.FX.flat(s) in flat for s in (
        "Akg Surveyors", "011-26190298", "25-07-2026", ACCT, "Qzpur Co-operative Bank Ltd", "Rs. 10,00,000 (Cash Credit)",
        "Grocery Shop", "4.5 feet", F.CAUSE_TEXT, "deduction of {User Need to Fill It} has been considered",
        "loan A/c " + ACCT, "Net Adjusted Loss assessed by us is Rs.", "For : Akg Surveyors")),
        [s for s in ("Akg Surveyors", "011-26190298", "25-07-2026", ACCT, "Rs. 10,00,000 (Cash Credit)", "Grocery Shop",
                     "4.5 feet", F.CAUSE_TEXT, "loan A/c " + ACCT, "For : Akg Surveyors") if BF.FX.flat(s) not in flat])
    check("B8 %s ends with the Claim Discharge cum Satisfaction Voucher, claim / policy number and date of loss "
          "filled" % name, "CLAIM DISCHARGE CUM SATISFACTION VOUCHER" in txt
          and all(s in txt.split("CLAIM DISCHARGE CUM SATISFACTION VOUCHER")[-1]
                  for s in ("QZ-CLM-2026-0042", BF.POLICY_NO, "20-07-2026")))
encl = gm["enclosures"]
check("B9 the documents the bank rows / CC limit / clause rest on are enclosures, by professional name",
      "Loan Sanction Letter" in encl and "Cancelled Cheque Copy" in encl and "Insurance Policy Copy" in encl, encl)
pf = BF.read(sid)
check("B10 the Builder is handed exactly what prints (SCREEN == REPORT), the voucher on",
      all(pf["fields"].get(k) == gv[x] for k, x in (("bfsr_cc_limit", "cc_limit"), ("bfsr_occupancy", "occupancy"),
                                                     ("bfsr_hypothecation_clause", "hypothecation_clause"),
                                                     ("bfsr_cause", "cause")))
      and pf["fields"].get("bfsr_voucher_print") == "Yes", {k: pf["fields"].get(k) for k in F.DERIVED_KEYS})
# an underinsurance amount in crores stays on one line: the RS cell under 'Underinsurance' takes width from its
# '%' cell (one grid, both renderers) and Word never wraps a figure in it
import tempfile                                          # noqa: E402
import docx as _docx                                     # noqa: E402
from backend.rag import fire_fsr_render as FR            # noqa: E402
wide = copy.deepcopy(gm)
wide["adequacy"] = ["14,24,40,000", "4,10,00,000", "1,40,00,000", "100.00"]
_tmp = tempfile.mkdtemp(prefix="bfsr_grid_")
FR.render_docx(copy.deepcopy(wide), _tmp + "/w.docx")
FR.render_pdf(copy.deepcopy(wide), _tmp + "/w.pdf")
with fitz.open(_tmp + "/w.pdf") as _d:
    one_line = any(pg.search_for("1,40,00,000") for pg in _d)
_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_t = _docx.Document(_tmp + "/w.docx").tables[0]._tbl
_cell = next(tc for tc in _t.iter(_W + "tc") if "".join(x.text or "" for x in tc.iter(_W + "t")) == "1,40,00,000")
check("B12 an underinsurance figure in crores is one line in the PDF; in the DOCX its cell never wraps and carries "
      "the shared grid's width", one_line and _cell.find(_W + "tcPr/" + _W + "noWrap") is not None
      and _cell.find(_W + "tcPr/" + _W + "tcW").get(_W + "w") == str(sum(FR._GRID[6:8]))
      and [int(g.get(_W + "w")) for g in _t.find(_W + "tblGrid")] == FR._GRID)

# B11 a case whose Builder autosaved the EARLIER composition (the old contact person row, its seed) and one
# value the surveyor really typed: the read restores the autosave to today's value, never the typed one
from backend.api import overrides as OV                  # noqa: E402
_old = {"bfsr_contact_person": "Qzaran Mehta", "bfsr_endorsements": "Nil",
        "_fire_seed": json.dumps({"bfsr_contact_person": R._fire_fp("Qzaran Mehta")})}
BF.INC._drive(OV.save_overrides_endpoint(sid, OV.OverrideSaveRequest(field_overrides=_old, department="Fire",
                                                                     report_type="FSR")))
sup = set(BF.read(sid).get("narrative_superseded_keys") or [])
check("B11 a saved autosave of an earlier composition is handed back as today's value (with today's seed); the "
      "surveyor's own entry is never touched", {"bfsr_contact_person", "_fire_seed"} <= sup
      and "bfsr_endorsements" not in sup, sorted(sup))

print("\n%d checks, %d failed" % (CHECKS[0], len(FAILS)))
for f in FAILS:
    print("  FAILED:", f)
sys.exit(1 if FAILS else 0)
