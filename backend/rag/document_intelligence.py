"""
document_intelligence.py — AKG AI ClaimBrain v6.0
====================================================
COMPLETE REWRITE - fixes all known issues:
  1. MARINE_POLICY detected as INVOICE (fixed priority + patterns)
  2. LR_DOCUMENT not recognized (added)
  3. TAX_INVOICE vs COMMERCIAL_INVOICE distinction
  4. Structured markdown summaries with tables
  5. All fields extracted correctly
"""
from __future__ import annotations

import json
import logging  
import re
from typing import Any, Dict, List, Optional, Tuple

log = logging.getLogger(__name__)

# ── Document type patterns (ORDER MATTERS - highest priority first) ──────────
# Each type is tested in order. First match with score > 0 wins.
# Weighted: each pattern has a score weight.

DOC_TYPE_PATTERNS: Dict[str, List[Tuple[str, int]]] = {
    # Weight 3 = very strong signal, 2 = strong, 1 = weak
    # A PROPERTY / fire policy is told by its own product TITLE and property
    # vocabulary. Listed FIRST so a tie goes to it. Generic signals every policy
    # prints (an IRDAI UIN, "Sum Insured Rs.") belong to no family and score nowhere.
    "PROPERTY_POLICY": [
        (r"standard\s+fire\s+(?:and|&)\s+special\s+perils", 3),
        (r"bharat\s+(?:sookshma|sukshma|laghu|griha)\s+(?:udyam\s+)?(?:suraksha|raksha)", 3),
        (r"commercial\s+property\s+(?:guard|insurance|policy)", 3),
        (r"property\s+(?:all\s+risks?|insurance\s+policy|damage\s+policy)", 3),
        (r"\bfire\s+(?:insurance\s+)?policy\s+schedule", 2),
        (r"(?:shop|office|house\s*holder|business)\s*(?:keeper'?s?)?\s+package\s+policy", 2),
        (r"\bstfi\b|storm,?\s+tempest,?\s+flood\s+(?:and|&)\s+inundation", 2),
        (r"\brsmd\b|riot,?\s+strike,?\s+malicious\s+damage", 1),
        (r"reinstatement\s+value", 1),
        (r"plinth\s+(?:and|&)\s+foundation", 1),
    ],
    "MARINE_POLICY": [
        (r"marine\s+open\s+inland\s+declaration\s+policy", 3),
        (r"marine\s+open\s+declaration\s+policy", 3),
        (r"inland\s+transit\s+insurance", 3),
        (r"marine\s+(cargo\s+)?insurance\s+policy", 2),
        (r"institute\s+cargo\s+clause", 2),
        (r"limit\s+per\s+sending", 2),
        (r"cargo\s+termination", 2),
        (r"\bvoyage\b|bill\s+of\s+lading|mode\s+of\s+conveyance", 1),
    ],
    "LR_DOCUMENT": [
        (r"delhivery", 3),
        (r"bluedart", 3),
        (r"spoton\s+logistics", 3),
        (r"dtdc", 3),
        (r"xpressbees", 3),
        (r"ecom\s+express", 3),
        (r"lm\s+pod", 3),
        (r"pod.*document\s+type", 3),
        (r"shipment\s+delivered\s+to", 2),
        (r"shipment\s+picked\s+from", 2),
        (r"awb\s+no", 2),
        (r"lorry\s+receipt", 2),
        (r"\bEWBN\b", 2),
        (r"master\s+awb", 2),
        (r"said\s+to\s+contain", 2),
        (r"pod\s+remarks", 2),
        (r"self\s+drop\b", 1),
        (r"self\s+collect\b", 1),
    ],
    "TAX_INVOICE": [
        (r"tax\s+invoice", 3),
        (r"e-invoice\s+irn", 3),
        (r"e.way\s+bill\s+no", 2),
        (r"hsn\s+code", 2),
        (r"cgst.*sgst", 2),
        (r"ack\s+no\.\s*:", 2),
        (r"place\s+of\s+supply", 1),
    ],
    "PDI_REPORT": [
        (r"pre.?dispatch\s+inspection", 3),
        (r"\bPDI\b.*report", 3),
        (r"pre-dispatch\s+survey", 3),
        (r"dispatch\s+inspection\s+report", 2),
    ],
    "SURVEY_REPORT": [
        (r"survey\s+report", 3),
        (r"loss\s+assess(ment)?", 3),
        (r"surveyors?\s+report", 3),
        (r"claim.*survey", 2),
        (r"date\s+of\s+loss", 2),
        (r"cause\s+of\s+loss", 2),
    ],
    "CLAIM_FORM": [
        (r"claim\s+form", 3),
        (r"intimation.*date", 2),
        (r"claim\s+intimation", 2),
        # claim correspondence quoting a policy's product title is claim-side
        (r"claim\s+(?:number|no\.?)\b", 2),
        (r"estimated\s+loss", 2),
        (r"nature\s+of\s+loss", 1),
    ],
    "BILL_OF_LADING": [
        (r"bill\s+of\s+lading", 3),
        (r"\bB/L\b.*no", 2),
        (r"shipper.*consignee.*notify", 2),
        (r"container\s+no", 1),
        (r"port\s+of\s+loading", 2),
    ],
    "COMMERCIAL_INVOICE": [
        (r"commercial\s+invoice", 3),
        (r"invoice\s+no", 1),
        (r"GSTIN", 1),
        (r"total\s+amount", 1),
    ],
}

