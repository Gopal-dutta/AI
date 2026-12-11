"""Bajaj General Fire FSR (the Cyclone-Arnab.docx format) -- offline, synthetic, zero network.

  A  pure rules (fire_fsr): bank readings by content and their choice, the loss address and its
     PIN, the risk location, the section-wise Sum Insured and its total, the damage remarks, the
     issue date, the manual placeholders, the voucher, the template's labels.
  B  the narrative contract: the Fire ILA's prompts byte-identical to HEAD for depth 'ila', the FSR's
     own prompts / responsibilities, the water-level evidence by content, the registries.
  C  the REAL path (tools/_bajaj_fsr_fixture.py): upload -> ingestion -> prefetch -> GET -> the FSR
     narrative -> generation -> DOCX + PDF, first-time AND incremental (+ Re-Extract) with the same
     material result, the surveyor's manual sections kept, GET / renders that never pay, negatives.
  D  the two artefacts: every template row filled, no template sample data, placeholders red,
     DOCX == PDF values, the voucher left out unless included.
  E  release: the insurer this format prints vs the policy's own (a CRITICAL conflict, the server's
     copy), the AKG stamp on EVERY issue (draft and FINAL, once, the release state unchanged by it),
     the FINAL blockers (409 FSR_FINAL_INCOMPLETE), the voucher optional / off by default /
     unexecuted, the Adjustment of Loss headings kept.

Run: venv\\Scripts\\python.exe tools\\test_bajaj_fire_fsr.py
"""
from __future__ import annotations

if __name__ == '__main__':
    if __package__:
        from ._test_workspace import contain_legacy_test
    else:
        from _test_workspace import contain_legacy_test
    contain_legacy_test(__file__, __name__)


import copy
import importlib.util
import io
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for _p in (str(ROOT), str(ROOT / "tools"), str(ROOT / "frontend")):
    if _p not in sys.path:
        sys.path.insert(0, _p)
sys.stdout.reconfigure(encoding="utf-8")

CHECKS, FAILS = [0], []


def check(msg, cond, detail=""):
    CHECKS[0] += 1
    print(("PASS " if cond else "FAIL ") + msg + ("" if cond or not detail else "  -- " + str(detail)[:400]))
    if not cond:
        FAILS.append(msg)


import _bajaj_fsr_fixture as BF                        # noqa: E402  (offline environment first)
from backend.rag import fire_fsr as F                  # noqa: E402
from backend.rag import fire_fsr_render as FR          # noqa: E402
from backend.rag import fire_sections as FS            # noqa: E402
from backend.rag import repo_narrative as RN           # noqa: E402
from backend.rag import fire_evidence as FE            # noqa: E402
from backend.rag import narrative_guard as NG          # noqa: E402
R = BF.R
U = F.USER_FILL


# ═════════════════════════════════════════════════════════════════════════════
print("\nA  pure rules")
# A1 bank readings: labelled account numbers only, exact strings, never a cheque / MICR / IFSC number
cheque = BF.CHEQUE
ev = F.bank_evidence({"chq.pdf": [(1, cheque)]})
check("A1 a cancelled cheque yields ONE labelled account, its digits exact with leading zeroes (a string)",
      len(ev) == 1 and ev[0]["account_number"] == BF.ACCOUNT and isinstance(ev[0]["account_number"], str), ev)
check("A1 the cheque is read as a cancelled cheque by CONTENT, with its IFSC, bank and branch",
      ev and ev[0]["kind"] == "cancelled_cheque" and ev[0]["ifsc"] == "QZCB0000123"
      and "CO-OPERATIVE BANK" in ev[0]["bank_name"] and ev[0]["branch"].upper().startswith("QZPUR MAIN"), ev)
check("A1 the cheque number and the MICR code are recorded apart and never the account",
      ev and ev[0]["cheque_number"] == "000457" and ev[0]["micr"] == "400123002"
      and ev[0]["account_number"] not in ("000457", "400123002", "004567"), ev)
check("A1 the account holder printed above 'Authorised Signatory' is read for the consistency check",
      ev and "QZETA AGRO" in ev[0]["holder"].upper(), ev)
check("A1 a page with a cheque number, MICR, IFSC and customer id but no labelled account yields NO account",
      not F.bank_evidence({"x.pdf": [(1, "QZPUR BANK\nCheque No. 000123\nMICR 400123002\nIFSC QZCB0000123\n"
                                          "Customer ID 99887766\n\"000123\" 400123002: 004567\" 31")]}))
check("A1 a masked / partial account reading is never an account number",
      not F.bank_evidence({"x.pdf": [(1, "A/c No. XXXXXXXX4567\nAccount No. 1234")]}))
check("A1 a grouped reading keeps its digits ('0001 2000 4567 891' -> '000120004567891'), a neighbouring "
      "cheque number is never appended",
      [e["account_number"] for e in F.bank_evidence({"x": [(1, "A/c No. 0001 2000 4567 891\nCheque No. 000457")]})]
      == ["000120004567891"] and [e["account_number"] for e in F.bank_evidence(
          {"x": [(1, "Account No: 0123456789 123456")]})] == ["0123456789"])
_pol_txt = ("POLICY SCHEDULE\nSum Insured: Rs. 10,00,000\nPeriod of Insurance: 01-04-2026 to 31-03-2027\n"
            "Premium: Rs. 2,000\nPremium paid from A/c No. 123456789012")
pol = F.bank_evidence({"pol.pdf": [(1, _pol_txt)]}, {"pol.pdf": "POLICY"})
check("A1 a policy schedule is never a bank ACCOUNT record (read for its financier entries alone)",
      [e for e in pol if e.get("reading") != "financier"] == [], pol)
_sl = F.bank_evidence({"sanction.pdf": [(1, "LETTER OF SANCTION\nAccount No. : 123456789012\nCASH CREDIT: 500000.0\n"
                                           "For Qzpur Co-operative Bank Ltd")]}, {"sanction.pdf": "POLICY"})
check("A1 a document the classifier typed POLICY that does not read as a policy schedule (a bank's sanction "
      "letter) is read by its content: its account and its credit facility",
      [(e["reading"], e.get("account_number")) for e in _sl] == [("account", "123456789012"), ("facility", "123456789012")]
      and _sl[0]["kind"] == "loan_document", _sl)
cert = F.bank_evidence({"letter.txt": [(1, BF.BANK_LETTER)]})
check("A1 a bank certificate (no cheque) yields the account, by content", len(cert) == 1
      and cert[0]["kind"] == "bank_certificate" and cert[0]["account_number"] == BF.ACCOUNT, cert)
inv = F.bank_evidence({"inv.txt": [(1, BF.INVOICE)]})
ch = F.bank_choice(inv, "M/s. " + BF.INSURED)
check("A1 an invoice's supplier bank account is never the insured's (no selection)",
      ch["status"] == "none" and not ch["selected"], ch)
mand = F.bank_evidence({"claim.txt": [(1, "CLAIM FORM\nBank details of the insured\nName of Account Holder: Qzeta "
                                           "Agro Processors Pvt Ltd\nAccount No: 000120004567891\nIFSC: QZCB0000123")]})
check("A1 a claim document's 'bank details of the insured' is a usable record of the insured's account",
      mand and mand[0]["kind"] == "claim_bank_details"
      and F.bank_choice(mand, BF.INSURED)["selected"].get("account_number") == BF.ACCOUNT, mand)
both = F.bank_choice(cert + F.bank_evidence({"chq.pdf": [(1, cheque.replace(BF.ACCOUNT, "000120009999999"))]}),
                     "M/s. " + BF.INSURED)
check("A1 two accounts of the insured: none is chosen, both are named (FSR_BANK_ACCOUNT_CONFLICT)",
      both["status"] == "conflict" and any("FSR_BANK_ACCOUNT_CONFLICT" in n and BF.ACCOUNT in n
                                           and "000120009999999" in n for n in both["notes"]), both)
one = F.bank_choice(ev + inv, "M/s. " + BF.INSURED)
check("A1 the insured's cheque is chosen beside a supplier's invoice account (never 'the first document')",
      one["status"] == "selected" and one["selected"]["account_number"] == BF.ACCOUNT, one)
other_holder = F.bank_choice(F.bank_evidence({"c.pdf": [(1, cheque.replace("FOR QZETA AGRO PROCESSORS PVT LTD",
                                                                          "FOR QZOLAR TRADERS"))]}),
                             "M/s. " + BF.INSURED)
check("A1 an account printed in another name is flagged for confirmation (FSR_BANK_HOLDER_DIFFERS)",
      any("FSR_BANK_HOLDER_DIFFERS" in n for n in other_holder["notes"]), other_holder)

# A2 the place of loss: the case record's, COMPLETED by a claim document's fuller reading of the same place
la = F.loss_address(BF.API_PLACE, [(BF.PLACE, "03-JIR first visit.txt")])
check("A2 a partial case-record place of loss is completed from the JIR's fuller reading of the same place",
      la["value"] == BF.PLACE and "completed" in la["basis"] and not la["notes"], la)
la2 = F.loss_address(BF.API_PLACE, [("Plot 7, Qzmarg Warehousing Complex, Qzkheda 401209", "claim form")])
check("A2 a claim document placing the loss ELSEWHERE never replaces the case record's value: both kept, named",
      la2["value"] == BF.API_PLACE and any("FSR_LOSS_ADDRESS_CONFLICT" in n and "Qzkheda" in n
                                            for n in la2["notes"]), la2)
la3 = F.loss_address("Plot 12, Qzpur Industrial Estate, Qzpur", [("Plot 14, Qzpur Industrial Estate, Qzpur 400701", "x")])
check("A2 another plot of the same estate is a DIFFERENT premises (never a completion)",
      la3["value"].startswith("Plot 12") and la3["notes"], la3)
check("A2 no case-record place: the claim documents' reading", F.loss_address("", [(BF.PLACE, "jir")])["value"] == BF.PLACE)

# A3 PIN: the place's own; the risk location's only for the same premises
check("A3 the PIN printed in the place of loss", F.pin_code(BF.PLACE, "")["value"] == "400701")
pc = F.pin_code("Plot 12, Qzpur Industrial Estate, Qzpur", "Plot 12, Qzpur Industrial Estate, Qzpur 400701")
check("A3 no PIN in the place of loss: the risk location's, the same premises", pc["value"] == "400701"
      and "risk location" in pc["basis"], pc)
pc2 = F.pin_code("Plot 12, Qzpur Industrial Estate, Qzpur", "Plot 14, Qzpur Industrial Estate, Qzpur 400701")
check("A3 a risk location on another plot never lends its PIN (left for the surveyor, named)",
      pc2["value"] == "" and any("FSR_PIN_UNRESOLVED" in n for n in pc2["notes"]), pc2)
