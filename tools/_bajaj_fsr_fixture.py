"""Synthetic Bajaj General Fire FSR cases, offline -- the REAL path end to end.

  POST /upload (the endpoint)  -> ingestion (text extraction, chunking, a FAKE embedding model,
  a local Qdrant in a temp folder) -> the upload's background report work -> the Fire prefetch
  (build_repo with its bank readings and section evidence, fill, the common narrative) ->
  GET /report/prefetch (Fire / FSR / Bajaj General) -> POST .../narrative (the FSR narrative:
  statement transcription, circumstances, cause, nature & extent, semantic facts, nature of
  business, water level) -> generation -> DOCX + PDF.

The environment is the incremental fixture's (every provider / socket / OCR edge poisoned, all
storage in a temp folder, the chat / overrides DB redirected). The scripted router answers each
request from what the request itself carries (prompt + cached bundle), so a fact the evidence
does not hold never appears in an answer. Every name, number and address here is fictional.
"""
from __future__ import annotations

import copy
import json
import re
from pathlib import Path

import _incremental_fixture as INC                       # noqa: F401  (the offline environment)
from _incremental_fixture import FX, R, RT, ING, upload, refresh, _run_tasks, fresh_sid   # noqa: F401

TEMPLATE = "Bajaj General"
ARGS = dict(report_type="FSR", sub_type=TEMPLATE, department="Fire")


def _prepass_gate(pdf_path, include_empty=False, unaligned=None):
    """The cloud-OCR pre-pass's OWN first gate (sarvam_ocr.sarvam_prepass): with no cloud OCR
    provider configured it returns {} before any request. Past that gate the call stays blocked
    and counted (FX.NET) -- a test fails on it."""
    import os as _os
    if _os.getenv("OCR_CLOUD_PROVIDER", "google").strip().lower() != "sarvam":
        return {}
    FX.NET["calls"] += 1
    raise RuntimeError("cloud OCR attempted in an offline Bajaj FSR test")


import backend.ocr.sarvam_ocr as _SO                      # noqa: E402
_SO.sarvam_prepass = _prepass_gate

INSURED = "Qzeta Agro Processors Private Limited"
INSURER = "Qzeta General Insurance Limited"
POLICY_NO = "QZ/SFSP/2026/7711"
PLACE = "Plot 12, Qzpur Industrial Estate, Phase-II, Qzpur, District Qzpur 400701"
API_PLACE = "Qzpur Industrial Estate, Qzpur"                 # the case record's partial place of loss
REG_OFFICE = "B-14, Qz Commercial Complex, New Delhi 110020"  # the insured's registered office
INSURER_OFFICE = "5th Floor, Qz Towers, Andheri East, Mumbai 400069"
ACCOUNT = "000120004567891"                                 # leading zeroes are part of the number

MAIL = ("From: Qz Claims Desk\nSent: 22 July 2026 11:05\nTo: Property Claims Surveyors\n"
        "Subject: Survey appointment - storm and flood loss at Qzeta Agro Processors\nDear Sir, We hereby "
        "appoint you to carry out the survey of the captioned claim under policy " + POLICY_NO + ". The insured "
        "reported that on 20-07-2026 flood water entered their unit at Qzpur after heavy rain and a storm.\n"
        "Regards, Claims Desk")
POLICY = ("POLICY SCHEDULE\nStandard Fire and Special Perils Policy\n" + INSURER + "\n"
          "Registered Office: 1st Floor, Qz House, Nariman Point, Mumbai 400021\n"
          "Issuing Office: " + INSURER_OFFICE + "\nPolicy No: " + POLICY_NO + "\n"
          "Insured Name: " + INSURED + "\nInsured Address (Registered Office): " + REG_OFFICE + "\n"
          "Period of Insurance: 01-04-2026 to 31-03-2027\nRisk Location: Plot 12, Qzpur Industrial Estate, "
          "Phase-II, Qzpur 400701\nOccupancy: Grain processing and packing unit\n"
          "Section I - Material Damage\n1. Building Rs. 2,00,00,000\n2. Plant and Machinery Rs. 1,50,00,000\n"
          "   of which Rooftop Solar Plant Rs. 40,00,000\n3. Stocks of rice, pulses and packing material "
          "Rs. 50,00,000\n4. Furniture, Fixtures and Fittings Rs. 10,00,000\nTotal Sum Insured: Rs. 4,10,00,000\n"
          "Excess: 5% of claim amount subject to minimum Rs. 10,000\nAgreed Bank Clause: Qzpur Co-operative Bank Ltd")
