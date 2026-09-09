# pretrain_intelligence.py — AKG AI ClaimBrain v3.0
# AI Pre-Training & Self-Improving Intelligence Module
#
# PURPOSE: Provides structured intelligence layer that instructs LLM models
# HOW to extract, classify, validate, and populate fields from insurance documents.
#
# MODULES:
#   1. SynonymKnowledgeBase — maps terminology variations across insurers
#   2. CrossDocumentComparator — 3-way comparison with priority rules
#   3. FieldAutoClassifier — auto-detect project details, affected items from docs
#   4. ExtractionRuleEngine — self-improving rules learned from user corrections
#   5. PreTrainPromptBuilder — builds context-aware prompts for LLM extraction

from __future__ import annotations
import json, logging, os, re, time
from dataclasses import dataclass, field as dc_field
from typing import Any, Dict, List, Optional, Tuple, Set
from pathlib import Path

log = logging.getLogger(__name__)

# ─── 1. SYNONYM KNOWLEDGE BASE ──────────────────────────────────────────────
# Maps field names to ALL known terminology variations across insurers/documents.
# AI uses this to understand that "Risk Location" = "Loss Location" = "Site Address"

SYNONYM_GROUPS: Dict[str, List[str]] = {
    # ── Location synonyms
    "location_of_loss": [
        "risk location", "loss location", "place of incident", "affected premises",
        "site address", "insured location", "premises to be insured", "location details",
        "location of premises", "address of loss", "place of survey", "place held at",
        "actual address of the affected location", "project location", "windmill location",
    ],
    # ── Insured synonyms
    "insured": [
        "insured name", "name of insured", "policy holder", "claimant",
        "insured and communication address", "insured & address of insured",
        "name of the insured", "insured (name + address combined)",
    ],
    # ── Insurer synonyms
    "insurer": [
        "insurer name", "insurance company", "underwriter",
        "instructions received from", "instruction received from",
        "appointed by", "insurer (name + address combined)",
    ],
    # ── Policy number synonyms
    "policy_no": [
        "policy number", "policy #", "policy no.", "iar policy no",
        "cpm policy #", "cpm policy no", "business shield insurance policy",
    ],
    # ── Sum insured synonyms
    "sum_insured_total": [
        "total sum insured", "total si", "sum insured", "policy limit",
        "limit of indemnity", "sum assured", "total (md + bi)",
        "total md si", "specification of sum insured",
    ],
    # ── Affected item synonyms
    "affected_item_name": [
        "affected item", "damaged machine", "equipment description",
        "property involved", "description of the affected item",
        "details of affected machinery", "type of equipment",
        "description of damage items", "affected item name",
    ],
    # ── Policy excess / deductible synonyms
    "policy_excess": [
        "deductible", "policy excess", "self-retention", "clause excess",
        "excess amount", "deductible - material damage section",
        "excess", "deductibles",
    ],
    # ── Date of loss synonyms
    "date_of_loss": [
        "date of loss", "date & time of loss", "date of incident",
        "date of occurrence", "loss date", "incident date",
    ],
    # ── Cause of loss synonyms
    "cause_of_loss": [
        "cause of loss", "proximate cause", "circumstances of loss",
        "circumstances of the loss", "nature of loss", "type of loss",
    ],
    # ── Period of insurance synonyms
    "period": [
        "period of insurance", "policy period", "cover period",
        "from", "validity period",
    ],
    # ── Business synonyms
    "business": [
        "business of the insured", "occupancy", "risk occupancy",
        "nature of business", "business activity",
    ],
    # ── Appointed by synonyms
    "appointed_by": [
        "appointed by", "instructions received from", "instruction received from",
        "instructed by",
    ],
    # ── Project capacity synonyms
    "project_capacity": [
        "project capacity", "total project capacity", "plant capacity",
        "installed capacity", "total capacity of the project",
        "capacity (ac/dc)", "total capacity",
    ],
}