pc3 = F.pin_code("Plot 12, Qzpur Industrial Estate, Qzpur", "B-14, Qz Commercial Complex, New Delhi 110020")
check("A3 an unrelated address's PIN (the registered office) is never copied", pc3["value"] == "", pc3)
check("A3 a risk location with no PIN leaves the PIN to the surveyor",
      F.pin_code("Plot 12, Qzpur Industrial Estate, Qzpur", "Plot 12, Qzpur Industrial Estate, Qzpur")["value"] == "")

# A4 section-wise Sum Insured: every scheduled category, hierarchy kept, sub-limits / total row never added
sched = copy.deepcopy(BF.POLICY_STRUCTURE["sum_insured_rows"])
st = F.si_table({"_fire_property_schedule": json.dumps(sched)})
descs = [r["description"] for r in st["rows"]]
check("A4 every scheduled category in the policy's order, the printed TOTAL line never a row",
      descs == ["Section I - Material Damage", "Building", "Plant and Machinery", "of which Rooftop Solar Plant",
                "Stocks of rice, pulses and packing material", "Furniture, Fixtures and Fittings"], descs)
check("A4 the sub-limit is not counted; the components add up to the policy's own printed total",
      [r["counted"] for r in st["rows"]] == [False, True, True, False, True, True]
      and st["total"] == "4,10,00,000" and "printed total" in st["total_basis"] and not st["notes"], st)
bad = copy.deepcopy(sched)
bad[-1]["amount"] = "5,00,00,000"
st2 = F.si_table({"_fire_property_schedule": json.dumps(bad)})
check("A4 a printed total the rows do not reproduce is shown and NAMED, never repaired",
      st2["total"] == "5,00,00,000" and any("FSR_SI_TOTAL_MISMATCH" in n and "4,10,00,000" in n for n in st2["notes"]), st2)
st3 = F.si_table({"_fire_property_schedule": json.dumps([r for r in sched if not F.norm_label(r["description"]).startswith("total")])})
check("A4 no printed total: the arithmetic of the counted rows only (a sub-limit never added)",
      st3["total"] == "4,10,00,000" and "sum of the scheduled" in st3["total_basis"], st3)
check("A4 no generic Stocks / Building / FFF / Other row is invented for a policy that does not print them",
      [r["description"] for r in F.si_table({"_fire_property_schedule": json.dumps(
          [{"description": "Stock of garments", "amount": "25,00,000", "level": 1}])})["rows"]] == ["Stock of garments"])

# A5 damage remarks: each item to the ONE category it belongs to; uncertain ones named, never forced
rows = st["rows"]
items = [{"item": "Rice bags", "quantity": "40 Nos.", "condition": "Found wet", "category": "Godown stock"},
         {"item": "Roof sheets of the inverter room", "quantity": "6 Nos.", "condition": "Displaced"},
         {"item": "Solar inverter 50 kW", "condition": "Burnt internally"},
         {"item": "Office furniture", "condition": "Water damaged"},
         {"item": "Wall of the godown", "condition": "Cracked", "verification_status": "NOT_PHYSICALLY_VERIFIED"},
         {"item": "Rice polishing machine motor", "condition": "Submerged"}]
dm = F.damage_remarks(rows, items)
rem = {rows[i]["description"]: t for i, t in dm["remarks"].items()}
check("A5 stock goes to Stocks (never Building)", "Rice bags" in rem.get("Stocks of rice, pulses and packing material", "")
      and "Rice bags" not in rem.get("Building", ""), rem)
check("A5 roof sheets / a wall go to Building (never Plant & Machinery), a reported condition says so",
      "Roof sheets" in rem.get("Building", "") and "Wall of the godown" in rem.get("Building", "")
      and "(reported; not physically verified)" in rem.get("Building", "")
      and "Roof sheets" not in rem.get("Plant and Machinery", ""), rem)
check("A5 a solar inverter goes to the scheduled rooftop solar plant row (the most specific), never Building",
      "Solar inverter" in rem.get("of which Rooftop Solar Plant", "") and "Solar inverter" not in rem.get("Building", ""), rem)
check("A5 a machine motor goes to Plant and Machinery", "motor" in rem.get("Plant and Machinery", "").lower(), rem)
check("A5 furniture goes to the FFF row", "Office furniture" in rem.get("Furniture, Fixtures and Fittings", ""), rem)
dm2 = F.damage_remarks([r for r in rows if "Furniture" not in r["description"]], items[3:4])
check("A5 furniture with no FFF row in the schedule is NOT forced into Stocks: named for the surveyor",
      not dm2["remarks"] and dm2["unmapped"] == ["Office furniture"]
      and any("FSR_SI_REMARK_UNMAPPED" in n for n in dm2["notes"]), dm2)
check("A5 a category the policy schedules with no affected item carries no remark",
      not rem.get("Section I - Material Damage") and set(rem) <= {r["description"] for r in rows})
dm3 = F.damage_remarks([{"description": "Plant & Machinery - Block A", "kind": "item", "level": 1},
                        {"description": "Plant & Machinery - Block B", "kind": "item", "level": 1}],
                       [{"item": "Compressor", "condition": "Damaged"}])
check("A5 an item fitting two scheduled rows equally is named, never assigned", not dm3["remarks"]
      and dm3["unmapped"] == ["Compressor"], dm3)

# A6 the issue date is India's
from datetime import datetime, timezone                 # noqa: E402
check("A6 the issue date is taken in Asia/Kolkata (UTC 20:00 on 01-11 is 02-11 in India)",
      F.issue_date(datetime(2026, 11, 1, 20, 0, tzinfo=timezone.utc)) == "02-11-2026")

# A7 the composer over a synthetic field set: API values, the template insurer, manual placeholders
def comp(raw, prov, hdr=None, issue="02-11-2026"):
    return F.compose({"raw_fields": raw, "field_provenance": prov, "header_overrides": hdr or {}, "issue_date": issue})
api_keys = ("insured", "insurer", "insurer_claim_no", "policy_no", "type_of_policy", "policy_period", "date_of_loss",
            "date_of_intimation", "date_of_appointment", "date_of_survey", "location_of_loss", "md_intimated_loss",
            "held_in_presence_of")
raw0 = dict(BF.API, ref_no="SYN/FIRE/BJ/0001", _fire_property_schedule=json.dumps(sched),
            fire_risk_location="PLOT 12, QZPUR INDUSTRIAL ESTATE, PHASE-II, QZPUR 400701",
            fire_policy_occupancy="Grain processing and packing unit")
prov0 = {k: {"source": "website_api"} for k in api_keys}
m0 = comp(dict(raw0), copy.deepcopy(prov0))
v0 = m0["values"]
check("A7 the insurance company is the template's (Bajaj General Insurance Limited), whatever insurer the API names",
      v0["insurance_company"] == "Bajaj General Insurance Limited" and BF.INSURER not in json.dumps(v0))
check("A7 claim number, dates of loss / intimation, policy number / type from the case record",
      (v0["claim_no"], v0["date_of_loss"], v0["date_of_intimation"], v0["policy_no"], v0["policy_type"]) ==
      ("QZ-CLM-2026-0042", "20-07-2026", "21-07-2026", BF.POLICY_NO, "Standard Fire and Special Perils Policy"), v0)
check("A7 the policy period split into its start and end dates",
      m0["period"] == {"start": "01-04-2026", "end": "31-03-2027"}, m0["period"])
check("A7 the SURVEYOR's contact person and number are the template's standard values (never the insured's "
      "loss contact)", (v0["contact_person"], v0["contact_number"]) == (F.CONTACT_PERSON, F.CONTACT_NUMBER)
      == ("Akg Surveyors", "011-26190298"), v0)
check("A7 the appointment date is the case record's survey date (never its date_of_appointment, the legacy name "
      "of the intimation date)", v0["appointment_date"] == "25-07-2026", v0["appointment_date"])
check("A7 the insured's claimed amount is the case record's ESTIMATED loss", v0["claimed_amount"] == "Rs. 18,50,000")
check("A7 the risk location prints in natural title case with its identifiers kept (Phase-II, the PIN)",
      v0["risk_location"] == "Plot 12, Qzpur Industrial Estate, Phase-II, Qzpur 400701", v0["risk_location"])
manual = ("salvage", "endorsements")
check("A7 the surveyor's own entries stay the red placeholder until filled (no salvage, endorsement or "
      "underinsurance is ever composed)", all(v0[k] == U for k in manual)
      and m0["received_date"] == U and m0["adequacy"] == ["", "", "", ""]
      and not m0["var"]["rows"] and not m0["adjustment"]["rows"] and m0["adjustment"]["net"] == ["", ""], m0)
check("A7 the template's standard wording: Cause of Loss, the surveyor's name 'Akg Surveyors'",
      v0["cause"] == F.CAUSE_TEXT == "The insured attributed the loss to rain and flooding during a cyclone."
      and m0["surveyor_name"] == "Akg Surveyors", (v0["cause"], m0["surveyor_name"]))
check("A7 liability: the documented peril, 'during the policy period' (the loss date inside it), the applicable "
      "excess the surveyor's while no provision is decided",
      v0["liability_comment"] == F.LIABILITY_TEXT.format(cause="storm and water inundation",
                                                         period=" during the policy period", excess="Rs. " + U),
      v0["liability_comment"])
check("A7 dead stock: the standard allowance sentence, its percentage the surveyor's while no applicable excess "
      "states one; the remark: the standard two paragraphs, Net Adjusted Loss and mail date the surveyor's",
      v0["dead_stock"] == F.DEAD_STOCK_TEXT.format(pct=U)
      and v0["overall_remark"].count(U) == 3 and "admissible." not in v0["overall_remark"]
      and "consent on same" not in v0["overall_remark"], (v0["dead_stock"], v0["overall_remark"]))
check("A7 no bank document: bank rows, CC limit and hypothecation clause are the surveyor's",
      all(v0[k] == U for k in ("bank_name", "bank_account_no", "bank_branch", "cc_limit", "hypothecation_clause")), v0)
check("A7 the voucher prints by default, unexecuted: claim / policy number and the date of loss filled, no "
      "settlement amount or property (never the estimate / SI / reserve)",
      m0["voucher"]["include"] is True and m0["voucher"]["amount"] == "" and m0["voucher"]["loss"] == ""
      and m0["voucher"]["date"] == "20-07-2026"
      and m0["voucher"]["claim_no"] == "QZ-CLM-2026-0042" and m0["voucher"]["policy_no"] == BF.POLICY_NO, m0["voucher"])
check("A7 the Survey Report Date is the issue date given at generation (both places print one value)",
      m0["date"] == "02-11-2026")
check("A7 a header date (the surveyor's) is kept", comp(dict(raw0), copy.deepcopy(prov0), {"date": "05-11-2026"})["date"]
      == "05-11-2026")