JIR1 = ("JOINT INSPECTION REPORT\nDate of survey: 25-07-2026\nPlace held at: " + PLACE + "\n"
        "Held in presence of: Mr. Qzaran Mehta, Plant Manager\nLocation of loss: " + PLACE + "\n"
        "Observations: Due to heavy rain and storm on the night of 19-07-2026, flood water entered the processing "
        "hall and the finished goods godown. During our inspection, water marks were observed on the godown walls "
        "at a height of about 2 feet from the floor. 40 bags of rice stored in the godown were found wet; 6 roof "
        "sheets of the processing hall were found displaced and damaged; the 15 HP motor of the rice polishing "
        "machine was found submerged and not operational; insulation testing of the motor is pending.")
STATEMENT = ("Statement of eyewitness\nI am the plant manager of the unit. On the night of 19-07-2026 there was "
             "heavy rain and a storm. At about 2:30 AM on 20-07-2026 I noticed water entering the godown through the "
             "main shutter. I immediately informed the proprietor and shifted some bags to the upper racks. I was told "
             "by the night guard that part of the roof sheets of the processing hall had blown off at about 1:45 AM. "
             "By morning the water inside the godown was about knee deep.")
CHEQUE = ("QZPUR CO-OPERATIVE BANK LTD\nQZPUR MAIN BRANCH, STATION ROAD, QZPUR\nIFSC: QZCB0000123\n"
          "PAY ______________________ OR BEARER\nRUPEES ____________________\nA/c No. " + ACCOUNT + "\n"
          "FOR QZETA AGRO PROCESSORS PVT LTD\nAuthorised Signatory\nCANCELLED\nCheque No. 000457\n"
          "\"000457\" 400123002: 004567\" 31")
JIR2 = ("JOINT INSPECTION REPORT (RE-INSPECTION)\nDate of survey: 06-08-2026\nPlace held at: " + PLACE + "\n"
        "Held in presence of: Mr. Qzaran Mehta, Plant Manager\nObservations: The insulation resistance test of the "
        "15 HP motor of the rice polishing machine was carried out in our presence and the motor winding was found "
        "failed; the motor has been sent for rewinding. On re-inspection, 55 bags of rice in total were found wet, "
        "including 15 more bags found at the rear of the godown. The roof sheets have been replaced by the insured.")
CLAIM_FORM = ("CLAIM FORM - FIRE\nPolicy No: " + POLICY_NO + "\nName of the insured: " + INSURED + "\n"
              "Date of loss: 20-07-2026\nAmount claimed: Rs. 16,80,000\nDescription of loss: storm and flood water "
              "damage to stock, roof sheets and machinery")
BANK_LETTER = ("QZPUR CO-OPERATIVE BANK LTD\nQzpur Main Branch, Station Road, Qzpur\nTO WHOMSOEVER IT MAY CONCERN\n"
               "This is to certify that M/s. Qzeta Agro Processors Pvt Ltd is maintaining a Current Account No. "
               + ACCOUNT + " with our Qzpur Main branch. IFSC: QZCB0000123.\nBranch Manager")
INVOICE = ("TAX INVOICE\nQzolar Motors\nInvoice No: QM-2291\nBuyer: " + INSURED + "\n15 HP motor, 1 No\n"
           "Bank details for payment: Qzolar Motors, A/c No. 998877665544, IFSC QZCB0000999")