# Build reverse lookup: term → canonical field name
_TERM_TO_FIELD: Dict[str, str] = {}
for canonical, terms in SYNONYM_GROUPS.items():
    for t in terms:
        _TERM_TO_FIELD[t.lower().strip()] = canonical
    _TERM_TO_FIELD[canonical.lower().strip()] = canonical


def resolve_synonym(term: str) -> str:
    """Given a document label/term, return canonical field key."""
    t = term.lower().strip()
    # Exact match
    if t in _TERM_TO_FIELD:
        return _TERM_TO_FIELD[t]
    # Fuzzy: check if term contains any known synonym
    for syn, canonical in _TERM_TO_FIELD.items():
        if syn in t or t in syn:
            return canonical
    return ""


# ─── 2. DOCUMENT TYPE CLASSIFICATION ────────────────────────────────────────
# Classifies uploaded documents to determine extraction priority

@dataclass
class DocProfile:
    filename: str
    doc_type: str          # "policy", "intimation", "jir", "fir", "invoice", "unknown"
    confidence: float
    key_signals: List[str]
    priority: int          # 1=highest (JIR), 2=policy, 3=intimation, 4=others


DOC_TYPE_PATTERNS = {
    "jir": {
        "patterns": [
            r"joint\s*inspection\s*report", r"\bJIR\b", r"MOM\b",
            r"minutes\s*of\s*meeting", r"spot\s*survey", r"site\s*inspection",
            r"survey\s*report.*(?:preliminary|final)", r"occurrence\s*of\s*loss",
        ],
        "priority": 1,
        "description": "Joint Inspection Report / Survey Document — physically verified data",
    },
    "policy": {
        "patterns": [
            r"policy\s*(?:no|number|schedule)", r"period\s*of\s*insurance",
            r"sum\s*insured", r"premium", r"policy\s*copy",
            r"schedule\s*(?:of\s*)?insurance", r"indemnity\s*period",
            r"section\s*wise\s*sum\s*insured", r"specification\s*of\s*sum\s*insured",
        ],
        "priority": 2,
        "description": "Policy Schedule / Insurance Document",
    },
    "intimation": {
        "patterns": [
            r"intimation\s*(?:email|mail|letter)?", r"claim\s*intimation",
            r"from\s*:.*@", r"subject\s*:", r"dear\s*sir",
            r"claim\s*(?:no|number|ref)", r"please\s*(?:find|note)",
        ],
        "priority": 3,
        "description": "Claim Intimation Email / Letter",
    },
    "fir": {
        "patterns": [
            r"first\s*information\s*report", r"\bFIR\b.*\d+",
            r"police\s*station", r"general\s*diary",
            r"u/s\s*\d+", r"indian\s*penal\s*code",
        ],
        "priority": 4,
        "description": "FIR / Police Report",
    },
    "invoice": {
        "patterns": [
            r"tax\s*invoice", r"proforma\s*invoice", r"quotation",
            r"estimate\s*(?:for|of)", r"sales\s*order",
            r"bill\s*of\s*(?:lading|materials)", r"purchase\s*order",
        ],
        "priority": 5,
        "description": "Invoice / Quotation / Estimate",
    },
}


def classify_document(text: str, filename: str = "") -> DocProfile:
    """Classify document type from its text content."""
    scores: Dict[str, float] = {}
    signals: Dict[str, List[str]] = {}

    text_lower = text[:10000].lower()
    fn_lower = filename.lower()

    for dtype, config in DOC_TYPE_PATTERNS.items():
        score = 0.0
        found = []
        for pat in config["patterns"]:
            matches = re.findall(pat, text_lower, re.I)
            if matches:
                score += len(matches) * 0.15
                found.append(pat[:30])
        # Filename hints
        if dtype in fn_lower or (dtype == "policy" and "policy" in fn_lower):
            score += 0.3
        if dtype == "intimation" and any(k in fn_lower for k in ["email", "intim", "mail"]):
            score += 0.3

        scores[dtype] = min(score, 1.0)
        signals[dtype] = found

    # Pick highest score
    best = max(scores, key=scores.get) if scores else "unknown"
    conf = scores.get(best, 0.0)

    if conf < 0.15:
        best = "unknown"
        conf = 0.0

    return DocProfile(
        filename=filename,
        doc_type=best,
        confidence=round(conf, 2),
        key_signals=signals.get(best, []),
        priority=DOC_TYPE_PATTERNS.get(best, {}).get("priority", 9),
    )