typed = dict(raw0, bfsr_liability_comment="Liability under Section I subject to policy terms.",
             bfsr_var_rows=json.dumps([{"description": "Stock as per books", "amount": "52,00,000", "remark": ""}]),
             bfsr_salvage="Rs. 15,000 (wet rice bags)", bfsr_voucher_print="No")
mt = comp(typed, dict(copy.deepcopy(prov0), bfsr_liability_comment={"source": "manual"}))
check("A7 the surveyor's manual entries print exactly as typed; a voucher excluded is excluded",
      mt["values"]["liability_comment"] == "Liability under Section I subject to policy terms."
      and mt["values"]["salvage"] == "Rs. 15,000 (wet rice bags)" and mt["var"]["rows"][0]["amount"] == "52,00,000"
      and mt["voucher"]["include"] is False, mt["values"])
ins_risk = comp(dict(raw0, fire_risk_location=BF.INSURER_OFFICE, insurer=BF.INSURER + "\n" + BF.INSURER_OFFICE),
                copy.deepcopy(prov0))
check("A7 the insurer's office is never printed as the risk location (named for the surveyor)",
      ins_risk["values"]["risk_location"] == U and any("FSR_RISK_LOCATION_REVIEW" in n for n in ins_risk["notes"]),
      ins_risk["values"]["risk_location"])
no_api = {k: v for k, v in raw0.items() if k not in ("insurer_claim_no", "date_of_loss", "held_in_presence_of",
                                                     "md_intimated_loss")}
mn = comp(no_api, {k: v for k, v in copy.deepcopy(prov0).items() if k in no_api})
check("A7 a value the case record does not hold is the surveyor's (placeholder), never invented",
      all(mn["values"][k] == U for k in ("claim_no", "date_of_loss", "claimed_amount"))
      and mn["values"]["contact_person"] == F.CONTACT_PERSON, mn["values"])
mna = comp({k: v for k, v in raw0.items() if k != "date_of_survey"},
           {k: v for k, v in copy.deepcopy(prov0).items() if k != "date_of_survey"})
check("A7 no survey date on the case record: the appointment date is the surveyor's (no document's date in its place)",
      mna["values"]["appointment_date"] == U, mna["values"]["appointment_date"])

# A8 the template's own labels: every single-value row the composer fills exists in the template
import docx                                             # noqa: E402
tpl = docx.Document(FR.TEMPLATE)
labels = {F.norm_label(r.cells[0].text) for r in tpl.tables[0].rows}
want = [lbl for lbl, _ in F.PART1 + F.BANK + F.POLICY + F.SURVEY + F.TAIL + F.CLOSE]
check("A8 every label the model fills is a row of the reference template (and none is missing)",
      all(F.norm_label(lbl) in labels for lbl in want), [lbl for lbl in want if F.norm_label(lbl) not in labels])
tpl_text = "\n".join(c.text for r in tpl.tables[0].rows for c in r.cells)
check("A8 the reference template is the user's Cyclone-Arnab.docx, unchanged",
      Path(FR.TEMPLATE).read_bytes() == (ROOT / "Cyclone-Arnab.docx").read_bytes()
      if (ROOT / "Cyclone-Arnab.docx").exists() else "Cyclone Fani" in tpl_text)

# A9 negatives of the specification on the composer
reg = dict(raw0, insured="M/s. " + BF.INSURED + "\n" + BF.REG_OFFICE)
reg.pop("location_of_loss", None)
mr = comp(reg, {k: v for k, v in copy.deepcopy(prov0).items() if k != "location_of_loss"})
check("A9 the insured's registered office is never the place of loss (no evidence -> the surveyor's), and its PIN "
      "is never borrowed", mr["values"]["loss_address"] == U and mr["values"]["pin_code"] != "110020"
      and "110020" not in mr["values"]["pin_code"], (mr["values"]["loss_address"], mr["values"]["pin_code"]))
ne_items = [{"item": "Roof sheets of processing hall", "quantity": "6 Nos."},
            {"item": "Motor of rice polishing machine", "quantity": "1 No."},
            {"item": "Rice bags", "quantity": "40 Nos."}]
ne_full = ("During our inspection on 25-07-2026, 40 bags of rice were found wet, 6 roof sheets of the processing "
           "hall were displaced, and the 15 HP motor of the rice polishing machine was found submerged.")
check("A9 Nature & Extent describing every affected item and its quantity raises nothing",
      F.nature_extent_gaps(ne_full, ne_items) == [], F.nature_extent_gaps(ne_full, ne_items))
gaps = F.nature_extent_gaps("During our inspection, 40 bags of rice were wet and the polishing machine's motor was "
                            "submerged. Roof sheets of the hall were displaced.", ne_items)
check("A9 a missing technical fact is FLAGGED (an item's recorded quantity not stated), never rewritten",
      gaps == ["the recorded quantity of 'Roof sheets of processing hall' (6 Nos.) is not stated"], gaps)
gaps = F.nature_extent_gaps("During our inspection, 40 bags of rice were found wet.", ne_items)
check("A9 an affected item the Nature & Extent never describes is named",
      len(gaps) == 2 and all("is not described" in g for g in gaps), gaps)
check("A9 no narrative yet (the placeholder) raises nothing", F.nature_extent_gaps(U, ne_items) == [])
src_rows = json.dumps([{"item": "Rice bags", "quantity": "40 Nos.", "condition": "found wet",
                        "source_document": "03-JIR first visit.txt"},
                       {"item": "Roof sheets of processing hall", "quantity": "6 Nos.", "condition": "displaced",
                        "source_document": "03-JIR first visit.txt"}])
short = "During our inspection, 40 bags of rice were found wet."
mg = comp(dict(raw0, fire_item_rows_source=src_rows, fire_nature_extent=short),
          dict(copy.deepcopy(prov0), fire_nature_extent={"source": "repo:narrative"}))
check("A9 the composer names the gap to the surveyor (FSR_NATURE_EXTENT_INCOMPLETE) and prints the text as written",
      any(n.startswith("FSR_NATURE_EXTENT_INCOMPLETE") and "Roof sheets" in n for n in mg["notes"])
      and mg["values"]["nature_extent"] == short, (mg["notes"], mg["values"]["nature_extent"]))


# ═════════════════════════════════════════════════════════════════════════════
print("\nB  the narrative contract")
import hashlib                                           # noqa: E402
_h = lambda s: hashlib.sha256(s.encode("utf-8")).hexdigest()
gold = json.loads((ROOT / "tools" / "fixtures" / "bajaj_fire_fsr" / "ila_prompt_golden.json").read_text(encoding="utf-8"))
# B1 reconciliation: d25aab57438a4b521b893433e3dda91e5f9d493d only.
# All other ILA hashes and existing B1/B2/B3 rules remain frozen.
_B1_APPROVED_CIRCUMSTANCES_SHA256 = 'b1c246e514fb3362de6b743f8753a1c32532e9014fe5fd7990227c7ea38552e1'
_B1_FSR_PROMPTS = {'_p_fsr_circumstances': (['- Date of loss: 20-07-2026\n- Location of loss: Plot 12, Qzpur\nSTATEMENT(S) ON RECORD ...'], 'ad322afd8def8ae49ac17b406fb1ba8f1a545060174df1cb0082ec5c4ccb87c3'), '_p_fsr_nature': (['- Date of loss: 20-07-2026\n- Location of loss: Plot 12, Qzpur\nSTATEMENT(S) ON RECORD ...'], '49224b167797d2d7bb8790143041ec5c36d6889c115e2edc308c98450068266b'), '_p_fsr_nature_of_business': (['- Date of loss: 20-07-2026\n- Location of loss: Plot 12, Qzpur\nSTATEMENT(S) ON RECORD ...', 'Fire', 'fire_fsr'], '22b13037a0ed805b4d94d73acd910dda796838fd6edbfefa585e471f28fb691f'), '_p_fsr_water_level': (['- Date of loss: 20-07-2026\n- Location of loss: Plot 12, Qzpur\nSTATEMENT(S) ON RECORD ...', 'Fire', 'fire_fsr'], 'd85a2ae575d1778c8aea301ff98f53ca860cb91501696c64904b2b592eb1aa9b'), '_p_fire_circumstances': (['- Date of loss: 20-07-2026\n- Location of loss: Plot 12, Qzpur\nSTATEMENT(S) ON RECORD ...', 'Fire', 'fire_fsr'], 'ad322afd8def8ae49ac17b406fb1ba8f1a545060174df1cb0082ec5c4ccb87c3'), '_p_fire_nature': (['- Date of loss: 20-07-2026\n- Location of loss: Plot 12, Qzpur\nSTATEMENT(S) ON RECORD ...', 'Fire', 'fire_fsr'], '49224b167797d2d7bb8790143041ec5c36d6889c115e2edc308c98450068266b'), '_p_fire_pp_cause': (['- Date of loss: 20-07-2026\n- Location of loss: Plot 12, Qzpur\nSTATEMENT(S) ON RECORD ...', 'Fire', 'fire_fsr'], 'cd263def3e2bb383acea333d0c60fdf09cfbd82abc887de8c4a5da077d49a782'), '_p_fire_observations': (['- Date of loss: 20-07-2026\n- Location of loss: Plot 12, Qzpur\nSTATEMENT(S) ON RECORD ...', 'Fire', 'fire_fsr'], '0a3303d58cc4cfb047b9040cc38aa1bfda6a77d562f4b545ad80910322868daf'), '_p_fire_eyewitness': (['- Date of loss: 20-07-2026\n- Location of loss: Plot 12, Qzpur\nSTATEMENT(S) ON RECORD ...', 'Fire', 'fire_fsr'], 'c4d0bd706875ed7b67c68ab8852c704deceb4aee43b658d6a36688f451580cc9'), '_p_fire_semantic': (['- Date of loss: 20-07-2026\n- Location of loss: Plot 12, Qzpur\nSTATEMENT(S) ON RECORD ...', 'Fire', 'fire_fsr'], '4e72387cf94f802ee240a4945f8480a805ce6fedbf9dbfa52d54c72cb5a0647b'), '_p_fire_construction': (['- Date of loss: 20-07-2026\n- Location of loss: Plot 12, Qzpur\nSTATEMENT(S) ON RECORD ...', 'Fire', 'fire_fsr'], '41e5fa2ae6b8395f586404e114fba345608a6f610381b1b5b44f941ea36bdad2'), '_p_fire_news_police': (['- Date of loss: 20-07-2026\n- Location of loss: Plot 12, Qzpur\nSTATEMENT(S) ON RECORD ...', 'Fire', 'fire_fsr'], 'a6391a4b34568ac95a01dbcbfe64fca8c545b886f7459375d06e6c25d58ee275')}