DOCS = {
    "01-Appointment mail.txt": MAIL,
    "02-Policy schedule.txt": POLICY,
    "03-JIR first visit.txt": JIR1,
    "04-Statement of plant manager.txt": STATEMENT,
    "05-Cancelled cheque.pdf": CHEQUE,
    "06-JIR second visit.txt": JIR2,
    "07-Claim form.txt": CLAIM_FORM,
    "08-Bank certificate.txt": BANK_LETTER,
    "09-Motor invoice.txt": INVOICE,
}
FIRST = ("01-Appointment mail.txt", "02-Policy schedule.txt", "03-JIR first visit.txt",
         "04-Statement of plant manager.txt", "05-Cancelled cheque.pdf")
LATER = ("06-JIR second visit.txt", "07-Claim form.txt")
ALL = FIRST + LATER

_ITEMS1 = [{"item": "Rice bags", "quantity": "40", "unit": "Nos", "condition": "Found wet",
            "verification_status": "PHYSICALLY_VERIFIED", "group": "Finished goods godown stock"},
           {"item": "Roof sheets of processing hall", "quantity": "6", "unit": "Nos",
            "condition": "Displaced and damaged", "verification_status": "PHYSICALLY_VERIFIED"},
           {"item": "Motor of rice polishing machine", "specification": "15 HP", "quantity": "1", "unit": "No",
            "condition": "Submerged and not operational - insulation testing pending",
            "verification_status": "PHYSICALLY_VERIFIED"}]
_ITEMS2 = [{"item": "Rice bags", "quantity": "55", "unit": "Nos",
            "condition": "Found wet - 15 more bags at the rear of the godown",
            "verification_status": "PHYSICALLY_VERIFIED", "group": "Finished goods godown stock"},
           {"item": "Motor of rice polishing machine", "specification": "15 HP", "quantity": "1", "unit": "No",
            "condition": "Winding failed in insulation resistance test - sent for rewinding",
            "verification_status": "PHYSICALLY_VERIFIED"}]
ANSWERS = {
    "01-Appointment mail.txt": {"intimation_date": "22-07-2026", "date_of_loss": "20-07-2026",
                                "cause_of_loss_short": "Storm and flood"},
    "03-JIR first visit.txt": {"date_of_survey": "25-07-2026", "place_held_at": PLACE,
                               "held_in_presence_of": "Mr. Qzaran Mehta, Plant Manager", "location_of_loss": PLACE,
                               "date_of_loss": "20-07-2026",
                               "cause_of_loss_short": "Flood water due to heavy rain and storm",
                               "item_quantities": _ITEMS1},
    "04-Statement of plant manager.txt": {"statement_by": "Plant Manager",
                                          "statement_summary": "noticed water entering the godown"},
    "05-Cancelled cheque.pdf": {"key_values": {"document": "cancelled cheque"}},
    "06-JIR second visit.txt": {"date_of_survey": "06-08-2026", "place_held_at": PLACE,
                                "held_in_presence_of": "Mr. Qzaran Mehta, Plant Manager",
                                "item_quantities": _ITEMS2},
    "07-Claim form.txt": {"claim_bill_amount": "16,80,000", "date_of_loss": "20-07-2026"},
    "08-Bank certificate.txt": {"key_values": {"document": "bank certificate"}},
    "09-Motor invoice.txt": {"invoice_no": "QM-2291", "supplier": "Qzolar Motors"},
}
POLICY_STRUCTURE = {
    "facts": {"policy_no": POLICY_NO, "policy_period": "01-04-2026 to 31-03-2027",
              "insured": INSURED + "\n" + REG_OFFICE, "insurer": INSURER + "\n" + INSURER_OFFICE,
              "type_of_policy": "Standard Fire and Special Perils Policy",
              "risk_location": "Plot 12, Qzpur Industrial Estate, Phase-II, Qzpur 400701",
              "occupancy": "Grain processing and packing unit"},
    "sum_insured_rows": [
        {"description": "Section I - Material Damage", "amount": "", "level": 0, "section": "Section I",
         "value_kind": "section"},
        {"sl_no": "1", "description": "Building", "amount": "2,00,00,000", "level": 1, "section": "Section I",
         "value_kind": "main_si"},
        {"sl_no": "2", "description": "Plant and Machinery", "amount": "1,50,00,000", "level": 1,
         "section": "Section I", "value_kind": "main_si"},
        {"description": "of which Rooftop Solar Plant", "amount": "40,00,000", "level": 2, "section": "Section I",
         "value_kind": "sub_limit"},
        {"sl_no": "3", "description": "Stocks of rice, pulses and packing material", "amount": "50,00,000",
         "level": 1, "section": "Section I", "value_kind": "main_si"},
        {"sl_no": "4", "description": "Furniture, Fixtures and Fittings", "amount": "10,00,000", "level": 1,
         "section": "Section I", "value_kind": "main_si"},
        {"description": "Total Sum Insured", "amount": "4,10,00,000", "level": 1, "section": "Section I",
         "value_kind": "main_si"}],
    "excess": [{"claim_type": "All claims", "text": "5% of claim amount subject to minimum Rs. 10,000",
                "section": "Section I"}]}
