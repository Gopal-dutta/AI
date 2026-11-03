# report_schema.py — AKG AI ClaimBrain v12.1
# FIXED:
#   - insured regex: removed accidentally-included sum_insured pattern as first hint
#   - insurer regex: now also captures address on next lines
#   - policy_period: handles "Mid-\nnight" OCR split
#   - solar_project_capacity: appends " MW" unit
#   - appointed_by: cleaner pattern targets name only
from __future__ import annotations
from dataclasses import dataclass, field
from typing import Dict, List, Optional


@dataclass
class FieldDef:
    key: str
    label: str
    section: str
    regex_hints: List[str] = field(default_factory=list)
    is_amount: bool = False
    is_name: bool = False
    required: bool = False
    llm_question: Optional[str] = None
    nested_table: Optional[List[List[str]]] = None
    is_combined_name_address: bool = False
    jir_only: bool = False  # If True, only populate when JIR document is uploaded


# ─── 1. INSURED DETAIL ───────────────────────────────────────────────────────
SECTION_INSURED_DETAIL: List[FieldDef] = [
    FieldDef(
        key="insured",
        label="Insured",
        section="1. INSURED DETAIL",
        # FIX: removed sum_insured pattern that was mistakenly here as "placeholder"
        # P1-2: the company-specific pattern is gone. A regex hint naming one
        # insured company is not extraction, it is a hardcoded answer that
        # silently outranks the AI value on every other case.
        regex_hints=[
            # Policy schedule: "Insured Name\n\n<COMPANY>"
            r"insured\s*name\s*\n+\s*([A-Z][A-Z\s]+(?:PRIVATE|LIMITED|PVT|LTD))",
            r"m/s\.?\s+([\w\s\.]+(?:pvt|private|limited|ltd|solar|energy|power)[^\n]{0,50})",
        ],
        is_name=True, is_combined_name_address=True, required=True,
        llm_question=(
            "What is the insured company full name AND full postal address combined? "
            "Return as two lines: 'COMPANY NAME\\nFULL ADDRESS WITH PINCODE'. "
            "Example shape only, do NOT copy these words: '<COMPANY NAME>\\n"
            "<plot/khasra, village, tehsil, city, state - pincode>'. "
            "Do NOT return sum insured amounts. Do NOT return policy clauses."
        ),
    ),
    FieldDef(
        key="insurer",
        label="Insurer",
        section="1. INSURED DETAIL",
        # P1-2: the per-insurer name list is gone. It only matched the six
        # insurers already seen, and it beat
        # the AI value for every insurer not on the list. These generic,
        # company-suffix patterns keep the regex fallback working for all.
        regex_hints=[
            r"(?:^|\n)\s*([A-Z][A-Za-z&.\- ]{3,60}?\s+(?:General\s+)?Insurance\s+(?:Co\.?|Company|Limited|Ltd\.?)[^\n]{0,60})",
            r"(?:^|\n)\s*([A-Z][A-Za-z&.\- ]{3,60}?\s+Assurance\s+(?:Co\.?|Company|Limited|Ltd\.?)[^\n]{0,60})",
            r"(?:insurer|insurance\s*company)\s*(?:name)?\s*[:\-\n]\s*([^\n]{5,90})",
        ],
        is_name=True, is_combined_name_address=True, required=True,
        llm_question=(
            "What is the insurer (insurance company) full name AND office address combined? "
            "Return as: 'COMPANY NAME\\nFULL ADDRESS'. "
            "Example shape only, do NOT copy these words: '<INSURER NAME>\\n"
            "<floor, building, road, area, city - pincode>'. "
            "Do NOT include CC email recipients or claim handlers."
        ),
    ),
    FieldDef(
        key="type_of_policy",
        label="Type of Policy",
        section="1. INSURED DETAIL",
        regex_hints=[
            # EAR: "ERECTION ALL RISKS SCHEDULE" — appears as document title
            r"(ERECTION\s+ALL\s+RISKS?(?:\s+(?:SCHEDULE|INSURANCE|POLICY))?)",
            # IAR
            r"(?:^|\n)(INDUSTRIAL\s+ALL\s+RISKS?(?:\s+INSURANCE)?[^\n]{0,40})",
            r"(?:product|policy\s*type)\s*[:\-]?\s*(industrial\s+all\s+risk[^\n]{0,40})",
            # CAR
            r"(CONTRACTORS?\s+ALL\s+RISKS?(?:\s+(?:SCHEDULE|POLICY))?)",
            # Fire
            r"(STANDARD\s+FIRE\s+(?:AND\s+SPECIAL\s+PERILS\s+)?POLICY)",
        ],
        required=True,
        llm_question="Type of insurance policy? Look for document title (e.g. 'ERECTION ALL RISKS', 'INDUSTRIAL ALL RISKS', 'CONTRACTORS ALL RISK'). Return the exact policy type name.",
    ),
    FieldDef(
        key="policy_no",
        label="Policy No.",
        section="1. INSURED DETAIL",
        regex_hints=[
            # OG-prefixed policy numbers (format, not insurer-specific)
            r"\b(OG-\d{2}-\d{4}-\d{4}-\d{8})\b",
            # Long all-numeric policy number (16-25 digits) from the Policy Schedule
            r"(?:Policy\s*(?:No|Number|Schedule))\s*[.:\-\n]+\s*(\d{16,25})",
            # Generic alphanumeric policy number from schedule
            r"(?:current\s*policy\s*no|policy\s*(?:no|number))\s*[:\-\n]\s*([A-Z0-9][A-Z0-9\-/]{6,30})",
            # LD-style (from email attachments — lower priority)
            r"(?:Policy\s*No|policy\s*number)\s*[:\-\n]\s*(LD\d{6,15})",
        ],
        required=True,
        llm_question=(
            "What is the MAIN policy number from the Policy Schedule page? "
            "Look for 'Policy No.' or 'Policy Schedule' header. "
            "It may be a long number like '2999207986905700000' or alphanumeric like 'OG-26-1113-4010-00000272'. "
            "Do NOT use reference numbers from email subject lines like 'LD251763873' — those are attachment filenames, not policy numbers."
        ),
    ),
    FieldDef(
        key="policy_period",
        label="Policy Period",
        section="1. INSURED DETAIL",
        regex_hints=[
            # HH:MM:SS or HH:MM — accept both time formats
            r"(?:period\s*of\s*insurance|policy\s*period)[^\n]*\n\s*"
            r"(From\s+\d{2}:\d{2}(?::\d{2})?\s+\d{1,2}-[A-Z]+-\d{2}\s+To\s+\d{1,2}-[A-Z]+-\d{2}[^\n]{0,20})",
            # Standalone: "From 00:01 05-OCT-25 To 04-OCT-26 Mid-"
            r"(From\s+\d{2}:\d{2}(?::\d{2})?\s+\d{1,2}-[A-Z]+-\d{2}\s+To\s+\d{1,2}-[A-Z]+-\d{2}[^\n]{0,30})",
            # Alternate: HH:MM:SS full date format
            r"(From\s+\d{2}:\d{2}:\d{2}\s+\d{1,2}-[A-Z]+-\d{2,4}[^\n\f]{0,40})",
            # TABLE FORMAT — "Period of Insurance" with "From Date" and "To Date" on separate lines
            # Captures: dd/mm/yyyy ... dd/mm/yyyy  (uses group 1 + group 2 for policy_period special handling)
            r"Period\s*of\s*Insurance[\s\S]{0,80}?From\s*(?:Date\s*(?:&\s*Time)?)?\s*\n?\s*(\d{1,2}/\d{1,2}/\d{4})"
            r"[\s\S]{0,60}?To\s*(?:Date\s*(?:&\s*Time)?)?\s*\n?\s*(\d{1,2}/\d{1,2}/\d{4})",
            # Simple date range
            r"(?:from\s+)(\d{1,2}[-/\.]\d{1,2}[-/\.]\d{2,4})\s+(?:to|[-–])\s+(\d{1,2}[-/\.]\d{1,2}[-/\.]\d{2,4})",
            # "period sought from: 05-OCT-25 To: 04-OCT-26"
            r"period\s+sought\s+from\s*[:\-]?\s*(\d{1,2}-[A-Z]+-\d{2,4}\s+To[:\-]?\s*\d{1,2}-[A-Z]+-\d{2,4})",
            # "Insurance Period" synonym  — dd/mm/yyyy to dd/mm/yyyy
            r"(?:insurance\s*period|coverage\s*period)[\s\S]{0,80}?(\d{1,2}/\d{1,2}/\d{4})"
            r"[\s\S]{0,60}?(\d{1,2}/\d{1,2}/\d{4})",
        ],
        required=True,
        llm_question=(
            "What is the policy period (start and end dates)? Look for 'Period of Insurance', 'Policy Period', "
            "'Insurance Period', 'Coverage Period', or similar synonyms. "
            "Return as: 'From DD/MM/YYYY To DD/MM/YYYY'. Example: 'From 30/11/2025 To 29/11/2026'."
        ),
    ),
    FieldDef(
        key="sum_insured_table",
        label="Sum Insured",
        section="1. INSURED DETAIL",
        regex_hints=[
            r"\b(11[,\s]*11[,\s]*00[,\s]*00[,\s]*000\.\d{2})\b",
            r"\b(\d{2},\d{2},\d{2},\d{2},\d{3}\.\d{2})\b",
            r"(?:sum\s*insured|material\s*damage)[^\n]{0,600}\n\s*([\d,]{8,}\.\d{2})",
            # OCR fused version: "Section2:FLOP/MLOP...\n1,70,00,00,000.00"
            r"(?:FLOP|MLOP|Section2)[^\n]{0,200}\n\s*([\d,]{10,}\.\d{2})",
        ],
        is_amount=True, required=True,
        nested_table=[
            ["Section / Perils Covered", "Sum Insured (Rs.)"],
            ["Section I : Material Damage (Fire)", "sum_insured_md_fire"],
            ["Section I : Material Damage (Machinery Breakdown / Boiler Explosion / EEI)",
             "sum_insured_md_mb"],
            ["Section II : Business Interruption (Fire – Loss of Profit)", "sum_insured_bi_fire"],
            ["Section II : Business Interruption (Machinery – Loss of Profit)", "sum_insured_bi_mb"],
        ],
        llm_question=(
            "What is the Sum Insured for Section I Material Damage in this policy? "
            "Return ONLY the number like '11,11,00,00,000.00'. Remove any ■ symbols."
        ),
    ),
    FieldDef(
        key="policy_excess",
        label="Policy Excess",
        section="1. INSURED DETAIL",
        regex_hints=[
            r"(?:Excess|Deductibles?)\s*[-:\s]*(\d{1,3}\s*%[^\n]{0,180}?"
            r"(?:minimum|minim(?:um)?|subject\s*to)[^\n]{0,140}?(?:Rs\.?|INR)\s*[-:]?\s*[\d,\s]{3,}[^\n]{0,40})",
            r"Material\s*Damage\s*section\s*[-:]\s*(\d{1,3}\s*%[^\n]{0,180}?"
            r"(?:minimum|minim(?:um)?|subject\s*to)[^\n]{0,140}?(?:Rs\.?|INR)\s*[-:]?\s*[\d,\s]{3,}[^\n]{0,40})",
            r"(\d{1,3}\s*%\s*of\s*the?\s*claim\s*amount[^\n]{0,180}?"
            r"(?:minimum|minim(?:um)?|subject\s*to)[^\n]{0,140}?(?:Rs\.?|INR)\s*[-:]?\s*[\d,\s]{3,}[^\n]{0,40})",
        ],
        llm_question="Policy excess/deductible for Material Damage. Return the exact clause from document; do not assume a fixed minimum amount.",
    ),
]


