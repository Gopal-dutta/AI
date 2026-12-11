"""frontend/views/report/schema.py — which fields the editor shows, in which order.

This is PRESENTATION ONLY. It mirrors the report layout the backend renders so
the surveyor edits the same things in the same order; it never decides what a
value is. Moved verbatim out of the old single-file app so the field list is
readable and editable in one place.
"""
from __future__ import annotations

PROJECT_FIELDS = {
    "Solar": [
        ("solar_insured_business",   "Insured's Business"),
        ("solar_project_capacity",   "Project Capacity"),
        ("solar_commissioning_date", "Commissioning Date"),
        ("solar_risk_location",      "Risk Location as per Policy"),
    ],
    "WTG": [
        ("wtg_insured_business",   "Insured's Business"),
        ("wtg_total_nos",          "Total Nos. of WTG"),
        ("wtg_total_capacity",     "Total Capacity of the Project"),
        ("wtg_affected_capacity",  "Affected WTG Capacity"),
        ("wtg_commissioning_date", "Commissioning Date"),
        ("wtg_location",           "Windmill Location"),
    ],
    "Erection": [
        ("erection_principal",        "Principal"),
        ("erection_contractor",       "Contractor"),
        ("erection_project_name",     "Project Name"),
        ("erection_contract_value",   "Contract Value"),
        ("erection_project_location", "Project Location"),
    ],
}


def project_fields(sub_type: str):
    return list(PROJECT_FIELDS.get(sub_type, []))


# The Sum Insured rows are injected immediately before this key, in this section.
SI_CARRIER_SECTION = "4. POLICY PARTICULARS"
SI_ANCHOR_FIELD = "policy_excess"

FSR_DEFAULTS = {
    "fsr_uw_damage_section": "Material Damage Section",
    "fsr_breach_warranty": (
        "As per survey carried out by us, no policy condition or warranty appears to have been "
        "breached or violated.\n\n"
        "This report is being submitted without prejudice and is subject to the terms and conditions "
        "of the policy of insurance."
    ),
    "fsr_claim_under_insurance":
        "We request you to refer the Adequacy of Sum Insured section of the report.",
}

LONG_FIELDS = {
    "insured", "insurer", "insured_address", "insurer_address", "policy_excess", "policy_reference_values",
    "policy_excess_inventory", "cargo_description", "cargo_condition", "shortage_details", "salvage_details",
    "location_of_loss", "affected_item_name", "security_guards", "cctv_detail",
    "item_description", "affected_items_specification", "erection_project_location",
    "page1_survey_brief", "project_description",
    "appointed_by", "held_in_presence_of", "place_held_at", "reason_of_delay",
    "incident_in_brief", "our_observations", "cause_of_loss",
    "md_intimated_loss", "deductible_excess", "basis_of_reserve", "documents_requested",
    "documents_collected", "about_the_insured", "insured_claim", "preamble",
    "nature_extent_of_damage", "observation_and_findings", "provision_amount",
    "ila_occurrence",
    "pp_cause_of_loss", "pp_policy_validity", "pp_place_risk_location",
    "pp_property_covered", "pp_risk_occupancy", "pp_insurable_interest",
    "pp_fir_section", "status",
    "fsr_adequacy_of_si", "fsr_claim_quantity", "fsr_claim_rates",
    "fsr_claim_depreciation", "fsr_claim_salvage", "fsr_claim_under_insurance",
    "fsr_claim_excess", "fsr_uw_damage_section", "fsr_breach_warranty",
    "policy_clauses", "policy_warranties", "policy_conditions",
    "policy_exclusions", "policy_addon_covers",
    # Fire ILA prose and addresses
    "fire_loss_location", "fire_survey_location", "fire_risk_location",
    "fire_affected_items", "fire_preamble", "fire_circumstances", "fire_eyewitness",
    "fire_nature_extent", "fire_observations_final", "fire_pp_cause",
    "fire_pp_validity", "fire_pp_place", "fire_pp_property", "fire_pp_occupancy",
    "fire_pp_interest", "fire_insured_claim", "fire_provision_text", "fire_status",
    "fire_related_policies", "fire_construction", "fire_newspaper_police_report",
    # Bajaj General Fire FSR prose / addresses / manual remarks
    "bfsr_loss_address", "bfsr_risk_location", "fsr_nature_of_business", "fsr_water_level", "bfsr_cause",
    "bfsr_liability_comment", "bfsr_dead_stock", "bfsr_salvage", "bfsr_hypothecation_clause",
    "bfsr_endorsements", "bfsr_enclosures", "bfsr_overall_remark", "bfsr_voucher_loss", "bfsr_coverage_basis",
}

