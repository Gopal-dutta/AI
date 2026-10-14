"""A synthetic CFS / container claim with the FAILURE SHAPES of a controlled real run.

Nothing here names a real case, insurer, insured, container, vessel or place. Shapes:
  * a reefer container (another party's, held in the CFS's custody) damaged by an
    unknown trailer; the policy carries an own-equipment section (Sec I, machinery
    breakdown of handling equipment) AND a care-and-custody liability section
    (Sec II), and the relevance stage tied the loss to the WRONG one;
  * the Sec I schedule figure is the section's AOA / AOY limit (its own term says so);
  * the container number typed by three documents, misread by OCR on two handwritten
    ones (one reading fails ISO 6346, one passes it and still differs);
  * an OCR-only estimate, an outlier arrival date, a disputed destuffing date;
  * a survey address with a landmark and an OCR variant of the CFS code;
  * an incident NOTICE the model returned as "the statement";
  * minutes of meeting that LIST other documents (tally, movement report, invoice);
  * a handwritten case reference read wrongly;
  * narrative written with every defect the guard must catch.
"""
from __future__ import annotations

import copy
import json

POLICY = "qz-01-schedule.pdf"
NOTE = "qz-02-scan.jpg"
MOVE = "qz-03-scan.jpeg"
TALLY = "qz-04-scan.jpg"
JIR = "qz-05.pdf"
MOM = "qz-06.pdf"

CONTAINER = "QZXU6042151"          # ISO 6346 valid (check digit 1)
CONTAINER_OCR_BAD = "GZXUG 042151"  # 5 letters + 6 digits: fails the format
REF = "AKG/QZ/26-27/09901"

SEC1, SEC2 = "Sec I", "Sec II"


def _iso6346_valid(code: str) -> bool:
    """ISO 6346 check digit, computed here so the fixture builds on any code base."""
    vals, v = {}, 10
    for ch in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
        v += 1 if v % 11 == 0 else 0
        vals[ch] = v
        v += 1
    if len(code) != 11 or not code[:4].isalpha() or not code[4:].isdigit():
        return False
    total = sum((vals[c] if c.isalpha() else int(c)) * 2 ** i for i, c in enumerate(code[:10]))
    return (total % 11) % 10 == int(code[10])


def iso_valid_variant(code: str) -> str:
    """A different, still ISO-valid reading of `code` (two digits changed)."""
    iso6346_valid = _iso6346_valid
    digits = "0123456789"
    for i in range(4, 10):
        for j in range(i + 1, 10):
            for a in digits:
                for b in digits:
                    v = code[:i] + a + code[i + 1:j] + b + code[j + 1:]
                    if v != code and a != code[i] and b != code[j] and iso6346_valid(v):
                        return v
    raise AssertionError("no valid variant")


def policy_structure() -> dict:
    return {
        "sum_insured_rows": [
            {"sl_no": "1", "description": "Machinery breakdown of handling equipment within the terminal",
             "amount": "2,00,00,000.00", "level": 1, "section": SEC1, "value_kind": "main_si",
             "source_pages": "1-6", "applies_to_loss": True,
             "relevance": "container handling equipment damage at the terminal"},
            {"sl_no": "2", "description": "Public Liability Cover", "amount": "10,00,00,000.00",
             "level": 1, "section": SEC2, "value_kind": "main_si", "source_pages": "1-6",
             "applies_to_loss": False},
        ],
        "excess": [
            {"claim_type": "Sec I - Other than AOG", "text": "Rs. 25,000", "section": SEC1,
             "source_pages": "1-6", "applies_to_loss": True,
             "relevance": "impact damage is a non-AOG peril under Sec I"},
            {"claim_type": "Sec II - Laden Reefer Container",
             "text": "5% of claim amount subject to min. Rs. 50,000", "section": SEC2,
             "source_pages": "1-6", "applies_to_loss": False},
        ],
        "section_terms": [
            {"section": SEC1, "kind": "cover_wording",
             "text": "Physical damage to the insured's handling equipment incl. machinery breakdown "
                     "within the terminal", "limit": "", "source_pages": "1-6"},
            {"section": SEC1, "kind": "limit",
             "text": "Total Asset Value (CPM): INR 12,34,56,789 (Liability is limited to Rs. "
                     "2,00,00,000/- for AOA/AOY)", "limit": "2,00,00,000", "source_pages": "1-6"},
            {"section": SEC2, "kind": "cover_wording",
             "text": "It covers liability of cargo & containers arising out of contractual liability "
                     "stemming from the insured's negligence, resulting in loss / damage to "
                     "containers / cargo whilst in the insured's care & custody.",
             "limit": "", "source_pages": "1-6"},
            {"section": SEC2, "kind": "limit",
             "text": "Total Liability under Sec II for AOA/AOY: Rs. 10,00,00,000/-",
             "limit": "10,00,00,000", "source_pages": "1-6"},
        ],
        "insured_items": [
            {"identifier": "QZFL-0001", "description": "Diesel fork lift 3 ton", "amount": "9,00,000.00"},
            {"identifier": "QZRS-0002", "description": "Reach stacker 45 ton", "amount": "3,50,00,000.00"},
        ],
    }