def _b1_ila_mismatches(module, checkpoint):
    expected = dict(checkpoint["prompts"])
    expected["_p_fire_circumstances"] = _B1_APPROVED_CIRCUMSTANCES_SHA256
    return [name for name, digest in expected.items()
            if _h(getattr(module, name)(checkpoint["facts"], "Fire", "ila")) != digest]

def _b1_fsr_mismatches(module):
    return [name for name, (args, digest) in _B1_FSR_PROMPTS.items()
            if _h(getattr(module, name)(*args)) != digest]

diff_p = _b1_ila_mismatches(RN, gold)
check("B1 all ILA checkpoint hashes retained except the exact approved d25aab5 circumstances guidance",
      not diff_p, diff_p)
diff_fsr = _b1_fsr_mismatches(RN)
check("B1 all original FSR-specific prompts and FSR-depth dispatch outputs remain byte-identical",
      not diff_fsr, diff_fsr)
check("B1 the Fire evidence rule and the global rules are unchanged for the ILA",
      _h(RN._FIRE_EVIDENCE_RULE) == gold["fire_evidence_rule"] and _h(RN._global_rules("ila")) == gold["global_rules_ila"]
      and _h(RN._global_rules("fsr")) == gold["global_rules_fsr"])
head_src = subprocess.run(["git", "show", "HEAD:backend/rag/repo_narrative.py"], cwd=str(ROOT),
                          capture_output=True, text=True, encoding="utf-8").stdout
if "_p_fire_circumstances" in head_src:          # live HEAD as well, where its history is at hand
    spec = importlib.util.spec_from_loader("_rn_head", loader=None)
    head = importlib.util.module_from_spec(spec)
    exec(compile(head_src, "repo_narrative@HEAD", "exec"), head.__dict__)
    check("B1 ... and to the repository's HEAD",
          all((_h(getattr(RN, f)(gold["facts"], "Fire", "ila")) == _B1_APPROVED_CIRCUMSTANCES_SHA256
             if f == "_p_fire_circumstances" else
             getattr(RN, f)(gold["facts"], "Fire", "ila") == getattr(head, f)(gold["facts"], "Fire", "ila"))
              for f in gold["prompts"]))
fsr_c = RN._p_fire_circumstances("FACTS", "Fire", RN.FIRE_FSR_DEPTH)
check("B2 the FSR's Circumstances prompt: a FINAL SURVEY REPORT, the attributed statement summary (no "
      "separate statement section), each speaker apart, never word for word",
      "FINAL SURVEY REPORT" in fsr_c and "NO separate statement section" in fsr_c and "never merge several speakers"
      in fsr_c and "never copy a statement sentence word for word" in fsr_c and "Immediate Loss Advice" not in fsr_c)
check("B2 the FSR evidence rule differs from the ILA's ONLY in its statement sentence",
      RN._FIRE_FSR_EVIDENCE_RULE.replace(RN._FSR_STMT_NEW, RN._FSR_STMT_OLD) == RN._FIRE_EVIDENCE_RULE
      and "full statement is quoted in its own section" not in RN._FIRE_FSR_EVIDENCE_RULE)
fsr_n = RN._p_fire_nature("FACTS", "Fire", RN.FIRE_FSR_DEPTH)
check("B2 the FSR's Nature & Extent asks for every item's specification, quantity, condition, verification, "
      "testing, repair / replacement and later inspections -- never the remark column's one-liners",
      all(w in fsr_n for w in ("specification", "quantity", "verification status", "testing", "replacement",
                               "later", "never reduce this section to a list")), fsr_n[:200])
check("B2 the FSR's Circumstances prompt: plain everyday English (never the stiff record-keeping phrases) and "
      "the OPENING with the recorded water height in the template's own words, never an estimated one",
      "plain, simple, everyday English" in fsr_c and "professional surveyor prose" not in fsr_c
      and "'It was reported that the water level in and around the premises reached approximately" in fsr_c
      and "resulting in" in fsr_c and "never estimate one" in fsr_c and "'is recorded as having'" in fsr_c, fsr_c[:400])
check("B2 the FSR asks no model for its Cause of Loss (the template's standard sentence): no cause job, no cause "
      "in the FSR's guarded prose; the ILA's cause prompt unchanged at its own depth",
      "fire_pp_cause" not in F.NARRATIVE_KEYS and "fire_pp_cause" not in F.PROSE_KEYS
      and "fire_pp_cause" not in NG.FIRE_FSR_GUARD_ORDER and not hasattr(RN, "_p_fsr_cause")
      and "Immediate Loss Advice" in RN._p_fire_pp_cause("FACTS", "Fire", "ila"))
check("B2 the FSR runs under the FSR terminology rules (no 'ILA' / 'LOR')", RN._global_rules(RN.FIRE_FSR_DEPTH)
      == RN._global_rules("fsr"))
wl = RN._p_fsr_water_level("FACTS", "Fire")
check("B3 the water-level prompt: exact value and unit, basis, never a depth from a photograph, never 'Nil' "
      "unrecorded, strict JSON", all(w in wl for w in ("EXACTLY", "photograph", "'Nil'", "STRICT JSON", "derived")))
pk = FS.evidence_pack({"jir.txt": [(1, BF.JIR1)], "fire.txt": [(1, "The fire tender sprayed water to douse "
                                                                 "the fire in the store.")],
                       "pol.txt": [(1, "Flood, inundation and water damage are covered perils.")]},
                      {"jir.txt": "JIR", "pol.txt": "POLICY"})
check("B3 water-level evidence by CONTENT: the JIR's water marks; 'water' used to douse a fire is none; a "
      "policy's flood wording never", [r["document"] for r in pk["water"]] == ["jir.txt"], pk.get("water"))
check("B3 the Fire ILA's sections are unchanged (construction / media / police only)",
      FS.SECTION_KEYS == ("fire_construction", "fire_newspaper_police_report") and NG.SECTION_RULE_KEYS == FS.SECTION_KEYS)
pkg = {"chronology": [], "statements": [], "survey": {}, "inventory": [], "visits": [
    {"display": "25-07-2026"}, {"display": "06-08-2026"}], "conflicts": []}
check("B4 the evidence package reads the ILA's responsibility unchanged; the FSR's own with fsr=True "
      "(visit-wise findings inside Nature & Extent)",
      FE.RESPONSIBILITY["fire_nature_extent"] in FE.render(pkg, "fire_nature_extent")
      and FE.RESPONSIBILITY_FSR["fire_nature_extent"] in FE.render(pkg, "fire_nature_extent", fsr=True)
      and "never retell it here" in FE.render(pkg, "fire_nature_extent")
      and "During our first visit on" in FE.render(pkg, "fire_nature_extent", fsr=True))
check("B5 the profile: its own narrative keys, its own asset marker, the ILA's untouched",
      R._narrative_keys("FSR", "Fire") == F.NARRATIVE_KEYS and R.narrative_marker("FSR", "Fire") == "bfsr-n2:FSR"
      and R.narrative_marker("ILA", "Fire") == "fire-n8:ILA" and R._narrative_keys("ILA", "Fire")
      == R._FIRE_ILA_NARRATIVE_KEYS and NG.prose_keys("ILA", "Fire") == NG.GUARDED_KEYS)
from backend.rag.report_schema import get_schema, CATEGORY_TREE   # noqa: E402
try:
    get_schema("Fire", "FSR", "Fire")
    refused = False
except ValueError:
    refused = True
check("B5 a Fire FSR that does not name the template is refused (never a guessed insurer layout)",
      refused and CATEGORY_TREE["Fire"]["report_types"]["FSR"]["sub_types"] == ["Bajaj General"])
from backend.rag.field_cache import REPORT_SPECIFIC_FIELDS   # noqa: E402
check("B5 the FSR's keys are never common cache data (a cleared manual field cannot come back)",
      set(F.MANUAL_KEYS) | set(F.DERIVED_KEYS) | {"fsr_nature_of_business", "fsr_water_level"} <= REPORT_SPECIFIC_FIELDS)


# ═════════════════════════════════════════════════════════════════════════════
print("\nC  the REAL path (upload -> ingestion -> prefetch -> narrative -> generation -> DOCX + PDF)")
ROUTER = BF.ROUTER

# C1 first-time: every document at once
sid_a = BF.fresh_sid("bfsr_batch")
BF.write_api(sid_a)
BF.upload_docs(sid_a, BF.ALL)
n0 = len(ROUTER.calls)
pf = BF.read(sid_a)
check("C1 the Builder's read of a prepared case: ready, the FSR narrative named missing, NOTHING paid",
      pf.get("status") == "ready" and pf.get("narrative_status") == "missing" and len(ROUTER.calls) == n0,
      (pf.get("status"), pf.get("narrative_status"), ROUTER.calls[n0:]))
BF.prepare(sid_a)
kinds = ROUTER.calls[n0:]
check("C1 the explicit preparation writes the FSR narrative once: statement, circumstances, nature & extent, "
      "semantic facts, nature of business, water level (no cause -- the template's sentence --, no ILA section, "
      "no observations)",
      sorted(kinds) == sorted(["narrative:statement", "narrative:fsr_circumstances", "narrative:fsr_nature_extent",
                               "narrative:fire_semantic", "narrative:fsr_nature_of_business",
                               "narrative:fsr_water_level"]), kinds)
reqs = {k: (p, mt) for k, p, _c, mt, _s in ROUTER.requests[n0:]}
circ_req = reqs.get("narrative:fsr_circumstances", ("", 0))[0]
check("C1 the Circumstances request carries the statement on record and the evidence package (Fire quality)",
      "STATEMENT(S) ON RECORD" in circ_req and "EVIDENCE PACKAGE" in circ_req and "knee deep" in circ_req)
check("C1 the FSR sections get the FSR budget (never lower than the ILA's)",
      reqs.get("narrative:fsr_nature_extent", ("", 0))[1] >= 3200, reqs.get("narrative:fsr_nature_extent", ("", 0))[1])
n1 = len(ROUTER.calls)
pf2 = BF.prepare(sid_a)
for _ in range(3):
    BF.read(sid_a)
check("C1 a second preparation and repeated reads pay nothing (the marked asset is reused)",
      len(ROUTER.calls) == n1 and pf2.get("narrative_status") == "ready", ROUTER.calls[n1:])
gen_a = BF.generate(sid_a)
check("C1 generation and both renders make ZERO provider calls", len(ROUTER.calls) == n1, ROUTER.calls[n1:])
check("C1 zero network attempts, zero unscripted prompts", BF.INC.FX.NET["calls"] == 0 and not ROUTER.unknown,
      ROUTER.unknown)
m, v = gen_a["model"], gen_a["model"].get("values") or {}
check("C1 the case record's values print in their rows", (v.get("claim_no"), v.get("date_of_loss"),
                                                           v.get("date_of_intimation"), v.get("policy_no")) ==
      ("QZ-CLM-2026-0042", "20-07-2026", "21-07-2026", BF.POLICY_NO), v)