# Fields whose lines are auto-bulleted when the payload is built.
BULLET_FIELDS = {
    "incident_in_brief", "our_observations",
    "observation_and_findings", "item_description", "provision_amount",
    "fsr_adequacy_of_si", "fsr_claim_quantity", "fsr_claim_rates",
    "fsr_claim_depreciation", "fsr_claim_salvage",
    "fsr_claim_under_insurance", "fsr_claim_excess",
    "policy_excess",
    "policy_clauses", "policy_warranties", "policy_conditions",
    "policy_exclusions", "policy_addon_covers",
}

POLICY_LIST_FIELDS = ("policy_clauses", "policy_warranties", "policy_conditions",
                      "policy_exclusions", "policy_addon_covers")

_SHARED = {
    "1. PREAMBLE": [("preamble", "Preamble")],
    "2. ABOUT THE INSURED": [("about_the_insured", "About the Insured")],
    "3. INSURED DETAILS": [
        ("insured",       "Insured (Name + Address combined)"),
        ("insurer",       "Insurer (Name + Address combined)"),
        ("insured_claim", "Insured's Claim"),
    ],
    "5. APPOINTMENT DETAIL": [
        ("appointed_by",        "Appointed By"),
        ("date_of_appointment", "Date of Appointment"),
    ],
    "6. LOSS DETAILS": [
        ('initial_estimate', 'Initial estimate (documentary)'),
        ("repair_estimate",   "Repairer's estimate (documentary)"),
        ("claim_bill_amount", "Formal claim amount (documentary)"),
        ("date_of_loss",      "Date of Loss"),
        ("location_of_loss",  "Location of Loss"),
        ("affected_item_name", "Affected Item Name"),
        # the affected items TABLE (printed full width, exactly as shown here)
        ("affected_items_rows", "Affected Items / Specification"),
    ],
    "8. DETAIL ABOUT THE SECURITY": [
        ("security_arrangement_name", "Security Arrangement Name (if any)"),
        ("security_guards",           "Security Guards"),
        ("cctv_detail",               "CCTV Detail"),
    ],
    "9. SURVEY PARTICULARS": [
        ("date_of_survey",             "Date of Survey"),
        ("held_in_presence_of",        "Held In Presence of"),
        ("place_held_at",              "Place Held At"),
        ("is_different_than_intended", "Is It Different Than Intended"),
        ("reason_of_delay",            "Reason of Delay in Holding the Survey"),
    ],
}

# The occurrence section belongs to ONE report type; the editor must show the
# fields that report actually prints, and only those.
#
#   ILA  ->  ONE concise "Occurrence of Loss & Observation" (ila_occurrence)
#   FSR  ->  the four sections it prints separately
#
# Showing the FSR four while an ILA is selected is how an edit was made to a
# field the ILA never renders (and vice versa). The other report type's
# narrative is still stored — it is hidden here, never destroyed.
_OCCURRENCE_ILA = [
    ("ila_occurrence",   "Occurrence of Loss & Observation (AI narrative — editable)"),
    ("provision_amount", "Provision Amount (leave blank if not applicable)"),
]
_OCCURRENCE_FSR = [
    ("incident_in_brief",        "Incident In Brief"),
    ("cause_of_loss",            "Cause of Loss"),
    ("nature_extent_of_damage",  "Nature and Extent of Damage/Loss"),
    ("observation_and_findings", "Observation and Findings"),
    ("provision_amount",         "Provision Amount (leave blank if not applicable)"),
]

_POLICY_FSR = [
    ('policy_reference_values', 'Recorded policy values — applicability requires confirmation'),
    ("policy_no",         "Policy No."),
    ("type_of_policy",    "Type of Policy"),
    ("policy_period",     "Policy Period"),
    ("policy_excess",     "Policy Excess"),
    ("applicable_excess", "Applicable excess"),
    ("policy_excess_inventory", "Excess provisions recorded in the policy"),
    ("co_insurance_rows", "Co-Insurance Details (Table)"),
    ("policy_clauses",      "Clauses"),
    ("policy_warranties",   "Warranties"),
    ("policy_conditions",   "Conditions"),
    ("policy_exclusions",   "Exclusions"),
    ("policy_addon_covers", "Covers / Add-on Covers"),
]