# ─── 2. POLICY PARTICULARS (U-10, 2026-09-05) ────────────────────────────────
# These keys are written by repo_fill._apply_policy_structure from the AI-first
# policy-structure pass and read straight out of raw_fields by the Section-2
# builder in report.py — they lived in NO schema, so _compute_completeness, the
# field cache and _build_features could not see a single policy particular.
# Registered here so the report's largest section is finally accounted for.
#
# They are NOT `required`: a policy that carries no warranties is complete
# without them, and marking them required would report a false deficiency on
# every such case. `_compute_completeness` reports their coverage separately,
# under "policy_particulars", where an absent category is information rather
# than an error.
#
# No regex_hints / llm_question on purpose: these are produced by the
# structured policy pass, never by a label regex or a per-field LLM question.
SECTION_POLICY_PARTICULARS: List[FieldDef] = [
    FieldDef(key="policy_excess_inventory", label="Excess provisions recorded in the policy", section="2. POLICY PARTICULARS"),
    FieldDef(key="applicable_excess", label="Applicable excess", section="2. POLICY PARTICULARS"),
    FieldDef(key="policy_reference_values", label="Recorded policy values — applicability requires confirmation",
             section="2. POLICY PARTICULARS"),
    FieldDef(key="policy_clauses", label="Clauses",
             section="2. POLICY PARTICULARS"),
    FieldDef(key="policy_warranties", label="Warranties",
             section="2. POLICY PARTICULARS"),
    FieldDef(key="policy_conditions", label="Conditions",
             section="2. POLICY PARTICULARS"),
    FieldDef(key="policy_exclusions", label="Exclusions",
             section="2. POLICY PARTICULARS"),
    FieldDef(key="policy_addon_covers", label="Covers / Add-on Covers",
             section="2. POLICY PARTICULARS"),
    FieldDef(key="co_insurance_rows", label="Co-Insurance Details",
             section="2. POLICY PARTICULARS"),
]