def texts(variant: str) -> dict:
    return {
        POLICY: ("Policy Schedule - Special Contingency Excluding Liability\nPolicy Number: QZ/SC/2026/0001\n"
                 "Premium 5,00,000.00\nCGST 45,000.00\nTotal\n5,90,000.00"),
        NOTE: ("INCIDENT NOTES\n\nThis is to inform you that, regarding an accident involving container "
               "NO-" + CONTAINER + "/40' was arrived at Qzz CFS QZP on 02-09-2026 at 10:15 hrs & said "
               "box was placed along side warehouse area as scheduled DE-stuff plan as on 5-09-2026.\n\n"
               "On 05-09-2026 it is learnt that the front side of the container got damaged by outside "
               "unknown trailer on 04-09-26.\n\nThe LCL container was destuffed on 05-09-26 and all the "
               "cargo inside the container were found intact condition.\n\nContainer No." + CONTAINER
               + "/40 Shipping Line : Qzz Lines"),
        MOVE: ("CONTAINER MOVEMENT REPORT Container / Job No: " + CONTAINER + " DATE OF ARRIVAL 02/09/2026 "
               "10:15 DATE OF DELIVERY / DESTUFF 05/09/2026 18:00 LINE NAME QZZ LINES"),
        TALLY: ("LCL Container Destuffing/Tally/Report Tally Sheet No : 7001 Destuff Date : 03/09/2026 "
                "11:00 Container No : " + CONTAINER + " Item Goods Desc. Destuff Short Qty 10.1 Qzz "
                "panels 12.00 0.00 10.2 Qzz cables and fittings 3.00 9.00"),
        JIR: ("JOINT INSPECTION REPORT AKG Ref No. AKG/QZ/26-27-0991 Date of Loss 04.09.2026 Date of "
              "Survey 08.09.2026 Name of Insured Qzz Freight Station Ltd. Place of Survey (Address) Qzz "
              "Freight Station Ltd. CFS, QPZ, 3, Qzz Road, Qzzpur-999099 near Qzz Godown. Cause of "
              "loss Accident. Item Affected Condensar Coil unit including fitment accessories of Reefer "
              "Container.\n[p2]\naccidentally hit the front side of the container bearing No.- "
              + CONTAINER_OCR_BAD + ", Size 40ft. resulting in damage to the condenser coil unit "
              "including fitment accessories both internally and externally."),
        MOM: ("Minutes of Meeting AKG Ref: AKG/QZ/26-27/09907 Survey Date: 08.09.2026 Time Held: 3:30 "
              "Document Collected: Copy of Container movement Report, Destuffing tally Sheet, IGM. Points "
              "Discussed and agreed: During the course of our survey on 08.09.26, we visited Qzz Freight "
              "Station Ltd. CFS, QPZ, 3, Qzz Road, Near Qzz Godown, Qzp- 999099, for Inspection of the "
              "damage sustained to the Reefer Container. Mr. Qzz Rep informed us that the Subject "
              "Container bearing NO. " + variant[:4] + " " + variant[4:] + ", Size-40ft. had arrived by "
              "truck to Qzz CFS, QPZ on 08.09.26 09:30 hrs. As informed, on 04.09.26 an unknown trailer "
              "truck accidentally hit the front side of the Subject Reefer Container. A Service Engineer "
              "had verbally assessed that the condenser coil unit had sustained damage. The estimated "
              "loss was stated to be approximately Rs. 1,80,000/- During our inspection, we observed the "
              "subject damaged Reefer Container standing separately inside the Qzz Freight Station Ltd. "
              "QPZ, CFS near the office premises. We have requested to provide the purchase invoice of "
              "the container, contract copy with the owner of the container, estimate of loss, CCTV "
              "footage etc., However, the same was not provided to us during our physical inspection."),
    }