STATEMENT_ANSWER = {"found": True, "statements": [{
    "maker_name": "", "maker_role": "Plant Manager", "statement_date": "", "source_language": "English",
    "segments": [{"page": 1, "kind": "heading", "original": "Statement of eyewitness",
                  "english": "Statement of eyewitness", "unclear": []},
                 {"page": 1, "kind": "body", "original": STATEMENT.split("\n", 1)[1],
                  "english": STATEMENT.split("\n", 1)[1], "unclear": []}]}],
    "pages_without_statement_text": []}

API = {"insured": "M/s. " + INSURED + "\n" + REG_OFFICE, "insurer": INSURER, "insurer_claim_no": "QZ-CLM-2026-0042",
       "policy_no": POLICY_NO, "type_of_policy": "Standard Fire and Special Perils Policy",
       "policy_period": "From 01-04-2026 To 31-03-2027", "date_of_loss": "20-07-2026",
       "date_of_intimation": "21-07-2026", "date_of_appointment": "21-07-2026", "date_of_survey": "25-07-2026",
       "cause_of_loss_brief": "Storm and Flood", "location_of_loss": API_PLACE, "md_intimated_loss": "18,50,000.00",
       "held_in_presence_of": "Qzaran Mehta (98765 43210)", "_api_claim_type": "FIRE"}


def write_api(sid: str, **over) -> None:
    folder = Path(ING.session_upload_dir(sid))
    folder.mkdir(parents=True, exist_ok=True)
    mapped = {k: v for k, v in dict(API, ref_no="SYN/FIRE/BJ/" + sid, **over).items() if v is not None}
    (folder / "_api_fields.json").write_text(json.dumps({"mapped_fields": mapped, "raw_summary": {
        "claimType": "FIRE", "lossContactPerson": "Qzaran Mehta", "lossMobile": "98765 43210"}}),
        encoding="utf-8")