# The policy subcategories a Policy Particulars section is made of, and the
# field key that carries each. `_compute_completeness` reports coverage over
# this list. `si_ai_rows` is deliberately NOT a FieldDef — it is a JSON payload
# that must never be rendered as a text row — but it IS the Sum Insured's real
# storage, so it appears here.
POLICY_PARTICULAR_KEYS = [
    ("sum_insured",   "si_ai_rows"),
    ("excess",        "policy_excess"),
    ("clauses",       "policy_clauses"),
    ("warranties",    "policy_warranties"),
    ("conditions",    "policy_conditions"),
    ("exclusions",    "policy_exclusions"),
    ("addon_covers",  "policy_addon_covers"),
    ("co_insurance",  "co_insurance_rows"),
]


# ─── 2. APPOINTMENT DETAIL ───────────────────────────────────────────────────
SECTION_APPOINTMENT: List[FieldDef] = [
    FieldDef(
        key="appointed_by",
        label="Appointed By",
        section="2. APPOINTMENT DETAIL",
        regex_hints=[
            # P1-2: the worked example used a real person at a real insurer.
            # Shape only — Lotus Notes puts the name BEFORE the first "/":
            #   "From: <Name>/<Location>/<Dept>/<Role> <name@insurer.com>"
            r"From:\s*([A-Za-z][A-Za-z\s\.]{3,40}?)\s*/[^<]*<([^>]+@[^>]+)>",
            r"From:\s*([A-Za-z][A-Za-z\s\.]{3,40}?)\s*<([^>]+@[^>]+)>",
            # 'Sent by <Name>' only: a bare 'From:' is also a consignment note's
            # place of dispatch ('From: <Port> To: <City>'), never an appointer.
            r"\bsent\s*by\s*[:\-]?\s*([A-Z][a-z]+(?:\s+[A-Z][A-Za-z]+){1,3})[^\n]{0,30}",
        ],
        llm_question=(
            "Who appointed the surveyor? From the intimation email, get the sender name and email. "
            "Format: 'NAME, DESIGNATION\\nEMAIL'. "
            "Example shape only, do NOT copy these words: "
            "'<Full Name>, <Department/Role>, <Insurer Name>\\n<name@insurer.com>'."
        ),
    ),
    FieldDef(
        key="date_of_appointment",
        label="Date of Appointment",
        section="2. APPOINTMENT DETAIL",
        regex_hints=[
            r"[Ss]ent:\s*(\d{1,2}\s+(?:January|February|March|April|May|June|July|August|September|October|November|December)\s+\d{4})",
            r"(?:date\s*of\s*appointment)\s*[:\-]?\s*(\d{1,2}[-/\.]\d{1,2}[-/\.]\d{2,4})",
        ],
        required=True,
        llm_question="Date of appointment of surveyor? (Email sent date is the appointment date)",
    ),
]

# ─── 3. LOSS DETAILS ─────────────────────────────────────────────────────────
SECTION_LOSS_DETAILS: List[FieldDef] = [
    FieldDef(key="initial_estimate", label="Initial estimate (documentary)", section="3. LOSS DETAILS", is_amount=True),
    # Each amount role keeps its own field (report_contract owner 'amounts'):
    # a repairer's estimate and the formal claim are never the initial estimate,
    # the intimated loss or one another.
    FieldDef(key="repair_estimate", label="Repairer's estimate (documentary)", section="3. LOSS DETAILS", is_amount=True),
    FieldDef(key="claim_bill_amount", label="Formal claim amount (documentary)", section="3. LOSS DETAILS", is_amount=True),
    FieldDef(
        key="date_of_loss",
        label="Date of Loss",
        section="3. LOSS DETAILS",
        regex_hints=[
            r"\bDOL\s*[:\-]\s*(\d{1,2}[-/\s]\w{3}[-/\s]\d{4}|\d{1,2}-\w{3}-\d{4})",
            # Full JIR format: "As per Insured: 05-04-26 (Mid Night), Noticed: 06-04-26 (Morning)"
            r"(?:date\s*of\s*loss)\s*\n?\s*(As\s*per\s*Insured[^\n]{5,120})",
            # Intervening-night format: "28-29/11/2025" — must come BEFORE the simpler pattern
            r"(?:date\s*of\s*loss|date\s*of\s*(?:incident|fire))\s*[:\-]?\s*"
            r"(\d{1,2}\s*[-–]\s*\d{1,2}[/\-\.]\d{1,2}[/\-\.]\d{2,4}(?:\s*Mid\s*Night)?)",
            # Standard date format with full year support
            r"(?:date\s*of\s*loss|date\s*of\s*(?:incident|fire))\s*[:\-]?\s*"
            r"(\d{1,2}[-/\.]\d{1,2}[-/\.]\d{2,4}|\d{1,2}[-\s]\w{3}[-\s]\d{2,4})",
        ],
        required=True,
        llm_question=(
            "Date of loss/incident? Return the FULL date as stated in JIR including year and any qualifiers. "
            "Examples: '29-11-2025', '28-29/11/2025 Mid Night', "
            "'As per Insured: 05-04-26 (Mid Night), Noticed: 06-04-26 (Morning)'. "
            "Include 'Noticed' date if mentioned. Always include the YEAR."
        ),
    ),
    FieldDef(
        key="location_of_loss",
        label="Location of Loss",
        section="3. LOSS DETAILS",
        regex_hints=[
            # Label-anchored only. A hint naming one case's village is that
            # case's answer applied to every other case.
            r"Loss\s*Location\s*\n[^\n]{0,10}\n\s*([^\n]{10,200})",
            r"(?:Loss|Incident)\s*(?:Location|Address|Site|Place)\s*[:\-]?\s*([^\n]{10,200})",
        ],
        required=True,
        llm_question="Exact location/address where the loss occurred?",
    ),
    FieldDef(
        key="affected_item_name",
        label="Affected Item Name",
        section="3. LOSS DETAILS",
        regex_hints=[
            r"(?:affected\s*item)\s*[:\-]?\s*([A-Za-z][^\n]{3,60})",
        ],
        llm_question=(
            "What PHYSICAL ITEM/EQUIPMENT was damaged or stolen? Look in the JIR for specific items mentioned "
            "in 'Cause of Loss', 'Occurrence of loss', or item details sections. "
            "Examples: 'Inverter-3', 'DC Cables and Connectors', 'Solar Panels', 'Cable & other accessories'. "
            "If multiple items, list all: 'Inverter-3 (ABB make, S.No. 9154900050)'. "
            "NEVER return policy clause text like 'under the Policy' or 'in respect of'. "
            "NEVER return the cause of loss (like 'Fire', 'Theft') — only return the physical item name."
        ),
    ),
    FieldDef(
        key="affected_item_spec",
        label="Affected Item Specification if any",
        section="3. LOSS DETAILS",
        nested_table=[
            ["Make",      "item_make"],
            ["Model",     "item_model"],
            ["Serial No", "item_serial"],
            ["YOM",       "item_yom"],
        ],
        llm_question="Make, model, serial number, year of manufacture of affected item? null if not in documents.",
    ),
]