# ─── 3. CROSS-DOCUMENT COMPARISON & VALIDATION ─────────────────────────────
# When same field found in multiple documents, apply priority rules

@dataclass
class FieldCandidate:
    value: str
    source_doc: str
    doc_type: str
    confidence: float
    page: Optional[int] = None


# Priority: JIR > Policy > Intimation > Others
# Exception: policy_no → Policy takes precedence
# Exception: sum_insured fields → Policy takes precedence
FIELD_DOC_PRIORITY = {
    # Default: JIR wins (physically verified data)
    "__default__": ["jir", "policy", "intimation", "fir", "invoice", "unknown"],
    # These fields: Policy is authoritative
    "policy_no": ["policy", "intimation", "jir"],
    "period": ["policy", "intimation", "jir"],
    "policy_type": ["policy", "intimation", "jir"],
    "policy_excess": ["policy", "intimation", "jir"],
    "insured": ["policy", "intimation", "jir"],
    "insurer": ["intimation", "policy", "jir"],
    # Sum insured: always from policy
    "sum_insured_md_fire": ["policy"],
    "sum_insured_md_mb": ["policy"],
    "sum_insured_bi_fire": ["policy"],
    "sum_insured_bi_mb": ["policy"],
    "sum_insured_total": ["policy"],
    "sum_insured_erection": ["policy"],
    "sum_insured_tpl": ["policy"],
    "sum_insured_burglary": ["policy"],
    "sum_insured_item": ["policy"],
    "sum_insured_loi": ["policy"],
    # Location: JIR is physically verified
    "location_of_loss": ["jir", "intimation", "policy"],
    # Affected items: JIR has actual inspection data
    "affected_item_name": ["jir", "intimation"],
    "item_make": ["jir", "invoice"],
    "item_model": ["jir", "invoice"],
    "item_serial": ["jir", "invoice"],
    "item_capacity": ["jir", "policy"],
}


def resolve_field_conflict(
    field_key: str,
    candidates: List[FieldCandidate],
) -> Tuple[str, str, bool]:
    """
    Given multiple candidates for same field from different documents,
    return (best_value, source_doc, needs_manual_review).

    Returns:
        (value, source, conflict_flag)
    """
    if not candidates:
        return ("", "", False)
    if len(candidates) == 1:
        return (candidates[0].value, candidates[0].source_doc, False)

    # Get priority order for this field
    priority_order = FIELD_DOC_PRIORITY.get(
        field_key,
        FIELD_DOC_PRIORITY["__default__"]
    )

    # Sort candidates by priority
    def _sort_key(c: FieldCandidate) -> int:
        try:
            return priority_order.index(c.doc_type)
        except ValueError:
            return 99

    sorted_cands = sorted(candidates, key=_sort_key)
    best = sorted_cands[0]

    # Check for conflict: if different docs have different non-empty values
    unique_values = set()
    for c in candidates:
        v = c.value.strip().lower()
        if v and v not in {"n/a", "na", "none", "awaited", "-", "."}:
            unique_values.add(v)

    conflict = len(unique_values) > 1

    if conflict:
        log.info(
            "Field %s: conflict detected across %d docs. Using %s (type=%s). "
            "Other values: %s",
            field_key, len(candidates), best.source_doc, best.doc_type,
            [c.value[:50] for c in sorted_cands[1:]]
        )

    return (best.value, best.source_doc, conflict)


# ─── 4. AUTO-CLASSIFICATION: Project Details & Affected Items ───────────────
# Reads document content and auto-detects what fields should exist

@dataclass
class DetectedField:
    """A field auto-detected from document content."""
    field_name: str       # e.g. "Inverter Capacity"
    field_value: str      # e.g. "250 KW"
    category: str         # "project_detail", "affected_item", "sum_insured"
    confidence: float
    source_context: str   # snippet where found