class Router:
    """Scripted provider for the Fire prefetch + the Bajaj FSR narrative. Every call recorded by
    KIND; each answer written from what the request carries (a fact appears only when the
    evidence the request holds records it)."""

    def __init__(self):
        self.calls, self.requests, self.unknown = [], [], []

    def kinds(self, prefix=""):
        return [c for c in self.calls if c.startswith(prefix)]

    def complete(self, prompt, task="deep", max_tokens=2048, system="", **kw):
        return self.cached_complete(prompt, "", task, max_tokens, system)

    def cached_complete(self, prompt, cache_context="", task="deep", max_tokens=2048, system="", **kw):
        p, ctx = str(prompt), str(cache_context or "")
        seen = p + "\n" + ctx
        second = "06-08-2026" in seen and "rewinding" in seen

        def rec(kind, answer):
            self.calls.append(kind)
            self.requests.append((kind, p, ctx, max_tokens, system))
            return answer
        if "TRANSCRIBE the written STATEMENT" in p:
            return rec("narrative:statement", json.dumps(STATEMENT_ANSWER))
        if p.startswith("Read the WHOLE policy schedule") or p.startswith("Read the policy schedule"):
            # the insurer as the schedule in the request prints it (a variant case's own insurer)
            ans = json.dumps(POLICY_STRUCTURE)
            printed = re.search(r"Standard Fire and Special Perils Policy\n([^\n]+)\nRegistered Office", seen)
            if printed and INSURER not in seen:
                ans = ans.replace(INSURER, printed.group(1).strip())
            return rec("policy_read", ans)
        if "You are re-checking which rows" in p:
            return rec("relevance", "")
        if p.startswith("Write 'About the Insured'"):
            return rec("narrative:about", "%s is engaged in grain processing and packing at its unit at Qzpur "
                                          "Industrial Estate, Qzpur." % INSURED)
        if "FIRE REPORT FACTS" in p:
            return rec("narrative:fire_semantic", json.dumps({
                "affected_premises": "affected godown and processing hall",
                "actual_premises_use": "being used for grain processing and packing",
                "insured_business_short": "grain processing and packing", "loss_nature": "water damage",
                "occupancy_conforms": "yes",
                "property_match": {"insured_category": "", "damaged_items": "", "comes_under_definition": "",
                                   "excluded_items": ""}}))
        fsr = "FINAL SURVEY REPORT" in p
        if fsr and "'CIRCUMSTANCES OF LOSS' section" in p:
            txt = ("Following heavy rain and a storm on the night of 19-07-2026, flood water entered the "
                   "processing hall and the finished goods godown of the insured's unit at Qzpur Industrial "
                   "Estate, Qzpur on 20-07-2026.\n\n"
                   "The plant manager stated that at about 2:30 AM on 20-07-2026 he noticed water entering the "
                   "godown through the main shutter, that he immediately informed the proprietor and shifted some "
                   "bags to the upper racks, and that by morning the water inside the godown was about knee deep. "
                   "He added that the night guard had told him that some of the roof sheets over the processing "
                   "hall were blown off at about 1:45 AM.")
            if second:
                txt += ("\n\nThe motor of the rice polishing machine was subsequently sent for rewinding, and the "
                        "roof sheets have been replaced by the insured.")
            return rec("narrative:fsr_circumstances", txt)
        if fsr and "'NATURE & EXTENT OF DAMAGE' section" in p:
            txt = ("During our inspection on 25-07-2026, 40 bags of rice stored in the finished goods godown were "
                   "found wet, 6 roof sheets of the processing hall were found displaced and damaged, and the 15 HP "
                   "motor of the rice polishing machine was found submerged and not operational, with its insulation "
                   "testing pending.")
            if second:
                txt += ("\n\nDuring our second visit on 06-08-2026, the insulation resistance test of the 15 HP "
                        "motor was carried out in our presence and its winding was found failed; the motor has been "
                        "sent for rewinding. On re-inspection, 55 bags of rice in total were found wet, including 15 "
                        "more bags at the rear of the godown. The roof sheets have been replaced by the insured.")
            return rec("narrative:fsr_nature_extent", txt)
        if fsr and "'CAUSE OF LOSS' section" in p:
            return rec("narrative:fsr_cause",
                       "The insured reported that flood water entered the processing hall and the finished goods "
                       "godown following heavy rain and a storm on the night of 19-07-2026, and the plant manager "
                       "stated that part of the roof sheets had blown off during the storm. The exact cause of the "
                       "roof sheet damage requires confirmation.")
        if fsr and "'NATURE OF BUSINESS' entry" in p:
            return rec("narrative:fsr_nature_of_business",
                       "The insured is engaged in grain processing and packing at its unit at Qzpur Industrial "
                       "Estate, Qzpur.")
        if fsr and "'WATER LEVEL INSIDE THE PREMISES' entry" in p:
            facts = []
            if "at a height of about 2 feet" in seen:
                facts.append({"value": "2", "unit": "feet", "location": "godown walls",
                              "area": "finished goods godown", "basis": "water_marks",
                              "reported_by": "our survey record", "date": "25-07-2026", "time": "",
                              "status": "present", "document": "03-JIR first visit.txt", "page": 1,
                              "quote": "water marks were observed on the godown walls at a height of about 2 feet "
                                       "from the floor"})
            paras = ["During our survey on 25-07-2026, water marks were observed on the godown walls at a height "
                     "of about 2 feet from the floor."] if facts else []
            if "about knee deep" in seen:
                paras.append("The plant manager stated that by the morning of 20-07-2026 the water inside the "
                             "godown was about knee deep.")
            return rec("narrative:fsr_water_level", json.dumps({"facts": facts, "paragraphs": paras}))
        named = re.search(r"its upload file name is '([^']+)'", p) or re.search(r"text of '([^']+)'", p)
        if named:
            name = named.group(1)
            return rec("extract:" + name, json.dumps(ANSWERS.get(name) or {"key_values": {"read": name}}))
        if p.startswith(("Extract specifics from documents", "Extract one report field")):
            return rec("legacy", "")
        self.unknown.append(p[:160])
        return rec("unknown", "")


