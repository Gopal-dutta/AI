"""Fire ILA-only field recovery and inventory selection. No I/O or paid calls.

These functions use retained typed evidence, never a historical report as truth.
They operate on copies in the composer; saved cases and original evidence survive.
"""
from __future__ import annotations
import copy
import json
import re
from datetime import datetime

MANUAL = frozenset(("manual", "user", "user_saved", "authorized_override"))
# Deliberately exclude N/A, not provided, disputed, not verified and genuine zero.
PLACEHOLDERS = frozenset(("", "null", "none", "-", "to be filled by user", "[to be filled by user]"))
EVENTS = {
    "date_of_loss": ("date_of_loss", "INCIDENT"),
    "date_of_survey": ("date_of_survey", "SURVEY"),
    "date_of_intimation": ("intimation_date", "INTIMATION"),
    "date_of_appointment": ("appointment_date", "APPOINTMENT"),
}


def missing(value):
    return value is None or (isinstance(value, str) and value.strip().casefold() in PLACEHOLDERS)


# ── FIRE-1: the Fire ILA's canonical FACT VIEW field table (fire_ila_intelligence.canonical_view) ──
# One row per fact the view summarises: (key, group, expected source role, primary severity -- the
# release severity of the fact being MISSING, None when it is not a primary fact -- and the narrative
# sections / purview subjects that read it). The keys are the EXISTING field keys (no rename); the
# table creates no field and decides no value. Severity None for a key the composer already prints
# as the red manual slot when missing (its UNRESOLVED_REPORT_PLACEHOLDER item is the review).
FIRE1_FACTS = (
    ("ref_no", "claim_identity", "SURVEYOR/CASE_RECORD", "minor", ()),
    ("insurer_claim_no", "claim_identity", "CASE_RECORD", "major", ()),
    ("insurer", "claim_identity", "CASE_RECORD", None, ("preamble",)),
    ("insured", "claim_identity", "CASE_RECORD", "critical", ("about", "preamble", "fire_pp_interest")),
    ("fire_risk_location", "policy_identity", "POLICY_SCHEDULE", "major", ("fire_pp_place",)),
    ("policy_no", "policy_identity", "CASE_RECORD", "critical", ("fire_pp_validity",)),
    ("type_of_policy", "policy_identity", "CASE_RECORD", "major", ("fire_pp_property",)),
    ("policy_period", "policy_identity", "CASE_RECORD", "critical", ("fire_pp_validity",)),
    ("date_of_loss", "loss", "CASE_RECORD", "critical", ("circumstances", "fire_pp_validity")),
    ("fire_time_of_loss", "loss", "CLAIM_DOC/STATEMENT", None, ("circumstances",)),
    ("fire_time_intimated", "loss", "CLAIM_DOC", None, ("circumstances",)),
    ("date_of_intimation", "loss", "CASE_RECORD", "major", ("circumstances",)),
    ("date_of_survey", "loss", "CASE_RECORD", "major", ("preamble", "observations")),
    ("location_of_loss", "loss", "CASE_RECORD", "major", ("preamble", "circumstances", "fire_pp_place")),
    ("fire_loss_location", "loss", "CLAIM_DOC", None, ("circumstances", "fire_pp_place")),
    ("fire_survey_location", "loss", "OUR_SURVEY", None, ("preamble",)),
    ("cause_of_loss_brief", "loss", "CASE_RECORD", "major", ("circumstances", "fire_pp_cause")),
    ("_fire_documented_cause", "loss", "CLAIM_DOC/AUTHORITY", None, ("fire_pp_cause",)),
    ("fire_item_rows_source", "affected_property", "CLAIM_DOC/OUR_SURVEY", None,
     ("nature", "observations", "fire_pp_property", "insured_claim")),
    ("affected_items_rows", "affected_property", "CLAIM_DOC/OUR_SURVEY/SURVEYOR", None,
     ("nature", "observations", "fire_pp_property", "insured_claim")),
    ("fire_type_of_shop", "policy", "POLICY_SCHEDULE/DERIVED", None, ("fire_pp_occupancy", "about")),
    ("fire_policy_occupancy", "policy", "POLICY_SCHEDULE", None, ("fire_pp_occupancy",)),
    ("fire_total_sum_insured", "policy", "POLICY_SCHEDULE", None, ("fire_pp_property",)),
    ("fire_si_rows", "policy", "POLICY_SCHEDULE", None, ("fire_pp_property",)),
    ("fire_excess_rows", "policy", "POLICY_SCHEDULE", None, ()),
    ("policy_particulars", "policy", "POLICY_SCHEDULE", None, ("fire_pp_property", "fire_pp_interest")),
    ("md_intimated_loss", "claim", "CASE_RECORD", None, ("insured_claim",)),
    ("fire_provision_amount", "claim", "SURVEYOR", None, ()),
)
# purview subject -> the SOURCE facts it is decided from, as groups: the subject's input is missing
# only when EVERY key of a group is missing. Only server-side / case-record keys -- never a value the
# composer derives for display (fire_type_of_shop, affected_items_rows), which round-trips through the
# Builder and would make the Builder's review differ from the generation's. Occupancy is not listed:
# the composer prints its own 'Not found' state from the policy occupancy and the documented business.
FIRE1_PURVIEW_INPUTS = {
    "fire_pp_validity": (("date_of_loss",), ("policy_period",)),
    "fire_pp_place": (("location_of_loss", "fire_loss_location"),),
    "fire_pp_property": (("fire_item_rows_source", "affected_items_specification", "affected_item_name"),),
    "fire_pp_interest": (("insured",),),
}
# a primary fact is MISSING only when its alternates are missing too (the same fact under another key)
FIRE1_ALTERNATES = {"location_of_loss": ("fire_loss_location",)}