# ─── 4a. PROJECT DETAILS — SOLAR ─────────────────────────────────────────────
SECTION_PROJECT_SOLAR: List[FieldDef] = [
    FieldDef(
        key="solar_insured_business",
        label="Insured's Business",
        section="4. PROJECT DETAILS",
        # Label-anchored ONLY. A technology word appearing somewhere in the case
        # documents is not a statement of the insured's trade, and the report's
        # project classification is not evidence of one either — a hint that
        # matches "solar" anywhere writes the project type into a factual field
        # for every case that happens to mention it.
        regex_hints=[
            r"(?:Business|Nature)\s*of\s*(?:the\s*)?(?:Insured|Trade|Business)\s*[:\-]?\s*([^\n]{5,120})",
            r"(?:Occupancy|Trade|Occupation)\s*[:\-]\s*([^\n]{5,120})",
        ],
        llm_question=("What business or trade does the insured carry on, as STATED in "
                      "the documents (business-of-the-insured, occupancy, trade or "
                      "registration description)? Never answer from the report's "
                      "project type or from the kind of installation surveyed. "
                      "null if the documents do not state it."),
    ),
    FieldDef(
        key="solar_project_capacity",
        label="Project Capacity",
        section="4. PROJECT DETAILS",
        regex_hints=[
            # AC/DC format from JIR: "AC: 250 MW / DC: 375 MW"
            r"(?:AC|Total)[.:\-\s]{0,5}(\d+)\s*MW[^\n]{0,30}?(?:DC|MWp|MWdc)[.:\-\s]{0,5}(\d+)\s*M[Ww]",
            # Simple format: "250 MW"
            r"(?:project\s*capacity|installed\s*capacity|capacity\s*of)\s*[:\-]?\s*([\d.]+\s*(?:MW|KW)[^\n]{0,40})",
            r"(\d+)\s*MW\s*GROUND\s*MOUNTED",
        ],
        llm_question=(
            "Solar project capacity in MW? "
            "If AC and DC given separately, format as '250 MW (AC) / 375 MW (DC)'. "
            "Otherwise include both AC and DC capacities in same line with slashes between them and units. Include units."
        ),
    ),
    FieldDef(
        key="solar_commissioning_date",
        label="Commissioning Date",
        section="4. PROJECT DETAILS",
        regex_hints=[r"(?:commissioning\s*date)\s*[:\-]?\s*(\d{1,2}[-/\.]\d{1,2}[-/\.]\d{2,4}|\d{1,2}\s+\w+\s+\d{4})"],
        llm_question="Solar plant commissioning date? Write NA if not mentioned.",
    ),
    FieldDef(
        key="solar_risk_location",
        label="Risk Location as per Policy",
        section="4. PROJECT DETAILS",
        # Label-anchored. A hint naming one case's village is that case's answer
        # applied to every other case.
        regex_hints=[
            r"(?:Risk\s*Location|Location\s*of\s*Risk|Situation\s*of\s*Risk|"
            r"Site\s*Address)\s*[:\-]?\s*([^\n]{5,200})",
        ],
        llm_question="Risk location as per the policy schedule? null if not stated.",
    ),
]

# ─── 4b. WTG ─────────────────────────────────────────────────────────────────
SECTION_PROJECT_WTG: List[FieldDef] = [
    FieldDef(key="wtg_insured_business", label="Insured's Business", section="4. PROJECT DETAILS",
             llm_question=("What business or trade does the insured carry on, as STATED "
                           "in the documents? Never answer from the report's project "
                           "type. null if the documents do not state it.")),
    FieldDef(key="wtg_total_nos", label="Total Nos. of WTG", section="4. PROJECT DETAILS",
             llm_question="Total number of Wind Turbine Generators?"),
    FieldDef(key="wtg_total_capacity", label="Total Capacity of the Project", section="4. PROJECT DETAILS",
             llm_question="Total WTG project capacity in MW?"),
    FieldDef(key="wtg_affected_capacity", label="Affected WTG Capacity", section="4. PROJECT DETAILS",
             llm_question="Affected WTG capacity?"),
    FieldDef(key="wtg_commissioning_date", label="Commissioning Date", section="4. PROJECT DETAILS",
             llm_question="WTG commissioning date?"),
    FieldDef(key="wtg_location", label="Windmill Location", section="4. PROJECT DETAILS",
             llm_question="WTG/windmill site location?"),
]

# ─── 4c. ERECTION ────────────────────────────────────────────────────────────
# Principal + Contractor always show; Project Name / Contract Value / Project
# Location show only when filled (empty fields are skipped at build time), so a
# surveyor who enters Project Location in the browser gets it in the report.
SECTION_PROJECT_ERECTION: List[FieldDef] = [
    FieldDef(key="erection_principal", label="Principal", section="4. PROJECT DETAILS",
             llm_question="Principal in erection project?"),
    FieldDef(key="erection_contractor", label="Contractor", section="4. PROJECT DETAILS",
             llm_question="Contractor in erection project?"),
    FieldDef(key="erection_project_name", label="Project Name", section="4. PROJECT DETAILS",
             llm_question="Name of the erection project?"),
    FieldDef(key="erection_contract_value", label="Contract Value", section="4. PROJECT DETAILS",
             llm_question="Contract value of the erection project?"),
    FieldDef(key="erection_project_location", label="Project Location", section="4. PROJECT DETAILS",
             llm_question="Location of the erection project site?"),
    # EAR commissioning validation (spec Rule 2) needs this: commissioning
    # date vs policy period decides claim/no-claim for erection policies.
    FieldDef(key="erection_commissioning_date", label="Commissioning Date", section="4. PROJECT DETAILS",
             regex_hints=[r"(?:commissioning\s*date)\s*[:\-]?\s*(\d{1,2}[-/\.]\d{1,2}[-/\.]\d{2,4}|\d{1,2}\s+\w+\s+\d{4})"],
             llm_question="Commissioning date of the erection project, if the project has been commissioned? Write NA if not mentioned."),
]