# Patterns for auto-detecting project-type-specific fields
PROJECT_DETAIL_PATTERNS = {
    # Solar
    "solar": [
        (r"(?:total\s*)?(?:project\s*)?capacity\s*(?:\(ac/?dc\))?\s*[:=\-]?\s*([\d,.]+\s*(?:MW|KW|MWp|KWp|GW)(?:\s*/\s*[\d,.]+\s*(?:MW|KW|MWp))?)",
         "Project Capacity"),
        (r"(?:no\.?\s*of\s*)?(?:solar\s*)?(?:modules?|panels?)\s*[:=\-]?\s*([\d,]+\s*(?:nos?\.?)?)",
         "No. of Modules"),
        (r"(?:module|panel)\s*(?:type|make|supplier)\s*[:=\-]?\s*([^\n]{3,60})",
         "Module Type/Supplier"),
        (r"(?:module|panel)\s*(?:rating|capacity|watt)\s*[:=\-]?\s*([\d,.]+\s*(?:Wp|W|KW))",
         "Module Rating"),
        (r"inverter\s*(?:capacity|rating|make)\s*[:=\-]?\s*([^\n]{3,60})",
         "Inverter Details"),
        (r"(?:no\.?\s*of\s*)?(?:inverters?)\s*[:=\-]?\s*([\d,]+)",
         "No. of Inverters"),
        (r"(?:no\.?\s*of\s*)?(?:strings?|arrays?)\s*[:=\-]?\s*([\d,]+)",
         "No. of Strings"),
        (r"(?:no\.?\s*of\s*)?(?:transformers?|DTs?)\s*[:=\-]?\s*([\d,]+)",
         "No. of Transformers"),
        (r"(?:transformer)\s*(?:rating|capacity)\s*[:=\-]?\s*([\d,.]+\s*(?:MVA|KVA))",
         "Transformer Rating"),
        (r"(?:commissioning|cod)\s*(?:date)?\s*[:=\-]?\s*(\d{1,2}[-/.]\d{1,2}[-/.]\d{2,4})",
         "Commissioning Date"),
        (r"(?:area|land)\s*(?:of\s*project)?\s*[:=\-]?\s*([\d,.]+\s*(?:acres?|hectares?|sq\.?\s*(?:m|km|ft)))",
         "Project Area"),
        (r"(?:O&M|operation\s*&?\s*maintenance)\s*(?:contractor|company)\s*[:=\-]?\s*([^\n]{3,60})",
         "O&M Contractor"),
        (r"(?:electricity|power)\s*(?:sold\s*to|buyer|purchaser|offtaker)\s*[:=\-]?\s*([^\n]{3,60})",
         "Power Buyer"),
    ],
    # WTG / Wind
    "wtg": [
        (r"WTG\s*(?:make|manufacturer)\s*(?:&\s*model)?\s*[:=\-]?\s*([^\n]{3,60})", "WTG Make & Model"),
        (r"hub\s*height\s*[:=\-]?\s*([\d,.]+\s*(?:m|meters?|mtr))", "Hub Height"),
        (r"rotor\s*(?:dia(?:meter)?|diameter)\s*[:=\-]?\s*([\d,.]+\s*(?:m|meters?))", "Rotor Diameter"),
        (r"(?:total\s*)?(?:no\.?\s*of\s*)?WTGs?\s*[:=\-]?\s*([\d,]+)", "Total No. of WTG"),
        (r"blade\s*(?:length|size)\s*[:=\-]?\s*([\d,.]+\s*(?:m|meters?))", "Blade Length"),
    ],
    # Machinery / Sugar / Industrial
    "machinery": [
        (r"(?:machine|equipment)\s*(?:name|type)\s*[:=\-]?\s*([^\n]{3,60})", "Machine Name"),
        (r"(?:make|manufacturer)\s*[:=\-]?\s*([^\n]{3,60})", "Make"),
        (r"(?:model)\s*[:=\-]?\s*([^\n]{3,60})", "Model"),
        (r"(?:serial\s*(?:no\.?|number|#))\s*[:=\-]?\s*([^\n]{3,40})", "Serial No."),
        (r"(?:year\s*of\s*(?:mfg\.?|manufacturing|make))\s*[:=\-]?\s*(\d{4})", "Year of Mfg."),
        (r"(?:engine\s*(?:no\.?|number|#))\s*[:=\-]?\s*([^\n]{3,40})", "Engine No."),
        (r"(?:capacity|rating)\s*[:=\-]?\s*([\d,.]+\s*(?:MW|KW|HP|KVA|MVA|TCD|Tons?)[^\n]{0,30})", "Capacity/Rating"),
    ],
    # EAR / Erection
    "erection": [
        (r"(?:contract|project)\s*(?:value|amount)\s*[:=\-]?\s*(?:Rs\.?\s*|INR\s*)?([\d,]+(?:\.\d+)?(?:\s*(?:Lacs?|Lakhs?|Crores?))?)", "Contract Value"),
        (r"(?:principal|owner|employer)\s*[:=\-]?\s*([^\n]{3,60})", "Principal/Owner"),
        (r"(?:main\s*)?contractor\s*[:=\-]?\s*([^\n]{3,60})", "Main Contractor"),
    ],
}