check("C1 the appointment date is the case record's survey date (25-07-2026) -- never the appointing mail's own "
      "date (22-07-2026) or the case record's intimation date",
      v.get("appointment_date") == "25-07-2026", v.get("appointment_date"))
check("C1 the bank details from the cancelled cheque: name, EXACT account number, branch",
      v.get("bank_account_no") == BF.ACCOUNT and "Co-Operative Bank" in v.get("bank_name", "")
      and v.get("bank_branch") == "Qzpur Main Branch" and v.get("cc_limit") == U, v)
check("C1 the place of loss: the case record's partial value completed from the JIR, with its PIN",
      v.get("loss_address") == BF.PLACE and v.get("pin_code") == "400701", (v.get("loss_address"), v.get("pin_code")))
check("C1 the risk location is the policy's insured premises -- never the insurer's office or the insured's "
      "registered office", v.get("risk_location") == "Plot 12, Qzpur Industrial Estate, Phase-II, Qzpur 400701"
      and "Andheri" not in v.get("risk_location", "") and "New Delhi" not in v.get("risk_location", ""), v.get("risk_location"))
check("C1 occupancy as the policy prints it; nature of business from the evidence (not the occupancy line copied)",
      v.get("occupancy") == "Grain processing and packing unit" and "grain processing and packing"
      in v.get("nature_of_business", "") and v.get("nature_of_business") != v.get("occupancy"), v)
si = m.get("si") or {}
si_d = {r["description"]: r for r in si.get("rows") or []}
check("C1 the section-wise Sum Insured: every scheduled category with its exact figure, the sub-limit marked, "
      "the policy's own total", len(si.get("rows") or []) == 6 and si_d.get("Building", {}).get("amount")
      == "2,00,00,000" and si_d.get("Plant and Machinery", {}).get("amount") == "1,50,00,000"
      and si_d.get("Furniture, Fixtures and Fittings", {}).get("amount") == "10,00,000"
      and si.get("total") == "4,10,00,000" and any("(sub-limit)" in d for d in si_d), list(si_d))
check("C1 damage remarks: roof sheets under Building, the motor under Plant and Machinery, rice under Stocks; "
      "the undamaged FFF row carries none", "Roof sheets" in si_d.get("Building", {}).get("remark", "")
      and "Motor" in si_d.get("Plant and Machinery", {}).get("remark", "")
      and "Rice bags" in si_d.get("Stocks of rice, pulses and packing material", {}).get("remark", "")
      and not si_d.get("Furniture, Fixtures and Fittings", {}).get("remark"), {k: r.get("remark") for k, r in si_d.items()})
circ = v.get("circumstances", "")
check("C1 Circumstances: the chronology AND every material statement fact, attributed to its maker "
      "(2:30 AM, the shutter, the proprietor informed, bags shifted, knee deep, the night guard's account)",
      all(w in circ for w in ("19-07-2026", "The plant manager stated", "2:30 AM", "main shutter", "proprietor",
                              "upper racks", "knee deep", "night guard", "1:45 AM")), circ)
check("C1 no separate statement section and no verbatim statement copy in the report",
      "Statement of eyewitness" not in gen_a["docx"] and "Quote" not in gen_a["docx"]
      and "I noticed water entering" not in gen_a["docx"])
ne = v.get("nature_extent", "")
check("C1 Nature & Extent: every item with quantity, specification, condition and verification, AND the second "
      "visit's findings and the consolidated position (55 bags, the failed winding)",
      all(w in ne for w in ("40 bags", "6 roof sheets", "15 HP", "insulation", "second visit", "55 bags",
                            "rewinding")) and ne != "\n".join(r.get("remark", "") for r in si.get("rows") or []), ne)
check("C1 Cause: the template's standard sentence; Circumstances OPEN with the grounded water height in the "
      "template's words", v.get("cause") == F.CAUSE_TEXT and circ.startswith(
          "It was reported that the water level in and around the premises reached approximately 2 feet"),
      (v.get("cause"), circ[:160]))
wlv = v.get("water_level", "")
check("C1 Water level: 2 feet as observed (water marks, our survey) and 'knee deep' as reported -- each apart, "
      "the unit as recorded, nothing converted", "2 feet" in wlv and "water marks" in wlv and "knee deep" in wlv
      and "The plant manager stated" in wlv and not re.search(r"\b0\.6\d?\s*m", wlv), wlv)
wrec = json.loads((gen_a["report"].get("raw_fields") or {}).get("fsr_water_level_facts") or "{}")
check("C1 the water-level fact is GROUNDED on its own quote in the JIR",
      wrec.get("status") == "ok" and any(f.get("grounded") for f in wrec.get("facts") or []), wrec)
check("C1 the insured's claimed amount is the case record's estimated loss; the different formal claim is "
      "named for the surveyor, never printed in its place", v.get("claimed_amount") == "Rs. 18,50,000"
      and "16,80,000" not in gen_a["docx"] and any("FSR_CLAIM_AMOUNT_DIFFERS" in n for n in m.get("notes") or []))
check("C1 surveyor notes are never printed in the client's report",
      "FSR_" not in gen_a["docx"] and "FSR_" not in gen_a["pdf"] and "NARRATIVE_CONSISTENCY" not in gen_a["docx"])
check("C1 the Fire narrative's consistency check ran over the FSR's own sections (findings recorded with the "
      "release record, surveyor-only)", isinstance(m.get("consistency"), list)
      and "narrative_consistency" in (gen_a["report"].get("release") or {})
      and not any("FSR_CONSISTENCY_CHECK_SKIPPED" in n for n in m.get("notes") or []), m.get("notes"))
handed = gen_a["handed"]
check("C1 SCREEN == REPORT: the Builder was handed the values the report prints",
      handed.get("bfsr_bank_account_no") == v.get("bank_account_no") and handed.get("bfsr_loss_address")
      == v.get("loss_address") and handed.get("bfsr_appointment_date") == v.get("appointment_date")
      and json.loads(handed.get("bfsr_si_rows") or "[]")[1]["remark"] == si.get("rows")[1]["remark"])

# C2 incremental: the first five documents, then the rest + Re-Extract -> the SAME material result
sid_b = BF.fresh_sid("bfsr_incremental")
BF.write_api(sid_b)
BF.upload_docs(sid_b, BF.FIRST)
BF.prepare(sid_b)
gen_b1 = BF.generate(sid_b)
v1 = gen_b1["model"]["values"]
check("C2 the first batch: the first visit's position only (40 bags, no second visit, no formal claim yet)",
      "40 bags" in v1["nature_extent"] and "second visit" not in v1["nature_extent"]
      and not any("FSR_CLAIM_AMOUNT_DIFFERS" in n for n in gen_b1["model"]["notes"]), v1["nature_extent"])
# the surveyor's own work, saved through the REAL overrides router the Builder posts to
from backend.api import overrides as OV                  # noqa: E402
mine = {"bfsr_cc_limit": "Rs. 1,00,00,000 (cash credit)", "bfsr_liability_comment": "Our comment is reserved.",
        "bfsr_salvage": "Rs. 12,500", "bfsr_var_rows": json.dumps([{"description": "Stock as per books",
                                                                     "amount": "52,00,000", "remark": "audited"}]),
        "bfsr_adjustment_rows": json.dumps([{"c1": "Rice bags", "c2": "55 Nos", "c3": "wet", "assessment": "1,10,000",
                                              "c5": "", "remark": "subject to salvage"}]),
        "bfsr_net_adjusted_loss": "1,10,000", "bfsr_enclosures": "Claim form\nJIR\nCancelled cheque",
        "bfsr_bank_branch": "Qzpur Main Branch, Station Road"}
BF.INC._drive(OV.save_overrides_endpoint(sid_b, OV.OverrideSaveRequest(field_overrides=mine, department="Fire",
                                                                       report_type="FSR")))
n2 = len(ROUTER.calls)
BF.upload_docs(sid_b, BF.LATER)
extracted = [c for c in ROUTER.calls[n2:] if c.startswith("extract:")]
check("C2 the later upload extracts ONLY the new documents (nothing already read is read again)",
      sorted(extracted) == sorted("extract:" + n for n in BF.LATER), extracted)
check("C2 the later upload pays no report narrative (the FSR asset is not rewritten by an upload)",
      not [c for c in ROUTER.calls[n2:] if c.startswith("narrative:fsr")], ROUTER.calls[n2:])
pf_b = BF.read(sid_b)
check("C2 the read names the FSR narrative stale (written from earlier evidence), never serves it as current",
      pf_b.get("narrative_status") in ("stale", "missing"), pf_b.get("narrative_status"))
BF.reextract(sid_b)
n3 = len(ROUTER.calls)
BF.prepare(sid_b, regenerate=True)
check("C2 the explicit regeneration writes the FSR narrative again from ALL the documents",
      "narrative:fsr_nature_extent" in ROUTER.calls[n3:], ROUTER.calls[n3:])
gen_b2 = BF.generate(sid_b)
v2 = gen_b2["model"]["values"]
check("C2 after Re-Extract: the second visit's findings and the formal-claim difference are in",
      "55 bags" in v2["nature_extent"] and "second visit" in v2["nature_extent"]
      and any("FSR_CLAIM_AMOUNT_DIFFERS" in n for n in gen_b2["model"]["notes"]), v2["nature_extent"])
saved_ok = all((gen_b2["report"]["raw_fields"].get(k) or "") == val for k, val in mine.items())
check("C2 the surveyor's manual sections and an edited derived row survive the Re-Extract (printed as typed)",
      saved_ok and v2["cc_limit"] == mine["bfsr_cc_limit"] and v2["salvage"] == "Rs. 12,500"
      and v2["bank_branch"] == "Qzpur Main Branch, Station Road"
      and gen_b2["model"]["var"]["rows"][0]["amount"] == "52,00,000"
      and gen_b2["model"]["adjustment"]["net"][0] == "1,10,000" and gen_b2["model"]["enclosures"] ==
      ["Claim form", "JIR", "Cancelled cheque"], {k: gen_b2["report"]["raw_fields"].get(k) for k in mine})

# C3 A (all at once) vs B (initial + additional + Re-Extract): the same material facts and narrative
def material(gen, sid):
    mm = gen["model"]
    vv = dict(mm["values"])
    for k in ("ref_no", "cc_limit", "salvage", "liability_comment", "bank_branch", "overall_remark"):
        vv.pop(k, None)                    # the case reference + the surveyor's own entries of case B (its
        #                                    remark carries case B's Net Adjusted Loss)
    return {"values": vv, "si": mm["si"], "period": mm["period"],
            "notes": sorted(n for n in mm["notes"] if not n.startswith("FSR_BANK"))}