# ── Field extractors (field_name, regex, group_index) ────────────────────────

FIELD_EXTRACTORS: Dict[str, List[Tuple[str, str]]] = {

    "MARINE_POLICY": [
        # Policy identifiers
        ("policy_no",          r"[Pp]olicy\s+[Nn]umber\s*[:\-]?\s*(\d{4}/\d{6,}/\d{2}/\d{3,})"),
        ("policy_no",          r"[Pp]olicy\s+[Nn]o\.?\s*[:\-]?\s*([A-Z0-9\-/]{8,30})"),
        ("uin",                r"UIN[:\-\s]+([A-Z0-9]+)"),
        # Insured details
        ("insured_name",       r"[Nn]ame\s+of\s+(?:the\s+)?[Ii]nsured\s*[:\-]\s*(.+?)(?:\n|$)"),
        ("insured_address",    r"[Mm]ailing\s+[Aa]ddress[^:]*[:\-]\s*(.+?)(?:\n[A-Z]|\n\n)"),
        ("issued_at",          r"[Ii]ssued\s+[Aa]t\s*[:\-]\s*(.+?)(?:\n|$)"),
        # Broker/Agent
        ("broker_code",        r"[Aa]gency/[Bb]roker\s+[Cc]ode\s*[:\-]\s*(.+?)(?:\n|$)"),
        ("broker_name",        r"[Aa]gency/[Bb]roker\s+[Nn]ame\s*[:\-]\s*(.+?)(?:\n|$)"),
        ("broker_mobile",      r"[Aa]gent.*?[Mm]obile\s*[Nn]o\.?\s*[:\-]\s*(\d{10,})"),
        ("broker_email",       r"[Aa]gent.*?[Ee]mail\s*[Ii][Dd]\s*[:\-]\s*(\S+@\S+)"),
        # Policy period
        ("period_from",        r"[Ff]rom\s*[:\-]?\s*(\d{2}:\d{2}\s+[Hh]ours\s+of\s+[A-Za-z]+\s+\d{1,2},?\s*\d{4})"),
        ("period_to",          r"[Tt]o\s*[:\-]?\s*([Mm]idnight\s+of\s+[A-Za-z]+\s+\d{1,2},?\s*\d{4})"),
        # Coverage
        ("subject_material",   r"[Ss]ubject\s+[Mm]aterial\s+[Ii]nsured\s*[:\-]\s*(.+?)(?:\n[A-Z]|\n\n)"),
        ("transit_from",       r"[Dd]etails\s+of\s+[Tt]ransit.*?[Ff]rom\s*[:\-]\s*(.+?)(?:\n|To\s)"),
        ("transit_to",         r"[Dd]etails\s+of\s+[Tt]ransit.*?[Tt]o\s*[:\-]\s*(.+?)(?:\n|$)"),
        ("mode_of_conveyance", r"[Mm]ode\s+of\s+[Cc]onveyance\s*[:\-]\s*(.+?)(?:\n|$)"),
        # Financial
        ("total_sum_insured",  r"[Tt]otal\s+[Ss]um\s+[Ii]nsured\s*[:\-]\s*(?:Rs\.?|₹)?\s*([\d,\.]+)"),
        ("cargo_sum_insured",  r"[Cc]argo\s+[Ss]um\s+[Ii]nsured\s*[:\-]\s*(?:Rs\.?|₹)?\s*([\d,\.]+)"),
        ("estimated_annual",   r"[Ee]stimated\s+[Aa]nnual\s+[Ss]um\s+[Ii]nsured\s*[:\-]\s*(?:Rs\.?|₹)?\s*([\d,\.]+)"),
        ("limit_per_sending",  r"[Ll]imit\s+[Pp]er\s+[Ss]ending\s*[:\-]\s*(?:Rs\.?|₹)?\s*([\d,\.]+)"),
        ("limit_per_location", r"[Ll]imit\s+[Pp]er\s+[Ll]ocation\s*[:\-]\s*(?:Rs\.?|₹)?\s*([\d,\.]+)"),
        ("basis_of_valuation", r"[Bb]asis\s+of\s+[Vv]aluation\s*[:\-]\s*(.+?)(?:\n|$)"),
        ("itc_a_cover",        r"ITC\s*\(A\)\s+[Cc]over\s*[:\-]\s*(?:Rs\.?|₹)?\s*([\d,\.]+)"),
        ("srcc_cover",         r"SRCC\s+[Cc]over\s*[:\-]\s*(?:Rs\.?|₹)?\s*([\d,\.]+)"),
        ("stamp_duty",         r"[Ss]tamp\s+[Dd]uty\s*[:\-]\s*(?:\(Rs\.\))?\s*([\d,\.]+)"),
        ("total_premium",      r"\*?[Tt]otal\s+[Pp]remium\s*[:\-]?\s*(?:\(Rs\.\))?\s*([\d,\.]+)"),
        ("excess",             r"[Ee]xcess\s*\n(.+?)(?:\n[A-Z]|\n\n)"),
        ("packaging",          r"[Dd]escription\s+of\s+[Pp]ackag\w+\s*[:\-]\s*(.+?)(?:\n|$)"),
        # Tax/GST
        ("gstin_insurer",      r"GSTIN\s+[Rr]eg\.?\s*[Nn]o\.?\s*[:\-]\s*([0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][0-9A-Z]{3})"),
        ("gstin_address",      r"IL\s+GIC\s+GSTIN\s+[Aa]ddress\s*[:\-]\s*(.+?)(?:\n[A-Z]|\n\n)"),
        ("hsn_code",           r"HSN/SAC\s+code\s*[:\-]\s*(\d{6}[^\n]*)"),
    ],

    "LR_DOCUMENT": [
        ("lr_number",          r"(?:EWBN|AWB\s*[Nn]o\.?|LR\s*[Nn]o\.?|Shipment\s*ID)[:\s]*([A-Z0-9\-]{6,25})"),
        ("master_awb",         r"[Mm]aster\s+AWB[:\s]*([A-Z0-9\-]{6,25})"),
        ("shipper",            r"SHIPMENT\s+PICKED\s+FROM[:\s]*\n?\s*(.+?)(?:\n|$)"),
        ("shipper_name",       r"Shipper.s.\s*[Nn]ame[:\s]*(.+?)(?:\n|$)"),
        ("consignee_name",     r"Recipient.s.\s*[Nn]ame[:\s]*(.+?)(?:\n|$)"),
        ("consignee_address",  r"Street\s+[Nn]ame[:\s]*(.+?)(?:\n|City|State|Pincode)"),
        ("consignee_city",     r"City[:\s]*([A-Za-z ]+?)(?:\n|,|\s{2,}|$)"),
        ("consignee_state",    r"State[:\s]*([A-Za-z]+?)(?:\n|,|\s{2,}|$)"),
        ("pincode",            r"Pincode[:\s]*(\d{6})"),
        ("gstin",              r"GSTIN[:\-\s]*([0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][0-9A-Z]{3})"),
        ("invoice_no",         r"[Ii]nvoice\s*[Nn]o\.?[:\s]*([A-Z0-9/\-]+)"),
        ("invoice_value",      r"TOTAL\s+INVOICE\s+VALUE[:\s]*(?:Rs\.?|₹)?\s*([\d,\.]+)"),
        ("weight_kg",          r"ACTUAL\s+WEIGHT\s*(?:\(kg\))?[:\s]*([\d\.]+)"),
        ("no_of_boxes",        r"TOTAL\s+NUMBER\s+OF\s+BOXES[:\s]*(\d+)"),
        ("dimensions",         r"BOXES\s*[Xx]\s*DIMENSION[^\n]*\n?(.+?)(?:\n|$)"),
        ("goods_description",  r"SAID\s+TO\s+CONTAIN[:\s]*(.+?)(?:\n|$)"),
        ("mode_of_transport",  r"MOT[:\s]*(.+?)(?:\n|$)"),
        ("pod_remarks",        r"POD\s+REMARKS[:\s]*(.+?)(?:\n|$)"),
        ("created_date",       r"[Cc]reated\s+[Dd]ate[:\s]*(\d{1,2}[/-]\d{1,2}[/-]\d{2,4})"),
        ("delivery_date",      r"[Dd]elivery\s+[Dd]ate[:\s]*(\d{1,2}[/-]\d{1,2}[/-]\d{2,4})"),
        ("payment_mode",       r"[Ff]reight\s+[Pp]ayment[:\s]*(.+?)(?:\n|$)"),
    ],

    "TAX_INVOICE": [
        ("invoice_no",         r"[Ii]nvoice\s*[Nn]o\.?\s*[:\|]\s*([A-Z0-9/\-]+)"),
        ("eway_bill_no",       r"e-?[Ww]ay\s+[Bb]ill\s+[Nn]o\.?\s*[:\|]\s*(\d{12})"),
        ("irn",                r"IRN\s*[:\s]+([a-f0-9]{64})"),
        ("ack_no",             r"[Aa]ck\s+[Nn]o\.?\s*[:\s]+(\d+)"),
        ("ack_date",           r"[Aa]ck\s+[Dd]ate\s*[:\s]+(.+?)(?:\n|$)"),
        ("invoice_date",       r"[Dd]ated\s*[:\|]?\s*(\d{1,2}[-/\s][A-Za-z]+-?\d{0,2}[-/\s]\d{2,4})"),
        ("seller_name",        r"^(.+?(?:Private\s+Limited|Pvt\.?\s*Ltd\.?|LLP|LLC))",),
        ("seller_gstin",       r"GSTIN/UIN[:\s]*([0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][0-9A-Z]{3})"),
        ("buyer_name",         r"(?:Bill\s+To|Buyer\s*[:\-])\s*\n?\s*(.+?)(?:\n|$)"),
        ("buyer_gstin",        r"GSTIN\s*[:\s]*([0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][0-9A-Z]{3})",),
        ("hsn_code",           r"HSN\s*[Cc]ode[:\s]*(\d{4,8})"),
        ("quantity",           r"[Qq]ty[:\s|]*(\d+)\s*(?:Pcs|Nos|Units?)"),
        ("rate",               r"[Rr]ate[:\s|]*([\d,\.]+)"),
        ("taxable_amount",     r"[Tt]axable\s+[Aa]mount[:\s|]*([\d,\.]+)"),
        ("cgst_amount",        r"CGST[^:\n]*[:\|]?\s*([\d,\.]+)"),
        ("sgst_amount",        r"SGST[^:\n]*[:\|]?\s*([\d,\.]+)"),
        ("igst_amount",        r"IGST[^:\n]*[:\|]?\s*([\d,\.]+)"),
        ("total_amount",       r"[Tt]otal\s*(?:[Aa]mount)?[:\|]?\s*(?:Rs\.?|₹)?\s*([\d,\.]+)"),
        ("place_of_supply",    r"[Pp]lace\s+of\s+[Ss]upply[:\s]*(.+?)(?:\n|$)"),
        ("state_code",         r"[Ss]tate\s+[Nn]ame\s*[:\s]*([A-Za-z ]+),\s*[Cc]ode\s*[:\s]*(\d+)"),
        ("dispatch_from",      r"[Dd]ispatch\s+[Ff]rom\s*[:\s]*(.+?)(?:\n|$)"),
        ("ship_to",            r"[Ss]hip\s+[Tt]o\s*[:\-]?\s*\n?\s*(.+?)(?:\n|$)"),
    ],

    "PDI_REPORT": [
        ("ref_no",             r"[Rr]ef\.?\s*[Nn]o\.?\s*[:\-]\s*([A-Z0-9/\-]+)"),
        ("report_date",        r"[Dd]ate\s*[:\-]\s*(\d{1,2}[-/\.]\w+[-/\.]\d{2,4})"),
        ("consignor",          r"[Cc]onsignor\s*[:\-]\s*(.+?)(?:\n|$)"),
        ("consignee",          r"[Cc]onsignee\s*[:\-]\s*(.+?)(?:\n|$)"),
        ("invoice_no",         r"[Ii]nvoice\s*[Nn]o\.?\s*[:\-]\s*([A-Z0-9/\-]+)"),
        ("invoice_date",       r"[Ii]nvoice.*?[Dd]ated?\s*(\d{1,2}[-/\.]\w+[-/\.]\d{2,4})"),
        ("invoice_amount",     r"[Ii]nvoice\s+[Aa]mount\s*[:\-]\s*[\$₹£€]?\s*([\d,\.]+)"),
        ("bill_of_lading",     r"[Bb]ill\s+of\s+[Ll]ading.*?[:\-]\s*([A-Z0-9]+)"),
        ("no_of_packages",     r"[Nn]os?\.?\s+of\s+[Pp]ackage[s]?\s*[:\-]\s*(\d+)"),
        ("origin",             r"[Ff]rom\s*[:\-]\s*(.+?)(?:[Tt]o|via|\n|$)"),
        ("destination",        r"[Tt]o\s*[:\-]\s*(.+?)(?:\n|$)"),
        ("inspection_date",    r"(?:inspection|survey)\s+(?:on\s+)?[Dd]ated?\s*(\d{1,2}[-/\.]\w+[-/\.]\d{2,4})"),
        ("inspection_site",    r"inspection\s+site\s*[:\-]?\s*(.+?)(?:\.|,|\n)"),
        ("conclusion",         r"(?:CONCLUSION|[Cc]onclusion)[^\n]*\n(.{20,500})"),
    ],

    "SURVEY_REPORT": [
        ("claim_no",           r"[Cc]laim\s*[Nn]o\.?\s*[:\-]?\s*([A-Z0-9/\-]+)"),
        ("policy_no",          r"[Pp]olicy\s*[Nn]o\.?\s*[:\-]?\s*([A-Z0-9/\-]+)"),
        ("insured_name",       r"[Ii]nsured\s*[:\-]?\s*([A-Z][^\n]{3,60})"),
        ("date_of_loss",       r"[Dd]ate\s+of\s+[Ll]oss\s*[:\-]?\s*(\d{1,2}[-/\.]\w+[-/\.]\d{2,4})"),
        ("date_of_survey",     r"[Dd]ate\s+of\s+[Ss]urvey\s*[:\-]?\s*(\d{1,2}[-/\.]\w+[-/\.]\d{2,4})"),
        ("cause_of_loss",      r"[Cc]ause\s+of\s+[Ll]oss\s*[:\-]?\s*(.+?)(?:\n|$)"),
        ("surveyor",           r"[Ss]urveyor\s*[:\-]?\s*([A-Z][^\n]{3,60})"),
        ("gross_loss",         r"[Gg]ross\s+[Ll]oss\s*[:\-]?\s*(?:Rs\.?|₹)?\s*([\d,\.]+)"),
        ("net_loss",           r"[Nn]et\s+[Ll]oss\s*[:\-]?\s*(?:Rs\.?|₹)?\s*([\d,\.]+)"),
        ("salvage",            r"[Ss]alvage\s*[:\-]?\s*(?:Rs\.?|₹)?\s*([\d,\.]+)"),
    ],

    "BILL_OF_LADING": [
        ("bl_no",              r"B/?L\s*[Nn]o\.?\s*[:\-]\s*([A-Z0-9]+)"),
        ("bl_date",            r"B/?L.*?[Dd]ate\s*[:\-]\s*(\d{1,2}[-/\.]\w+[-/\.]\d{2,4})"),
        ("vessel",             r"[Vv]essel\s*[:\-]\s*(.+?)(?:\n|$)"),
        ("port_of_loading",    r"[Pp]ort\s+of\s+[Ll]oad\w*\s*[:\-]\s*(.+?)(?:\n|$)"),
        ("port_of_discharge",  r"[Pp]ort\s+of\s+[Dd]is\w*\s*[:\-]\s*(.+?)(?:\n|$)"),
        ("container_no",       r"[Cc]ontainer\s*[Nn]o\.?\s*[:\-]\s*([A-Z]{4}\d{7})"),
        ("shipper",            r"[Ss]hipper\s*[:\-]\s*(.+?)(?:\n|$)"),
        ("consignee",          r"[Cc]onsignee\s*[:\-]\s*(.+?)(?:\n|$)"),
        ("description",        r"[Dd]escription\s+of\s+[Gg]oods\s*[:\-]\s*(.+?)(?:\n|$)"),
        ("gross_weight",       r"[Gg]ross\s+[Ww]eight\s*[:\-]\s*([\d\.]+ ?(?:MT|KG|Kg|kg)?)"),
        ("no_of_packages",     r"[Nn]o\.?\s+of\s+[Pp]kg\w*\s*[:\-]\s*(\d+)"),
    ],

    "COMMERCIAL_INVOICE": [
        ("invoice_no",         r"[Ii]nvoice\s*[Nn]o\.?\s*[:\-]?\s*([A-Z0-9/\-]+)"),
        ("invoice_date",       r"[Ii]nvoice\s*[Dd]ate\s*[:\-]?\s*(\d{1,2}[-/\.]\w+[-/\.]\d{2,4})"),
        ("seller",             r"(?:[Ss]eller|[Ss]upplier|[Ff]rom)\s*[:\-]\s*(.+?)(?:\n|$)"),
        ("buyer",              r"(?:[Bb]uyer|[Cc]ustomer|[Tt]o)\s*[:\-]\s*(.+?)(?:\n|$)"),
        ("total_amount",       r"[Tt]otal\s+[Aa]mount\s*[:\-]?\s*(?:Rs\.?|₹|\$)?\s*([\d,\.]+)"),
        ("gstin_seller",       r"GSTIN\s*[:\-]?\s*([0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][0-9A-Z]{3})"),
        ("description",        r"[Dd]escription\s+of\s+[Gg]oods\s*[:\-]\s*(.+?)(?:\n|$)"),
    ],

    "GENERAL": [
        ("date",               r"\b(\d{1,2}[-/\.]\w+[-/\.]\d{2,4})\b"),
        ("ref_no",             r"[Rr]ef\.?\s*[Nn]o\.?\s*[:\-]\s*([A-Z0-9/\-]+)"),
        ("amount",             r"(?:[Aa]mount|[Tt]otal)\s*[:\-]?\s*(?:Rs\.?|₹|\$)?\s*([\d,\.]+)"),
    ],
}