# Affected item detection patterns (universal across all types)
AFFECTED_ITEM_PATTERNS = [
    # Table format: "Description | Particulars" or "S.no | Description | Particular"
    (r"(?:machine\s*name|type\s*of\s*equipment)\s*[:=\-]?\s*([^\n]{3,80})", "item_name"),
    (r"(?:make|manufacturer)\s*[:=\-]?\s*([^\n]{3,60})", "item_make"),
    (r"(?:model|model\s*no\.?)\s*[:=\-]?\s*([^\n]{3,60})", "item_model"),
    (r"(?:serial\s*(?:no\.?|number|#)|S/N|SN#)\s*[:=\-]?\s*([^\n]{3,40})", "item_serial"),
    (r"(?:year\s*of\s*(?:mfg\.?|manufacturing|make)|Mfg\.?\s*year)\s*[:=\-]?\s*(\d{4})", "item_yom"),
    (r"(?:capacity|rating|specification)\s*[:=\-]?\s*([\d,.]+\s*[A-Za-z/]+[^\n]{0,40})", "item_capacity"),
    (r"(?:quantity|qty\.?|nos\.?)\s*[:=\-]?\s*([\d,]+\s*(?:nos?\.?|pieces?|units?|sets?)?)", "item_quantity"),
    (r"(?:length|size|dimension)\s*[:=\-]?\s*([\d,.]+\s*(?:KM|m|meters?|mm|ft|inches?)?)", "item_length"),
    (r"(?:asset\s*(?:id|no\.?|number)|FAR\s*(?:#|no\.?))\s*[:=\-]?\s*([^\n]{3,40})", "item_asset_id"),
]


def auto_detect_project_fields(text: str, plant_type: str = "") -> List[DetectedField]:
    """Auto-detect project-specific fields from document text.
    
    Unlike hardcoded fields, this reads the actual document and discovers
    what fields exist and their values.
    """
    detected = []
    text_lower = text.lower()
    
    # Auto-detect plant type if not provided
    if not plant_type:
        if re.search(r"solar|photovoltaic|PV\s*plant|module.*(?:mono|poly)", text, re.I):
            plant_type = "solar"
        elif re.search(r"WTG|wind\s*turbine|windmill|wind\s*farm", text, re.I):
            plant_type = "wtg"
        elif re.search(r"erection\s*all\s*risk|EAR|CAR|contractor", text, re.I):
            plant_type = "erection"
        else:
            plant_type = "machinery"
    
    # Apply plant-type-specific patterns
    patterns = PROJECT_DETAIL_PATTERNS.get(plant_type, PROJECT_DETAIL_PATTERNS["machinery"])
    
    for pat, field_name in patterns:
        m = re.search(pat, text, re.I)
        if m:
            value = m.group(1).strip()
            if len(value) >= 2 and not re.match(r"^[.\-,]+$", value):
                detected.append(DetectedField(
                    field_name=field_name,
                    field_value=value,
                    category="project_detail",
                    confidence=0.8,
                    source_context=text[max(0,m.start()-20):m.end()+20],
                ))
    
    return detected