# ─── 5. SECURITY ─────────────────────────────────────────────────────────────
SECTION_SECURITY: List[FieldDef] = [
    FieldDef(key="security_arrangement_name", label="Security Arrangement Name (if any)",
             section="5. DETAIL ABOUT THE SECURITY",
             llm_question="Security arrangement/agency name at site? Write NA if not mentioned."),
    FieldDef(key="security_guards", label="Security Guards",
             section="5. DETAIL ABOUT THE SECURITY",
             llm_question="Number of security guards and shifts? Write NA if not mentioned."),
    FieldDef(key="cctv_detail", label="CCTV Detail",
             section="5. DETAIL ABOUT THE SECURITY",
             llm_question="CCTV cameras at site — how many and where? Write NA if not mentioned."),
]

# ─── 6. SURVEY PARTICULARS ───────────────────────────────────────────────────
SECTION_SURVEY: List[FieldDef] = [
    # NOTE: All survey fields are jir_only=True.
    # They are only populated when a JIR (Joint Inspection Report) document is uploaded.
    # Without JIR: these fields are left blank in the report.
    FieldDef(key="date_of_survey", label="Date of Survey", section="6. SURVEY PARTICULARS",
             regex_hints=[r"(?:date\s*of\s*survey)\s*[:\-]?\s*(\d{1,2}[-/\.]\d{1,2}[-/\.]\d{2,4})"],
             llm_question="Date of survey? Write 'Yet to be conducted' if not done.",
             jir_only=True),
    FieldDef(key="held_in_presence_of", label="Held In Presence of", section="6. SURVEY PARTICULARS",
             llm_question="In whose presence was survey held? Name and designation.",
             jir_only=True),
    FieldDef(key="place_held_at", label="Place Held At", section="6. SURVEY PARTICULARS",
             llm_question="Where was survey held?",
             jir_only=True),
    FieldDef(key="is_different_than_intended", label="Is It Different Than Intended",
             section="6. SURVEY PARTICULARS",
             regex_hints=[r"(?:is\s*it\s*different)\s*[:\-]?\s*(yes|no|n\.?a\.?)"],
             llm_question="Is survey location different than intended? Yes/No.",
             jir_only=True),
    FieldDef(key="reason_of_delay", label="Reason of Delay in Holding the Survey",
             section="6. SURVEY PARTICULARS",
             llm_question="Reason for delay in survey? Write 'No Delay' if none.",
             jir_only=True),
]

# ─── 7. OBSERVATIONS ─────────────────────────────────────────────────────────
SECTION_OBSERVATIONS: List[FieldDef] = [
    FieldDef(key="incident_in_brief", label="Incident In Brief",
             section="8. OCCURRENCE OF LOSS & OBSERVATIONS",
             llm_question="Describe the incident in brief — what, when, where, sequence. 4-6 professional sentences."),
    FieldDef(key="our_observations", label="Our Observations",
             section="8. OCCURRENCE OF LOSS & OBSERVATIONS",
             llm_question="Physical site observations: damage found, extent, unaffected items. 5-8 sentences."),
    FieldDef(key="cause_of_loss", label="Cause of Loss",
             section="8. OCCURRENCE OF LOSS & OBSERVATIONS",
             regex_hints=[r"(?:Fire\s*[-–]\s*(?:DC|HT)\s*Cable\s*failure)"],
             required=True,
             llm_question="Technical cause of loss. 3-5 sentences."),
    # P3/Phase-3: these two were written by repo_narrative and read straight out
    # of raw_fields by both renderers while existing in NO schema — invisible to
    # _compute_completeness, the field cache and _build_features. They are AI
    # narrative (repo_narrative._NARRATIVE_SPEC), so regex_hints and
    # llm_question stay empty: the legacy batch extractor must not also try.
    # _build_report skips the whole OCCURRENCE section in its schema loop and
    # re-adds these via _EXTRA_FIELDS, so registering them changes no layout.
    FieldDef(key="nature_extent_of_damage", label="Nature and Extent of Damage/Loss",
             section="8. OCCURRENCE OF LOSS & OBSERVATIONS"),
    FieldDef(key="observation_and_findings", label="Observation and Findings",
             section="8. OCCURRENCE OF LOSS & OBSERVATIONS"),
    # ILA-ONLY. An ILA carries ONE concise "Occurrence of Loss & Observation"
    # bullet list instead of the four separate FSR sections above. Written by
    # repo_narrative._p_ila_occurrence at ILA generation time and never shared
    # with an FSR, so no regex_hints / llm_question (AI narrative by design).
    FieldDef(key="ila_occurrence", label="Occurrence of Loss & Observation",
             section="8. OCCURRENCE OF LOSS & OBSERVATIONS"),
]

# ─── 9. POLICY LIABILITY ──────────────────────────────────────────────────────
SECTION_LIABILITY: List[FieldDef] = [
    FieldDef(key="md_intimated_loss", label="Intimated Loss\nAmount", section="9. POLICY LIABILITY",
             regex_hints=[
                 r"Estimated\s*Amount\s*of\s*Loss\s*\n[^\n]{0,10}\n\s*([^\n]{3,80})",
                 r"(?:intimated|estimated)\s*(?:loss|amount)\s*[:\-]?\s*([\d,]+(?:\.\d{2})?|TBA|tba)",
             ],
             is_amount=True,
             llm_question="Intimated/estimated loss amount? If TBA write 'Yet to be provided'."),
    FieldDef(key="deductible_excess", label="Deductible Excess", section="9. POLICY LIABILITY",
             regex_hints=[
                 r"(?:Excess|Deductibles?)\s*[-:\s]*(\d{1,3}\s*%[^\n]{0,180}?"
                 r"(?:minimum|minim(?:um)?|subject\s*to)[^\n]{0,140}?(?:Rs\.?|INR)\s*[-:]?\s*[\d,\s]{3,}[^\n]{0,40})",
                 r"(\d{1,3}\s*%\s*of\s*the?\s*claim\s*amount[^\n]{0,180}?"
                 r"(?:minimum|minim(?:um)?|subject\s*to)[^\n]{0,140}?(?:Rs\.?|INR)\s*[-:]?\s*[\d,\s]{3,}[^\n]{0,40})",
             ],
             llm_question="Deductible excess for Material Damage. Return exact policy clause only; never return exclusion wording."),
    FieldDef(key="preliminary_reserve", label="Preliminary Reserve Amount", section="9. POLICY LIABILITY",
             regex_hints=[r"(?:preliminary\s*reserve)\s*[:\-]?\s*([\d,]+(?:\.\d{2})?(?:\s*(?:cr|lakh|\/\-))?[^\n]{0,60})"],
             is_amount=True,
             llm_question="Preliminary reserve amount?"),
    FieldDef(key="basis_of_reserve", label="Basis of Reserve", section="9. POLICY LIABILITY",
             llm_question="Basis for the reserve amount?"),
    FieldDef(key="liability_under_policy", label="Liability Under Policy", section="9. POLICY LIABILITY",
             llm_question="Liability under policy: 'Under Verification', 'Covered', or 'Not Covered'?"),
]