# ── Detection ─────────────────────────────────────────────────────────────────

def detect_doc_type(text: str) -> str:
    """Score-based detection — highest weighted score wins."""
    text_lower = text.lower()[:5000]  # Only check first 5000 chars
    scores: Dict[str, int] = {}

    for doc_type, patterns in DOC_TYPE_PATTERNS.items():
        score = 0
        for pattern, weight in patterns:
            if re.search(pattern, text_lower, re.I):
                score += weight
        scores[doc_type] = score

    if all(v == 0 for v in scores.values()):
        return "GENERAL"

    best = max(scores, key=lambda k: scores[k])
    log.debug(f"Doc type scores: {scores} → {best}")
    return best


# ── Field extraction ──────────────────────────────────────────────────────────

def extract_fields(text: str, doc_type: str) -> Dict[str, Any]:
    """Extract fields using type-specific regex patterns."""
    extractors = FIELD_EXTRACTORS.get(doc_type, FIELD_EXTRACTORS["GENERAL"])
    fields: Dict[str, Any] = {}

    for field_name, pattern in extractors:
        if field_name in fields:
            continue  # First match wins
        try:
            m = re.search(pattern, text, re.I | re.MULTILINE | re.DOTALL)
            if m:
                groups = [g for g in m.groups() if g and g.strip()]
                if groups:
                    value = groups[0].strip()
                    value = re.sub(r"\s+", " ", value).rstrip(".,;:")
                    if len(value) > 250:
                        value = value[:250]
                    if len(value) >= 2:
                        fields[field_name] = value
        except Exception as e:
            log.debug(f"Pattern error {field_name}: {e}")

    return fields