def auto_detect_affected_items(text: str) -> List[DetectedField]:
    """Auto-detect affected item specification fields from document content.
    
    Scans for table-like structures and labeled fields that describe
    the damaged/affected equipment.
    """
    detected = []
    
    # Look for "Affected" or "Damaged" sections
    affected_sections = re.finditer(
        r"(?:affected|damaged|description\s*of\s*(?:the\s*)?(?:affected|damaged))"
        r"[^\n]*\n((?:[^\n]+\n){1,20})",
        text, re.I
    )
    
    search_text = text  # default: search full text
    for m in affected_sections:
        search_text = m.group(0) + "\n" + (m.group(1) or "")
        break  # use first match section
    
    for pat, field_key in AFFECTED_ITEM_PATTERNS:
        m = re.search(pat, search_text, re.I)
        if m:
            value = m.group(1).strip()
            # Skip garbage values
            if len(value) < 2 or re.match(r"^[.\-,: ]+$", value):
                continue
            # Skip if value looks like another label
            if re.match(r"^(?:make|model|serial|year|capacity|rating|quantity)$", value, re.I):
                continue
            detected.append(DetectedField(
                field_name=field_key,
                field_value=value,
                category="affected_item",
                confidence=0.75,
                source_context=search_text[max(0,m.start()-20):m.end()+20],
            ))
    
    return detected


def auto_detect_sum_insured(text: str) -> List[DetectedField]:
    """Auto-detect all sum insured entries from policy document.
    
    Handles diverse formats:
    - Table: "SN | Section | Sum Insured"
    - Labeled: "Section I: Material Damage (Fire) Rs. 4,00,00,000"
    - Inline: "Total MD SI: 6,183,651,834"
    """
    detected = []
    
    # Pattern: labeled SI fields
    si_patterns = [
        (r"(?:electronic\s*equipment)\s*(?:insurance)?\s*(?:Rs\.?\s*|INR\s*)([\d,]+(?:\.\d+)?)", "sum_insured_md_eei"),
        (r"(?:machinery\s*breakdown)\s*(?:insurance)?\s*(?:Rs\.?\s*|INR\s*)([\d,]+(?:\.\d+)?)", "sum_insured_md_mb"),
        (r"(?:standard\s*fire.*?perils?)\s*[-–]?\s*(?:contents?)?\s*(?:Rs\.?\s*|INR\s*)([\d,]+(?:\.\d+)?)", "sum_insured_md_fire"),
        (r"(?:standard\s*fire.*?perils?)\s*[-–]?\s*(?:building)\s*(?:Rs\.?\s*|INR\s*)([\d,]+(?:\.\d+)?)", "sum_insured_md_fire"),
        (r"(?:plate\s*glass)\s*(?:Rs\.?\s*|INR\s*)([\d,]+(?:\.\d+)?)", "sum_insured_plate_glass"),
        (r"(?:burglary)\s*(?:Rs\.?\s*|INR\s*)([\d,]+(?:\.\d+)?)", "sum_insured_burglary"),
        (r"(?:money\s*insurance)\s*(?:Rs\.?\s*|INR\s*)([\d,]+(?:\.\d+)?)", "sum_insured_money"),
        (r"(?:fidelity)\s*(?:Rs\.?\s*|INR\s*)([\d,]+(?:\.\d+)?)", "sum_insured_fidelity"),
        (r"(?:employer.*?liability|workmens?\s*compensation)\s*(?:Rs\.?\s*|INR\s*)([\d,]+(?:\.\d+)?)", "sum_insured_wc"),
        (r"(?:consequential\s*loss|loss\s*of\s*profit|fire\s*loss\s*profit|FLOP)\s*(?:Rs\.?\s*|INR\s*)([\d,]+(?:\.\d+)?)", "sum_insured_bi_fire"),
        (r"(?:all\s*risk)\s*(?:insurance)?\s*(?:Rs\.?\s*|INR\s*)([\d,]+(?:\.\d+)?)", "sum_insured_add_ons"),
        (r"(?:total\s*(?:md\s*)?si|total\s*sum\s*insured)\s*[:=]?\s*(?:Rs\.?\s*|INR\s*)?([\d,]+(?:\.\d+)?)", "sum_insured_total"),
        (r"(?:total\s*\(md\s*\+\s*bi\))\s*(?:Rs\.?\s*|INR\s*)?([\d,]+(?:\.\d+)?)", "sum_insured_total"),
    ]
    
    for pat, field_key in si_patterns:
        m = re.search(pat, text, re.I)
        if m:
            value = m.group(1).strip()
            if value and any(c.isdigit() for c in value):
                detected.append(DetectedField(
                    field_name=field_key,
                    field_value=value,
                    category="sum_insured",
                    confidence=0.85,
                    source_context=text[max(0,m.start()-30):m.end()+10],
                ))
    
    return detected