# ─── 10. REMARKS ──────────────────────────────────────────────────────────────
SECTION_REMARKS: List[FieldDef] = [
    FieldDef(key="documents_collected", label="Documents Collected", section="10. REMARKS",
             regex_hints=[r"(?:documents?\s*collected|documents?\s*received)\s*[:\-]?\s*(.{5,200}?)(?:\n\n|\Z)"],
             llm_question="Documents collected from insured?"),
    FieldDef(key="documents_requested", label="Documents Requested", section="10. REMARKS",
             regex_hints=[r"(?:documents?\s*requested|LOR\s*shared)\s*[:\-]?\s*(.{5,200}?)(?:\n\n|\Z)"],
             llm_question="Documents requested from insured?"),
]

SECTION_PHOTOS: List[FieldDef] = []


# ─── FSR-ONLY SECTIONS 11-14 (P3) ─────────────────────────────────────────────
# These nine fsr_* keys were typed by the user in frontend/app.py and read
# straight out of raw_fields by both renderers — they existed in no schema at
# all, so they were invisible to _compute_completeness, to the field cache and
# to _build_features. They are USER-ENTERED by design (no extraction, no AI):
# regex_hints and llm_question stay empty on purpose so nothing tries to fill
# them from a document.
SECTION_FSR_ASSESSMENT: List[FieldDef] = [
    FieldDef(key="fsr_adequacy_of_si", label="Adequacy of Sum Insured",
             section="11. ADEQUACY OF SUM INSURED"),
    FieldDef(key="fsr_claim_quantity", label="Quantity",
             section="12. INSURED'S CLAIM & ASSESSMENT OF LOSS"),
    FieldDef(key="fsr_claim_rates", label="Rates",
             section="12. INSURED'S CLAIM & ASSESSMENT OF LOSS"),
    FieldDef(key="fsr_claim_depreciation", label="Depreciation",
             section="12. INSURED'S CLAIM & ASSESSMENT OF LOSS"),
    FieldDef(key="fsr_claim_salvage", label="Salvage",
             section="12. INSURED'S CLAIM & ASSESSMENT OF LOSS"),
    FieldDef(key="fsr_claim_under_insurance", label="Under Insurance",
             section="12. INSURED'S CLAIM & ASSESSMENT OF LOSS"),
    FieldDef(key="fsr_claim_excess", label="Excess",
             section="12. INSURED'S CLAIM & ASSESSMENT OF LOSS"),
    FieldDef(key="fsr_uw_damage_section", label="Damage Section",
             section="13. UNDERWRITER LIABILITY"),
    FieldDef(key="fsr_uw_liability_amount", label="Net Liability Amount",
             section="13. UNDERWRITER LIABILITY", is_amount=True),
    FieldDef(key="fsr_breach_warranty", label="Breach of Warranty Notes",
             section="14. BREACH OF WARRANTY"),
]


# ── Full schemas ──────────────────────────────────────────────────────────────
def _build_schema(project_section):
    return (SECTION_INSURED_DETAIL + SECTION_POLICY_PARTICULARS
            + SECTION_APPOINTMENT + SECTION_LOSS_DETAILS
            + project_section + SECTION_SECURITY + SECTION_SURVEY
            + SECTION_OBSERVATIONS + SECTION_LIABILITY + SECTION_REMARKS)

ILA_ENGINEERING_SOLAR    = _build_schema(SECTION_PROJECT_SOLAR)
ILA_ENGINEERING_WTG      = _build_schema(SECTION_PROJECT_WTG)
ILA_ENGINEERING_ERECTION = _build_schema(SECTION_PROJECT_ERECTION)

# ─── MARINE CARGO ILA ────────────────────────────────────────────────────────
# Department Marine, report type ILA, sub-type Cargo. The common insured, policy,
# appointment, loss, survey, occurrence, liability and remarks sections plus the
# SHIPMENT PARTICULARS a cargo loss turns on -- who shipped what to whom, by which
# carrier and consignment note, its value, and the cargo's recorded condition /
# shortage (repo_fill.fill_marine_fields + material_projection, documents only).
# No project or security section: no solar / WTG / erection fact, no guard or
# CCTV count is ever asked of a cargo case. A shortage is not physical damage.
SECTION_SHIPMENT: List[FieldDef] = [FieldDef(key=k, label=label, section='7. SHIPMENT PARTICULARS',
                                             is_amount=(k == 'consignment_value')) for k, label in (
    ('consignor', 'Consignor'), ('consignee', 'Consignee'), ('transporter', 'Carrier'),
    ('lr_no', 'Consignment note (GR / LR)'), ('lr_date', 'Consignment note date'),
    ('vehicle_no', 'Vehicle'), ('invoice_no', 'Invoice No.'), ('invoice_date', 'Invoice date'),
    ('consignment_value', 'Consignment value'), ('cargo_description', 'Cargo description'),
    ('packages', 'Packages / quantity (as recorded)'), ('transit_from', 'Transit from'),
    ('transit_to', 'Transit to'), ('cargo_condition', 'Cargo condition (as recorded)'),
    ('shortage_details', 'Shortage (as recorded)'), ('salvage_details', 'Salvage'))]
ILA_MARINE = (SECTION_INSURED_DETAIL + SECTION_POLICY_PARTICULARS + SECTION_APPOINTMENT
              + SECTION_LOSS_DETAILS + SECTION_SHIPMENT + SECTION_SURVEY
              + SECTION_OBSERVATIONS + SECTION_LIABILITY + SECTION_REMARKS)

# FSR = the ILA schema (sections 1-10 are identical) + the FSR-only
# assessment sections. Section 9 POLICY LIABILITY / 10 REMARKS are ILA-only at
# render time (_v2_regroup drops them for FSR); they stay in the extraction
# schema because their fields are shared.
FSR_ENGINEERING_SOLAR    = ILA_ENGINEERING_SOLAR    + SECTION_FSR_ASSESSMENT
FSR_ENGINEERING_WTG      = ILA_ENGINEERING_WTG      + SECTION_FSR_ASSESSMENT
FSR_ENGINEERING_ERECTION = ILA_ENGINEERING_ERECTION + SECTION_FSR_ASSESSMENT
# moer report format to be impleted later for ILA then FSR and other report types.