DOC_TYPES = {POLICY: "POLICY", NOTE: "GENERAL", MOVE: "GENERAL", TALLY: "GENERAL", JIR: "JIR", MOM: "MOM"}


def doc_fields(variant: str) -> dict:
    return {
        POLICY: {"insured": "QZZ FREIGHT STATION LIMITED\n9 QZZ AVENUE, QZZPUR 999001",
                 "insurer": "QZZ GENERAL INSURANCE COMPANY LIMITED\nQZZ BUSINESS OFFICE XIX, QZZPUR 999002",
                 "policy_no": "QZ/SC/2026/0001",
                 "type_of_policy": "Special Contingency Excluding Liability",
                 "policy_period": "Policy Effective from 00:00 hours, on 01/07/2026 to midnight of 30/06/2027",
                 "risk_location": "CFS QZP, Qzz Road, Qzzpur - 999099",
                 "policy_structure": policy_structure()},
        NOTE: {"date_of_loss": "04-09-26", "location_of_loss": "Qzz CFS QZP",
               "affected_item_name": "condenser coil unit including fitment accessories",
               "item_quantities": [{"item": "condenser coil unit including fitment accessories",
                                    "condition": "damaged due to the said hit",
                                    "context": "Container No. " + CONTAINER + "/40' reefer container"}],
               "statement_by": "Qzz Signatory", "statement_date": "08/09/2026",
               "key_values": {"Container No": CONTAINER + "/40", "Arrival date": "02-09-2026 at 10:15 hrs",
                              "Destuff date": "05-09-26", "Shipping Line": "Qzz Lines"}},
        MOVE: {"key_values": {"Container_No": CONTAINER, "Date_of_Arrival": "02/09/2026 10:15",
                              "Date_of_Delivery_Destuff": "05/09/2026 18:00", "Line_Name": "QZZ LINES"}},
        TALLY: {"container_no": CONTAINER, "destuff_date": "03/09/2026 11:00",
                "key_values": {"Tally Sheet No": "7001", "Destuff Date": "03/09/2026 11:00",
                               "Container No": CONTAINER},
                "item_quantities": [
                    {"item": "Qzz panels", "quantity": "12.00", "unit": "Pkgs", "condition": "Excess 0.00"},
                    {"item": "Qzz cables and fittings", "quantity": "12.00", "unit": "Pkgs",
                     "condition": "Short Qty 9.00"}]},
        JIR: {"insured": "Qzz Freight Station Ltd.\nCFS, QPZ, 3, Qzz Road, Qzzpur-999099 near Qzz Godown",
              "akg_ref": "AKG/QZ/26-27-0991", "date_of_loss": "04.09.2026", "date_of_survey": "08.09.2026",
              "location_of_loss": "Qzz Freight Station Ltd. CFS, QPZ 3, Qzz Road, Qzzpur-999099. near Qzz Godown",
              "place_held_at": "Qzz Freight Station Ltd. CFS, QPZ, 3, Qzz Road, Qzzpur-999099 near Qzz Godown",
              "held_in_presence_of": "Mr. Qzz Rep Kumar - Dy. Manager, Operations",
              "cause_of_loss_short": "Accident",
              "affected_item_name": "Condensar Coil unit including fitment accessories of Reefer Container",
              "item_quantities": [{"item": "Condenser Coil unit including fitment accessories",
                                   "specification": "of Reefer Container bearing No.- " + CONTAINER_OCR_BAD
                                                    + ", Size 40ft",
                                   "condition": "damaged both internally and externally",
                                   "context": "front side of the container accidentally hit by unknown "
                                              "trailer truck on 04.09.2026"}]},
        MOM: {"akg_ref": "AKG/QZ/26-27/09907", "date_of_survey": "08.09.2026", "meeting_date": "08.09.2026",
              "place_held_at": "Qzz Freight Station Ltd, CFS, QPZ, 3, Qzz Road, near Qzz Godown Qzzpur - 999099",
              "held_in_presence_of": ["Dy. Manager, operation"],
              "documents_requested": ["purchase invoice of the container",
                                      "contract copy with the owner of the container",
                                      "estimate of loss", "CCTV footage"],
              "estimated_loss": "Rs. 1,80,000/-",
              "affected_item_name": "Condenser coil unit including fitment accessories",
              "cause_of_loss_short": "an unknown trailer truck accidentally hit the front side of the "
                                     "Subject Reefer Container"},
    }