# ─── 5. SELF-IMPROVING EXTRACTION RULES ─────────────────────────────────────
# Learns from user corrections to improve future extractions

RULES_FILE = os.path.join(
    os.getenv("STORAGE_DIR", "./storage"),
    "pretrain_rules.json"
)


@dataclass
class ExtractionRule:
    """A learned rule from user corrections."""
    field_key: str
    pattern: str          # regex or keyword
    action: str           # "prefer_source", "use_regex", "skip_value", "transform"
    value_template: str   # template or replacement
    confidence: float
    created_at: str
    times_applied: int = 0


def load_rules() -> List[ExtractionRule]:
    """Load self-improving rules from disk."""
    if not os.path.exists(RULES_FILE):
        return []
    try:
        with open(RULES_FILE, "r") as f:
            data = json.load(f)
        return [ExtractionRule(**r) for r in data]
    except Exception:
        return []


def save_rules(rules: List[ExtractionRule]):
    """Persist rules to disk."""
    os.makedirs(os.path.dirname(RULES_FILE), exist_ok=True)
    with open(RULES_FILE, "w") as f:
        json.dump([r.__dict__ for r in rules], f, indent=2)


def learn_from_correction(
    field_key: str,
    ai_value: str,
    user_value: str,
    source_doc: str = "",
):
    """Learn a new rule from user correction.
    
    Called when user manually edits an AI-extracted field.
    Stores the pattern so future extractions improve.
    """
    if not user_value or user_value.strip() == ai_value.strip():
        return  # No correction
    
    rules = load_rules()
    
    # Check if we already have a rule for this field
    existing = [r for r in rules if r.field_key == field_key]
    
    new_rule = ExtractionRule(
        field_key=field_key,
        pattern=re.escape(ai_value[:100]) if ai_value else "",
        action="prefer_user_value",
        value_template=user_value[:500],
        confidence=0.9,
        created_at=time.strftime("%Y-%m-%d %H:%M:%S"),
    )
    
    # Don't duplicate
    for r in existing:
        if r.value_template == user_value:
            r.times_applied += 1
            save_rules(rules)
            return
    
    rules.append(new_rule)
    
    # Keep max 500 rules, prune oldest
    if len(rules) > 500:
        rules.sort(key=lambda r: r.times_applied, reverse=True)
        rules = rules[:500]
    
    save_rules(rules)
    log.info("Learned rule for field %s: %s → %s", field_key, ai_value[:30], user_value[:30])


# ─── 6. PRE-TRAIN PROMPT BUILDER ────────────────────────────────────────────
# Builds context-aware prompts that instruct LLM how to extract fields