# Co-Insurance is a POLICY fact, not an FSR-only one: the two report types
# share the whole Policy Particulars section, so a co-insured policy must show
# its shares in the editor for an ILA as well. It used to be filtered out here,
# which is why the extracted co_insurance_rows were invisible on an ILA.
_POLICY_ILA = list(_POLICY_FSR)


# The Fire ILA editor shows exactly what the Fire report prints, key for key
# (backend api/report.fire_builder_fields hands over those values). The
# fire_* derived keys are recomposed from the facts while untouched and print
# verbatim once edited. No Engineering key (pp_*, preamble, status) is edited
# here: the Fire report never printed them.
# Claim Details closes with LOSS CLAIMED and PROVISION AMOUNT. LOSS CLAIMED is the
# case record's estimated loss (also stated in the Insured's Claim sentence); the
# formal claim and the documentary estimates are kept for reference and audit.
_FIRE_CLAIM = [
    ("date_of_loss", "Date of Loss"),
    ("date_of_intimation", "Date of Intimation to Us"),
    ("date_of_survey", "Date of Survey"),
    ("fire_loss_location", "Place of Loss"),
    ("fire_survey_location", "Place of Survey / Inspection (when not the place of loss)"),
    ("cause_of_loss_brief", "Cause of Loss"),
    ("affected_items_rows", "Affected Items / Specification"),
    ("md_intimated_loss", "Loss Claimed (the case record's estimated loss)"),
    ("fire_provision_amount", "Provision Amount"),
    ("claim_bill_amount", "Formal claim amount (documentary) — reference; printed under Loss Claimed only "
                          "when the case record holds no estimated loss"),
    ("initial_estimate", "Initial estimate (documentary) — reference, not printed"),
    ("repair_estimate", "Repairer's estimate (documentary) — reference, not printed"),
]

_FIRE_POLICY = [
    ('policy_reference_values', 'Recorded policy values — applicability requires confirmation'),
    ("policy_no", "Policy No."),
    ("type_of_policy", "Policy Type"),
    ("policy_period", "Period of Insurance"),
    ("fire_risk_location", "Risk Location (as per Policy)"),
    ("fire_policy_occupancy", "Occupancy (as printed in the Policy)"),
    ("fire_type_of_shop", "Type of Shop"),
    ("fire_total_sum_insured", "Total Sum Insured"),
    ("fire_si_rows", "Sum Insured Details"),
    ("fire_excess_rows", "Applicable Excess"),
    ("policy_excess_inventory", "Excess provisions recorded in the policy — reference, not printed"),
]

# The PREAMBLE follows the claim details in the report (backend api/report.FIRE_SECTION_ORDER):
# its own section, shown on the Claim tab.
_FIRE_PREAMBLE = [("fire_preamble", "Preamble")]

# In report order. CONSTRUCTION and INCIDENT REPORTING / EXTERNAL CORROBORATION are written from the
# evidence located in the documents; blank (and editable) when none is located.
_FIRE_NARRATIVE = [
    ("about_the_insured", "About the Insured"),
    ("fire_construction", "Construction"),
    ("fire_circumstances", "Circumstances of Loss"),
    # rendered as the STATEMENT REVIEW panel (views/report/statement.py)
    ("fire_eyewitness", "Statement of Eyewitness (the complete statement, printed between Quote and Unquote)"),
    ("fire_newspaper_police_report", "Incident Reporting / External Corroboration"),
    ("fire_nature_extent", "Nature & Extent of Damage"),
    ("fire_observations_final", "Observations & Findings"),
]

_FIRE_PURVIEW = [
    ("fire_pp_cause", "Policy Purview - Cause of Loss"),
    ("fire_pp_validity", "Policy Purview - Policy Validity"),
    ("fire_pp_place", "Policy Purview - Place (Risk Location)"),
    ("fire_pp_property", "Policy Purview - Property (Item Covered)"),
    ("fire_pp_occupancy", "Policy Purview - Risk Occupancy"),
    ("fire_pp_interest", "Policy Purview - Insurable Interest"),
]

_FIRE_FINAL = [
    ("fire_insured_claim", "Insured's Claim"),
    ("fire_provision_text", "Provision"),
    ("lor_date", "LOR e-mail date (the date in the STATUS sentence)"),
    ("fire_status", "Status (the standard LOR sentence)"),
]