API_FIELDS = {
    "ref_no": REF, "insured": "Qzz Freight Station Limited\n9 Qzz Avenue, Qzzpur 999001",
    "insurer": "Qzz General Insurance Company Limited", "policy_no": "QZ/SC/2026/0001",
    "type_of_policy": "Special Contingency Excluding Liability",
    "policy_period": "From 01 Jul 2026 To 30 Jun 2027", "date_of_loss": "04 Sep 2026",
    "date_of_intimation": "07 Sep 2026", "date_of_appointment": "07 Sep 2026",
    "date_of_survey": "2026-09-08", "md_intimated_loss": "150,000.00",
    "location_of_loss": "M/s Qzz Freight Station Limited, CFS, QZP, 3, Qzz Road, Qzzpur",
    "held_in_presence_of": "Qzz Rep (9000000000)", "cause_of_loss_brief": "IMPACT DAMAGE",
    "insurer_claim_no": "Awaited",
}


def make_repo(profile: str = "fire") -> dict:
    """The doc_repo shape repo_fill reads, with the claim documents' OCR text."""
    from backend.rag.source_roles import classify_source_roles
    variant = iso_valid_variant(CONTAINER)
    tx, fl = texts(variant), doc_fields(variant)
    documents, by_field = {}, {}
    for fn, f in fl.items():
        documents[fn] = {"doc_type": DOC_TYPES[fn], "fields": copy.deepcopy(f),
                         "field_pages": {k: "1" for k in f},
                         "source_roles": classify_source_roles(tx[fn])}
        for k, v in f.items():
            by_field.setdefault(k, []).append({"value": copy.deepcopy(v), "source": fn,
                                               "doc_type": DOC_TYPES[fn], "pages": "1"})
    bundle = "\n".join("===== DOCUMENT: %s (TYPE: %s) =====\n[p1]\n%s" % (fn, DOC_TYPES[fn], t)
                       for fn, t in tx.items())
    repo = {"documents": documents, "by_field": by_field, "doc_types": dict(DOC_TYPES),
            "_cache_bundle": bundle,
            "_page_kinds": {fn: ({"1": "digital"} if fn == POLICY else {"1": "ocr", "2": "ocr"})
                            for fn in DOC_TYPES}}
    if profile:
        repo["_profile"] = profile
    return repo


def api_prov() -> dict:
    return {k: {"source": "website_api"} for k in API_FIELDS}