def build_extraction_prompt(
    field_key: str,
    field_label: str,
    context: str,
    doc_profiles: List[DocProfile] = None,
    detected_fields: List[DetectedField] = None,
) -> str:
    """Build a pre-trained prompt for field extraction.
    
    Includes synonym knowledge, document priority hints, and any
    auto-detected candidates.
    """
    # Get synonyms for this field
    synonyms = SYNONYM_GROUPS.get(field_key, [])
    syn_hint = ""
    if synonyms:
        syn_hint = (
            f"\nSYNONYM AWARENESS: This field may appear in documents as any of: "
            f"{', '.join(synonyms[:8])}. "
            f"Look for ALL these variations.\n"
        )
    
    # Document priority hint
    doc_hint = ""
    if doc_profiles:
        priority_order = FIELD_DOC_PRIORITY.get(field_key, FIELD_DOC_PRIORITY["__default__"])
        doc_hint = (
            f"\nDOCUMENT PRIORITY: For this field, prefer data from: "
            f"{' > '.join(priority_order[:3])}. "
            f"Available documents: {', '.join(f'{d.filename}({d.doc_type})' for d in (doc_profiles or [])[:5])}\n"
        )
    
    # Auto-detected candidates hint
    candidate_hint = ""
    if detected_fields:
        relevant = [d for d in detected_fields if d.field_name == field_key or field_key in d.field_name]
        if relevant:
            candidate_hint = (
                f"\nAUTO-DETECTED CANDIDATE: Found potential value '{relevant[0].field_value}' "
                f"(confidence: {relevant[0].confidence}). Verify against context.\n"
            )
    
    # Load any learned rules
    rules = load_rules()
    rule_hint = ""
    field_rules = [r for r in rules if r.field_key == field_key and r.times_applied >= 2]
    if field_rules:
        rule_hint = (
            f"\nLEARNED PATTERN: In past extractions, users corrected this field. "
            f"Expected format similar to: '{field_rules[0].value_template[:100]}'\n"
        )
    
    prompt = f"""You are an expert insurance document analyzer. Extract the specific field requested.

FIELD: {field_label} (key: {field_key})
{syn_hint}{doc_hint}{candidate_hint}{rule_hint}
CROSS-DOCUMENT RULES:
1. If data found in multiple documents, compare values
2. Choose the most SPECIFIC, physically-verified value
3. For policy numbers/SI/period → prefer Policy Schedule
4. For loss details/location/affected items → prefer JIR
5. If contradictory, flag but use higher-priority source

EXTRACTION RULES:
- Return ONLY the value, no explanation
- For amounts: include currency and full number (e.g., Rs. 4,00,00,000)
- For dates: use DD/MM/YYYY or as-is from document
- For names: include full name with prefix (M/s., Mr., etc.)
- If truly not found, return: NOT_FOUND

Context:
{context[:8000]}

Value:"""
    
    return prompt


def build_observation_prompt(
    field_key: str,
    context: str,
    plant_type: str = "",
    detected_items: List[DetectedField] = None,
) -> str:
    """Build prompt for Section 8 observation fields.
    
    These need detailed, structured bullet-point content.
    """
    item_context = ""
    if detected_items:
        items_str = "\n".join(
            f"  - {d.field_name}: {d.field_value}" 
            for d in detected_items[:10]
        )
        item_context = f"\nAUTO-DETECTED ITEMS:\n{items_str}\n"
    
    prompt = f"""You are writing Section 8 (Occurrence of Loss & Observations) for an insurance survey report.

FIELD: {field_key}
PLANT TYPE: {plant_type or 'General'}
{item_context}
FORMAT REQUIREMENTS:
- Write as bullet points, each starting on new line
- Each bullet: factual, specific, with measurements/numbers where available
- Include: dates, names, serial numbers, quantities, specifications
- Keep professional surveyor tone
- For "Incident In Brief": chronological sequence of events
- For "Cause of Loss": technical proximate cause analysis
- For "Observation and Findings": itemized physical inspection findings
- For "Nature and Extent of Damage": detailed damage inventory

Context from documents:
{context[:8000]}

Write the {field_key} content:"""
    
    return prompt