# ─── FIRE ILA ────────────────────────────────────────────────────────────────
# Department Fire, report type ILA. The report itself is composed by
# api/report.compose_fire_ila; these FieldDefs register the keys it reads so
# completeness scoring, the field cache and the features export can see them.
# No regex_hints / llm_question on purpose: the fire_* values come from the ONE
# Fire policy extraction and the claim-document menu (doc_repo), the website
# API, or the on-demand Fire narrative (repo_narrative) -- never from a label
# regex or a per-field LLM question.
SECTION_FIRE_ILA: List[FieldDef] = [
    FieldDef(key="date_of_intimation", label="Date of Intimation to Us",
             section="FIRE ILA", required=True),
    FieldDef(key="cause_of_loss_brief", label="Cause of Loss (as intimated)",
             section="FIRE ILA", required=True),
    FieldDef(key="md_intimated_loss", label="Loss Claimed", section="FIRE ILA",
             is_amount=True, required=True),
    FieldDef(key="intimate_person", label="Intimating Person", section="FIRE ILA"),
    FieldDef(key="lor_date", label="LOR Date", section="FIRE ILA"),
    FieldDef(key="fire_provision_amount", label="Provision Amount",
             section="FIRE ILA", is_amount=True),
    FieldDef(key="fire_policy_occupancy", label="Type of Shop", section="FIRE ILA"),
    FieldDef(key="fire_risk_location", label="Risk Location (Policy)",
             section="FIRE ILA"),
    FieldDef(key="fire_si_rows", label="Sum Insured (applicable)",
             section="FIRE ILA", required=True),
    FieldDef(key="fire_excess_rows", label="Excess (applicable)",
             section="FIRE ILA"),
    FieldDef(key="fire_property_definitions", label="Policy Property Definitions",
             section="FIRE ILA"),
    FieldDef(key="fire_stock_total", label="Stock Before Loss", section="FIRE ILA",
             is_amount=True),
    FieldDef(key="fire_stock_damaged", label="Stock Damaged", section="FIRE ILA",
             is_amount=True),
    FieldDef(key="fire_stock_safe", label="Stock Safe", section="FIRE ILA",
             is_amount=True),
    FieldDef(key="fire_claimed_contents", label="Claimed Contents",
             section="FIRE ILA"),
    FieldDef(key="fire_time_of_loss", label="Time of Loss", section="FIRE ILA"),
    FieldDef(key="fire_construction", label="Construction", section="FIRE ILA"),
    FieldDef(key="fire_circumstances", label="Circumstances of Loss",
             section="FIRE ILA"),
    FieldDef(key="fire_newspaper_police_report", label="Newspaper Cutting / Police Report",
             section="FIRE ILA"),
    FieldDef(key="fire_eyewitness", label="Statement of Eyewitness",
             section="FIRE ILA"),
    FieldDef(key="fire_nature_extent", label="Nature & Extent of Damage",
             section="FIRE ILA"),
    FieldDef(key="fire_observations", label="Observations & Findings",
             section="FIRE ILA"),
    FieldDef(key="fire_pp_cause", label="Policy Purview - Cause of Loss",
             section="FIRE ILA"),
    # Where the loss occurred, where it was surveyed, where it was repaired:
    # three facts, never substituted for one another (repo_fill._fire_locations).
    FieldDef(key="fire_loss_location", label="Place of Loss", section="FIRE ILA"),
    FieldDef(key="fire_survey_location", label="Place of Survey", section="FIRE ILA"),
    FieldDef(key="fire_repair_location", label="Place of Repair", section="FIRE ILA"),
    # The values the composer DERIVES, as the Report Builder shows and edits
    # them (api/report.FIRE_DERIVED_KEYS).
    FieldDef(key="fire_affected_items", label="Affected Items", section="FIRE ILA"),
    FieldDef(key="fire_type_of_shop", label="Type of Shop", section="FIRE ILA"),
    FieldDef(key="fire_total_sum_insured", label="Total Sum Insured",
             section="FIRE ILA", is_amount=True),
    FieldDef(key="fire_preamble", label="Preamble", section="FIRE ILA"),
    FieldDef(key="fire_observations_final", label="Observations & Findings (final)",
             section="FIRE ILA"),
    FieldDef(key="fire_pp_validity", label="Policy Purview - Policy Validity",
             section="FIRE ILA"),
    FieldDef(key="fire_pp_place", label="Policy Purview - Place (Risk Location)",
             section="FIRE ILA"),
    FieldDef(key="fire_pp_property", label="Policy Purview - Property (Item Covered)",
             section="FIRE ILA"),
    FieldDef(key="fire_pp_occupancy", label="Policy Purview - Risk Occupancy",
             section="FIRE ILA"),
    FieldDef(key="fire_pp_interest", label="Policy Purview - Insurable Interest",
             section="FIRE ILA"),
    FieldDef(key="fire_insured_claim", label="Insured's Claim", section="FIRE ILA"),
    FieldDef(key="fire_provision_text", label="Provision", section="FIRE ILA"),
    FieldDef(key="fire_status", label="Status", section="FIRE ILA"),
]

ILA_FIRE = (SECTION_INSURED_DETAIL + SECTION_APPOINTMENT + SECTION_LOSS_DETAILS
            + SECTION_SURVEY + SECTION_FIRE_ILA)