# ── Summary builders ──────────────────────────────────────────────────────────

def _fmt(val: Optional[str], prefix: str = "") -> str:
    """Format a value with optional prefix, empty string if None."""
    return f"{prefix}{val}" if val else ""


def build_clean_summary(text: str, doc_type: str, fields: Dict) -> str:
    """
    Build structured markdown summary.
    - Tables for tabular data (financial, parties)
    - Sections for clauses/conditions
    - All extracted fields displayed
    """
    L: List[str] = []

    if doc_type == "MARINE_POLICY":
        L += ["## 🏢 Marine Insurance Policy", ""]
        # Identity table
        L.append("| Field | Value |")
        L.append("|-------|-------|")
        if fields.get("policy_no"):     L.append(f"| Policy No | `{fields['policy_no']}` |")
        if fields.get("uin"):           L.append(f"| UIN | {fields['uin']} |")
        # Never state an insurer the document did not name -- this line
        # used to print one company for EVERY marine policy.
        if fields.get("insurer_name"):
            L.append(f"| Insurer | {fields['insurer_name']} |")
        if fields.get("insured_name"):  L.append(f"| Insured | **{fields['insured_name']}** |")
        if fields.get("insured_address"):L.append(f"| Address | {fields['insured_address'][:100]} |")
        if fields.get("issued_at"):     L.append(f"| Issued At | {fields['issued_at']} |")
        L.append("")

        # Policy period
        if fields.get("period_from") or fields.get("period_to"):
            L += ["### 📅 Policy Period", ""]
            if fields.get("period_from"): L.append(f"- **From:** {fields['period_from']}")
            if fields.get("period_to"):   L.append(f"- **To:** {fields['period_to']}")
            L.append("")

        # Coverage table
        L += ["### 📦 Coverage Details", ""]
        L.append("| Field | Value |")
        L.append("|-------|-------|")
        if fields.get("subject_material"):   L.append(f"| Subject Material | {fields['subject_material'][:120]} |")
        if fields.get("transit_from"):       L.append(f"| Transit From | {fields['transit_from']} |")
        if fields.get("transit_to"):         L.append(f"| Transit To | {fields['transit_to']} |")
        if fields.get("mode_of_conveyance"): L.append(f"| Mode of Conveyance | {fields['mode_of_conveyance']} |")
        if fields.get("total_sum_insured"):  L.append(f"| Total Sum Insured | ₹{fields['total_sum_insured']} |")
        if fields.get("cargo_sum_insured"):  L.append(f"| Cargo Sum Insured | ₹{fields['cargo_sum_insured']} |")
        if fields.get("estimated_annual"):   L.append(f"| Est. Annual Sum Insured | ₹{fields['estimated_annual']} |")
        if fields.get("limit_per_sending"):  L.append(f"| Limit Per Sending | ₹{fields['limit_per_sending']} |")
        if fields.get("limit_per_location"): L.append(f"| Limit Per Location | ₹{fields['limit_per_location']} |")
        if fields.get("basis_of_valuation"): L.append(f"| Basis of Valuation | {fields['basis_of_valuation']} |")
        if fields.get("packaging"):          L.append(f"| Packaging | {fields['packaging']} |")
        if fields.get("excess"):             L.append(f"| Excess / Deductible | {fields['excess'][:80]} |")
        L.append("")

        # Premium table
        L += ["### 💰 Premium Computation", ""]
        L.append("| Component | Amount |")
        L.append("|-----------|--------|")
        if fields.get("itc_a_cover"):   L.append(f"| ITC (A) Cover | ₹{fields['itc_a_cover']} |")
        if fields.get("srcc_cover"):    L.append(f"| SRCC Cover | ₹{fields['srcc_cover']} |")
        if fields.get("stamp_duty"):    L.append(f"| Stamp Duty | ₹{fields['stamp_duty']} |")
        if fields.get("total_premium"): L.append(f"| **Total Premium (incl. tax)** | **₹{fields['total_premium']}** |")
        L.append("")

        # Intermediary
        if fields.get("broker_name"):
            L += ["### 🤝 Intermediary / Broker", ""]
            L.append("| Field | Value |")
            L.append("|-------|-------|")
            if fields.get("broker_code"):   L.append(f"| Broker Code | {fields['broker_code']} |")
            if fields.get("broker_name"):   L.append(f"| Broker Name | {fields['broker_name']} |")
            if fields.get("broker_mobile"): L.append(f"| Mobile | {fields['broker_mobile']} |")
            if fields.get("broker_email"):  L.append(f"| Email | {fields['broker_email']} |")
            L.append("")

        # GST
        if fields.get("gstin_insurer"):
            L += ["### 🧾 GST Details", ""]
            if fields.get("gstin_insurer"):  L.append(f"- **GSTIN (Insurer):** `{fields['gstin_insurer']}`")
            if fields.get("hsn_code"):       L.append(f"- **HSN/SAC Code:** {fields['hsn_code']}")
            if fields.get("gstin_address"):  L.append(f"- **GSTIN Address:** {fields['gstin_address'][:100]}")
            L.append("")

    elif doc_type == "LR_DOCUMENT":
        L += ["## 🚚 Lorry Receipt / Courier Document", ""]
        L.append("| Field | Value |")
        L.append("|-------|-------|")
        if fields.get("lr_number"):      L.append(f"| LR / AWB No | `{fields['lr_number']}` |")
        if fields.get("master_awb"):     L.append(f"| Master AWB | `{fields['master_awb']}` |")
        if fields.get("created_date"):   L.append(f"| Date | {fields['created_date']} |")
        if fields.get("delivery_date"):  L.append(f"| Delivery Date | {fields['delivery_date']} |")
        if fields.get("payment_mode"):   L.append(f"| Payment Mode | {fields['payment_mode']} |")
        L.append("")
        L += ["### 👥 Parties", ""]
        L.append("| Role | Details |")
        L.append("|------|---------|")
        if fields.get("shipper") or fields.get("shipper_name"):
            val = fields.get("shipper_name") or fields.get("shipper","")
            L.append(f"| Consignor (Shipper) | {val} |")
        if fields.get("consignee_name"): L.append(f"| Consignee (Recipient) | **{fields['consignee_name']}** |")
        addr = ", ".join(filter(None, [
            fields.get("consignee_address",""),
            fields.get("consignee_city",""),
            fields.get("consignee_state",""),
            fields.get("pincode",""),
        ]))
        if addr.strip(", "): L.append(f"| Delivery Address | {addr.strip(', ')} |")
        if fields.get("gstin"):          L.append(f"| GSTIN | `{fields['gstin']}` |")
        L.append("")
        L += ["### 📦 Shipment Details", ""]
        L.append("| Field | Value |")
        L.append("|-------|-------|")
        if fields.get("goods_description"): L.append(f"| Goods | {fields['goods_description']} |")
        if fields.get("invoice_no"):         L.append(f"| Invoice No | {fields['invoice_no']} |")
        if fields.get("invoice_value"):      L.append(f"| Invoice Value | ₹{fields['invoice_value']} |")
        if fields.get("no_of_boxes"):        L.append(f"| No. of Boxes | {fields['no_of_boxes']} |")
        if fields.get("weight_kg"):          L.append(f"| Weight | {fields['weight_kg']} kg |")
        if fields.get("dimensions"):         L.append(f"| Dimensions | {fields['dimensions']} |")
        if fields.get("mode_of_transport"):  L.append(f"| Mode | {fields['mode_of_transport']} |")
        L.append("")
        if fields.get("pod_remarks"):
            L += ["### ✅ POD Remarks", "", f"> {fields['pod_remarks']}", ""]

    elif doc_type == "TAX_INVOICE":
        L += ["## 🧾 Tax Invoice (e-Invoice)", ""]
        L.append("| Field | Value |")
        L.append("|-------|-------|")
        if fields.get("invoice_no"):   L.append(f"| Invoice No | `{fields['invoice_no']}` |")
        if fields.get("eway_bill_no"): L.append(f"| e-Way Bill No | `{fields['eway_bill_no']}` |")
        if fields.get("invoice_date"): L.append(f"| Date | {fields['invoice_date']} |")
        if fields.get("ack_no"):       L.append(f"| Ack No | {fields['ack_no']} |")
        if fields.get("ack_date"):     L.append(f"| Ack Date | {fields['ack_date']} |")
        if fields.get("irn"):          L.append(f"| IRN | `{fields['irn'][:20]}...` |")
        L.append("")
        L += ["### 👥 Parties", ""]
        L.append("| Role | Name | GSTIN |")
        L.append("|------|------|-------|")
        seller = fields.get("seller_name","")
        s_gstin = fields.get("seller_gstin","")
        buyer = fields.get("buyer_name","")
        b_gstin = fields.get("buyer_gstin","")
        if seller or s_gstin: L.append(f"| Seller | {seller} | `{s_gstin}` |")
        if buyer or b_gstin:  L.append(f"| Buyer | {buyer} | `{b_gstin}` |")
        L.append("")
        if fields.get("dispatch_from") or fields.get("ship_to"):
            L += ["### 📍 Dispatch / Delivery", ""]
            if fields.get("dispatch_from"): L.append(f"- **Dispatch From:** {fields['dispatch_from']}")
            if fields.get("ship_to"):       L.append(f"- **Ship To:** {fields['ship_to']}")
            L.append("")
        L += ["### 💰 Financial Summary", ""]
        L.append("| Component | Amount |")
        L.append("|-----------|--------|")
        if fields.get("quantity"):       L.append(f"| Quantity | {fields['quantity']} pcs |")
        if fields.get("rate"):           L.append(f"| Rate per Unit | ₹{fields['rate']} |")
        if fields.get("taxable_amount"): L.append(f"| Taxable Amount | ₹{fields['taxable_amount']} |")
        if fields.get("cgst_amount"):    L.append(f"| CGST | ₹{fields['cgst_amount']} |")
        if fields.get("sgst_amount"):    L.append(f"| SGST | ₹{fields['sgst_amount']} |")
        if fields.get("igst_amount"):    L.append(f"| IGST | ₹{fields['igst_amount']} |")
        if fields.get("total_amount"):   L.append(f"| **Total Amount** | **₹{fields['total_amount']}** |")
        if fields.get("place_of_supply"): L.append(f"| Place of Supply | {fields['place_of_supply']} |")
        L.append("")
        if fields.get("hsn_code"):
            L.append(f"- **HSN Code:** {fields['hsn_code']}")

    elif doc_type == "PDI_REPORT":
        L += ["## 🔍 Pre-Dispatch Inspection Report", ""]
        L.append("| Field | Value |")
        L.append("|-------|-------|")
        if fields.get("ref_no"):         L.append(f"| Reference No | `{fields['ref_no']}` |")
        if fields.get("report_date"):    L.append(f"| Report Date | {fields['report_date']} |")
        if fields.get("inspection_date"):L.append(f"| Inspection Date | {fields['inspection_date']} |")
        if fields.get("inspection_site"):L.append(f"| Inspection Site | {fields['inspection_site']} |")
        L.append("")
        L += ["### 👥 Parties", ""]
        if fields.get("consignor"): L.append(f"- **Consignor:** {fields['consignor']}")
        if fields.get("consignee"): L.append(f"- **Consignee:** {fields['consignee']}")
        L.append("")
        L += ["### 📦 Shipment", ""]
        L.append("| Field | Value |")
        L.append("|-------|-------|")
        if fields.get("invoice_no"):     L.append(f"| Invoice No | {fields['invoice_no']} |")
        if fields.get("invoice_date"):   L.append(f"| Invoice Date | {fields['invoice_date']} |")
        if fields.get("invoice_amount"): L.append(f"| Invoice Amount | ₹{fields['invoice_amount']} |")
        if fields.get("bill_of_lading"): L.append(f"| Bill of Lading | {fields['bill_of_lading']} |")
        if fields.get("no_of_packages"): L.append(f"| No. of Packages | {fields['no_of_packages']} |")
        if fields.get("origin"):         L.append(f"| Origin | {fields['origin']} |")
        if fields.get("destination"):    L.append(f"| Destination | {fields['destination']} |")
        L.append("")
        if fields.get("conclusion"):
            L += ["### 📋 Conclusion / Findings", "", fields["conclusion"][:500], ""]

    elif doc_type == "SURVEY_REPORT":
        L += ["## 📊 Survey / Loss Assessment Report", ""]
        L.append("| Field | Value |")
        L.append("|-------|-------|")
        if fields.get("claim_no"):      L.append(f"| Claim No | `{fields['claim_no']}` |")
        if fields.get("policy_no"):     L.append(f"| Policy No | `{fields['policy_no']}` |")
        if fields.get("insured_name"):  L.append(f"| Insured | **{fields['insured_name']}** |")
        if fields.get("date_of_loss"):  L.append(f"| Date of Loss | {fields['date_of_loss']} |")
        if fields.get("date_of_survey"):L.append(f"| Date of Survey | {fields['date_of_survey']} |")
        if fields.get("cause_of_loss"): L.append(f"| Cause of Loss | {fields['cause_of_loss']} |")
        if fields.get("surveyor"):      L.append(f"| Surveyor | {fields['surveyor']} |")
        L.append("")
        L += ["### 💰 Financial Assessment", ""]
        L.append("| Item | Amount |")
        L.append("|------|--------|")
        if fields.get("gross_loss"): L.append(f"| Gross Loss | ₹{fields['gross_loss']} |")
        if fields.get("salvage"):    L.append(f"| Salvage | ₹{fields['salvage']} |")
        if fields.get("net_loss"):   L.append(f"| **Net Loss** | **₹{fields['net_loss']}** |")
        L.append("")

    elif doc_type == "BILL_OF_LADING":
        L += ["## 📋 Bill of Lading", ""]
        L.append("| Field | Value |")
        L.append("|-------|-------|")
        if fields.get("bl_no"):             L.append(f"| B/L No | `{fields['bl_no']}` |")
        if fields.get("bl_date"):           L.append(f"| Date | {fields['bl_date']} |")
        if fields.get("vessel"):            L.append(f"| Vessel | {fields['vessel']} |")
        if fields.get("port_of_loading"):   L.append(f"| Port of Loading | {fields['port_of_loading']} |")
        if fields.get("port_of_discharge"): L.append(f"| Port of Discharge | {fields['port_of_discharge']} |")
        if fields.get("container_no"):      L.append(f"| Container No | `{fields['container_no']}` |")
        if fields.get("shipper"):           L.append(f"| Shipper | {fields['shipper']} |")
        if fields.get("consignee"):         L.append(f"| Consignee | {fields['consignee']} |")
        if fields.get("description"):       L.append(f"| Goods | {fields['description']} |")
        if fields.get("gross_weight"):      L.append(f"| Gross Weight | {fields['gross_weight']} |")
        if fields.get("no_of_packages"):    L.append(f"| No. of Packages | {fields['no_of_packages']} |")
        L.append("")

    else:  # GENERAL or COMMERCIAL_INVOICE
        header = "## 🧾 Commercial Invoice" if doc_type == "COMMERCIAL_INVOICE" else "## 📄 Document Summary"
        L += [header, ""]
        if fields:
            L.append("| Field | Value |")
            L.append("|-------|-------|")
            for k, v in fields.items():
                L.append(f"| {k.replace('_',' ').title()} | {v} |")
            L.append("")

    # Fallback content preview for sparse results
    if len([line for line in L if line.strip() and not line.startswith("|") and not line.startswith("#")]) < 3:
        paras = [p.strip() for p in text.split("\n\n") if len(p.strip()) > 80]
        if paras:
            L += ["### Content Preview", "", f"_{paras[0][:600]}_", ""]

    return "\n".join(L)