def _records(value):
    if isinstance(value, list):
        return value
    try:
        obj = json.loads(value or "[]")
        return obj if isinstance(obj, list) else []
    except (ValueError, TypeError):
        return []


def recover(raw, provenance):
    """Recover only unambiguous exact event dates, retaining documentary status.

    Do not promote appointment/intimation into attendance. A typed manual blank
    is intentional. Awaited can advance only on sufficient same-field evidence;
    its prior state is retained in the recovery audit.
    The documentary date must be a valid full date, with a named source and page;
    conflicting, malformed and incomplete extractions remain for review.
    """
    fields, prov = copy.deepcopy(raw), copy.deepcopy(provenance)
    events = _records(fields.get("_event_facts"))
    audit = []
    for key, (fact_key, event_type) in EVENTS.items():
        source = str((prov.get(key) or {}).get("source") or "").casefold()
        previous = fields.get(key)
        if source in MANUAL or not (missing(previous) or str(previous).strip().casefold() == "awaited"):
            continue
        candidates, invalid = [], False
        for fact in events:
            if not isinstance(fact, dict) or fact.get("field") not in (fact_key, key) or fact.get("event_type") != event_type:
                continue
            if (fact.get("status") != "RECORDED_IN_DOCUMENT" or not fact.get("source")
                    or not str(fact.get("pages") or "").strip()):
                invalid = True
                continue
            value = str(fact.get("value") or "").strip()
            try:
                # Exact dates only. A multi-visit date list needs the visit resolver.
                date = datetime.strptime(re.sub(r"[/.]", "-", value), "%d-%m-%Y").strftime("%d-%m-%Y")
            except ValueError:
                invalid = True
                continue
            candidates.append((date, fact))
        distinct = {date for date, _ in candidates}
        if len(distinct) == 1 and not invalid:
            value, fact = candidates[0]
            fields[key] = value
            prov[key] = {"source": "repo:" + str(fact["source"]), "pages": str(fact["pages"]),
                         "status": "RECORDED_IN_DOCUMENT", "verification": "requires_source_review",
                         "recovery": "retained_typed_event"}
            audit.append({"field": key, "state": "recovered_documentary", "previous_value": previous, "value": value,
                          "evidence": [{"document": f["source"], "page": f["pages"]} for _, f in candidates]})
        elif candidates or invalid:
            audit.append({"field": key, "state": "review_required", "values": sorted(distinct),
                          "evidence": [{"document": f["source"], "page": f["pages"]} for _, f in candidates]})
    return fields, prov, audit