A, B = material(gen_a, sid_a), material(gen_b2, sid_b)
diff = {k: (A["values"].get(k), B["values"].get(k)) for k in set(A["values"]) | set(B["values"])
        if A["values"].get(k) != B["values"].get(k)}
check("C3 ACCEPTANCE: all documents at once == first batch + later documents + Re-Extract (every printed value, "
      "the Sum Insured table with its remarks, the period, the surveyor notes)",
      not diff and A["si"] == B["si"] and A["period"] == B["period"] and A["notes"] == B["notes"],
      {"values": diff, "si_equal": A["si"] == B["si"], "notes": (A["notes"], B["notes"])})

# C4 negatives on the real path: a fire-only loss -- no water evidence, no appointing mail, a cheque with
# no labelled account, a bank letter elsewhere supplying it (the second case of the specification)
sid_c = BF.fresh_sid("bfsr_negative")
fire_jir = ("JOINT INSPECTION REPORT\nDate of survey: 25-07-2026\nPlace held at: " + BF.PLACE + "\nHeld in presence "
            "of: Mr. Qzaran Mehta, Plant Manager\nLocation of loss: " + BF.PLACE + "\nObservations: A fire in the "
            "packing section damaged 30 bags of packing material; the fire brigade sprayed water to control the "
            "fire. The electrical panel of the packing machine was found burnt.")
neg_router = BF.use_router(BF.Router())
BF.write_api(sid_c, cause_of_loss_brief="Fire")
BF.upload_docs(sid_c, ("02-Policy schedule.txt", "03-JIR first visit.txt", "05-Cancelled cheque.pdf",
                       "08-Bank certificate.txt", "09-Motor invoice.txt"),
               {"03-JIR first visit.txt": fire_jir,
                "05-Cancelled cheque.pdf": BF.CHEQUE.replace("A/c No. " + BF.ACCOUNT + "\n", "")})
BF.prepare(sid_c)
gen_c = BF.generate(sid_c)
vc = gen_c["model"]["values"]
check("C4 a fire-only loss: NO water-level call, the water level left to the surveyor (never 'Nil', never "
      "invented)", "narrative:fsr_water_level" not in neg_router.calls and vc["water_level"] == U, (neg_router.calls, vc["water_level"]))
check("C4 no appointing document: the appointment date is still the case record's survey date (a document's "
      "date is never needed for it)", vc["appointment_date"] == "25-07-2026", vc["appointment_date"])
check("C4 the account the cheque does not print comes from the bank certificate; the supplier's invoice account "
      "is never used", vc["bank_account_no"] == BF.ACCOUNT and "998877665544" not in gen_c["docx"], vc["bank_account_no"])


# C5 a water level read from a PHOTOGRAPH (no scale, no record): the model's answer is never evidence
class _PhotoWaterRouter(BF.Router):
    def __init__(self, with_record):
        super().__init__()
        self.with_record = with_record

    def cached_complete(self, prompt, cache_context="", task="deep", max_tokens=2048, system="", **kw):
        if "FINAL SURVEY REPORT" in str(prompt) and "'WATER LEVEL INSIDE THE PREMISES' entry" in str(prompt):
            facts = [{"value": "3", "unit": "feet", "location": "rear wall", "area": "godown", "basis": "photograph",
                      "reported_by": "", "date": "", "time": "", "status": "present", "document": "Photo 3.jpg",
                      "page": 1, "quote": "photograph shows water up to the third rack"}]
            paras = ["The photographs show that the water had risen to about 4.5 feet near the rear wall of the "
                     "godown."]
            if self.with_record:
                facts.append({"value": "2", "unit": "feet", "location": "godown walls", "area": "finished goods godown",
                              "basis": "water_marks", "reported_by": "our survey record", "date": "25-07-2026",
                              "time": "", "status": "present", "document": "03-JIR first visit.txt", "page": 1,
                              "quote": "water marks were observed on the godown walls at a height of about 2 feet "
                                       "from the floor"})
                paras.insert(0, "During our survey on 25-07-2026, water marks were observed on the godown walls at "
                                "a height of about 2 feet from the floor.")
            self.calls.append("narrative:fsr_water_level")
            return json.dumps({"facts": facts, "paragraphs": paras})
        return super().cached_complete(prompt, cache_context, task, max_tokens, system, **kw)


photo_out = {}
for with_record in (False, True):
    BF.use_router(_PhotoWaterRouter(with_record))
    photo_out[with_record] = BF.build_case(BF.fresh_sid("bfsr_photo%d" % with_record))
w0, w1 = photo_out[False]["model"]["values"]["water_level"], photo_out[True]["model"]["values"]["water_level"]
check("C5 a water level only a photograph 'shows' (no record, no scale) is never printed: nothing located -> the "
      "surveyor's", w0 == U and "4.5" not in photo_out[False]["docx"], w0)
check("C5 beside a recorded level, the photograph-derived figure is removed and the recorded level stays",
      "2 feet" in w1 and "4.5" not in w1 and "photograph" not in w1.lower()
      and "4.5 feet" not in photo_out[True]["docx"], w1)
BF.use_router(ROUTER)

# ═════════════════════════════════════════════════════════════════════════════
print("\nD  the two artefacts")
docx_text, pdf_text = gen_a["docx"], gen_a["pdf"]
flat_d, flat_p = BF.FX.flat(docx_text), BF.FX.flat(pdf_text)
check("D1 none of the template's sample data reaches the report (Cyclone Fani, 3-May-2019, FFF, XYZ)",
      not any(s in flat_d or s in flat_p for s in ("Cyclone", "Fani", "3-May-2019", "FFF", "XYZ")))
check("D1 the template's own wording is kept: titles, section headings, the closing line, the signatory line "
      "and firm (the voucher only when included: section E)",
      all(s in flat_d for s in ("Survey Report", "Hypothecations / Loan Particulars",
                                "Insurance Policy Particulars", "Adjustment of loss",
                                "This report is issued subject to Policy terms & conditions.",
                                "Authorised Signatory", "AKG INSURANCE SURVEYOR AND LOSS ASSESSORS PVT. LTD.")))
vals = [x for x in (v.get(k) for k in ("claim_no", "bank_account_no", "loss_address", "pin_code", "risk_location",
                                       "policy_no", "occupancy", "claimed_amount")) if x]
check("D2 DOCX == PDF: every printed value is in both files", all(BF.FX.flat(x) in flat_d and BF.FX.flat(x) in flat_p
                                                                  for x in vals),
      [x for x in vals if BF.FX.flat(x) not in flat_d or BF.FX.flat(x) not in flat_p])
check("D2 the Survey Report Date prints twice (both places the template asks), one value",
      flat_d.count("Survey Report Date : " + m["date"]) == 2 and flat_p.count("Survey Report Date : " + m["date"]) == 2)
d = docx.Document(gen_a["docx_path"])
reds = [r.text for p in d.element.body.iter("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}p")
        for r in docx.text.paragraph.Paragraph(p, d).runs if r.font.color is not None and r.font.color.rgb is not None
        and str(r.font.color.rgb) == "FF0000"]
check("D3 every placeholder slot prints RED in the DOCX (and nothing else does)",
      reds and all(t == U for t in reds), reds[:5])
sec = d.sections[0]
check("D3 the template's page setup, letterhead header / footer and first-page layout are kept",
      round(sec.page_width.cm, 1) == 21.0 and round(sec.page_height.cm, 1) == 29.7
      and sec.different_first_page_header_footer and len(d.inline_shapes) >= 1)
import fitz                                              # noqa: E402
with fitz.open(gen_a["pdf_path"]) as pdoc:
    pages = len(pdoc)
    sizes = {(round(p.rect.width), round(p.rect.height)) for p in pdoc}
    imgs = sum(len(p.get_images()) for p in pdoc)
check("D4 the PDF: A4 pages, the letterhead / stamp images drawn, a few pages", sizes == {(595, 842)}
      and imgs >= 3 and 3 <= pages <= 8, (sizes, imgs, pages))
sid_v = sid_a
gv = BF.generate(sid_v, manual=dict(BF.read(sid_v).get("fields") or {}, bfsr_voucher_print="No"))
check("D5 the voucher prints at the end of BOTH files by default (the template's last page); one the surveyor "
      "leaves out is absent from both", "CLAIM DISCHARGE" not in gv["docx"] and "CLAIM DISCHARGE" not in gv["pdf"]
      and "CLAIM DISCHARGE" in gen_a["docx"] and "CLAIM DISCHARGE" in gen_a["pdf"])
with fitz.open(gen_a["pdf_path"]) as pdoc:
    vpages = [i for i, p in enumerate(pdoc) if "CLAIM DISCHARGE CUM SATISFACTION VOUCHER" in p.get_text()]
    last_txt = pdoc[-1].get_text()
    last_imgs = len(pdoc[-1].get_images())
    n_pdf = len(pdoc)
_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_vd = docx.Document(gen_a["docx_path"]).element.body
_vparas = list(_vd.iter(_W + "p"))
_vi = next(i for i, p in enumerate(_vparas) if "CLAIM DISCHARGE CUM SATISFACTION VOUCHER" in "".join(
    t.text or "" for t in p.iter(_W + "t")))
_brk = [p for p in _vparas[:_vi] if p.find(_W + "pPr") is not None
        and p.find(_W + "pPr").find(_W + "pageBreakBefore") is not None]
check("D5 the voucher is its OWN last page: in the PDF the last page alone carries it (no signatory line, no stamp, "
      "every voucher line and both blank signature captions); in the DOCX the slip starts a new page",
      vpages == [n_pdf - 1] and "Authorised Signatory" not in last_txt
      and last_imgs == 0 and all(s in last_txt for s in (
          "Bajaj General Insurance Limited", "Claim No.", "FULL & Final", "I am fully satisfied",
          "Signature of Insured", "Attending Assessor / Surveyor"))
      and len(_brk) == 1 and not "".join(t.text or "" for t in _brk[0].iter(_W + "t")).strip(),
      (vpages, last_imgs, len(_brk)))


# ═════════════════════════════════════════════════════════════════════════════
print("\nE  release: the insurer, the seal, the voucher, the FINAL gate")
import zipfile                                           # noqa: E402
from PIL import Image as _PIL                            # noqa: E402
from backend.rag import evidence_reconcile as ER         # noqa: E402
from fastapi import HTTPException                        # noqa: E402

# E1 the insurer this format prints vs the policy's own
check("E1 a reading of the template's insurer (any case, its legal form, its earlier 'Bajaj Allianz' name) is the "
      "template's; another insurer is not; a reading naming no insurer is none",
      F.is_template_insurer(F.INSURER) is True and F.is_template_insurer("BAJAJ GENERAL INSURANCE LTD.") is True
      and F.is_template_insurer("Bajaj Allianz General Insurance Company Limited") is True
      and F.is_template_insurer(BF.INSURER) is False and F.is_template_insurer("General Insurance Company") is None
      and F.is_template_insurer("") is None)
