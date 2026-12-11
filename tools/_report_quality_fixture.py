"""Synthetic Fire + Engineering cases for the report-quality pass, offline.

Shared by tools/test_report_quality_contract.py, tools/test_builder_structured_policy.py,
tools/test_statement_fidelity.py and tools/report_quality_offline.py (the visual
DOCX / PDF artefacts). Nothing here names a real case, insurer or insured.

`harness(...)` runs the REAL production path with every external edge stubbed:
  prefetch blob (fixture)  -> POST /report/prefetch/{sid}/narrative (the real
  generate_narrative, its prompts and post-processors, answered by ScriptRouter)
  -> GET /report/prefetch/{sid} (what the Report Builder is handed)
  -> Builder edits (the frontend's own payload helpers)
  -> _generate_report_impl -> _render_docx / _render_pdf.
The socket layer and every provider entry point are poisoned: a real call raises.
"""
from __future__ import annotations

import copy
import json
import os
import re
import socket
import sys
import tempfile
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for _p in (str(ROOT), str(ROOT / "frontend")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

NET = {"calls": 0}


def offline(tmp: str) -> None:
    """Poison every network / provider edge and point every writer at `tmp`."""
    def boom(*a, **k):
        NET["calls"] += 1
        raise RuntimeError("network / provider call attempted in an offline report-quality test")
    socket.socket.connect = boom
    socket.socket.connect_ex = boom
    socket.create_connection = boom
    urllib.request.urlopen = boom
    import backend.env_loader as EL
    EL.load_project_env = lambda *a, **k: None       # .env would reclaim REPORTS_DIR
    os.environ.update(REPORTS_DIR=os.path.join(tmp, "reports"),
                      UPLOAD_DIR=os.path.join(tmp, "uploads"),
                      USE_REPO_PIPELINE="true", INSURED_BUSINESS_WEB_LOOKUP="false",
                      CHAT_EXTERNAL_LOOKUP="false")
    from backend.llm import router as RT
    for name in ("_cloud_complete", "_openai_complete", "_claude_complete"):
        if hasattr(RT, name):
            setattr(RT, name, boom)
    try:
        import backend.ocr.sarvam_ocr as SO
        SO.sarvam_ocr_pdf = SO.sarvam_prepass = SO.sarvam_ocr_image_bytes = boom
    except Exception:
        pass
    try:
        import backend.rag.embedding_factory as EF
        EF._OpenAIEmbedding._call = boom
    except Exception:
        pass


# ─────────────────────────────────────────────────────────────────────────────
# FIRE
# ─────────────────────────────────────────────────────────────────────────────
FIRE_POLICY_FILE = "02-Policy Schedule BLUS_scan_final(1).pdf"
FIRE_JIR_FILE = "03-JIR_final scan.pdf"
FIRE_STMT_FILE = "04-Guard typed statement.txt"
FIRE_MAIL_FILE = "01-Intimation Mail.pdf"
FIRE_PG_FILE = "05-Plate Glass Policy.pdf"

FIRE_SI = [
    {"description": "Plant &\nMachinery,lift,gen.set,painting\nbooth,compressor,SERVER\nROOM,AC,"
                    "COMPUTERS,WHEEL\nALINMENT MACHINE,GEN\nSET,CAR LIFT,2 POST\nLIFT,CCTV CAMERA,",
     "amount": "3,50,00,000", "sl_no": "1", "level": 1, "value_kind": "main_si"},
    {"description": "STOCK OF NEW\nCARS", "amount": "5,00,00,000", "sl_no": "2"},
    {"description": "CUSTOMER CARS (HELD IN TRUST)", "amount": "1,00,00,000", "sl_no": "3"},
    {"description": "BUILDING", "amount": "2,50,00,000", "sl_no": "4"},
    {"description": "FURNITURE\tFIXTURES  &  FITTINGS", "amount": "40,00,000", "sl_no": "5"},
    {"description": "SPARE PARTS STOCK", "amount": "1,10,00,000", "sl_no": "6"},
    {"description": "PLATE GLASS", "amount": "10,00,000", "sl_no": "7"},
]
for _r in FIRE_SI:
    _r.update(section="Section I - Material Damage", source_file=FIRE_POLICY_FILE,
              source_pages="2", relevance="the insured property damaged in this fire")
    _r.setdefault("level", 1)
    _r.setdefault("value_kind", "main_si")

FIRE_EXCESS = [
    {"claim_type": "MATERIAL\nDAMAGE", "text": "5% OF CLAIM AMOUNT SUBJECT TO\nMINIMUM RS. 10,000",
     "section": "Section I - Material Damage", "source_file": FIRE_POLICY_FILE,
     "source_pages": "3", "relevance": "fire damage to insured property"},
    {"claim_type": "Terrorism", "text": "As per applicable terrorism clause",
     "section": "Terrorism", "source_file": FIRE_POLICY_FILE, "source_pages": "3",
     "relevance": "printed beside the material damage excess"},
]
FIRE_CANDIDATES = [
    {"list": "sum_insured", "description": "LOSS OF RENT", "amount": "12,00,000",
     "source_file": FIRE_POLICY_FILE, "reason": "not judged applicable to this loss"},
    {"list": "excess", "claim_type": "Earthquake", "text": "5% of Sum Insured",
     "name": "5% of Sum Insured", "source_file": FIRE_POLICY_FILE,
     "reason": "earthquake is not this loss"},
]

FIRE_PARTICULARS = {
    "primary": {"total_si": {"figure": 136000000, "method": "words+digits", "page": 2,
                             "document": FIRE_POLICY_FILE},
                "items": [], "excess": []},
    "related": [{"policy_no": "SYN/PG/2026/2222", "claim_no": "SYN-CLM-PG-0002",
                 "policy_type": "STANDARD PLATE GLASS POLICY",
                 "policy_period": "01-04-2026 to 31-03-2027", "total_si": {"figure": 1500000},
                 "relationship": "covering the plate glass of the same premises",
                 "overlap": [{"primary_item": "Plate Glass", "primary_si": 1000000}],
                 "source_document": FIRE_PG_FILE}],
}

FIRE_FIELDS = {
    "ref_no": "SYN/FIRE/QA/0001", "akg_ref": "SYN/FIRE/QA/0001",
    "insured": "M/s. Synthetic Motors Pvt. Ltd.\nPlot 9, Sector 4, Faridabad, Haryana 121004",
    "insured_name": "Synthetic Motors Pvt. Ltd.",
    "insurer": "Synthetic General Insurance Co. Ltd.\nIssuing Office, 2nd Floor, Barakhamba Road, "
               "New Delhi 110001",
    "insurer_claim_no": "SYN-CLM-0001",
    "policy_no": "SYN/BLUS/2026/1111",
    "type_of_policy": "Bharat Laghu Udyam Suraksha Policy",
    "policy_period": "01-04-2026 to 31-03-2027",
    "date_of_loss": "30-09-2026", "date_of_intimation": "01-10-2026",
    "date_of_survey": "02-10-2026, 03-10-2026 & 04-10-2026",
    "fire_loss_location": "Plot 9, Sector 4, Faridabad, Haryana 121004",
    "fire_risk_location": "Plot 9, Sector 4, Faridabad, Haryana 121004",
    "fire_policy_occupancy": "Automobile Showroom and Workshop",
    "cause_of_loss_brief": "Fire",
    "md_intimated_loss": "10,40,00,000",
    "held_in_presence_of": "Mr. Rakesh Contactperson (Accounts Manager)",
    "fire_time_of_loss": "04:50 AM", "fire_time_intimated": "07:45 AM",
    "affected_item_name": "GLASS DOOR, HYDRAULIC LIFT, SERVER ROOM AC CCTV CAMERA, IGBT MODULE",
    "affected_items_specification": (
        "• GLASS DOOR — 4 Nos.\n• HYDRAULIC\nLIFT — 2 Nos., 2 POST\n• SERVER ROOM AC CCTV CAMERA — 6 Nos.\n"
        "• IGBT MODULE OF UPS — 1 No.\n• SPARE PARTS STOCK IN FIRST FLOOR STORE"),
    "about_the_insured": (
        "Synthetic Motors Pvt. Ltd. is an authorised automobile dealership engaged in the sale and "
        "service of passenger cars at Faridabad. THE SHOWROOM AND WORKSHOP OPERATE FROM A TWO-STOREY "
        "BUILDING WITH A FIRST-FLOOR SPARE STORE."),
    "fire_si_rows": json.dumps(FIRE_SI, ensure_ascii=False),
    "fire_excess_rows": json.dumps(FIRE_EXCESS, ensure_ascii=False),
    "_fire_candidates": json.dumps(FIRE_CANDIDATES, ensure_ascii=False),
    "policy_particulars": json.dumps(FIRE_PARTICULARS, ensure_ascii=False),
    "lor_date": "",
}
FIRE_PROV = {k: {"source": "repo:" + FIRE_POLICY_FILE} for k in
             ("fire_si_rows", "fire_excess_rows", "fire_policy_occupancy", "fire_risk_location")}
FIRE_PROV.update({k: {"source": "website_api"} for k in (
    "insured", "insurer", "insurer_claim_no", "policy_no", "type_of_policy", "date_of_loss",
    "date_of_intimation", "date_of_survey", "md_intimated_loss", "fire_loss_location")})
FIRE_PROV.update({"affected_items_specification": {"source": "repo:" + FIRE_JIR_FILE},
                  "about_the_insured": {"source": "repo:" + FIRE_JIR_FILE}})

# The statement exactly as the (synthetic) guard wrote it. English variant.
STATEMENT_EN = (
    "I am working as security guard at this showroom since 2024. On 30-09-2026 I was on night "
    "duty at the main gate.\nAt about 4:30 AM I heard a sound like something falling inside the "
    "workshop. I did not see any person.\n\nAt approximately 4:50 AM I seen smoke coming out from "
    "the first floor spare store. I informed Mr. Sunil, the workshop manager, on phone and I "
    "called the fire brigade on 101. I was told by the neighbour that fire was also seen from the "
    "back side, but I did not see it myself.\n\nThe fire brigade reached at about 5:20 AM and the "
    "fire was controlled by 7:00 AM. I do not know how the fire started. Nobody was inside the "
    "building at that time. I [illegible] the shutter keys to the manager at 7:30 AM.")
# The model answers with the transcription AND a "translation" that silently
# improves the grammar: the English path must print the transcription, not it.
STATEMENT_EN_ANSWER = {
    "found": True, "source_document": FIRE_STMT_FILE, "source_pages": "1",
    "speaker_role": "Security Guard",
    # a contact person named elsewhere -- never the author unless the statement says so
    "speaker_name": "Rakesh Contactperson",
    "source_language": "English", "transcription_original": STATEMENT_EN,
    "translation_english": STATEMENT_EN.replace("I seen", "I saw"),
    "unreadable_spans": ["[illegible]"], "confidence": "medium"}

STATEMENT_HI = (
    "मैं इस शोरूम में सुरक्षा गार्ड के रूप में काम करता हूँ। दिनांक 30-09-2026 को मैं मुख्य गेट पर रात की "
    "ड्यूटी पर था।\n\nलगभग सुबह 4:50 बजे मैंने पहली मंज़िल के स्पेयर स्टोर से धुआँ निकलते देखा। मैंने "
    "मैनेजर को फोन किया और 101 पर फायर ब्रिगेड को बुलाया। मैंने शटर की [अस्पष्ट] चाबियाँ मैनेजर को दीं।"
    "\n\nमुझे नहीं पता कि आग कैसे लगी। मैंने कोई व्यक्ति नहीं देखा।")
STATEMENT_HI_EN = (
    "I work as a security guard at this showroom. On 30-09-2026 I was on night duty at the main "
    "gate.\n\nAt approximately 4:50 AM I saw smoke coming out of the spare store on the first "
    "floor. I phoned the manager and called the fire brigade on 101. I gave the [unclear] keys of "
    "the shutter to the manager.\n\nI do not know how the fire started. I did not see any person.")
STATEMENT_HI_ANSWER = {
    "found": True, "source_document": FIRE_STMT_FILE, "source_pages": "1",
    "speaker_role": "Security Guard", "speaker_name": "", "source_language": "Hindi",
    "transcription_original": STATEMENT_HI, "translation_english": STATEMENT_HI_EN,
    "unreadable_spans": ["[unclear]"], "confidence": "medium"}

FIRE_OBSERVATIONS = "\n".join("- " + x for x in [
    "We observed that the fire had originated in the first-floor spare store, where the steel "
    "racks were buckled and the stored spare parts were reduced to ash (Annexure: "
    + FIRE_JIR_FILE + ").",
    "We observed that the roof sheets above the store had collapsed at two locations and the "
    "purlins showed heat distortion over about 40 sq.m.",
    "We observed that soot deposits covered the walls of the ground-floor workshop, while the "
    "showroom display area was affected by smoke only.",
    "We observed that the electrical distribution board adjoining the store was charred; whether "
    "it was the source of the fire has not been established.",
    "Glass door damaged.", "Hydraulic lift damaged.", "CCTV cameras damaged.",
    "Server room AC damaged.", "Compressor damaged.",
    "SEVEN NEW CARS PARKED IN THE WORKSHOP BAY CARRIED HEAT AND SOOT DAMAGE TO THEIR PAINT AND "
    "INTERIORS AND WERE SEGREGATED FOR INSPECTION.",
    "The plate glass of the showroom front is also insured under a separate policy (Annexure: "
    "Policy Copy), and the two covers are to be confirmed against each other.",
    "We advised the Insured to preserve the damaged parts and to submit the stock register, the "
    "purchase invoices and the fire brigade report (Annexure: " + FIRE_MAIL_FILE + ").",
    "The fire brigade report and the police daily diary entry are awaited.",
])

FIRE_NARRATIVE = {
    "fire_circumstances": (
        "On 30-09-2026, in the early hours, the security guard on night duty noticed smoke from the "
        "first-floor spare\nstore of the showroom and informed the workshop manager; the fire brigade "
        "was called and the fire was brought under control by about 7:00 AM, as recorded in the joint "
        "inspection report (Annexure: " + FIRE_JIR_FILE + ").\n\n"
        "THE EXACT CAUSE OF THE FIRE IS NOT ESTABLISHED BY THE DOCUMENTS. The fire affected the spare "
        "store, the workshop and the vehicles parked in the workshop bay (Annexure: Intimation Mail)."),
    "fire_nature_extent": (
        "The spare parts stock in the first-floor store was burnt, the roof sheets above it collapsed "
        "and the\nworkshop walls carried heavy soot; the vehicles in the workshop bay carried heat and "
        "soot damage while the showroom was affected by smoke only."),
    "fire_observations": FIRE_OBSERVATIONS,
    "fire_pp_cause": (
        "The documents record a fire that started in the first-floor spare store. No sign of forced "
        "entry or malicious act was reported. The exact cause of the fire has not been conclusively "
        "established from the documents available and remains subject to further investigation."),
    "fire_semantic": {
        "affected_premises": "affected showroom and workshop premises",
        "actual_premises_use": "being used as an automobile showroom and workshop",
        "insured_business_short": "automobile dealership", "loss_nature": "fire damage",
        "occupancy_conforms": "yes",
        "property_match": {"insured_category": "", "damaged_items": "", "comes_under_definition": "",
                           "excluded_items": ""}},
}

FIRE_BUNDLE = "\n".join(
    f"===== DOCUMENT: {fn} (TYPE: {t}) =====\n[p1]\n{txt}" for fn, t, txt in (
        (FIRE_MAIL_FILE, "INTIMATION", "Fire at showroom on 30-09-2026. LOR will be shared."),
        (FIRE_POLICY_FILE, "POLICY", "Bharat Laghu Udyam Suraksha Policy schedule."),
        (FIRE_JIR_FILE, "JIR",
         "Joint inspection: first floor spare store burnt, steel racks buckled, spare parts reduced to ash; "
         "roof sheets above the store collapsed at two locations, purlins with heat distortion "
         "over about 40 sq.m; soot deposits on the ground-floor workshop walls, showroom display "
         "area affected by smoke only; electrical distribution board adjoining the store charred, "
         "source of fire not established. Glass door, hydraulic lift, CCTV cameras, server room "
         "AC and compressor damaged. Seven new cars in the workshop bay with heat and soot damage "
         "to paint and interiors, segregated for inspection. No sign of forced entry or malicious "
         "act. Insured advised to preserve the damaged parts; stock register, purchase invoices "
         "and fire brigade report requested."),
        (FIRE_STMT_FILE, "STATEMENT", STATEMENT_EN),
        (FIRE_PG_FILE, "POLICY", "Standard Plate Glass Policy."),
    ))
FIRE_REPO = {"documents": {FIRE_MAIL_FILE: {"doc_type": "INTIMATION"},
                           FIRE_POLICY_FILE: {"doc_type": "POLICY"},
                           FIRE_JIR_FILE: {"doc_type": "JIR"},
                           FIRE_STMT_FILE: {"doc_type": "STATEMENT"},
                           FIRE_PG_FILE: {"doc_type": "POLICY"}},
             "_cache_bundle": FIRE_BUNDLE}


# ─────────────────────────────────────────────────────────────────────────────
# ENGINEERING (WTG)
# ─────────────────────────────────────────────────────────────────────────────
ENG_JIR_FILE = "JIR_WTG-07 site visit scan.pdf"
ENG_POLICY_FILE = "Policy Copy MB 2026.pdf"
ENG_SI = [
    {"description": "SECTION I - MATERIAL DAMAGE", "amount": "", "level": 0, "value_kind": "section",
     "section": "Section I", "applies_to_loss": True, "relevance": "heading"},
    {"description": "WIND TURBINE\nGENERATORS (10 NOS.)", "amount": "1,20,00,00,000", "level": 1,
     "value_kind": "main_si", "section": "Section I", "applies_to_loss": True,
     "relevance": "the damaged WTG is one of the insured machines", "sl_no": "1",
     "source_file": ENG_POLICY_FILE},
    {"description": "SUBSTATION AND\tPOOLING EQUIPMENT", "amount": "8,00,00,000", "level": 1,
     "value_kind": "main_si", "section": "Section I", "applies_to_loss": False,
     "relevance": "not affected", "sl_no": "2", "source_file": ENG_POLICY_FILE},
]
ENG_FIELDS = {
    "ref_no": "SYN/ENG/QA/0002", "akg_ref": "SYN/ENG/QA/0002",
    "insured": "M/s. Synthetic Windpower Ltd.\nSurvey No. 12, Village Testpur, Kutch, Gujarat",
    "insurer": "Synthetic Assurance Co. Ltd.\nCorporate Office, Mumbai 400001",
    "insurer_claim_no": "SYN-ENG-CLM-9", "policy_no": "SYN/MB/2026/3333",
    "type_of_policy": "Machinery Breakdown Policy", "policy_period": "01-04-2026 to 31-03-2027",
    "date_of_loss": "12-09-2026", "date_of_intimation": "14-09-2026", "date_of_survey": "18-09-2026",
    "location_of_loss": "WTG No. 07, Village Testpur, Kutch, Gujarat",
    "affected_item_name": "SGL MAKE 2100 KW WIND POWER GENERATOR",
    "affected_items_specification": "• SGL MAKE 2100 KW WIND POWER GENERATOR\n• IGBT\nMODULE OF CONVERTER — 2 Nos.",
    "md_intimated_loss": "45,00,000",
    "policy_excess": "5% OF CLAIM AMOUNT SUBJECT TO MINIMUM RS. 1,00,000",
    "deductible_excess": "5% OF CLAIM AMOUNT SUBJECT TO MINIMUM RS. 1,00,000",
    "policy_clauses": "• Designation of Property Clause\n• 72 Hours Clause",
    "policy_warranties": "• Warranted that the machines are maintained as per OEM",
    "policy_conditions": "• Reasonable precautions condition",
    "policy_exclusions": "• Wear and tear",
    "policy_addon_covers": "• Escalation Cover",
    "wtg_insured_business": "Generation and sale of wind power",
    "wtg_total_nos": "10", "wtg_total_capacity": "21 MW", "wtg_affected_capacity": "2.1 MW",
    "preamble": "This is to certify that, as per instruction received from the insurers, we surveyed the loss.",
    "about_the_insured": "SYNTHETIC WINDPOWER LTD. OPERATES A 21 MW WIND FARM IN KUTCH.",
    "si_ai_rows": json.dumps(ENG_SI, ensure_ascii=False),
    "preliminary_reserve": "40,00,000",
}
ENG_PROV = {k: {"source": "website_api"} for k in (
    "insured", "insurer", "insurer_claim_no", "policy_no", "type_of_policy", "date_of_loss",
    "date_of_intimation", "md_intimated_loss")}
ENG_PROV.update({k: {"source": "repo:" + ENG_JIR_FILE} for k in (
    "affected_item_name", "affected_items_specification", "about_the_insured")})
ENG_PROV.update({k: {"source": "repo:" + ENG_POLICY_FILE} for k in (
    "policy_excess", "si_ai_rows", "policy_clauses")})
ENG_OCCURRENCE = "\n".join("- " + x for x in [
    "We observed that the 2100 kW generator of WTG-07 tripped on 12-09-2026 on a converter fault "
    "alarm recorded by the SCADA system, and the turbine has remained shut down since (Annexure: "
    + ENG_JIR_FILE + ").",
    "We observed that two IGBT modules of the converter showed burn marks at their terminals; the "
    "OEM service report attributes the trip to their failure (Annexure: OEM Report).",
    "We observed that the remaining nine machines were generating normally at the time of survey.",
    "The OEM has quoted for the replacement of both modules, and the quotation is under review.",
])
ENG_BUNDLE = "\n".join(
    f"===== DOCUMENT: {fn} (TYPE: {t}) =====\n{txt}" for fn, t, txt in (
        (ENG_JIR_FILE, "JIR", "WTG-07 converter IGBT failure; SCADA alarm."),
        (ENG_POLICY_FILE, "POLICY", "Machinery Breakdown Policy schedule."),
    ))
ENG_REPO = {"documents": {ENG_JIR_FILE: {"doc_type": "JIR"}, ENG_POLICY_FILE: {"doc_type": "POLICY"}},
            "_cache_bundle": ENG_BUNDLE}


class ScriptRouter:
    """Recorded provider answers, matched on the prompt's own section words.
    Counts every call; an unknown prompt fails loudly."""

    def __init__(self, statement_answer=None):
        self.calls = []
        self.statement_answer = statement_answer or STATEMENT_EN_ANSWER

    def complete(self, prompt, task="deep", max_tokens=2048, system=""):
        return self.cached_complete(prompt, "", task, max_tokens, system)

    def cached_complete(self, prompt, cache_context="", task="deep", max_tokens=2048, system="",
                        **_kw):
        p = str(prompt or "")
        self.calls.append({"task": task, "max_tokens": max_tokens, "head": p[:120]})
        if "TRANSCRIBE the written STATEMENT" in p:
            return json.dumps(self.statement_answer, ensure_ascii=False)
        if "CIRCUMSTANCES OF LOSS" in p and "Write the" in p:
            return FIRE_NARRATIVE["fire_circumstances"]
        if "NATURE & EXTENT OF DAMAGE" in p and "Write the" in p:
            return FIRE_NARRATIVE["fire_nature_extent"]
        if "OBSERVATIONS & FINDINGS" in p and "Write the" in p:
            return FIRE_NARRATIVE["fire_observations"]
        if "FIRE REPORT FACTS" in p:
            return json.dumps(FIRE_NARRATIVE["fire_semantic"])
        if "'CAUSE OF LOSS' for the POLICY PURVIEW" in p:
            return FIRE_NARRATIVE["fire_pp_cause"]
        if "Occurrence of Loss & Observation" in p:
            return ENG_OCCURRENCE
        raise AssertionError("unscripted prompt: " + p[:200])


def fire_case(statement_answer=None, statement_source=None):
    """`statement_source`: the statement document's own stored text (default: the
    answer's transcription -- a typed statement read exactly). The fidelity gate
    checks the transcription against it."""
    repo = copy.deepcopy(FIRE_REPO)
    ans = statement_answer or STATEMENT_EN_ANSWER
    src = statement_source if statement_source is not None else ans.get("transcription_original", "")
    repo["_cache_bundle"] = repo["_cache_bundle"].replace(STATEMENT_EN, src)
    return dict(fields=copy.deepcopy(FIRE_FIELDS), prov=copy.deepcopy(FIRE_PROV),
                repo=repo, department="Fire", report_type="ILA",
                sub_type="Fire", router=ScriptRouter(statement_answer))


def eng_case(report_type="ILA"):
    return dict(fields=copy.deepcopy(ENG_FIELDS), prov=copy.deepcopy(ENG_PROV),
                repo=copy.deepcopy(ENG_REPO), department="Engineering",
                report_type=report_type, sub_type="WTG", router=ScriptRouter())


class Harness:
    """One synthetic case through the production report path, offline."""

    def __init__(self, case: dict, sid: str):
        self.c, self.sid = case, sid
        import backend.rag.ingestion as ING
        import backend.rag.doc_repo as DR
        import backend.llm.router as RT
        import backend.rag.field_cache as FC
        import backend.db.user_overrides_db as UO
        from backend.api import report as R
        self.R = R
        prefetch = {"status": "ready", "fields": case["fields"],
                    "field_provenance": case["prov"], "detailed_observations": {}}

        class _Pipe:
            def __init__(self, *_a, **_k):
                pass

            def get_report_prefetch(self, *_a, **_k):
                return copy.deepcopy(prefetch)
        ING.IngestionPipeline = _Pipe
        DR.load_repo = lambda *_a, **_k: copy.deepcopy(case["repo"])
        RT.get_router = lambda *_a, **_k: case["router"]
        # The field cache and the overrides DB are REAL storage: never touched here.
        FC.save_fields = lambda *a, **k: None
        FC.load_common_fields = lambda *a, **k: {}
        FC.load_report_type_fields = lambda *a, **k: {}
        UO.get_overrides = lambda *a, **k: {}
        R._apply_report_selections = lambda *a, **k: []

    def args(self):
        c = self.c
        return dict(report_type=c["report_type"], sub_type=c["sub_type"], department=c["department"])

    def prepare_narrative(self) -> dict:
        """POST /report/prefetch/{sid}/narrative (the explicit, billed action)."""
        a = self.args()
        return self.R.prepare_report_narrative(self.sid, **a)["prefetch"]["fields"]

    def handed(self) -> dict:
        """GET /report/prefetch/{sid}: what the Report Builder is handed (a read)."""
        a = self.args()
        return self.R.get_prefetch_status(self.sid, **a)["prefetch"]["fields"]

    def generate(self, manual_fields: dict, header: dict | None = None, **extra) -> dict:
        """POST /report/generate with the Builder's payload: manual_fields plus the
        structure edits (custom_fields, custom_sections, deleted_fields, ...)."""
        req = self.R.ReportRequest(session_id=self.sid, manual_fields=manual_fields,
                                   header_overrides=header or {}, **self.args(), **extra)
        return self.R._generate_report_impl(req)["report"]

    def render(self, report: dict) -> tuple:
        docx = self.R._render_docx(copy.deepcopy(report), self.sid)
        pdf = self.R._render_pdf(copy.deepcopy(report), self.sid)
        return docx, pdf


def docx_text(path) -> str:
    """Every paragraph of the DOCX in document order, nested tables included."""
    import docx
    from docx.oxml.ns import qn
    d = docx.Document(path)
    out = []
    for p in d.element.body.iter(qn("w:p")):
        # Read the actual run structure: joining only w:t silently concatenates
        # words separated by explicit Word breaks/tabs, including nested cells.
        t = "".join((x.text or "") if x.tag == qn("w:t") else
                    "\n" if x.tag in (qn("w:br"), qn("w:cr")) else
                    "\t" if x.tag == qn("w:tab") else "" for x in p.iter())
        if t.strip():
            out.append(t)
    return "\n".join(out)


def pdf_text(path) -> str:
    import fitz
    with fitz.open(path) as doc:
        return "\n".join(page.get_text() for page in doc)


def pdf_body_text(path) -> str:
    """Body-only oracle for quotation fidelity across page boundaries.

    Running header/footer text is outside the quote. Layout tests must keep
    using pdf_text/get_text so the furniture itself is independently checked.
    """
    import fitz
    with fitz.open(path) as doc:
        return "\n".join(page.get_text(clip=fitz.Rect(
            0, 50, page.rect.width, page.rect.height - 35)) for page in doc)


def flat(s: str) -> str:
    """Whitespace-insensitive form for comparing printed text (line wraps differ)."""
    return re.sub(r"\s+", " ", str(s or "")).strip()


def tmpdir(prefix: str) -> str:
    return tempfile.mkdtemp(prefix=prefix)