# The narrative a model wrote: every defect of the real run, to be caught by the guard.
NARRATIVE = {
    "fire_circumstances": (
        "On 04-09-2026, an unknown trailer truck accidentally hit the front side of the reefer container "
        "bearing number " + CONTAINER_OCR_BAD + ", size 40 ft, which was standing inside the premises of "
        "M/s Qzz Freight Station Limited, CFS, QZP, 3, Qzz Road, Qzzpur.\n\n"
        "The container had arrived by truck to Qzz CFS, QPZ on 02-09-2026 at 10:15 hrs."),
    "fire_nature_extent": (
        "The condenser coil unit including fitment accessories was damaged both internally and "
        "externally. During our inspection, we observed the subject damaged Reefer Container standing "
        "separately inside the Qzz Freight Station Ltd. QPZ, CFS near the office premises; the damaged "
        "portion of the front side body had already been repaired for safety purposes."),
    "fire_observations": "\n".join("- " + x for x in [
        "We inspected the subject Reefer Container bearing No. " + CONTAINER_OCR_BAD + ", Size-40ft., "
        "standing separately inside the Qzz Freight Station Ltd. QPZ, CFS near the office premises.",
        "The insured's representative informed us that a service engineer had verbally assessed that the "
        "condenser coil unit had sustained damage, with an estimated loss of approximately Rs. 1,80,000.",
        "The LCL cargo inside the container was destuffed on 05-09-2026, and as recorded in the "
        "Destuffing Tally Report, all cargo items were found intact.",
        "The requested documents, namely the purchase invoice of the container, contract copy with the "
        "owner and the estimate of loss, were not provided during the physical inspection. The insured's "
        "representative informed that they would be provided by email.",
    ]),
    "fire_pp_cause": (
        "The cause of loss was intimated as impact damage.\n"
        "The minutes of meeting record that the subject container had arrived by truck to Qzz CFS, QPZ on "
        "08-09-2026 at 09:30 hours. It was stated that on 04-09-2026 an unknown trailer truck "
        "accidentally hit the front side of the subject reefer container."),
    "fire_semantic": {
        "affected_premises": "the CFS premises", "actual_premises_use": "a container freight station",
        "insured_business_short": "container freight station", "loss_nature": "impact damage",
        "occupancy_conforms": "undetermined",
        "property_match": {"insured_category": "", "damaged_items": "", "comes_under_definition": "",
                           "excluded_items": ""}},
}
# The model returned the incident NOTICE as "the statement".
STATEMENT_ANSWER = {
    "found": True, "source_document": NOTE, "source_pages": "1", "speaker_role": "Dy. Manager",
    "speaker_name": "", "source_language": "English",
    "transcription_original": "This is to inform you that the front side of the container got damaged.",
    "translation_english": "This is to inform you that the front side of the container got damaged.",
    "unreadable_spans": [], "confidence": "high"}


class Router:
    """Recorded answers for the Fire narrative prompts; an unknown prompt fails loudly."""

    def __init__(self):
        self.calls = []

    def complete(self, prompt, task="deep", max_tokens=2048, system=""):
        return self.cached_complete(prompt, "", task, max_tokens, system)

    def cached_complete(self, prompt, cache_context="", task="deep", max_tokens=2048, system="", **_kw):
        p = str(prompt or "")
        self.calls.append(p[:80])
        if "TRANSCRIBE the written STATEMENT" in p:
            return json.dumps(STATEMENT_ANSWER)
        if "CIRCUMSTANCES OF LOSS" in p and "Write the" in p:
            return NARRATIVE["fire_circumstances"]
        if "NATURE & EXTENT OF DAMAGE" in p and "Write the" in p:
            return NARRATIVE["fire_nature_extent"]
        if "OBSERVATIONS & FINDINGS" in p and "Write the" in p:
            return NARRATIVE["fire_observations"]
        if "FIRE REPORT FACTS" in p:
            return json.dumps(NARRATIVE["fire_semantic"])
        if "'CAUSE OF LOSS' for the POLICY PURVIEW" in p:
            return NARRATIVE["fire_pp_cause"]
        raise AssertionError("unscripted prompt: " + p[:200])


def filled(profile: str = "fire"):
    """(repo, fields, prov) after the REAL exact-fill (reconciliation, gate, typing)."""
    from backend.rag import repo_fill as RF
    repo = make_repo(profile)
    fields, prov = RF.fill_exact_fields(repo, dict(API_FIELDS), api_prov())
    return repo, fields, prov