ic = F.insurer_check(dict(raw0), copy.deepcopy(prov0))
mc = ER.material_conflicts({"_fact_conflicts": "; ".join(ic["conflicts"])})
check("E1 a case record naming another insurer: ONE CRITICAL conflict naming the reading and its source, one "
      "tagged line", ic["status"] == "mismatch" and len(ic["conflicts"]) == 1
      and ic["conflicts"][0].startswith(F.INSURER_CONFLICT_TAG) and BF.INSURER in ic["conflicts"][0]
      and "case record" in ic["conflicts"][0] and ";" not in ic["conflicts"][0] and len(mc) == 1 and mc[0]["critical"],
      (ic, mc))
check("E1 the template's own insurer in the case record: consistent, no conflict, no note",
      F.insurer_check(dict(raw0, insurer=F.INSURER), copy.deepcopy(prov0))
      == {"status": "consistent", "readings": [{"name": F.INSURER, "sources": ["case record"]}], "conflicts": [],
          "notes": []})
cands = [{"party_role": "insurer", "legal_name": F.INSURER, "relationship": "case_record",
          "source_document": "case record"},
         {"party_role": "insurer", "legal_name": BF.INSURER, "relationship": "primary_schedule",
          "source_document": "02-Policy schedule.txt"},
         {"party_role": "insurer", "legal_name": "Qzolar General Insurance Limited", "relationship": "related_policy",
          "source_document": "11-Other policy.pdf"}]
ic2 = F.insurer_check(dict(raw0, insurer=F.INSURER, _party_candidates=json.dumps(cands)), copy.deepcopy(prov0))
check("E1 the case record names the template's insurer but the policy schedule prints another: the schedule's "
      "reading is named (never hidden behind the case record); a RELATED policy's insurer is never a reading",
      ic2["status"] == "mismatch" and "02-Policy schedule.txt" in ic2["conflicts"][0]
      and "Qzolar" not in json.dumps(ic2), ic2)
unk = F.insurer_check({k: v for k, v in raw0.items() if k != "insurer"}, copy.deepcopy(prov0))
check("E1 no reading of the policy's insurer at all: named for the surveyor (FSR_INSURER_UNCONFIRMED), no conflict",
      unk["status"] == "unknown" and not unk["conflicts"]
      and any(n.startswith("FSR_INSURER_UNCONFIRMED") for n in unk["notes"]), unk)
check("E1 the report prints the template's insurer whatever the case's, and the model records the check "
      "(surveyor-only)", v0["insurance_company"] == F.INSURER and m0["insurer"]["status"] == "mismatch"
      and not any(F.INSURER_CONFLICT_TAG in str(x) for x in m0["values"].values()))

# E2 the seal and the FINAL blockers on the composer
check("E2 a report composed with no FINAL release record still carries the AKG stamp (standard presentation)",
      m0["seal"] is True)
need = {b["field"] for b in m0["release_blockers"]}
check("E2 the FINAL blockers of an untouched report name every red slot -- the slots inside the standard "
      "wording too (the applicable excess, the dead-stock percentage, the remark's Net Adjusted Loss and mail "
      "date) -- and the surveyor's assessment conclusion; the standard values (surveyor name) are none",
      {"Report Received Date", "Our comment on Liability", "Dead Stock, Slow moving factor", "Salvage Component",
       "Remark on Overall Survey", "Value at Risk - total", "Adequacy of Sum Insured - Underinsurance (%)",
       "Net Adjusted Loss", "Enclosures Documents"} <= need and "Surveyor name (For :)" not in need
      and all(b["code"] in ("FSR_PLACEHOLDER_UNRESOLVED", "FSR_ASSESSMENT_INCOMPLETE") for b in m0["release_blockers"]),
      sorted(need))
COMPLETE = {"bfsr_report_received_date": "28-10-2026", "bfsr_cc_limit": "Nil (as stated by the insured)",
            "bfsr_liability_comment": "Subject to the policy terms, the loss is assessed below.",
            "bfsr_dead_stock": "Nil", "bfsr_salvage": "Rs. 13,750", "bfsr_var_total": "4,24,40,000",
            "bfsr_adequacy_var": "4,24,40,000", "bfsr_adequacy_si": "4,10,00,000",
            "bfsr_adequacy_under_rs": "14,40,000", "bfsr_adequacy_under_pct": "3.39",
            "bfsr_hypothecation_clause": "Qzpur Co-operative Bank Ltd (Agreed Bank Clause)", "bfsr_endorsements": "Nil",
            "bfsr_net_adjusted_loss": "1,29,950", "bfsr_enclosures": "Claim form\nJoint inspection reports",
            "bfsr_overall_remark": "The survey was carried out with the insured's cooperation.",
            "bfsr_surveyor_name": "Q. Surveyor (fictional)"}
full = dict(raw0, insurer=F.INSURER, **COMPLETE, bfsr_appointment_date="22-07-2026", bfsr_bank_name="Qzpur Bank",
            bfsr_bank_account_no=BF.ACCOUNT, bfsr_bank_branch="Qzpur Main Branch", bfsr_pin_code="400701",
            fsr_nature_of_business="The insured is engaged in grain processing.",
            fire_circumstances="Flood water entered the godown.", fire_pp_cause="The cause requires confirmation.",
            fire_nature_extent="40 bags of rice were found wet.", fsr_water_level="Water marks of about 2 feet.")
fprov = dict(copy.deepcopy(prov0), **{k: {"source": "manual"} for k in ("fsr_nature_of_business", "fire_circumstances",
                                                                       "fire_pp_cause", "fire_nature_extent",
                                                                       "fsr_water_level")})
final = lambda raw: F.compose({"raw_fields": raw, "field_provenance": copy.deepcopy(fprov), "issue_date": "02-11-2026",
                               "release": {"state": "FINAL"}})
md = comp(dict(full), copy.deepcopy(fprov))
check("E2 a complete report composed as a DRAFT: nothing left for a FINAL issue, stamped",
      not md["release_blockers"] and md["seal"] is True, md["release_blockers"])
mfin = final(dict(full))
check("E2 the same report as a FINAL issue: stamped", mfin["seal"] is True and not mfin["release_blockers"])
part = dict(full)
part.pop("bfsr_net_adjusted_loss")
mpart = final(part)
check("E2 a FINAL release record over an incomplete assessment: the stamp prints, the blocker stays (Net Adjusted Loss)",
      mpart["seal"] is True and [b["field"] for b in mpart["release_blockers"]] == ["Net Adjusted Loss"],
      mpart["release_blockers"])
check("E2 'Nil' / 'Not applicable' is the surveyor's entry and completes it",
      not comp(dict(full, bfsr_var_total="Not applicable", bfsr_net_adjusted_loss="Nil"),
               copy.deepcopy(fprov))["release_blockers"])

# E3 the two renderers: the seal is the template's own artwork, printed on every issue
tmp = Path(tempfile.mkdtemp(prefix="bfsr_seal_"))
with zipfile.ZipFile(FR.TEMPLATE) as _z:
    STAMP = _z.read("word/media/" + FR.STAMP_MEDIA)
STAMP_PX = _PIL.open(io.BytesIO(STAMP)).size
_BLIP = "{http://schemas.openxmlformats.org/drawingml/2006/main}blip"
_EMBED = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}embed"


def docx_seal(path):
    """(pictures of the seal in the body, the seal image carried in the package at all)"""
    dd = docx.Document(path)
    pics = [b for b in dd.element.body.iter(_BLIP)
            if getattr(dd.part.related_parts.get(b.get(_EMBED)), "blob", None) == STAMP]
    with zipfile.ZipFile(path) as z:
        carried = any(z.read(n) == STAMP for n in z.namelist() if n.startswith("word/media/"))
    return len(pics), carried


def pdf_stamps(path):
    with fitz.open(path) as doc:
        return [i for i, pg in enumerate(doc) for im in pg.get_images(full=True) if (im[2], im[3]) == STAMP_PX]


d_draft, p_draft = FR.render_docx(md, str(tmp / "draft.docx")), FR.render_pdf(md, str(tmp / "draft.pdf"))
d_fin, p_fin = FR.render_docx(mfin, str(tmp / "final.docx")), FR.render_pdf(mfin, str(tmp / "final.pdf"))
check("E3 a draft DOCX carries the template's own stamp exactly once", docx_seal(d_draft) == (1, True),
      docx_seal(d_draft))
check("E3 a draft PDF draws the stamp exactly once", len(pdf_stamps(p_draft)) == 1, pdf_stamps(p_draft))
check("E3 a FINAL issue carries the template's own seal once, in both files",
      docx_seal(d_fin) == (1, True) and len(pdf_stamps(p_fin)) == 1, (docx_seal(d_fin), pdf_stamps(p_fin)))
signoff = (F.CLOSING, "Authorised Signatory", "AKG INSURANCE SURVEYOR AND LOSS ASSESSORS PVT. LTD.",
           "For : Q. Surveyor (fictional)")
check("E3 the sign-off is the template's either way (closing line, signatory line, firm, surveyor) and on the "
      "same page", all(BF.FX.flat(s) in BF.FX.flat(t) for t in (BF.FX.docx_text(d_draft), BF.FX.docx_text(d_fin),
                                                                 BF.FX.pdf_text(p_draft), BF.FX.pdf_text(p_fin))
                       for s in signoff)
      and fitz.open(p_draft).page_count == fitz.open(p_fin).page_count)

# E4 the discharge voucher: the template's last page, printed by default, never executed
check("E4 the discharge voucher prints unless the surveyor leaves it out ('No')",
      m0["voucher"]["include"] is True and md["voucher"]["include"] is True
      and comp(dict(full, bfsr_voucher_print="No"), copy.deepcopy(fprov))["voucher"]["include"] is False)
mvf = final(dict(full))
d_v, p_v = FR.render_docx(mvf, str(tmp / "final_voucher.docx")), FR.render_pdf(mvf, str(tmp / "final_voucher.pdf"))
tv_d, tv_p = BF.FX.docx_text(d_v), BF.FX.pdf_text(p_v)
check("E4 the voucher is the template's full form, unexecuted in both files: the claim and policy numbers and the "
      "date of loss, the settlement amount / property and both signatures left as blank lines",
      all(BF.FX.flat(s) in BF.FX.flat(t) for t in (tv_d, tv_p)
          for s in ("CLAIM DISCHARGE CUM SATISFACTION VOUCHER", "Signature of Insured", "Attending Assessor / Surveyor",
                    "I am fully satisfied with the Full & Final settlement", "QZ-CLM-2026-0042", BF.POLICY_NO,
                    "20-07-2026"))
      and re.search(r"sum of\s*Rs\.\s*_{5,}", tv_d) is not None and re.search(r"sum of\s*Rs\.\s*_{5,}", tv_p) is not None
      and re.search(r"loss of\s*_{5,}", tv_d) is not None
      and "13,750" not in tv_d.split("CLAIM DISCHARGE")[-1] and "1,29,950" not in tv_p.split("CLAIM DISCHARGE")[-1])