def fire_field_sections() -> dict:
    return {
        "1. CLAIM DETAILS": list(_FIRE_CLAIM),
        "PREAMBLE": list(_FIRE_PREAMBLE),
        "2. POLICY PARTICULARS": list(_FIRE_POLICY),
        "3. REPORT NARRATIVE": list(_FIRE_NARRATIVE),
        "4. POLICY PURVIEW": list(_FIRE_PURVIEW),
        "5. FINAL DETAILS": list(_FIRE_FINAL),
    }


# The Bajaj General Fire FSR (the Cyclone-Arnab.docx format) shows exactly what that report prints,
# in the template's order (backend fire_fsr.compose). The case record's values (claim / policy number,
# period, type, dates, insured, estimated loss) are edited in the Common information card and print
# under the API display precedence; the 'bfsr_' rows are composed from the facts while untouched and
# print as typed once edited; the assessment part is the surveyor's own.
FIRE_FSR_TEMPLATE = "Bajaj General"
FIRE_FSR_SECTIONS = {
    "FSR 1. SURVEY REPORT": [
        ("bfsr_report_received_date", "Report Received Date (dd-mm-yyyy)"),
        ("insurer_claim_no", "Claim Number"), ("date_of_loss", "Date of Loss"),
        ("date_of_intimation", "Date of Intimation"),
        ("bfsr_appointment_date", "Date of Surveyor Appointment (the case record's survey date)"),
        ("bfsr_contact_person", "Surveyor Contact Person"), ("bfsr_contact_number", "Contact Number")],
    "FSR 2. HYPOTHECATIONS / LOAN PARTICULARS": [
        ("bfsr_bank_name", "Bank Name"), ("bfsr_bank_account_no", "Bank Account Number (exact digits)"),
        ("bfsr_bank_branch", "Bank Branch Name"),
        ("bfsr_cc_limit", "CC Limit / Loan amount (the bank's sanction / renewal documents)")],
    "FSR 3. INSURANCE POLICY PARTICULARS": [
        ("insured", "Insured's Name"), ("bfsr_loss_address", "Place of Loss Detailed Address"),
        ("bfsr_pin_code", "Pin Code"), ("bfsr_risk_location", "Risk Location (as per Policy)"),
        ("type_of_policy", "Type of Policy"), ("policy_no", "Insurance Policy Number"),
        ("bfsr_occupancy", "Occupancy"), ("policy_period", "Policy Period"),
        ("bfsr_si_rows", "Section Wise Detailed Description & Sum Insured"),
        ("bfsr_si_total", "Total Sum Insured (the policy's own printed total)")],
    "FSR 4. SURVEY PARTICULARS": [
        ("fsr_nature_of_business", "Nature of Business"), ("fire_circumstances", "Circumstances of Loss"),
        ("bfsr_cause", "Cause of Loss"), ("fire_nature_extent", "Nature & Extent of Damage"),
        ("fsr_water_level", "Water Level inside the Premises"),
        ("md_intimated_loss", "Insured's Claimed Amount (the case record's estimated loss)")],
    "FSR 5. LIABILITY & ADEQUACY": [
        ("bfsr_liability_comment", "Our Comment on Liability"),
        ("bfsr_dead_stock_pct", "Dead stock / slow-moving deduction % (your assessment basis -- never the policy "
                                "excess; blank = not established)"),
        ("bfsr_dead_stock", "Dead Stock, Slow Moving Factor"), ("bfsr_salvage", "Salvage Component"),
        ("bfsr_var_rows", "Value at Risk (Calculation)"), ("bfsr_var_total", "Value at Risk - total (Rs.)"),
        ("bfsr_var_total_remark", "Value at Risk - total remark"),
        ("bfsr_adequacy_var", "Adequacy: Value at risk (Rs.)"), ("bfsr_adequacy_si", "Adequacy: Sum Insured (Rs.)"),
        ("bfsr_adequacy_under_rs", "Adequacy: Underinsurance (Rs.)"),
        ("bfsr_adequacy_under_pct", "Adequacy: Underinsurance (%)"),
        ("bfsr_hypothecation_clause", "Hypothecation Clause"), ("bfsr_endorsements", "Endorsements")],
    "FSR 6. ADJUSTMENT OF LOSS": [
        ("bfsr_adjustment_rows", "Adjustment of Loss"),
        ("bfsr_net_adjusted_loss", "Net Adjusted Loss - Assessment (Rs.)"),
        ("bfsr_net_adjusted_other", "Net Adjusted Loss - (column 5 / remark)")],
    "FSR 7. ENCLOSURES & SIGN-OFF": [
        ("bfsr_enclosures", "Enclosures Documents (one per line)"),
        ("bfsr_coverage_confirmed", "Coverage of the peril and admissibility verified by you"),
        ("bfsr_coverage_basis", "Coverage verification basis (policy wording / document / page you verified)"),
        ("bfsr_assessment_shared_date", "Date the assessment was mailed to the insured (dd-mm-yyyy)"),
        ("bfsr_insured_consent", "Insured's consent to the assessment"),
        ("bfsr_overall_remark", "Remark on Overall Survey"), ("bfsr_surveyor_name", "Surveyor Name")],
    "FSR 8. CLAIM DISCHARGE VOUCHER": [
        ("bfsr_voucher_print", "Print the Claim Discharge cum Satisfaction Voucher at the end of the report "
                               "(an unsigned form)"),
        ("bfsr_voucher_claim_no", "Voucher: Claim No."), ("bfsr_voucher_policy_no", "Voucher: Policy Number"),
        ("bfsr_voucher_amount", "Voucher: settlement amount (blank until settlement is approved)"),
        ("bfsr_voucher_loss", "Voucher: damage to / loss of (blank = a line to fill)"),
        ("bfsr_voucher_loss_date", "Voucher: on (the date of loss)")],
}
FIRE_FSR_TABS = [("Survey report", ["FSR 1. SURVEY REPORT", "FSR 2. HYPOTHECATIONS / LOAN PARTICULARS"]),
                 ("Policy & sum insured", ["FSR 3. INSURANCE POLICY PARTICULARS"]),
                 ("Survey particulars", ["FSR 4. SURVEY PARTICULARS"]),
                 ("Assessment", ["FSR 5. LIABILITY & ADEQUACY", "FSR 6. ADJUSTMENT OF LOSS"]),
                 ("Closing & voucher", ["FSR 7. ENCLOSURES & SIGN-OFF", "FSR 8. CLAIM DISCHARGE VOUCHER"])]