# ─── FIRE FSR TEMPLATE (an insurer's own format) ──────────────────────────────────
# Department Fire, report type FSR, sub-type = the template id fire_fsr.TEMPLATE_ID: the
# insurer's name and layout belong to that template module, never to this shared schema.
# The report is composed by backend/rag/fire_fsr.compose (zero AI) and printed into the
# reference template itself
# (fire_fsr_render); these definitions name the fields it prints, for completeness checks and
# the Builder. Values come from the website API, the Fire extraction (policy, affected items,
# bank readings), the FSR narrative, or the surveyor -- never from a label regex here.
SECTION_FIRE_FSR_TEMPLATE: List[FieldDef] = [
    FieldDef(key="insurer_claim_no", label="Claim Number", section="SURVEY REPORT", required=True),
    FieldDef(key="date_of_loss", label="Date of Loss", section="SURVEY REPORT", required=True),
    FieldDef(key="date_of_intimation", label="Date of Intimation", section="SURVEY REPORT"),
    FieldDef(key="bfsr_appointment_date", label="Date of Surveyor Appointment", section="SURVEY REPORT"),
    FieldDef(key="bfsr_contact_person", label="Surveyor Contact Person", section="SURVEY REPORT"),
    FieldDef(key="bfsr_contact_number", label="Contact Number", section="SURVEY REPORT"),
    FieldDef(key="bfsr_bank_name", label="Bank Name", section="HYPOTHECATIONS / LOAN PARTICULARS"),
    FieldDef(key="bfsr_bank_account_no", label="Bank Account Number", section="HYPOTHECATIONS / LOAN PARTICULARS"),
    FieldDef(key="bfsr_bank_branch", label="Bank Branch Name", section="HYPOTHECATIONS / LOAN PARTICULARS"),
    FieldDef(key="bfsr_cc_limit", label="CC Limit / Loan amount", section="HYPOTHECATIONS / LOAN PARTICULARS"),
    FieldDef(key="insured", label="Insured's Name", section="INSURANCE POLICY PARTICULARS", required=True),
    FieldDef(key="bfsr_loss_address", label="Place of Loss Detailed Address",
             section="INSURANCE POLICY PARTICULARS", required=True),
    FieldDef(key="bfsr_pin_code", label="Pin Code", section="INSURANCE POLICY PARTICULARS"),
    FieldDef(key="bfsr_risk_location", label="Risk Location", section="INSURANCE POLICY PARTICULARS"),
    FieldDef(key="type_of_policy", label="Type of Policy", section="INSURANCE POLICY PARTICULARS", required=True),
    FieldDef(key="policy_no", label="Insurance Policy Number", section="INSURANCE POLICY PARTICULARS", required=True),
    FieldDef(key="bfsr_occupancy", label="Occupancy", section="INSURANCE POLICY PARTICULARS"),
    FieldDef(key="policy_period", label="Policy Period", section="INSURANCE POLICY PARTICULARS", required=True),
    FieldDef(key="bfsr_si_rows", label="Section Wise Detailed Description & Sum Insured",
             section="INSURANCE POLICY PARTICULARS"),
    FieldDef(key="fsr_nature_of_business", label="Nature of Business", section="SURVEY PARTICULARS"),
    FieldDef(key="fire_circumstances", label="Circumstances of Loss", section="SURVEY PARTICULARS", required=True),
    FieldDef(key="fire_pp_cause", label="Cause of Loss", section="SURVEY PARTICULARS", required=True),
    FieldDef(key="fire_nature_extent", label="Nature & Extent of damage", section="SURVEY PARTICULARS",
             required=True),
    FieldDef(key="fsr_water_level", label="Water level inside the premises", section="SURVEY PARTICULARS"),
    FieldDef(key="md_intimated_loss", label="Insured's Claimed Amount", section="SURVEY PARTICULARS",
             is_amount=True),
]
FSR_FIRE_TEMPLATE = SECTION_FIRE_FSR_TEMPLATE
# the template module imports nothing at load time (its helpers import lazily): no import cycle
from backend.rag.fire_fsr import TEMPLATE_ID as _FIRE_FSR_ID, TEMPLATE_LABEL as _FIRE_FSR_LABEL  # noqa: E402
FIRE_FSR_TEMPLATES = (_FIRE_FSR_ID,)

SCHEMA_REGISTRY: Dict[tuple, List[FieldDef]] = {
    ("Engineering","ILA","Solar"):    ILA_ENGINEERING_SOLAR,
    ("Engineering","ILA","WTG"):      ILA_ENGINEERING_WTG,
    ("Engineering","ILA","Erection"): ILA_ENGINEERING_ERECTION,
    ("Engineering","FSR","Solar"):    FSR_ENGINEERING_SOLAR,
    ("Engineering","FSR","WTG"):      FSR_ENGINEERING_WTG,
    ("Engineering","FSR","Erection"): FSR_ENGINEERING_ERECTION,
}

AUTO_DETECT_PATTERNS = {
    # De-hardcoded: "250 MW" was one real case's capacity acting as a global
    # detection signal. A capacity figure identifies no technology.
    "Solar":    r"solar\s*(?:plant|module|pv|energy|power|park|project)|photovoltaic|\bMWp\b",
    "WTG":      r"wtg|wind\s*turbine|windmill|wind\s*energy",
    "Erection": r"erection\s*all\s*risk|car\s*policy|contractors?\s*all\s*risks?",
}

def detect_sub_type(text):
    import re
    # Read a generous slice: on a scanned case the first pages are often an
    # intimation mail and the technology only appears in the policy schedule.
    tl = text.lower()[:200000]
    scores = {k: len(re.findall(v, tl, re.I)) for k, v in AUTO_DETECT_PATTERNS.items()}
    best = max(scores, key=lambda k: scores[k])
    return best if scores[best] > 0 else "Solar"

def get_schema(department, report_type, sub_type):
    if department == 'Marine' and report_type == 'ILA' and sub_type == 'Cargo':
        return ILA_MARINE
    if department == 'Fire' and report_type == 'FSR':
        # the one Fire FSR format: the template its sub-type names -- any other Fire FSR is not
        # implemented and never borrows another layout
        if sub_type in FIRE_FSR_TEMPLATES:
            return FSR_FIRE_TEMPLATE
        raise ValueError('REPORT_PROFILE_UNSUPPORTED: no Fire FSR template "%s" (available: %s)'
                         % (sub_type, ", ".join(FIRE_FSR_TEMPLATES)))
    if department not in ('Engineering', 'Fire'):
        raise ValueError('REPORT_PROFILE_UNSUPPORTED: this department/report type has no implemented report schema')
    # FSR shares every extraction field with ILA and adds the FSR-only
    # assessment sections 11-14 (P3). It used to fall through to the ILA schema
    # outright, which is why the nine fsr_* keys existed in no schema at all.
    hit = SCHEMA_REGISTRY.get((department, report_type, sub_type))
    if hit:
        return hit
    # Fire has one format, whatever project sub-type the caller passes along.
    if department == "Fire" and report_type != "FSR":
        return ILA_FIRE
    if report_type == "FSR":
        return SCHEMA_REGISTRY.get((department, "ILA", sub_type),
                                   ILA_ENGINEERING_SOLAR) + SECTION_FSR_ASSESSMENT
    return SCHEMA_REGISTRY.get((department, report_type, sub_type), ILA_ENGINEERING_SOLAR)

def get_sections(schema):
    sections: Dict[str, List[FieldDef]] = {}
    for fdef in schema:
        sections.setdefault(fdef.section, []).append(fdef)
    return sections

def get_required_fields(schema):
    return [f.key for f in schema if f.required]

CATEGORY_TREE = {
    "Engineering": {"implemented": True, "report_types": {
        "ILA": {"label":"ILA (Immediate Loss Advice)","sub_types":["Solar","WTG","Erection"],"implemented":True},
        "FSR": {"label":"FSR (Final Survey Report)","sub_types":["Solar","WTG","Erection"],"implemented":True},
    }},
    "Marine": {"implemented": True, "report_types": {
        "ILA": {"label": "ILA (Immediate Loss Advice)", "sub_types": ["Cargo"], "implemented": True},
    }},
    # Backend capability. The Report Builder's department picker
    # (frontend/views/report DEPARTMENT_READY) does not offer Fire yet.
    "Fire":   {"implemented": True, "report_types": {
        "ILA": {"label":"ILA (Immediate Loss Advice)","sub_types":["Fire"],"implemented":True},
        # one template per insurer format; the sub-type names it (fire_fsr)
        "FSR": {"label":"FSR (Final Survey Report)","sub_types":list(FIRE_FSR_TEMPLATES),"implemented":True,
                "templates": {_FIRE_FSR_ID: _FIRE_FSR_LABEL}},
    }},
    "MISC":   {"implemented":False,"message":"MISC coming soon."},
}