check("E4 a FINAL issue with the voucher: the seal prints once (beside the report's sign-off), the voucher carries "
      "none", docx_seal(d_v) == (1, True) and len(pdf_stamps(p_v)) == 1, (docx_seal(d_v), pdf_stamps(p_v)))


# E5 the Adjustment of Loss: the template's headings, the surveyor's to rename, no amount invented
def adj_heads(path):
    trs = docx.Document(path).tables[0]._tbl.findall(FR._q("tr"))
    i = FR._find(trs, "Adjustment of loss")
    return [FR._text(tc).strip() for tc in FR._tcs(trs[i + 1])]


check("E5 the Adjustment of Loss keeps the template's own headings (three 'Description', 'Assessment - Rs', the "
      "fifth left blank for the surveyor, 'Remark'); no row or amount is invented",
      adj_heads(d_draft) == list(F.ADJ_HEADERS) and not m0["adjustment"]["rows"]
      and m0["adjustment"]["net"] == ["", ""], adj_heads(d_draft))
ren = comp(dict(full, bfsr_adjustment_headers=json.dumps(["Item", "Qty", "Rate", "Assessment - Rs", "Claimed - Rs",
                                                          "Remark"])), copy.deepcopy(fprov))
check("E5 a heading the surveyor renamed prints as named",
      adj_heads(FR.render_docx(ren, str(tmp / "renamed.docx"))) == ["Item", "Qty", "Rate", "Assessment - Rs",
                                                                    "Claimed - Rs", "Remark"])

# E6 the REAL path: the gates read the server's own copy
REPORTS = Path(os.getenv("REPORTS_DIR") or "")
snaps = lambda sid: len(list(REPORTS.glob("report_%s_*.json" % sid))) if REPORTS.is_dir() else -1


def refused(sid, **kw):
    try:
        BF.generate(sid, **kw)
    except HTTPException as e:
        return e
    return None


n_a = snaps(sid_a)
ea = refused(sid_a, finalize=True)
ins_note = [c for c in ((ea.detail or {}).get("conflicts") or []) if c["note"].startswith(F.INSURER_CONFLICT_TAG)] if ea else []
check("E6 the synthetic case's policy is another insurer's: a FINAL issue is refused with that conflict open "
      "(409 CONFLICT_CONFIRMATION_REQUIRED) and nothing is written",
      ea is not None and ea.status_code == 409 and ea.detail.get("code") == "CONFLICT_CONFIRMATION_REQUIRED"
      and len(ins_note) == 1 and BF.INSURER in ins_note[0]["note"] and snaps(sid_a) == n_a,
      getattr(ea, "detail", None))
rel_a = gen_a["report"].get("release") or {}
check("E6 its draft: stamped, still a draft, the insurer conflict an open critical conflict, the FINAL blockers "
      "recorded (surveyor-only)", rel_a.get("seal_applied") is True and rel_a.get("state") == "DRAFT_UNRESOLVED_CONFLICTS"
      and any(c["note"].startswith(F.INSURER_CONFLICT_TAG) for c in rel_a.get("unconfirmed_critical") or [])
      and rel_a.get("fsr_blockers") and (rel_a.get("insurer_check") or {}).get("status") == "mismatch"
      and docx_seal(gen_a["docx_path"]) == (1, True) and len(pdf_stamps(gen_a["pdf_path"])) == 1, rel_a.get("state"))
pf_a = BF.read(sid_a)
check("E6 the Builder's read names it: the critical conflict in material_conflicts and the insurer notice "
      "(fsr_insurer, a read -- never a field)",
      any(c.get("critical") and c["note"].startswith(F.INSURER_CONFLICT_TAG) for c in pf_a.get("material_conflicts") or [])
      and (pf_a.get("fsr_insurer") or {}).get("status") == "mismatch" and BF.INSURER in json.dumps(pf_a.get("fsr_insurer"))
      and not any(k.startswith("_fsr_insurer") for k in pf_a.get("fields") or {}), pf_a.get("fsr_insurer"))
forged = dict(pf_a.get("fields") or {}, _fact_conflicts="", _party_candidates="[]", insurer=F.INSURER, **COMPLETE)
ef = refused(sid_a, manual=forged, finalize=True)
check("E6 a Builder post that empties the conflicts / candidates or types the template's insurer never clears it",
      ef is not None and ef.detail.get("code") == "CONFLICT_CONFIRMATION_REQUIRED"
      and any(c["note"].startswith(F.INSURER_CONFLICT_TAG) for c in ef.detail.get("conflicts") or []),
      getattr(ef, "detail", None))
sid_e = BF.fresh_sid("bfsr_own_insurer")
gen_e = BF.build_case(sid_e, insurer=F.INSURER)
rel_e = gen_e["report"].get("release") or {}
check("E6 a policy of the template's own insurer: no insurer conflict, its draft stays a draft, stamped in both files",
      (rel_e.get("insurer_check") or {}).get("status") == "consistent"
      and not any(c["note"].startswith(F.INSURER_CONFLICT_TAG) for c in rel_e.get("unconfirmed_critical") or [])
      and rel_e.get("seal_applied") is True and rel_e.get("state") in ("DRAFT_ASSESSMENT_INCOMPLETE",)
      and docx_seal(gen_e["docx_path"]) == (1, True) and len(pdf_stamps(gen_e["pdf_path"])) == 1, rel_e)
n_e = snaps(sid_e)
# Automatic enclosures are already populated now. Explicitly clear them to exercise
# the empty-list FINAL gate alongside the still-open manual assessment fields.
ee = refused(sid_e, manual=dict(BF.read(sid_e).get("fields") or {}, bfsr_enclosures=""), finalize=True)
check("E6 FINAL with the surveyor's part open is refused (409 FSR_FINAL_INCOMPLETE) naming every open entry, and "
      "nothing is written", ee is not None and ee.status_code == 409 and ee.detail.get("code") == "FSR_FINAL_INCOMPLETE"
      and {"Remark on Overall Survey", "Net Adjusted Loss", "Salvage Component", "Enclosures Documents"}
      <= {b["field"] for b in ee.detail.get("fsr_blockers") or []} and snaps(sid_e) == n_e, getattr(ee, "detail", None))
gen_f = BF.generate(sid_e, manual=dict(BF.read(sid_e).get("fields") or {}, **COMPLETE, bfsr_voucher_print="No"),
                    finalize=True)
rel_f = gen_f["report"].get("release") or {}
check("E6 FINAL with the surveyor's part complete: issued FINAL and sealed in both files, the voucher left out by "
      "the surveyor, the manual entries as typed", rel_f.get("state") == "FINAL" and rel_f.get("seal_applied") is True
      and not gen_f["model"]["release_blockers"] and docx_seal(gen_f["docx_path"]) == (1, True)
      and len(pdf_stamps(gen_f["pdf_path"])) == 1 and "CLAIM DISCHARGE" not in gen_f["docx"]
      and gen_f["model"]["values"]["liability_comment"] == COMPLETE["bfsr_liability_comment"]
      and gen_f["model"]["adjustment"]["net"][0] == "1,29,950", rel_f)
if ea is not None:
    confs = [{"conflict_id": c["id"], "readings": c["note"], "confirmed_value": F.INSURER, "basis": "WRITTEN_CONFIRMATION",
              "basis_note": "the insurer's written confirmation (synthetic)", "confirmed_by": "Q. Surveyor",
              "confirmed_at": "2026-11-03T10:00:00"} for c in ea.detail.get("conflicts") or []]
    gen_c = BF.generate(sid_a, manual=dict(BF.read(sid_a).get("fields") or {}, **COMPLETE,
                                           _conflict_confirmations=json.dumps(confs)), finalize=True)
    check("E6 the surveyor's attributed confirmation of the insurer conflict (who, when, basis) opens the gate: "
          "FINAL, sealed, the confirmation in the release record",
          (gen_c["report"].get("release") or {}).get("state") == "FINAL" and gen_c["report"]["release"]["seal_applied"]
          and any(F.INSURER_CONFLICT_TAG in str(c.get("note")) for c in gen_c["report"]["release"].get("confirmations") or []),
          gen_c["report"].get("release"))

# ═════════════════════════════════════════════════════════════════════════════
print("\nF  two claims side by side: each FSR is built from its OWN case record and documents")
sid_x, sid_y = BF.fresh_sid("bfsr_iso_x"), BF.fresh_sid("bfsr_iso_y")
gx = BF.build_case(sid_x, insurer=F.INSURER)
gy = BF.build_case(sid_y, names=BF.FIRST, insurer=F.INSURER, insurer_claim_no="QZ-CLM-2026-0999",
                   md_intimated_loss="7,25,000.00")
gx2 = BF.generate(sid_x)                      # X again AFTER Y ran: nothing of Y reached it
tx, ty, tx2 = (g["docx"] + "\n" + g["pdf"] for g in (gx, gy, gx2))
check("F1 each report prints its own claim number and estimate, never the other's",
      "QZ-CLM-2026-0042" in tx and "18,50,000" in tx and "QZ-CLM-2026-0999" in ty and "7,25,000" in ty
      and "QZ-CLM-2026-0999" not in tx + tx2 and "7,25,000" not in tx + tx2
      and "QZ-CLM-2026-0042" not in ty and "18,50,000" not in ty)
check("F2 a claim uploaded with fewer documents never prints a fact only the other claim's documents carry "
      "(the second visit of 06-08-2026, printed in X)", "06-08-2026" in tx and "06-08-2026" not in ty, [l for l in ty.splitlines() if "06-08-2026" in l][:3])
check("F3 the case folders, the documents and the case references stay apart; X re-generated after Y is unchanged",
      sorted(os.listdir(BF.ING.session_upload_dir(sid_y))) != sorted(os.listdir(BF.ING.session_upload_dir(sid_x)))
      and gx["model"]["values"] == gx2["model"]["values"] and gx["model"]["enclosures"] == gx2["model"]["enclosures"],
      [k for k in gx["model"]["values"] if gx["model"]["values"][k] != gx2["model"]["values"].get(k)])
check("F4 both carry the AKG stamp once and stay drafts with their own open entries",
      gx["model"]["seal"] and gy["model"]["seal"] and docx_seal(gy["docx_path"]) == (1, True)
      and len(pdf_stamps(gy["pdf_path"])) == 1
      and str(gy["report"]["release"]["state"]).startswith("DRAFT"))

print("\n%d checks, %d failed" % (CHECKS[0], len(FAILS)))
for f in FAILS:
    print("  FAILED:", f)
sys.exit(1 if FAILS else 0)