def fire_fsr_field_sections() -> dict:
    return {k: list(v) for k, v in FIRE_FSR_SECTIONS.items()}


# Marine cargo ILA: the shipment particulars a cargo loss turns on (backend
# report_schema.SECTION_SHIPMENT), in place of project details; no security
# section is asked of a cargo case.
_SHIPMENT = [
    ("consignor", "Consignor"), ("consignee", "Consignee"), ("transporter", "Carrier"),
    ("lr_no", "Consignment note (GR / LR)"), ("lr_date", "Consignment note date"),
    ("vehicle_no", "Vehicle"), ("invoice_no", "Invoice No."), ("invoice_date", "Invoice date"),
    ("consignment_value", "Consignment value"), ("cargo_description", "Cargo description"),
    ("packages", "Packages / quantity (as recorded)"), ("transit_from", "Transit from"),
    ("transit_to", "Transit to"), ("cargo_condition", "Cargo condition (as recorded)"),
    ("shortage_details", "Shortage (as recorded)"), ("salvage_details", "Salvage"),
]


def field_sections(report_type: str, sub_type: str, department: str = "Engineering") -> dict:
    """The editor's section map for this report type. Order mirrors the report."""
    if (department or "").strip().lower() == "fire":
        return fire_fsr_field_sections() if str(report_type or "").upper() == "FSR" else fire_field_sections()
    if (department or "").strip().lower() == "marine":
        s = dict(_SHARED)
        return {
            "1. PREAMBLE": s["1. PREAMBLE"], "2. ABOUT THE INSURED": s["2. ABOUT THE INSURED"],
            "3. INSURED DETAILS": s["3. INSURED DETAILS"], "4. POLICY PARTICULARS": list(_POLICY_ILA),
            "5. APPOINTMENT DETAIL": s["5. APPOINTMENT DETAIL"], "6. LOSS DETAILS": s["6. LOSS DETAILS"],
            "7. SHIPMENT PARTICULARS": list(_SHIPMENT), "9. SURVEY PARTICULARS": s["9. SURVEY PARTICULARS"],
            "10. OCCURRENCE OF LOSS & OBSERVATIONS": list(_OCCURRENCE_ILA),
            "11. POLICY LIABILITY": [
                ("md_intimated_loss", "Intimated Loss Amount"), ("deductible_excess", "Deductible Excess"),
                ("preliminary_reserve", "Preliminary Reserve Amount"), ("basis_of_reserve", "Basis of Reserve"),
                ("liability_under_policy", "Liability Under Policy")],
            "12. REMARKS": [("documents_collected", "Documents Collected"),
                            ("documents_requested", "Documents Requested"),
                            ("status", "Status (leave blank if not applicable)")],
        }

    s = dict(_SHARED)
    s["4. POLICY PARTICULARS"] = list(_POLICY_FSR if report_type == "FSR" else _POLICY_ILA)
    s["10. OCCURRENCE OF LOSS & OBSERVATIONS"] = list(
        _OCCURRENCE_FSR if report_type == "FSR" else _OCCURRENCE_ILA)
    s["7. PROJECT DETAILS"] = project_fields(sub_type) + [
        ("project_description", "Project Summary (AI narrative — editable)")]

    ordered = {}
    for name in ["1. PREAMBLE", "2. ABOUT THE INSURED", "3. INSURED DETAILS",
                 "4. POLICY PARTICULARS", "5. APPOINTMENT DETAIL", "6. LOSS DETAILS",
                 "7. PROJECT DETAILS", "8. DETAIL ABOUT THE SECURITY",
                 "9. SURVEY PARTICULARS", "10. OCCURRENCE OF LOSS & OBSERVATIONS"]:
        ordered[name] = s[name]

    if report_type == "FSR":
        ordered["11. ADEQUACY OF SUM INSURED"] = [
            ("fsr_adequacy_of_si", "Adequacy Analysis (theory/narrative)")]
        ordered["12. INSURED'S CLAIM & ASSESSMENT OF LOSS"] = [
            ("fsr_claim_quantity",        "Quantity"),
            ("fsr_claim_rates",           "Rates"),
            ("fsr_claim_depreciation",    "Depreciation"),
            ("fsr_claim_salvage",         "Salvage"),
            ("fsr_claim_under_insurance", "Under Insurance"),
            ("fsr_claim_excess",          "Excess"),
        ]
        ordered["13. UNDERWRITER LIABILITY"] = [
            ("fsr_uw_damage_section",   "Damage Section (e.g. Material Damage Section)"),
            ("fsr_uw_liability_amount", "Net Liability Amount (Rs.)"),
        ]
        ordered["14. BREACH OF WARRANTY"] = [
            ("fsr_breach_warranty",
             "Breach of Warranty Notes (leave blank for standard text)")]
    else:
        ordered["11. POLICY LIABILITY"] = [
            ("md_intimated_loss",      "Intimated Loss Amount"),
            ("deductible_excess",      "Deductible Excess"),
            ("preliminary_reserve",    "Preliminary Reserve Amount"),
            ("basis_of_reserve",       "Basis of Reserve"),
            ("liability_under_policy", "Liability Under Policy"),
            ("pp_cause_of_loss",       "Policy Purview — i. Cause of Loss"),
            ("pp_policy_validity",     "Policy Purview — ii. Policy Validity"),
            ("pp_place_risk_location", "Policy Purview — iii. Place (Risk Location)"),
            ("pp_property_covered",    "Policy Purview — iv. Property (Item Covered) [user fills]"),
            ("pp_risk_occupancy",      "Policy Purview — v. Risk Occupancy"),
            ("pp_insurable_interest",  "Policy Purview — vi. Insurable Interest [user fills]"),
            ("pp_fir_section",         "Policy Purview — FIR/Police Section [if applicable]"),
        ]
        ordered["12. REMARKS"] = [
            ("documents_collected", "Documents Collected"),
            ("documents_requested", "Documents Requested"),
            ("status",              "Status (leave blank if not applicable)"),
        ]
    return ordered


# Sections grouped into workspace tabs. Every section appears exactly once.
TAB_GROUPS = [
    ("Overview",        ["1. PREAMBLE", "2. ABOUT THE INSURED", "3. INSURED DETAILS",
                         "5. APPOINTMENT DETAIL"]),
    ("Policy",          ["4. POLICY PARTICULARS"]),
    ("Loss & Project",  ["6. LOSS DETAILS", "7. PROJECT DETAILS", "7. SHIPMENT PARTICULARS",
                         "8. DETAIL ABOUT THE SECURITY"]),
    ("Survey",          ["9. SURVEY PARTICULARS",
                         "10. OCCURRENCE OF LOSS & OBSERVATIONS"]),
    ("Assessment",      ["11. POLICY LIABILITY", "11. ADEQUACY OF SUM INSURED",
                         "12. INSURED'S CLAIM & ASSESSMENT OF LOSS",
                         "13. UNDERWRITER LIABILITY", "14. BREACH OF WARRANTY",
                         "12. REMARKS"]),
]