def affected_source_rows(rows):
    """Exclude explicitly sound/replacement/reference rows; retain raw audit rows.

    Original source inventories already pass the shared row-level evidence
    classifier. This checks retained legacy rows too, without changing that
    shared classifier or discarding an uncertain damage reading.
    """
    from backend.rag.source_roles import property_evidence
    selected, excluded = [], []
    for row in rows:
        relationship = property_evidence(row, {"fields": {}})["relationship"]
        role = str(row.get("equipment_role") or "").upper()
        explicit = str(row.get("property_relationship") or "").upper()
        if relationship == "UNAFFECTED_PROPERTY" or role in ("REPLACEMENT", "UNAFFECTED") or explicit in (
                "INVENTORY", "REFERENCE_ONLY", "POLICY_PROPERTY", "UNAFFECTED_PROPERTY"):
            excluded.append(copy.deepcopy(row))
        else:
            selected.append(copy.deepcopy(row))
    return selected, excluded


# Each registered key has an explicit responsibility. A new schema key must be
# assigned here before acceptance; a broad catch-all would conceal omissions.
GROUPS = {
    "identity": ("insured insurer type_of_policy policy_no policy_period ref_no akg_ref insurer_claim_no insurer_address",
        "Claim/policy identity", "API identity then verified policy/correspondence; authorized corrections stand",
        "repo_fill.fill_exact_fields; policy_particulars; party_resolver", "API/correspondence or identified policy schedule",
        "page1 / policy particulars", "API/policy/document"),
    "appointment": ("appointed_by date_of_appointment intimate_person", "Instructions and reporting contact",
        "API or the actual appointing correspondence; never infer attendance",
        "repo_fill.appointment_evidence; fill_exact_fields", "Dated instruction or intimation correspondence",
        "preamble (contact retained internally)", "API/document"),
    "dates": ("date_of_loss date_of_survey date_of_intimation lor_date fire_time_of_loss cause_of_loss_brief", "Separate event chronology and reported peril",
        "Manual/authorized correction; valid API; existing supported value; exact retained same-event evidence",
        "repo_fill.fill_exact_fields; fill_fire_fields; fact_semantics.inventory; fire_ila_fields.recover",
        "Named same-event document/page; conflicts remain open", "claim details / preamble / status", "API/document"),
    "survey": ("held_in_presence_of place_held_at is_different_than_intended reason_of_delay fire_survey_location fire_repair_location",
        "Survey circumstances, separate attendance/location facts", "Valid API retained; survey records establish actual attendees and scope",
        "repo_fill.survey_attendees; survey_visits; _fire_locations", "JIR/MOM with reliable item-specific findings; API contact is not attendance",
        "preamble / observations (some schema fields retained internally)", "API/document"),
    "loss_location": ("location_of_loss fire_loss_location", "Reported place of loss",
        "API loss location; supported claim-document location when absent; never repair address",
        "repo_fill._fire_locations", "API loss address or incident evidence", "claim details / purview", "API/document"),
    "financial": ("initial_estimate repair_estimate claim_bill_amount md_intimated_loss fire_provision_amount fire_stock_total fire_stock_damaged fire_stock_safe fire_claimed_contents",
        "Distinct financial roles; never exchange estimate, SI, formal claim or reserve",
        "API estimate; formal claim only from claim evidence; reserve only authorized reserve entry; stock figures from one source",
        "repo_fill.fill_exact_fields; fill_fire_fields; fact_semantics.inventory", "Explicitly labelled amount, units and source; zero remains zero",
        "claim details / insured claim / provision / source audit", "API/document/manual"),
    "inventory": ("affected_item_name affected_item_spec affected_items_specification fire_affected_items affected_items_rows fire_item_rows_source",
        "Only reported/observed affected property with quantity, unit, condition, make/model/serial where available",
        "Surveyor table; source damage rows; supported affected-item text. No promotion from FAR/policy/stock alone",
        "repo_fill._fire_source_item_rows; source_roles.property_evidence; affected_items; fire_ila_fields.affected_source_rows",
        "Row-specific damage link and source; originals, replacements and safe stock remain separate",
        "claim details / full-width affected-items table", "document/manual"),
    "policy": ("sum_insured_table policy_excess fire_policy_occupancy fire_risk_location fire_si_rows fire_excess_rows fire_property_definitions fire_type_of_shop fire_total_sum_insured fire_related_policies policy_particulars policy_reference_values policy_excess_inventory applicable_excess policy_clauses policy_warranties policy_conditions policy_exclusions policy_addon_covers co_insurance_rows",
        "Policy schedule, applicable coverage, excess, occupancy, definitions and related contracts",
        "Existing Policy Engine selection and verified schedule; API identity does not replace contractual terms; manual choices recorded",
        "repo_fill.apply_fire_policy; policy_particulars; fire_coverage (existing policy adapter owns contract interpretation)",
        "Identified responding policy/endorsement, section and applicable location; unresolved annexure remains unresolved",
        "policy particulars / purview; definitions retained internally", "policy/calculated"),
    "narrative": ("about_the_insured fire_construction fire_circumstances fire_newspaper_police_report fire_nature_extent fire_observations fire_pp_cause",
        "Section-specific supported prose; business / construction / incident / media / damage / inspection / cause remain separate",
        "Manual text; valid source-supported cached narrative; existing-budget evidence-guarded drafting",
        "repo_narrative.generate_narrative; fire_sections; narrative_guard", "Relevant located evidence; attribute reported facts; uncertainty preserved",
        "about / construction / circumstances / newspaper_police / nature / observations / purview", "AI-drafted/document/manual"),
    "derived": ("fire_preamble fire_observations_final fire_pp_validity fire_pp_place fire_pp_property fire_pp_occupancy fire_pp_interest fire_insured_claim fire_provision_text fire_status",
        "Composed report field with the matching section's own responsibility",
        "Actual Builder edit or deliberate blank; existing field-specific composition from authoritative inputs; never arbitrary adjacent prose",
        "api.report.compose_fire_ila; fire_ila_quality.prepare", "Inputs above plus source references, conflict checks and surveyor verification",
        "matching Fire ILA narrative or purview subsection", "calculated/manual/template"),
    "statement": ("fire_eyewitness fire_statement_by fire_eyewitness_intro", "Maker's full statement/translation; introduction outside quotation",
        "Existing statement-fidelity contract and surveyor verification; never summarize or infer authorship from contact",
        "repo_narrative.generate_narrative; statement_fidelity.statement_views", "Complete source statement/pages; source-language and translation verification",
        "eyewitness (one block per maker)", "document/AI translation/manual"),
    "documents": ("documents_requested documents_collected", "Received records and genuine pending requirements",
        "Actual correspondence/receipt records; no blanket assumption that every requested document is still missing",
        "repo_fill.fill_exact_fields; fire_ila_quality.prepare", "Request and receipt evidence with dates; similar names alone do not prove identity",
        "status / internal requirements; no new standalone template section", "document/manual"),
    "fixed": ("title subtitle declaration signature header footer logo page_numbering photo_paths page1_photo date",
        "Registered headings/declaration/signature/furniture, selected photographs and report issue date",
        "Existing approved configuration/static text; issue date/header override; photographs selected from this report",
        "api.report.compose_fire_ila; _fire_docx_story; _fire_pdf_story", "Registered assets/styles; authorized signatory configuration; selected case photos",
        "cover / declaration / header / footer / photographs", "fixed/configuration/manual"),
}