# ── Main API ──────────────────────────────────────────────────────────────────

def profile_document(text: str, filename: str = "") -> Dict:
    if not text or len(text.strip()) < 20:
        return {"doc_type": "EMPTY", "fields": {}, "summary": "Document empty or unreadable.", "filename": filename}

    doc_type = detect_doc_type(text)
    fields   = extract_fields(text, doc_type)

    # Also run GENERAL extractors to fill any gaps
    if len(fields) < 3:
        for k, v in extract_fields(text, "GENERAL").items():
            if k not in fields:
                fields[k] = v

    summary = build_clean_summary(text, doc_type, fields)
    return {
        "doc_type":    doc_type,
        "fields":      fields,
        "summary":     summary,
        "filename":    filename,
        "text_length": len(text),
    }


def llm_enrich_fields(text: str, fields: Dict, doc_type: str) -> Dict:
    """LLM fallback for fields regex missed."""
    from backend.llm.router import call_with_completion, get_router
    router = get_router()

    extractors = FIELD_EXTRACTORS.get(doc_type, FIELD_EXTRACTORS.get("GENERAL", []))
    all_names = list(dict.fromkeys(
        item[0] for item in extractors if isinstance(item, (list, tuple)) and len(item) >= 1
    ))
    missing = [f for f in all_names if f not in fields][:12]
    if not missing:
        return fields

    prompt = (
        f"Extract these fields from the {doc_type.replace('_',' ').lower()} below.\n"
        f"Return ONLY valid JSON. No markdown. No explanation.\n"
        f"Fields: {', '.join(missing)}\n\n"
        f"Document:\n{text[:3000]}\n\nJSON:"
    )
    try:
        outcome = call_with_completion(router, "complete", prompt, task="fast")
        if not outcome.complete:
            log.warning("LLM enrichment for %s was incomplete; keeping fields missing",
                        doc_type)
            return fields
        resp = re.sub(r"```(?:json)?", "", outcome.text).strip().rstrip("```").strip()
        extracted = json.loads(resp)
        if isinstance(extracted, dict):
            for k, v in extracted.items():
                if v and k not in fields:
                    fields[k] = str(v).strip()
    except Exception as e:
        log.debug(f"LLM enrichment failed: {e}")
    return fields