ROUTER = Router()
RT.get_router = lambda *a, **k: ROUTER


def use_router(r: "Router") -> "Router":
    global ROUTER
    ROUTER = r
    RT.get_router = lambda *a, **k: r
    return r


def upload_docs(sid: str, names, contents=None) -> dict:
    return upload(sid, names, dict(DOCS, **(contents or {})))


def read(sid: str) -> dict:
    return R.get_prefetch_status(sid, **ARGS)["prefetch"]


def prepare(sid: str, regenerate: bool = False) -> dict:
    return R.prepare_report_narrative(sid, regenerate=regenerate, **ARGS)["prefetch"]


def reextract(sid: str) -> dict:
    from fastapi import BackgroundTasks
    bt = BackgroundTasks()
    out = R.refresh_prefetch(sid, bt, department="Fire", report_type="FSR", sub_type=TEMPLATE, force=True)
    _run_tasks(bt)
    return out


def generate(sid: str, manual=None, header=None, finalize: bool = False) -> dict:
    handed = read(sid).get("fields") or {}
    req = R.ReportRequest(session_id=sid, manual_fields=copy.deepcopy(manual if manual is not None else handed),
                          header_overrides=header or {}, finalize=finalize, **ARGS)
    rep = R._generate_report_impl(req)["report"]
    docx = R._render_docx(copy.deepcopy(rep), sid)
    pdf = R._render_pdf(copy.deepcopy(rep), sid)
    return dict(report=rep, model=rep.get("fire_fsr") or {}, docx=FX.docx_text(docx), pdf=FX.pdf_text(pdf),
                docx_path=docx, pdf_path=pdf, handed=handed)


def insurer_contents(insurer: str) -> dict:
    """The case's documents with the policy issued by `insurer` (the case record follows with
    write_api(sid, insurer=...)): every other document unchanged."""
    return {"02-Policy schedule.txt": POLICY.replace(INSURER, insurer)}


def build_case(sid: str, names=ALL, insurer: str = "", **api_over) -> dict:
    """Upload `names`, prepare the FSR narrative, generate: the whole first-time path. `insurer`:
    the policy's insurer in the case record and the schedule (default: the fixture's own)."""
    write_api(sid, **dict(api_over, **({"insurer": insurer} if insurer else {})))
    upload_docs(sid, names, insurer_contents(insurer) if insurer else None)
    prepare(sid)
    return generate(sid)