def registry():
    """All existing schema fields plus composed, header, table and fixed slots.

    A registered dependency is distinguished from a printed slot; this does not
    create new template fields. Repeated statement/row/custom slots are families.
    """
    from backend.rag.report_schema import get_schema
    schema = {f.key: f for f in get_schema("Fire", "ILA", "Fire")}
    section_keys = {
        "Cover and running reference": "ref_no akg_ref insurer_claim_no date title subtitle page1_photo",
        "Cover and Policy Particulars": "insured insurer insurer_address type_of_policy policy_no",
        "Claim Details": "date_of_loss date_of_survey date_of_intimation cause_of_loss_brief location_of_loss fire_loss_location md_intimated_loss fire_provision_amount",
        "Preamble": "fire_preamble date_of_appointment appointed_by fire_survey_location",
        "About the Insured": "about_the_insured",
        "Construction": "fire_construction",
        "Circumstances of Loss": "fire_circumstances",
        "Statement of Eyewitness": "fire_eyewitness fire_statement_by fire_eyewitness_intro",
        "Newspaper Cutting / Police Report": "fire_newspaper_police_report",
        "Nature and Extent of Damage": "fire_nature_extent",
        "Observations and Findings": "fire_observations fire_observations_final",
        "Affected Items / Specification": "affected_item_name affected_item_spec affected_items_specification fire_affected_items affected_items_rows fire_item_rows_source",
        "Policy Particulars": "policy_period sum_insured_table policy_excess fire_policy_occupancy fire_risk_location fire_si_rows fire_excess_rows fire_type_of_shop fire_total_sum_insured fire_related_policies policy_particulars policy_reference_values co_insurance_rows",
        "Policy Purview": "fire_pp_cause fire_pp_validity fire_pp_place fire_pp_property fire_pp_occupancy fire_pp_interest fire_property_definitions",
        "Insured's Claim": "fire_insured_claim claim_bill_amount fire_claimed_contents",
        "Provision Amount": "fire_provision_text",
        "Status and retained requirement evidence": "fire_status lor_date documents_requested documents_collected",
        "Retained survey/financial evidence; no standalone template row": "intimate_person held_in_presence_of place_held_at is_different_than_intended reason_of_delay fire_repair_location initial_estimate repair_estimate fire_stock_total fire_stock_damaged fire_stock_safe fire_time_of_loss",
        "Retained policy reasoning; relevant terms only in Purview": "policy_excess_inventory applicable_excess policy_clauses policy_warranties policy_conditions policy_exclusions policy_addon_covers",
        "Fixed declaration and signature": "declaration signature",
        "Page furniture": "header footer logo page_numbering",
        "Photographs": "photo_paths",
    }
    exact_sections = {key: section for section, keys in section_keys.items() for key in keys.split()}
    specs = {}
    for group, (keys, meaning, precedence, extractor, evidence, section, origin) in GROUPS.items():
        for key in keys.split():
            field = schema.get(key)
            specs[key] = dict(key=key, name=field.label if field else key,
                section=exact_sections.get(key, section), schema_section=field.section if field else None,
                expected_information=(field.label if field else key) + ": " + meaning, origin=origin, precedence=precedence,
                extraction_function=extractor, mapping_function="api.report.compose_fire_ila",
                rendering_function="api.report._fire_docx_story / _fire_pdf_story",
                supporting_evidence=evidence,
                permitted_fallback="Only the named same-field evidence; no guesses or paid fallback",
                null_behavior=("blank construction/media allowed without located evidence" if key in
                    ("fire_construction", "fire_newspaper_police_report") else
                    "Keep distinct missing/awaited/not applicable/disputed/zero states; template slot or review if unsupported"),
                manual_editing=group != "fixed" or key in ("photo_paths", "page1_photo", "date"),
                mandatory=bool(field and field.required), schema_registered=bool(field),
                hardcoded=group in ("fixed", "derived"),
                hardcoding_assessment=("legitimate registered text/configuration, never case facts" if group == "fixed" else
                    "template variable; unsupported attendance/LOR assertions qualified" if group == "derived" else "not a fixed case value"),
                population_assessment="Evaluate independently per case; absence is not proof of a software defect",
                family=group)
    unassigned = set(schema) - set(specs)
    if unassigned:
        raise ValueError("Uncontracted Fire ILA schema fields: " + ", ".join(sorted(unassigned)))
    return list(specs.values())


def printed_fields(model):
    """Enumerate every actual printed model slot, including dynamic table cells.

    This is an audit walker, not a renderer or a factual source. Repeated statement
    blocks and user-added rows/sections are included without a fixed row quota.
    """
    out = []
    def walk(value, path, section):
        if isinstance(value, dict):
            for key, item in value.items():
                if key in ("title", "subtitle", "ref_no", "date", "claim_no", "insurer_lines", "box", "photo",
                           "rows", "header", "headers", "table", "items_table", "total", "label", "value",
                           "intro", "paras", "items", "subsections", "blocks", "quote", "note", "num", "cells", "body", "group"):
                    walk(item, path + "." + key, section)
        elif isinstance(value, (list, tuple)):
            for i, item in enumerate(value):
                walk(item, path + "[%d]" % i, section)
        elif isinstance(value, (str, int, float)) and not isinstance(value, bool):
            out.append(dict(path=path, section=section, actual=value,
                            verification="NOT_INDEPENDENTLY_SOURCE_VERIFIED"))
    walk(model.get("page1") or {}, "page1", "cover")
    for i, section in enumerate(model.get("sections") or []):
        walk(section, "sections[%d]" % i, section.get("key"))
    return out
