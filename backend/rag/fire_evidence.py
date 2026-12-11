"""Fire ILA: the EVIDENCE PACKAGE a narrative is written from, and the CROSS-SECTION
CONSISTENCY check run on the composed report before it renders. Deterministic, zero AI,
idempotent; never printed in the client's report.

The package names every source by what the document IS (its content-based type,
evidence_reconcile.doc_label): a file name, an upload label or a folder name is
provenance only and never evidence. What a document's author REPORTS (the insured, a
complainant, a repairer, an authority) is kept apart from what OUR survey record (a
joint inspection report / minutes of meeting whose transcription is reliable) shows.

The check names, never rewrites: each finding is a surveyor note (NARRATIVE_CONSISTENCY)
and a record in `_narrative_consistency` for the Builder. Testimony, the case record and
a surveyor's own text are never changed here.

The same release review reads `language_check`: the report AS COMPOSED is English -- a passage,
name or term printed in another script, text the English backstop dropped from a printed value,
an affected-item row against its own source reading (check 13).

Every finding carries its SEVERITY for the release gate (evidence_reconcile.release_review):
CRITICAL blocks a FINAL issue until the text is corrected or the surveyor records the
evidence that supports it; MAJOR needs the surveyor's documented review; MINOR never
blocks. It also carries the exact sentence, the values that disagree, the evidence (document
label + page) and the action the surveyor takes."""
import json
import re
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

VERSION = "fe3"
PACKAGE_KEY = "_fire_evidence_package"
FINDINGS_KEY = "_narrative_consistency"
TAG = "NARRATIVE_CONSISTENCY"
SURVEY_TYPES = ("JIR", "MOM")
OURS, REPORTED, RECORD = "our survey record", "reported", "case record"
CRITICAL, MAJOR, MINOR = "critical", "major", "minor"

# code -> (severity, problem category, the action the surveyor takes). ALLEGATION_AS_FINDING
# is CRITICAL in the cause section (an unsupported cause conclusion), MAJOR elsewhere.
_RULES = {
    # FIRE-1 real-document correction (shared evidence rules; see evidence_normalize /
    # entity_reconcile / incident_taxonomy)
    "CLAIM_AMOUNT_APPROXIMATION_COMPATIBLE": (
        MINOR, "Claim amount (approximation)", "A documentary estimate states the case record amount approximately "
        "('about ...'); it is recorded as a compatible approximation, not an exact equality. No action unless the "
        "figures should be reconciled."),
    "PROCEDURAL_CLAIM_UNSUPPORTED": (
        MAJOR, "Procedural action not evidenced", "A sentence states an action of ours (requested / explained / "
        "advised / collected / informed ...) that no record of ours evidences; it was not printed. Restore it only "
        "with the record that evidences it."),
    "INCIDENT_RECORD_REVIEW": (
        MAJOR, "Incident / authority record", "An authority-related record was identified by its structure and "
        "markers; confirm its type (police / fire service / other), the authority and the date before relying on it."),
    "STATEMENT_ROLE_CONFLICT": (
        MAJOR, "Statement maker's role", "The role the statement gives its maker is contradicted by another record "
        "(another person in that role, a non-owner relation, or the maker's own words); the role is not printed "
        "until the surveyor confirms it."),
    "DATE_YEAR_REVIEW": (
        MAJOR, "Date / year", "A document writes a date whose year differs from the date of loss on record; the "
        "source is quoted as written. Confirm the date."),
    "LOCATION_COMPONENT_DIFFERENCE": (
        MAJOR, "Location comparison", "The policy's risk location and another reading of the premises differ in a "
        "material component (PIN / number / locality). Confirm the insured location; no coverage conclusion is drawn."),
    "CONSTRUCTION_EVIDENCE_NOT_NARRATED": (
        MAJOR, "Construction narrative incomplete", "Review the located construction passages and complete the section, "
        "or record why they do not support a construction description. No facts should be invented."),
    "MEDIA_POLICE_EVIDENCE_NOT_NARRATED": (
        MAJOR, "Media / police narrative incomplete", "Review the located documentary records and complete the section, "
        "or document why they do not apply. A blank section with no source evidence remains acceptable."),
    "IGNITION_ORIGIN_NOT_ESTABLISHED": (
        CRITICAL, "Ignition origin", "Discovery of smoke and the location of damage do not establish the ignition "
        "origin. Qualify the source account or remove the unsupported origin conclusion."),
    "NARRATIVE_ENDS_INCOMPLETE": (
        MAJOR, "Incomplete narrative response", "Complete the unfinished section from its sources; "
        "do not issue a truncated model answer as finished narration."),
    "TECHNICAL_FINDINGS_NOT_NARRATED": (
        MAJOR, "Technical observations completeness", "Retain the material technical survey findings, "
        "their verification status and pending tests, using the reliable survey records."),
    "NARRATIVE_WRITING_REVIEW": (
        MAJOR, "Narrative writing quality", "Review the named writing defect without changing facts, "
        "source attribution, quoted testimony or technical terms."),
    "EVIDENCE_SUPPORTED_NARRATIVE_MISSING": (
        MAJOR, "Missing evidence-supported narrative", "Generate or complete the named section from its sources. "
        "For an intentional manual blank, record the surveyor's reason before FINAL issue."),
    "DAMAGE_ITEM_NOT_NARRATED": (
        MAJOR, "Damage narrative completeness", "Review the source item and its condition, specification and "
        "verification status; retain qualified reported damage separately from physical findings."),
    "INCIDENT_EVENT_NOT_NARRATED": (
        MAJOR, "Incident chronology completeness", "Check the source event and narrate material incident developments "
        "in date order, preserving attribution and uncertainty."),
    "SOURCE_EVIDENCE_REVIEW": (
        MAJOR, "Source evidence fidelity", "Compare the original source and retain both readings. "
        "Resolve or explicitly review the equipment condition, count or malformed source date before FINAL issue."),
    "EQUIPMENT_IDENTITY_REVIEW": (
        MAJOR, "Original and replacement equipment", "Compare the serial readings with the source scan. "
        "Confirm the original damaged units, unaffected units and replacements separately; do not add their counts."),
    "PROPERTY_COVERAGE_UNRESOLVED": (
        MAJOR, "Insured property allocation", "Review each affected item's scheduled category, insured interest, "
        "location, responding section and applicable contract terms before FINAL issue."),
    "BLANKET_NON_COVERAGE": (
        CRITICAL, "Unsupported coverage conclusion", "A single property definition cannot deny the entire loss. "
        "Review all scheduled sections and record the applicable contractual basis for any denial."),
    "UNRESOLVED_REPORT_PLACEHOLDER": (
        MAJOR, "Unresolved report field", "Complete or explicitly review the missing field before FINAL release."),
    "LOSS_CLAIMED_REVIEW": (
        MAJOR, "Loss claimed", "The case record holds no estimated loss: confirm the amount shown under LOSS "
        "CLAIMED, or enter the case record's estimated loss."),
    "STATUS_TEMPLATE_REVIEW": (
        MAJOR, "Correspondence status", "Confirm the LOR position before issue: edit the STATUS line to state "
        "the actual position, or record why the standard wording stands."),
    "DOCUMENT_COMPARISON_LEAKAGE": (
        MAJOR, "Narrative composition", "Consolidate the facts; retain only material qualifications in client prose."),
    "ROUTINE_DOCUMENT_ATTRIBUTION": (
        MAJOR, "Narrative composition", "Use a connected narrative with necessary insured attribution; keep provenance internal."),
    "DOCUMENT_REFERENCE": (
        MINOR, "Narrative composition", "Keep the document's name only if it is indispensable (a contractual term, "
        "a formal procedural act, a material evidentiary limitation); otherwise state the fact itself."),
    "VISIT_REFERENCE_UNSUPPORTED": (
        MAJOR, "Survey visits", "State only the visits the case record and our survey records establish: correct "
        "the visit reference, or record which attendance the evidence supports."),
    "VISIT_NOT_NARRATED": (
        MAJOR, "Survey visits", "Add the visit-wise point for this established visit to Observations & Findings "
        "(what that visit's own records establish), or record why it carries no finding."),
    "VISIT_DATE_MISMATCH": (
        MAJOR, "Survey visits", "Correct the visit's date to the one its own record gives, or move the finding to "
        "the visit that recorded it."),
    "POLICY_EXCESS_UNRESOLVED": (
        MAJOR, "Applicable excess", "Decide the relevant deductible provisions and precedence from the policy; unrelated section excesses must not be applied."),
    "UNRELATED_EXCESS_APPLIED": (
        CRITICAL, "Unrelated deductible", "Remove the unrelated section deductible or document why that provision applies to this loss."),
    "EXCESS_BASIS_REVIEW": (
        MAJOR, "Applicable excess", "Confirm the sum insured the percentage excess is calculated on (the "
        "affected item's own scheduled value, not the policy total) before any excess is applied."),
    "CLAIM_AMOUNT_RECONCILIATION": (
        MAJOR, "Amount roles", "Reconcile the order / repair amounts with the insured's intimated estimate "
        "and the formal claim (pre-tax and tax separately); each figure keeps its own role."),
    "PHOTO_DUPLICATE": (
        MAJOR, "Photographs", "Remove the repeated photograph (the same file appears twice)."),
    "PHOTO_NEAR_DUPLICATE": (
        MINOR, "Photographs", "Keep near-identical frames only where each shows different evidence."),
    "PHOTO_DECODE_SUSPECT": (
        MAJOR, "Photographs", "Replace the damaged image with the camera original; the file itself is "
        "damaged, so it cannot be re-rendered correctly."),
    "INSURED_ADDRESS_IS_LOSS_LOCATION": (
        MAJOR, "Insured's address", "Confirm the insured's own (registered / correspondence) address; the "
        "place of loss is kept in its own field and is never the insured's address."),
    "DATE_FIELD_INVALID": (
        CRITICAL, "Date field", "Enter the date from the source record; the value held is not a date "
        "(an address or a description) and is not printed."),
    "POLICY_SCHEDULE_RECONCILIATION": (
        MAJOR, "Scheduled Fire sum insured", "Confirm endorsement effect, dates and location limit; do not equate an overall SI with beneficiary cover."),
    "LOCATION_ANNEXURE_UNRESOLVED": (
        MAJOR, "Risk location", "Resolve the referenced location schedule before concluding location coverage."),
    "OBSERVATION_WITHOUT_SURVEY_RECORD": (
        CRITICAL, "Unsupported survey observation",
        "Remove or attribute the sentence, or record the survey evidence (physical verification) that "
        "supports it."),
    "IDENTIFIER_VARIANT": (
        CRITICAL, "Equipment identity / serial number",
        "Confirm the identifier against the original document and correct the section that misreads it."),
    "POLICY_TERM_NOT_ADDRESSED": (
        CRITICAL, "Material policy term",
        "Address the term in the policy purview, or record why it does not bear on this loss."),
    "MONEY_ROLE_MISMATCH": (
        CRITICAL, "Monetary figure",
        "Correct the figure: an estimate, a formal claim, a reserve and a sum insured are different "
        "amounts."),
    "MONEY_UNSOURCED": (
        CRITICAL, "Monetary figure",
        "Remove the figure or record the document that states it."),
    "API_DISPLAY_CHANGED": (
        CRITICAL, "Case record display value",
        "Print the case record's value, or record an authorised override for this field."),
    "QUOTATION_ALTERED": (
        CRITICAL, "Statement quotation",
        "Restore the statement text between Quote and Unquote exactly as recorded."),
    "PERSON_UNSUPPORTED": (
        CRITICAL, "Persons named",
        "Name only persons the survey or the statement records, or record who was met."),
    "REPLACEMENT_IN_TABLE": (
        CRITICAL, "Replacement equipment",
        "Keep replacement equipment out of the affected items, or confirm the row is the damaged unit."),
    "ALLEGATION_AS_FINDING": (
        MAJOR, "Source attribution",
        "Attribute the sentence to the document that reports it, or record the evidence that "
        "establishes it."),
    "CAPACITY_DIFFERS": (
        MAJOR, "Equipment capacity",
        "Reconcile the rating with the affected-items table, or state both readings with their sources."),
    "REPLACEMENT_REFERENCE": (
        MAJOR, "Replacement equipment",
        "Confirm the sentence describes replacement equipment and never presents it as the damaged unit."),
    "DATE_OF_LOSS_DIFFERS": (
        MAJOR, "Dates",
        "Reconcile the date with the date of loss on record, or state both with their sources."),
    "DATE_ROLE_MISMATCH": (
        MAJOR, "Dates",
        "Keep the incident, intimation, appointment and survey dates apart."),
    "LOCATION_MERGED": (
        MAJOR, "Locations",
        "Keep the place of loss and the survey / inspection site apart."),
    "COMPONENT_NOT_IN_TABLE": (
        MAJOR, "Affected items",
        "Add the component to the affected items, or record why it is not affected property."),
    "NATURE_COMPONENT_NOT_IN_TABLE": (
        MAJOR, "Affected items",
        "Attribute the component to the document that records it, or add it to the affected items."),
    "AFFECTED_ROW_DROPPED": (
        MAJOR, "Affected items",
        "Restore the row or record why it is not affected property."),
    "QUANTITY_DIFFERS": (
        MAJOR, "Quantities",
        "Reconcile the quantity with the affected-items table."),
    "VERIFICATION_STATUS_CONFLICT": (
        MAJOR, "Verification status",
        "State the item's verification status as the record gives it (claimed, observed or verified)."),
    "CHRONOLOGY_REPEATED": (
        MAJOR, "Repetition",
        "Keep the incident chronology in Circumstances of Loss and remove it from this section."),
    "INVENTORY_REPEATED": (
        MAJOR, "Repetition",
        "Group the items instead of re-listing the affected-items table."),
    # 16. CONSTRUCTION / NEWSPAPER-POLICE (fire_sections.findings)
    "CONSTRUCTION_EVIDENCE_DIFFERS": (
        MAJOR, "Construction",
        "The documents and / or our survey record the construction differently: confirm the premises' "
        "construction and state both readings, or record which one stands and why."),
    "MEDIA_POLICE_DATE_DIFFERS": (
        MAJOR, "Newspaper / police record",
        "The media / police record dates the incident differently from the date of loss on record: confirm "
        "the date, and keep the record's date attributed to it."),
    "ORPHAN_CONNECTIVE": (
        MAJOR, "Narrative coherence",
        "The section opens by answering a sentence that is not there: complete or remove the sentence."),
    # 13. the report reads in English (language_check)
    "UNTRANSLATED_TEXT": (
        CRITICAL, "Untranslated text",
        "Translate the passage into English in the Report Builder (its source reading is shown), or "
        "record why it stands."),
    "TRANSLATION_FIGURE_MISSING": (
        CRITICAL, "Translated figures",
        "Correct the row so it carries every figure, unit and identifier its source reading prints, "
        "exactly as printed."),
    "SOURCE_SCRIPT_TERM": (
        MAJOR, "Name or term not in English",
        "Write the name in its established English spelling (as the case record or an English document "
        "writes it) or the term in English - never a guessed spelling of an unclear handwritten name."),
    "TRANSLITERATED_TEXT": (
        MAJOR, "Untranslated text (Latin letters)",
        "The sentence reads as Hindi written in Latin letters: translate it into English."),
    "UNTRANSLATED_TEXT_OMITTED": (
        MAJOR, "Untranslated text not printed",
        "The report does not print this source-language text: translate it into the section, or record "
        "that it is not material."),
    "TRANSLATION_UNCERTAIN": (
        MAJOR, "Translation to verify",
        "Compare the English row with its source reading and correct it, or record the review."),
    "TRANSLATION_FIGURE_ADDED": (
        MAJOR, "Translated figures",
        "Confirm the figure against the source reading (a number written in words), or remove it."),
    "UNTRANSLATED_ROWS_WITHHELD": (
        MAJOR, "Untranslated item list",
        "Translate the rows (the Report Builder's affected-items table) and add the damaged ones, or record "
        "why they are not affected property."),
    "SOURCE_GLOSS_OMITTED": (
        MINOR, "Source-language gloss not printed",
        "Confirm the English beside it states the same thing."),
}
# a section that OPENS with a word answering an earlier sentence ('However, ...') answers
# nothing: its antecedent was never written or was removed by the evidence guard
_ORPHAN_OPEN_RE = re.compile(r"^\W*(?:however|nevertheless|nonetheless|on\s+the\s+other\s+hand|but|moreover|"
                             r"furthermore|further|additionally|in\s+addition|also|instead|conversely|thus|"
                             r"therefore|hence|accordingly)\b\s*,?", re.I)


def severity(code: str, section: str = "") -> str:
    """CRITICAL / MAJOR / MINOR of a finding code (an unknown code is MAJOR: reviewed)."""
    if code == "ALLEGATION_AS_FINDING" and section == "cause":
        return CRITICAL
    return (_RULES.get(code) or (MAJOR,))[0]

# A sentence organised around a claim document's NAME (never a policy / contractual one), and
# a sentence that compares documents or narrates the transcription.
_DOC_NOUN = (r"(?:joint\s+inspection\s+report|inspection\s+report|minutes\s+of\s+(?:the\s+)?meeting|"
             r"meeting\s+minutes|JIR|MOM|annexure|claim\s+form|claim\s+documents?|claim\s+records?|"
             r"documents?\s+on\s+record|survey\s+(?:report|notes)|claim\s+intimation|intimation\s+(?:mail|letter))")
_DOC_LED_RE = re.compile(
    r"(?<![‘'“\"])\bas\s+per\s+(?:the\s+)?" + _DOC_NOUN
    + r"|\bas\s+(?:recorded|reported|stated|noted|mentioned|reflected|shown|given)\s+in\s+(?:the\s+)?" + _DOC_NOUN
    + r"|\b(?:the|a|one|another)\s+" + _DOC_NOUN
    + r"\s+(?:also\s+)?(?:states?|records?|mentions?|notes?|reports?|indicates?|shows?|describes?|gives?|"
      r"refers?|confirms?|establishes?)\b|\baccording\s+to\s+the\s+(?:documents|records|" + _DOC_NOUN[3:-1]
    + r")\b|\b(?:OCR|transcription)\s+(?:shows?|reads?|indicates?|records?)\b", re.I)
_DOC_COMPARE_RE = re.compile(
    r"\b(?:documents?|records?)\s+(?:disagree|differ|conflict)|\bwhereas\s+(?:another|the\s+other)\b|"
    r"\b(?:inconsistent|differs?|varies|vary)\s+(?:between|across|among)\s+(?:the|these)\s+(?:records|documents)\b|"
    r"\bwhile\s+(?:another|the\s+other)\s+(?:document|record)|\b(?:one|a)\s+(?:document|record)\b[^.]{0,120}"
    r"\b(?:another|the\s+other)\s+(?:document|record)|\bavailable\s+(?:claim\s+)?records\s+differ|"
    r"\b(?:transcriptions?|OCR)\s+(?:is|are|was|were)\s+(?:unreliable|corrupt|unclear|garbled)|"
    r"\b(?:unreliable|corrupt(?:ed)?|garbled)\s+(?:transcriptions?|OCR)\b|"
    r"\b(?:JIR|MOM)\b[^.]{0,100}\b(?:whereas|while|but)\b[^.]{0,100}\b(?:JIR|MOM)\b", re.I)

# B. What each model-written section is FOR (the prompts and the check read the same text)
RESPONSIBILITY = {
    "fire_circumstances": (
        "a chronological account of the incident: the reported peril, the initiating event, then "
        "each subsequent event, the resulting consequences and the relevant subsequent actions "
        "(removal, replacement, restoration), with the installation context they need. The case "
        "record's loss date and location; reported information qualified naturally and attributed "
        "to who reported it. Source names stay internal. No damage inventory, no survey findings, "
        "no document-by-document comparison."),
    "fire_nature_extent": (
        "the complete detail of the affected equipment: its damaged components, damage types, "
        "quantities, specifications, condition and extent, with their verification status (what we "
        "verified, or what the insured reported), grouped by equipment, every material component "
        "included. No incident chronology; replacement equipment supplied after the loss is never "
        "the damaged equipment."),
    "fire_observations": (
        "our survey findings (only where OUR SURVEY RECORD below allows them): physical inspection "
        "findings, verified versus reported damage, the status of the equipment, repairs / "
        "replacements, significant limitations and the technical verification still pending -- "
        "each a distinct point. Never the insured's account as our finding; no chronology; no "
        "item-by-item inventory; no two points saying the same thing; replacement equipment is "
        "never the damaged unit."),
    "fire_pp_cause": (
        "the mechanism as the documents report it, what the evidence establishes, what remains "
        "only reported and what needs confirmation (two to five sentences). No chronology, no "
        "inventory, no coverage conclusion -- never an exclusion inferred for an asset from a related "
        "line, structure or component."),
}
# The Bajaj General Fire FSR's own responsibilities for the same sections: it prints no
# Observations and no statement section, so Circumstances carries the attributed statement
# summary and Nature & Extent the visit-by-visit findings and the consolidated position.
RESPONSIBILITY_FSR = {
    "fire_circumstances": (
        "a detailed chronological account of the incident: date, time and place, the events before the "
        "loss, how and by whom it was discovered, immediate actions and emergency response, later "
        "developments -- and a faithful ATTRIBUTED summary of every material fact of each statement on "
        "record, each maker apart (this report has no statement section). What the insured reported, what "
        "a witness saw, what we observed, what an expert concluded and what remains unverified are kept "
        "apart. No damage inventory, no cause reasoning, no document-by-document comparison."),
    "fire_nature_extent": (
        "the complete, technically specific detail of the affected property: every damaged item / "
        "component with its specification, quantity, location, nature and extent of damage and its "
        "verification status (verified by us, reported, pending), testing / dismantling findings, repair "
        "or replacement status, what each survey visit found and the latest consolidated damage position. "
        "No incident chronology; replacement equipment supplied after the loss is never the damaged "
        "equipment."),
    "fire_pp_cause": (
        "the reported cause (attributed), the technical explanation and physical evidence where recorded, "
        "expert findings, whether the cause is established, and conflicting explanations stated apart. No "
        "chronology, no inventory, no coverage conclusion."),
}
_PARTS = {"fire_circumstances": ("mechanism", "chronology", "statements", "conflicts"),
          "fire_nature_extent": ("inventory", "survey", "conflicts"),
          "fire_observations": ("survey", "inventory", "statements", "conflicts"),
          "fire_pp_cause": ("mechanism", "chronology", "statements", "survey", "conflicts")}
_EVENT_NAMES = {"loss_occurrence_time": "Loss occurred (time as recorded)",
                "loss_discovery_time": "Loss first noticed / discovered",
                "witness_notice_time": "A witness noticed it",
                "intimation_time_to_insurer": "Loss intimated to the insurer",
                "intimation_time_to_surveyor": "Survey assigned to us"}
_CASE_DATES = (("date_of_loss", "Loss occurred (date)"),
               ("date_of_intimation", "Loss intimated to the insurer"),
               ("date_of_survey", "Our survey"))


def _jl(v: Any) -> List[Any]:
    if isinstance(v, list):
        return v
    try:
        x = json.loads(v or "[]")
    except (TypeError, ValueError):
        return []
    return x if isinstance(x, list) else []


def _jd(v: Any) -> Dict[str, Any]:
    if isinstance(v, dict):
        return v
    try:
        x = json.loads(v or "{}")
    except (TypeError, ValueError):
        return {}
    return x if isinstance(x, dict) else {}


def _notes(fields: Dict[str, Any], key: str, tags: Tuple[str, ...] = ()) -> List[str]:
    return [n.strip() for n in str(fields.get(key) or "").split(";")
            if n.strip() and (not tags or n.strip().startswith(tags))]


def _one_line(s: Any) -> str:
    return re.sub(r"\s+", " ", str(s or "")).strip()


# ── A. The evidence package ──────────────────────────────────────────────────
def package(repo: Dict[str, Any], fields: Dict[str, Any], prov: Optional[Dict[str, Any]] = None,
            statements: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """{version, chronology, mechanism, statements, survey, inventory, other_damage, policy,
    conflicts} -- every entry with its source (document, content label, page, kind:
    'our survey record' / 'reported' / 'case record'). `statements` is a statement
    container read in this run (the generation's own), else the fields' record."""
    from backend.rag import narrative_guard as NG
    from backend.rag import statement_fidelity as SF
    from backend.rag.evidence_reconcile import doc_label
    from backend.rag.repo_fill import (_schedule_docs, repo_get_all, appointment_evidence,
                                       survey_attendees, attendees_text, _fire_source_item_rows,
                                       records_insured_loss)
    from backend.rag.source_roles import property_evidence
    repo, fields, prov = repo or {}, dict(fields or {}), prov or {}
    if statements is not None:
        fields[SF.STATEMENT_KEY] = json.dumps(statements, ensure_ascii=False)
    docs = repo.get("documents") or {}
    schedule = _schedule_docs(repo)
    try:
        unreliable = NG._unreliable_docs(repo, fields, prov)
    except Exception:
        unreliable = set()

    case = {"document": None, "label": RECORD, "page": None, "kind": RECORD}
    api = lambda k: str((prov.get(k) or {}).get("source") or "") in ("website_api", "api")
    s_map = SF.statement_page_map(fields)
    passages = [(d, p, t) for d, p, t in NG.passages_from_bundle(str(repo.get("_cache_bundle") or ""), schedule)
                if not (d in s_map and (not s_map[d] or p is None or p in s_map[d]))]
    # OUR survey record by content -- the guard's own definition (narrative_guard.our_survey_records)
    types_map = {d: str((x or {}).get("doc_type") or "") for d, x in docs.items() if d not in schedule}
    ours = NG.our_survey_records(types_map, passages, unreliable)

    def kind(d: str) -> str:
        return OURS if d in ours else REPORTED

    def src(d: str, page: Any = None) -> Dict[str, Any]:
        return {"document": d, "label": doc_label(repo, d), "page": page, "kind": kind(d)}

    # CHRONOLOGY: every dated / timed event as recorded, one event under its own name
    chrono: List[Dict[str, Any]] = []

    def add(event: str, value: Any, where: Dict[str, Any]) -> None:
        v = _one_line(value)
        if v and not any(c["event"] == event and c["value"] == v and c.get("document") == where.get("document")
                         for c in chrono):
            chrono.append(dict(where, event=event, value=v))
    for k, name in _CASE_DATES:
        if str(fields.get(k) or "").strip() and api(k):
            add(name, fields[k], case)
    for k, name in (("date_of_loss", "Loss occurred (date)"), ("date_of_survey", "Our survey")):
        for c in repo_get_all(repo, k):
            s = str(c.get("source") or "")
            if s and s not in schedule and not isinstance(c.get("value"), (list, dict)):
                add(name, c.get("value"), src(s, c.get("pages")))
    for t in NG.event_times(passages):
        add(_EVENT_NAMES.get(t.get("event_type"), str(t.get("event_type"))), t.get("value"),
            src(str(t.get("source") or ""), t.get("page")))
    for a in appointment_evidence(repo):
        add("Survey assigned to us (the appointing mail's own date)", a.get("date"),
            src(str(a.get("document") or ""), a.get("page")))

    # STATEMENTS: who made each, its state, and what it may support (attributed only)
    stm = []
    for v in SF.statement_views(fields, prov):
        r = v.get("record") or {}
        d = str(r.get("source_document") or "")
        complete = v.get("content") == SF.COMPLETE
        stm.append({"maker": SF.maker_name_latin(r) or "", "role": str(r.get("speaker_role") or ""),
                    "date": str(r.get("statement_date") or ""), "language": str(r.get("source_language") or ""),
                    "document": d, "label": doc_label(repo, d) if d in docs else "statement",
                    "content": v.get("content"), "verification": v.get("verification"),
                    "use": ("the maker's account: attributed testimony only, never our observation"
                            if complete else "completeness not established: supports nothing")})
        if r.get("statement_date"):
            add("Statement dated", r["statement_date"], {"document": d, "label": "statement", "page": None,
                                                         "kind": "testimony"})
    chrono.sort(key=lambda c: (NG.dates_in(c["value"]) or [(9999, 99, 99)])[0])     # (y, m, d)

    # MECHANISM: the cause each claim document records (as reported), and the case record's
    mech = [dict(src(str(c.get("source") or "")), value=_one_line(c.get("value")))
            for c in repo_get_all(repo, "cause_of_loss_short")
            if str(c.get("source") or "") not in schedule and _one_line(c.get("value"))]
    if str(fields.get("cause_of_loss_brief") or "").strip():
        mech.append(dict(case, value=_one_line(fields["cause_of_loss_brief"]),
                         note="a display value of the case record, never the established cause"))

    # SURVEY: our records, their reliability, who was met, where and when
    recs = sorted(ours | {d for d, t in types_map.items() if t.upper() in SURVEY_TYPES})
    try:
        att = attendees_text(survey_attendees(repo, fields, prov))
    except Exception:
        att = str(fields.get("_survey_attendees_text") or "")
    survey = {"records": [dict(src(d), reliable=d in ours) for d in recs],
              "our_observation_allowed": bool(ours),
              "attendees": att, "dates": _one_line(fields.get("date_of_survey")),
              "place_of_loss_case_record": _one_line(fields.get("location_of_loss")) if api("location_of_loss") else "",
              "place_of_loss_documents": _one_line(fields.get("fire_loss_location")),
              "survey_site": _one_line(fields.get("fire_survey_location")),
              "repair_site": _one_line(fields.get("fire_repair_location")),
              "notes": _notes(fields, "_coverage_notes", ("FIRE_LOSS_LOCATION", "FIRE_OCR_UNCORROBORATED"))}

    # INVENTORY: the printed (structured) list as extracted; OTHER DAMAGE: what another claim
    # document records as damaged that the list does not carry (never merged into it)
    try:
        rows = _fire_source_item_rows(repo, fields, prov)
    except Exception:
        rows = []
    from backend.rag.fire_coverage import book_stock_evidence
    inv = [{"item": r.get("item"), "specification": r.get("specification"), "quantity": r.get("quantity"),
            "property_kind": "book_stock" if book_stock_evidence(fields, r.get("item")) else "",
            "unit": r.get("unit"), "condition": r.get("condition"), "group": r.get("group"),
            "verification_status": r.get("verification_status"), "context": r.get("context"),
            "verification_evidence": r.get("verification_evidence"), "verification_conflicted": r.get("verification_conflicted"),
            **src(str(r.get("source_document") or ""), r.get("source_page"))} for r in rows]
    if not inv:
        from backend.rag.affected_items import rows_from_text
        from backend.rag.report_text import collapse_source_soft_wraps
        for r in rows_from_text(collapse_source_soft_wraps(str(fields.get("affected_items_specification") or ""))):
            inv.append({"item": r.get("item"), "specification": r.get("specification"),
                        "quantity": r.get("quantity"), "unit": "", "condition": r.get("condition"),
                        "document": None, "label": "the report's affected-items text", "page": None,
                        "kind": RECORD})
    chosen = {str(r.get("source_document") or "") for r in rows}
    other = []
    for c in repo_get_all(repo, "item_quantities"):
        s = str(c.get("source") or "")
        if not s or s in schedule or s in chosen or not isinstance(c.get("value"), list):
            continue
        # only a document recording THIS insured's loss lists the insured's damage (a
        # newspaper's account of the area's storm damage is no affected property)
        if not records_insured_loss(repo, s):
            continue
        for r in c["value"]:
            if isinstance(r, dict) and property_evidence(r, docs.get(s) or {})["relationship"] == "DAMAGED_PROPERTY":
                other.append({"item": _one_line(r.get("item") or r.get("name") or r.get("description")),
                              "condition": _one_line(r.get("condition") or r.get("damage")),
                              "quantity": _one_line(r.get("quantity") or r.get("qty")), **src(s, c.get("pages"))})

    # Assertion status belongs to each fact, never to the document as a whole.
    assertions = []
    for row in inv + other:
        state = str(row.get("verification_status") or "").upper()
        unavailable = bool(re.search(r"not\s+(?:physically\s+)?verified|unavailable|not\s+available|"
                                     r"removed\s+before|took\s+away\s+the\s+damaged|not\s+inspected",
                                     " ".join(str(row.get(k) or "") for k in ("condition", "context")), re.I))
        status = ("CONFLICTED" if row.get("verification_conflicted") else
                  "UNVERIFIED" if unavailable or state == "NOT_PHYSICALLY_VERIFIED" else
                  "OBSERVED" if state in ("OBSERVED", "PHYSICALLY_VERIFIED") and row.get("kind") == OURS else
                  "REPORTED")
        row["assertion_status"] = status
        assertions.append(dict(row, subject="affected property", status=status))
    # Lifecycle limitations otherwise disappear when only the selected item table
    # is passed to the writer. Keep the source span; do not infer an inspection.
    for d, page, body in passages:
        for sentence in NG._sentences(re.sub(r"<[^>]+>", " ", body)):
            if re.search(r"\b(?:not\s+available|unavailable|removed|took\s+away|not\s+(?:been\s+)?installed|"
                         r"uninstalled|replacement|new\s+(?:panels|modules))\b", sentence, re.I):
                assertions.append(dict(src(d, page), subject="equipment lifecycle", value=_one_line(sentence),
                                       status="DOCUMENTED", confidence="source reading; verify unclear spans"))

    # POLICY: the terms the coverage analysis must account for (never evidence of a loss fact)
    pp = _jd(fields.get("policy_particulars")).get("primary") or {}
    policy = {"scope_restrictions": [x for x in pp.get("scope_restrictions") or [] if isinstance(x, dict)],
              "location_scope": pp.get("location_scope") if isinstance(pp.get("location_scope"), dict) else {},
              "coinsurance": pp.get("coinsurance") or [], "financiers": pp.get("financiers") or [],
              "applicable_terms": [{"list": r.get("list"), "name": _one_line(r.get("name"))}
                                   for r in _jl(fields.get("_policy_selection"))
                                   if isinstance(r, dict) and str(r.get("decision") or "").lower() == "applicable"
                                   and r.get("list") in ("exclusions", "conditions", "warranties", "clauses")],
              "limits": [{"name": _one_line(r.get("description")), "amount": _one_line(r.get("amount"))}
                         for r in _jl(fields.get("fire_si_rows")) if isinstance(r, dict)
                         and "limit" in str(r.get("value_type") or r.get("value_kind") or "")]}

    # CONFLICTS: what the sources state differently -- stated with each source, never resolved
    conf = _notes(fields, "_fact_conflicts")
    for c in _jl(fields.get("fire_spec_conflicts")):
        if isinstance(c, dict):
            lbl = c.get("labels") if isinstance(c.get("labels"), dict) else {}
            conf.append("RATING %s: " % c.get("unit") + "; ".join(
                "%s %s (%s)" % (r.get("value"), c.get("unit"), ", ".join(
                    str(lbl.get(d) or doc_label(repo, d)) for d in r.get("docs") or []))
                for r in c.get("readings") or [] if isinstance(r, dict)))
    conf += _notes(fields, "_coverage_notes", ("FIRE_LOSS_LOCATION", "FIRE_OCR_UNCORROBORATED",
                                               "INSURED_INTEREST_UNRESOLVED"))
    # SURVEY VISITS: our own attendances from the whole document set (survey_visits)
    try:
        from backend.rag.survey_visits import visit_history
        visits = visit_history(repo, fields, prov)
    except Exception:
        visits = []
    return {"version": VERSION, "chronology": chrono, "mechanism": mech, "statements": stm,
            "survey": survey, "inventory": inv, "other_damage": other, "policy": policy,
            "conflicts": list(dict.fromkeys(conf)), "assertions": assertions,
            "origin_findings": [dict(src(d, page), value=sentence) for d, page, body in passages
                                for sentence in NG._sentences(body)
                                if re.search(r"\b(?:fire\s+(?:(?:had|has)\s+)?(?:originated|started)\b|"
                                             r"(?:point|seat)\s+of\s+(?:origin|fire)|ignition\s+origin)\b", sentence, re.I)
                                and not re.search(r"\b(?:not|unknown|unestablished|uncertain|suspected|may|might)\b",
                                                  sentence, re.I)],
            "api_managed": {k: fields[k] for k in fields if api(k)}, "visits": visits}


def _src_txt(e: Dict[str, Any]) -> str:
    if e.get("kind") == RECORD:
        return str(e.get("label") or RECORD)
    s = str(e.get("label") or "a claim document")
    if e.get("document"):
        s += " - file '%s'" % e["document"]
    if e.get("page"):
        s += ", page %s" % e["page"]
    return s + " [%s]" % e.get("kind")


_VISIT_SECTIONS = ("fire_observations", "fire_nature_extent", "fire_circumstances", "fire_pp_cause")
_VISIT_RULES = {
    "fire_observations": (
        "VISIT-WISE POINTS: %(n)d survey visits are established (listed above). BEGIN the list with ONE "
        "bullet per visit, in date order, each opening 'During our %(first)s visit on <its date>, ...', "
        "'During our second visit on <its date>, ...' (first, second, third ...), stating what THAT visit's "
        "own records establish: what was examined and recorded, the condition found, damage identified or "
        "changed since the previous visit, repair / replacement progress, testing and what remained pending "
        "-- each fact under the visit that recorded it, never moved to another visit, nothing its records do "
        "not state, what was only reported attributed. THEN continue with the consolidated findings below: "
        "the visit-wise points are IN ADDITION to them (the 5-7 / up to 10 guide applies to the consolidated "
        "findings) and never replace them; the consolidated findings never retell a visit."),
    "fire_nature_extent": (
        "VISITS: %(n)d survey visits are established. State the CONSOLIDATED damage position from all of them: "
        "where a later inspection identified further damage or changed an earlier finding, state the later "
        "position and what it added. The visit-by-visit account belongs to Observations & Findings - never "
        "retell it here and never number the visits."),
    "fire_circumstances": (
        "VISITS: %(n)d survey visits are established; later developments (dismantling, repair, replacement) "
        "may be stated in date order where recorded. The visit-by-visit account belongs to Observations & "
        "Findings - never retell it here."),
    "fire_pp_cause": (
        "VISITS: %(n)d survey visits are established; weigh the cumulative findings of all of them. Never "
        "retell the visits."),
}


# Bajaj General Fire FSR: no Observations section -- the visit-by-visit findings belong to Nature &
# Extent (then the consolidated position); Circumstances / Cause as in the ILA
_VISIT_RULES_FSR = dict(_VISIT_RULES, fire_nature_extent=(
    "VISITS: %(n)d survey visits are established (listed above). State what EACH visit's own records "
    "establish about the damage, in date order ('During our %(first)s visit on <its date>, ...', 'During "
    "our second visit on <its date>, ...'), each fact under the visit that recorded it and never moved to "
    "another, then the CONSOLIDATED damage position from all of them (where a later inspection identified "
    "further damage or changed an earlier finding, the later position and what it added)."))


_ORD_WORDS = ("first", "second", "third", "fourth", "fifth", "sixth", "seventh", "eighth", "ninth", "tenth")
# OUR numbered / sequenced attendance ('our second visit', 'our subsequent inspection', 'Visit No. 2')
_VISIT_REF_RE = re.compile(
    r"\bour\s+(?P<ord>%s|initial|subsequent|further|follow-?up|final|last|next|earlier|later|previous)\s+"
    r"(?:site\s+)?(?:visit|inspection|survey|re-?inspection|attendance)\b|\bvisit\s+no\.?\s*(?P<num>\d{1,2})\b"
    % "|".join(_ORD_WORDS), re.I)


def _visit_index(m) -> Optional[int]:
    """The 0-based visit a reference names ('second' -> 1, 'Visit No. 3' -> 2), None for an
    unnumbered one ('our subsequent inspection')."""
    if m.group("num"):
        return int(m.group("num")) - 1
    w = str(m.group("ord") or "").lower()
    return _ORD_WORDS.index(w) if w in _ORD_WORDS else (0 if w == "initial" else None)


def _visit_anchor(sent: str, visits: Sequence[Dict[str, Any]]) -> Optional[int]:
    """The visit a sentence is anchored to (its ordinal reference, else one of its dates)."""
    for m in _VISIT_REF_RE.finditer(sent):
        i = _visit_index(m)
        if i is not None and i < len(visits):
            return i
    said = set()
    try:
        from backend.rag.narrative_guard import dates_in
        said = set(dates_in(sent))
    except Exception:
        pass
    for i, v in enumerate(visits):
        if said & {tuple(d) for d in v.get("dates") or []}:
            return i
    return None


def render_visits(visits: Sequence[Dict[str, Any]], key: str, fsr: bool = False) -> List[str]:
    """The SURVEY VISITS block of one section's prompt. NOTHING with one visit (or none):
    the section's prompt is then exactly what it always was -- no visit is numbered.
    `fsr`: the Bajaj General Fire FSR's rules (_VISIT_RULES_FSR)."""
    vs = [v for v in visits or () if isinstance(v, dict) and v.get("display")]
    if len(vs) < 2 or key not in _VISIT_SECTIONS:
        return []
    out = ["SURVEY VISITS (OUR own physical attendance, established from the case record's survey date and "
           "our survey records - never a telephone / online / office meeting, a proposed visit, an appointment "
           "mail or a repairer's visit): %d established, in date order:" % len(vs)]
    for v in vs:
        bits = []
        if v.get("sources"):
            bits.append("established by: " + "; ".join(v["sources"]))
        if v.get("attendees"):
            bits.append("persons met: " + "; ".join(v["attendees"]))
        if v.get("location"):
            bits.append("at: " + _one_line(v["location"]))
        if v.get("items"):
            bits.append("items its records list: " + "; ".join(
                "%s%s%s" % (r.get("item"), (" - " + " ".join(x for x in (r.get("quantity"), r.get("unit")) if x))
                            if r.get("quantity") else "", (" (" + r["condition"] + ")") if r.get("condition") else "")
                for r in v["items"]))
        notes = v.get("notes") or {}
        for name, lbl in (("observed", "its records state"), ("not_verified", "NOT verified / not available"),
                          ("changes", "changes recorded (dismantled / repaired / replaced / installed)"),
                          ("testing", "testing / examination"), ("pending", "pending")):
            if notes.get(name):
                bits.append("%s: %s" % (lbl, " | ".join(_one_line(x) for x in notes[name])))
        out.append("- %s visit on %s (%s)" % (str(v.get("label") or "").capitalize(), v["display"],
                                               " ; ".join(bits) or "dates only"))
    out.append((_VISIT_RULES_FSR if fsr else _VISIT_RULES)[key] % {"n": len(vs), "first": "first"})
    return out


def render(pkg: Dict[str, Any], key: str, fsr: bool = False) -> str:
    """The package as the prompt of ONE section reads it, with the section's job. '' for a
    section the package does not serve. `fsr`: the Bajaj General Fire FSR's own section
    responsibilities (RESPONSIBILITY_FSR); without it, the Fire ILA's -- unchanged."""
    parts = _PARTS.get(key)
    if not parts or not isinstance(pkg, dict):
        return ""
    out = ["\nEVIDENCE PACKAGE (deterministic, from the case's own records). Each line names its "
           "source by what the document IS - for YOUR assessment of the evidence only: never write "
           "the prose around these source names. A FILE NAME IS AN UPLOAD LABEL, NEVER EVIDENCE of a "
           "document's role, a party, a date, a cause or a finding. [reported] = what the document's "
           "author reports (the insured, a complainant, a repairer, an authority): attribute it to "
           "that person ('the insured reported'), not to the document. Only "
           "[our survey record] may contain observed AND reported facts: verify each item's own status. "
           "A document's role alone never proves physical inspection. Never add a fact neither this package "
           "nor the documents record; where they are silent, say nothing or say it is not established.",
           "SECTION RESPONSIBILITY: " + ((RESPONSIBILITY_FSR if fsr else {}).get(key) or RESPONSIBILITY.get(key, ""))]
    if "mechanism" in parts and pkg.get("mechanism"):
        out.append("MECHANISM / CAUSE AS RECORDED (each as its source states it):")
        out += ["- %s (%s)%s" % (m.get("value"), _src_txt(m), " - " + m["note"] if m.get("note") else "")
                for m in pkg["mechanism"]]
    if "chronology" in parts and pkg.get("chronology"):
        out.append("CHRONOLOGY (dated / timed events as recorded; each event only under its own name):")
        out += ["- %s: %s (%s)" % (c.get("event"), c.get("value"), _src_txt(c)) for c in pkg["chronology"]]
    if "statements" in parts and pkg.get("statements"):
        out.append("STATEMENTS ON RECORD:")
        out += ["- %s%s%s: content %s, verification %s - %s" % (
            s.get("maker") or ("the " + (s.get("role") or "maker").lower()),
            (", " + s["role"]) if s.get("maker") and s.get("role") else "",
            (", dated " + s["date"]) if s.get("date") else "", s.get("content"), s.get("verification"),
            s.get("use")) for s in pkg["statements"]]
    if "survey" in parts and isinstance(pkg.get("survey"), dict):
        sv = pkg["survey"]
        recs = sv.get("records") or []
        out.append("OUR SURVEY RECORD: " + ("; ".join(
            "%s (%s)" % (r.get("label"), "reliable" if r.get("reliable") else
                         "transcription unreliable - supports no observation") for r in recs)
            if recs else "none on record - write NO observation of ours ('we observed', 'was found')"))
        for k, lbl in (("attendees", "Persons recorded as met at the survey"), ("dates", "Survey date(s)"),
                       ("place_of_loss_documents", "Place of loss as the claim documents record it"),
                       ("place_of_loss_case_record", "Place of loss as the case record states it"),
                       ("survey_site", "Our survey / inspection site, where it differs"),
                       ("repair_site", "Repair site (never the place of loss)")):
            if sv.get(k):
                out.append("- %s: %s" % (lbl, sv[k]))
        out += ["- %s" % n for n in sv.get("notes") or []]
    out += render_visits(pkg.get("visits") or [], key, fsr=fsr)
    if "inventory" in parts and pkg.get("inventory"):
        out.append("INVENTORY (the affected-items table, as extracted; the table prints it - group it, "
                   "never re-list it):")
        out += ["- %s%s%s%s (%s)" % (
            r.get("item") or "", (" | " + r["specification"]) if r.get("specification") else "",
            (" | qty " + " ".join(x for x in (str(r.get("quantity") or ""), str(r.get("unit") or "")) if x))
            if r.get("quantity") else "", (" | condition as recorded: " + r["condition"]) if r.get("condition") else "",
            _src_txt(r)) for r in pkg["inventory"]]
        if pkg.get("other_damage"):
            out.append("OTHER DAMAGE RECORDED (consider for completeness; retain qualification and reconcile the table):")
            out += ["- %s%s (%s)" % (r.get("item"), (" - " + r["condition"]) if r.get("condition") else "",
                                     _src_txt(r)) for r in pkg["other_damage"]]
    if pkg.get("assertions"):
        out.append("CONSOLIDATED ASSERTIONS (status is fact-specific; never promote reported to observed):")
        out += ["- [%s] %s (%s)" % (a.get("status"), a.get("value") or
                   " | ".join(str(a.get(k) or "") for k in ("item", "quantity", "specification", "condition")),
                   _src_txt(a)) for a in pkg["assertions"]]
    if pkg.get("api_managed"):
        out.append("API-OWNED DISPLAY VALUES (preserve; source conflicts belong in review): " +
                   json.dumps(pkg["api_managed"], ensure_ascii=False))
    if "conflicts" in parts and pkg.get("conflicts"):
        out.append("UNRESOLVED CONFLICTS (internal review; concise qualification only where material, "
                   "never choose a reading or narrate document comparisons):")
        out += ["- %s" % _one_line(c)[:400] for c in pkg["conflicts"]]
    return "\n".join(out) + "\n"


# ── C. Cross-section consistency (on the COMPOSED report) ────────────────────
_RATING_RE = re.compile(r"(?<![\w.])(\d+(?:\.\d+)?)\s*(kva|kv|kwp|kwh|kw|mva|mwp|mw|hp|rpm|amps?|volts?|tr)\b", re.I)
_IDENT_RE = re.compile(r"(?<![\w/-])(?=[\w/-]*\d)(?=[\w/-]*[A-Za-z])[A-Za-z0-9][A-Za-z0-9/-]{4,}(?![\w/])")
_QTY_RE = re.compile(r"\b(\d+)\s*(?:nos?\.?|numbers?|pcs\.?|pieces?|sets?|units?)\b", re.I)
_STOP = frozenset("the and with from into for its their this that was were has have had been are is of "
                  "on in at to by as per one two all any each some other part parts item items unit "
                  "units damaged damage partly partially totally affected".split())


def _flat(obj: Any) -> str:
    """Every printed string of a model element (keys / kinds / numbering never)."""
    if isinstance(obj, str):
        return obj
    if isinstance(obj, dict):
        return "\n".join(_flat(v) for k, v in obj.items() if k not in ("key", "kind", "num", "id"))
    if isinstance(obj, (list, tuple)):
        return "\n".join(_flat(v) for v in obj)
    return ""


def _words(s: Any) -> frozenset:
    from backend.rag.narrative_guard import _tkey
    ws = {_tkey(w) for w in re.findall(r"[a-z]{3,}", str(s or "").lower()) if w not in _STOP}
    if _tkey("solar") in ws and _tkey("panel") in ws:     # a solar panel IS a solar module
        ws = (ws - {_tkey("panel")}) | {_tkey("module")}
    return frozenset(ws)


def _covered(name_words: frozenset, rows: Sequence[frozenset]) -> bool:
    """A name is represented by a row when one's significant words contain the other's."""
    return bool(name_words) and any(r and (name_words <= r or r <= name_words) for r in rows)


_UNIT_SHOWN = {"kva": "kVA", "kv": "kV", "kwp": "kWp", "kwh": "kWh", "kw": "kW", "mva": "MVA", "mwp": "MWp",
               "mw": "MW", "hp": "HP", "rpm": "RPM", "amp": "A", "volt": "V", "tr": "TR"}


def _ratings(text: str) -> Dict[str, set]:
    out: Dict[str, set] = {}
    for v, u in _RATING_RE.findall(text or ""):
        k = u.lower().rstrip("s")
        out.setdefault(_UNIT_SHOWN.get(k, k), set()).add(float(v))
    return out


def _idents(text: str) -> set:
    from backend.rag.narrative_guard import dates_in
    return {m.group(0) for m in _IDENT_RE.finditer(text or "")
            if not dates_in(m.group(0)) and not re.fullmatch(r"\d+(?:[a-z]{1,3})?", m.group(0), re.I)}


_DATED_RE = re.compile(r"\b(?:dated|dt\.?)\s*:?\s*(?:\d{1,2}[-/.]\d{1,2}[-/.]\d{2,4}|\d{1,2}\s+[A-Za-z]{3,9}\s+\d{4})",
                       re.I)


def _heading_like(s: Any) -> bool:
    """A heading or a fragment, never a factual claim: '# CAUSE OF LOSS', 'Observations:'."""
    t = re.sub(r"^[\s#*>•◦➤\-]+", "", str(s or "")).strip()
    return str(s or "").lstrip().startswith("#") or len(re.findall(r"[A-Za-z]{2,}", t)) < 4 or (
        t.isupper() and len(t.split()) <= 8)


def _norm_id(s: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", s.upper())


def _src_of(e: Dict[str, Any]) -> Dict[str, Any]:
    """{document, label, page} of an evidence entry (a package entry or a table row)."""
    return {"document": str(e.get("document") or e.get("source_document") or ""),
            "label": str(e.get("label") or ""), "page": e.get("page") or e.get("source_page") or None}


# a REPLACEMENT unit is not the damaged one: 'replaced with a new 160 kVA transformer',
# 'the replacement transformer', 'installed in place of the burnt one'
_REPLACE_RE = re.compile(r"\b(?:replacement|(?:was|were|been|is|are|got)\s+replaced|replaced\b[^.;]{0,80}?\b(?:with|by)|"
                         r"newly\s+(?:installed|purchased|procured|supplied)|new\s+(?:[\w-]+\s+){0,3}(?:was|were|"
                         r"has\s+been|have\s+been)\s+(?:installed|purchased|procured|supplied|fitted|commissioned)|"
                         r"installed\s+in\s+(?:its\s+)?place\s+of|in\s+place\s+of\s+the\s+(?:damaged|burnt|failed|"
                         r"affected))\b", re.I)
# an intimation EVENT (a verb), never a document's name ('the claim intimation')
_INTIMATED_RE = re.compile(r"\b(?:was|were|been|had|has|have|duly)\s+intimated\b|\bintimated\s+(?:the|to|by|on)\b|"
                           r"\b(?:informed|notified|apprised)\s+(?:the\s+)?(?:insurers?|underwriters?|insurance\s+"
                           r"company)\b|\breported\s+to\s+(?:the\s+)?(?:insurers?|underwriters?)\b", re.I)
# our survey / inspection EVENT
_SURVEYED_RE = re.compile(r"\b(?:we\s+(?:visited|surveyed|inspected|attended)|(?:the\s+|our\s+)?(?:survey|inspection|"
                          r"site\s+visit)\s+(?:was|were)\s+(?:carried\s+out|conducted|held|undertaken|made)|"
                          r"during\s+(?:our|the)\s+(?:survey|inspection|visit)\s+on)\b", re.I)
# ALLEGATION_AS_FINDING never names a sentence that is no allegation: one a named party's own
# verb attributes ('the insured attributed the fire to ...'), one about a DOCUMENT being collected /
# received, or one stating our own survey's date / place (`_SURVEYED_RE`)
_ACTOR_ATTRIB_RE = re.compile(r"\b(?:insured|complainant|owner|proprietor|guard|witness|representative|repairer|"
                              r"claimant|manager|executive|police|fire\s+brigade)\b[^.;]{0,40}\b(?:attributed|"
                              r"alleged|alleges|asserted|asserts|contended|contends|suspected|suspects|believes|"
                              r"believed)\b", re.I)
_DOC_HANDLING_RE = re.compile(r"\b(?:certificate|documents?|records?|cop(?:y|ies)|invoices?|bills?|forms?|reports?|"
                              r"statements?|letters?|mails?|registers?|photographs?)\b[^.;]{0,120}\b(?:was|were|"
                              r"has\s+been|have\s+been|is|are)\s+(?:collected|obtained|received|furnished|submitted|"
                              r"requested|provided|awaited)\b|\b(?:records?|reports?|documents?)\b[^.;]{0,80}"
                              r"\bremain(?:s)?\s+(?:awaited|pending)\b|\b(?:repair\s+)?quotation\b[^.;]{0,100}"
                              r"\b(?:totals?|quotes?|states?)\b", re.I)
_CAUSE_STATUS_RE = re.compile(r"\s*(?:the\s+)?(?:exact\s+)?cause(?:\s+of\s+(?:the\s+)?(?:fire|loss|incident))?\s+"
                              r"(?:has\s+not\s+been\s+established|is\s+not\s+(?:established|confirmed)|"
                              r"remains?\s+(?:unknown|unestablished|to\s+be\s+established))[.!]?\s*", re.I)
# the APPOINTMENT of the surveyor (never another party 'instructed' to do something)
_APPOINTED_RE = re.compile(r"\b(?:we\s+were|were|was)\s+(?:appointed|deputed)\b|\bappointed\s+(?:us|as\s+(?:the\s+)?"
                           r"surveyors?)\b|\bdeputed\s+us\b|\bsurvey\s+was\s+(?:assigned|allotted)\b", re.I)
# a ROW that is itself replacement equipment ('New transformer 160 kVA', 'installed in place of the
# damaged unit') -- never a damaged part the repairer 'replaced'
_REPLACE_ITEM_RE = re.compile(r"^\W*(?:new|replacement)\b", re.I)
_REPLACE_ROW_RE = re.compile(r"\b(?:replacement\s+(?:unit|equipment|item)|newly\s+(?:installed|purchased|procured|"
                             r"supplied)|installed\s+in\s+(?:its\s+)?place\s+of|in\s+place\s+of\s+the\s+(?:damaged|"
                             r"burnt|failed|affected))\b", re.I)
# a negated verification ('not physically verified') is never our observation
_NOT_VERIFIED_RE = re.compile(r"\bnot\s+(?:been\s+)?(?:physically\s+)?(?:verified|inspected|seen)\b|\bunverified\b",
                              re.I)
_PHYS_VERIFIED_RE = re.compile(r"\bphysically\s+verified\b|\bverified\s+(?:physically|at\s+site|during\s+(?:our|the)"
                               r"\s+(?:survey|visit|inspection))\b", re.I)
# the AMOUNT ROLE a sentence speaks of (Claim Details and the narrative keep them apart, §5.6)
_ROLE_RES = (
    ("repair", re.compile(r"\b(?:quotation|quote|repair(?:er'?s)?\s+estimate|estimate\s+of\s+repairs?)\b", re.I)),
    ("reserve", re.compile(r"\b(?:reserve|provision(?:al)?\s+amount|provision\s+of)\b", re.I)),
    ("sum_insured", re.compile(r"\bsum\s+insured\b|\bS\.\s?I\.", re.I)),
    ("claim", re.compile(r"\b(?:formal\s+claim|claim\s+(?:bill|form|amount)|lodged\s+(?:a|the|its)\s+claim|"
                         r"claimed|claim\s+of\s+(?:rs|inr))\b", re.I)),
    ("estimate", re.compile(r"\bestimat\w*\b", re.I)),
)
_ROLE_KEYS = {"estimate": ("md_intimated_loss", "initial_estimate", "estimated_loss"),
              "claim": ("claim_bill_amount",),
              "reserve": ("fire_provision_amount", "preliminary_reserve"),
              "repair": ("repair_estimate",)}
_HONORIFIC_NAME_RE = re.compile(r"\b(?:Mr|Mrs|Ms|Shri|Sri|Smt|Kumari|Dr)\.?\s+((?:[A-Z][a-z]+)(?:\s+[A-Z][a-z]+){0,3})")
_MET_NAMES_RE = re.compile(r"\bwe\s+met\s+(?:with\s+)?(?P<rest>[^.:]{3,300})", re.I)


def _rupees(s: Any) -> Optional[int]:
    m = re.search(r"\d[\d,]*(?:\.\d+)?", str(s or ""))
    if not m:
        return None
    try:
        return int(round(float(m.group(0).replace(",", ""))))
    except ValueError:
        return None


def _money_in(text: str) -> List[int]:
    from backend.rag.narrative_guard import _MONEY_RE
    out = []
    for m in _MONEY_RE.finditer(text or ""):
        v = _rupees(m.group(1) or m.group(2))
        if v is not None and v >= 100:
            out.append(v)
    return out


def _role_values(fields: Dict[str, Any], rows_si: Sequence[Dict[str, Any]]) -> Dict[str, set]:
    """{role: {whole rupees}} of every amount the report data holds, per ROLE."""
    vals: Dict[str, set] = {}
    for role, keys in _ROLE_KEYS.items():
        for k in keys:
            v = _rupees(fields.get(k)) if re.search(r"\d", str(fields.get(k) or "")) else None
            if v is not None and v >= 100:
                vals.setdefault(role, set()).add(v)
    for r in rows_si:
        v = _rupees(r.get("amount"))
        if v is not None and v >= 100:
            vals.setdefault("sum_insured", set()).add(v)
    pp = _jd(fields.get("policy_particulars")).get("primary") or {}
    tot = pp.get("total_si")
    v = _rupees(tot.get("amount") if isinstance(tot, dict) else tot)
    if v is not None and v >= 100:
        vals.setdefault("sum_insured", set()).add(v)
    return vals


def _person_words(name: str) -> set:
    return {w for w in re.findall(r"[a-z]{3,}", str(name or "").lower())}


def check(sections: List[Dict[str, Any]], rows: List[Dict[str, Any]], fields: Dict[str, Any],
          pkg: Optional[Dict[str, Any]] = None, table_edited: bool = False) -> List[Dict[str, Any]]:
    """[{check, code, section, detail, severity, category, action, text, values, evidence}] --
    the consistency checks over the report as composed (`sections`, the affected-items `rows`
    it prints) against the evidence package, the report data and the guard's support
    records. `table_edited`: the affected-items table is the surveyor's own (its rows are
    then never compared with the source list). Pure; names, never rewrites."""
    import difflib
    from backend.rag import narrative_guard as NG
    fields = fields or {}
    pkg = pkg if isinstance(pkg, dict) else _jd(fields.get(PACKAGE_KEY))
    sec = {s.get("key"): s for s in sections or [] if isinstance(s, dict)}
    pur = (sec.get("purview") or {}).get("subsections") or []
    text = {"circumstances": _flat((sec.get("circumstances") or {}).get("paras")),
            "nature": _flat((sec.get("nature") or {}).get("paras")),
            "observations": _flat((sec.get("observations") or {}).get("items")
                                  or (sec.get("observations") or {}).get("paras")),
            "cause": _flat(next((s.get("paras") for s in pur if "CAUSE" in str(s.get("title") or "")), []))}
    text = {k: ("" if v.strip() in ("", "To Be Filled By User") else v) for k, v in text.items()}
    purview = _flat(pur)
    claim = {str(r.get("label") or ""): str(r.get("value") or "")
             for r in (sec.get("claim_details") or {}).get("rows") or [] if isinstance(r, dict)}
    table_txt = claim.get("AFFECTED ITEMS", "") + "\n" + _flat(rows)
    out: List[Dict[str, Any]] = []

    def find(n: int, code: str, section: str, detail: str, text_: str = "",
             values: Sequence[Any] = (), evidence: Sequence[Dict[str, Any]] = ()) -> None:
        sev = severity(code, section)
        f = {"check": n, "code": code, "section": section, "detail": _one_line(detail)[:300],
             "severity": sev, "category": (_RULES.get(code) or ("", "Narrative consistency"))[1],
             "action": (_RULES.get(code) or ("", "", "Review the sentence."))[2],
             "text": _one_line(text_), "values": [_one_line(v) for v in values if _one_line(v)],
             "evidence": [e for e in evidence if isinstance(e, dict) and (e.get("document") or e.get("label"))]}
        if not f["text"]:
            # a finding about a whole section (no sentence of its own) is bound to that section's
            # text: an edit of it is a new finding (evidence_reconcile.finding_id reads `scope`)
            import hashlib
            whole = text.get(section) or (table_txt if section == "affected items" else
                                          purview if section == "purview" else "\n".join(text.values()))
            f["scope"] = hashlib.sha256(re.sub(r"[^a-z0-9]+", "", str(whole).lower()).encode()).hexdigest()[:12]
        if not any(x["code"] == f["code"] and x["section"] == f["section"] and x["detail"] == f["detail"]
                   for x in out):
            out.append(f)

    from backend.rag.fire_narrative_completeness import assess
    for code, section, detail, evidence in assess(text, pkg):
        find(16, code, section, detail, evidence=[_src_of(e) for e in evidence])
    from backend.rag.narrative_quality import validate as _writing_check
    _writing_fields = {"fire_circumstances": text["circumstances"], "fire_nature_extent": text["nature"],
                       "fire_observations": text["observations"], "fire_pp_cause": text["cause"]}
    _homes = {"fire_circumstances": "circumstances", "fire_nature_extent": "nature",
              "fire_observations": "observations", "fire_pp_cause": "cause"}
    for issue in _writing_check(_writing_fields)["findings"]:
        if issue.get("severity") != "advisory" and issue["code"] != "SEMICOLON_CHAIN":
            find(17, "NARRATIVE_WRITING_REVIEW", _homes[issue["section"]], issue["code"], issue["text"])
    if "origin_findings" in pkg and not pkg["origin_findings"]:
        for section, prose in text.items():
            for sentence in NG._sentences(prose):
                if re.search(r"\bfire\s+(?:(?:had|has)\s+)?(?:originated\s+(?:in|at|from)|started\s+(?:in|at))\b",
                             sentence, re.I) and not re.search(
                                 r"\b(?:not|unknown|unestablished|uncertain|suspected|reportedly|reported|may|might)\b",
                                 sentence, re.I):
                    find(18, "IGNITION_ORIGIN_NOT_ESTABLISHED", section,
                         "The report identifies an ignition origin, but the admissible documentary package "
                         "does not record an origin finding. Smoke discovery and damage location alone do not establish it.", sentence)

    from backend.rag.policy_particulars import fire_schedule_summary
    for note in _jl(fields.get("_fire_source_review_notes")):
        find(14, "SOURCE_EVIDENCE_REVIEW", "affected items", str(note))
    equipment = _jd(fields.get("_fire_equipment_evidence"))
    for document in equipment.get("requires_review_documents") or []:
        evidence_rows = [r for r in equipment.get("source_rows") or [] if r.get("source_document") == document]
        readings = ["%s: %s" % (r.get("equipment_role") or "role unverified", r.get("specification"))
                    for r in evidence_rows if r.get("specification")]
        find(14, "EQUIPMENT_IDENTITY_REVIEW", "affected items", "the source transcription is garbled; "
             "equipment roles and serial readings require verification against %s" % document,
             values=readings, evidence=[{"document": document, "label": "unverified equipment source"}])
    if re.search(r"\b(?:damaged items|entire loss|claim|loss)\s+(?:are|is)\s+(?:not covered|inadmissible)\b", purview, re.I):
        find(14, "BLANKET_NON_COVERAGE", "purview", "a blanket non-coverage conclusion requires review of "
             "all applicable insured categories and the specific contractual basis", purview)
    if "No final coverage conclusion is drawn pending that review" in purview:
        find(14, "PROPERTY_COVERAGE_UNRESOLVED", "purview", "the preliminary per-item allocation requires "
             "surveyor review of insured interest, location and section response", purview)
    primary = (_jd(fields.get("policy_particulars")).get("primary") or {})
    cause = str(fields.get("cause_of_loss_brief") or fields.get("cause_of_loss_short") or "")
    scheduled = fire_schedule_summary(primary, fields.get("date_of_loss"), "Burglary" if re.search(
        r"burglar|theft|robbery|house\s*-?\s*break", cause, re.I) else "Fire")
    if scheduled.get("requires_review"):
        vals = ["%s: Rs. %s%s" % (r.get("description"), r.get("figure"), "" if r.get("in_force") else
                                  " (effective after the date of loss)") for r in scheduled["rows"]]
        find(14, "POLICY_SCHEDULE_RECONCILIATION", "purview",
             "the schedule prints a %s base Sum Insured and addition(s) with an effective date; the total "
             "stated (%s) assumes the addition in force adds to the base - confirm the endorsement's effect "
             "and the affected location's own Sum Insured" % (
                 scheduled["section"], ("Rs. " + scheduled["total_figure"]) if scheduled["total"] is not None
                 else "none"), "", values=vals,
             evidence=[{"document": primary.get("source_document"), "label": "policy schedule"}])
    _amt = lambda x: re.sub(r"[^\d.]", "", re.sub(r"(?i)rs\.?|inr", "", str(x or ""))).strip(".")
    _est = _amt(fields.get("md_intimated_loss"))
    for _po in _jl(fields.get("_order_amounts")):
        if not isinstance(_po, dict):
            continue
        _vals = ["%s %s: Rs. %s" % (_po.get("order_no"), t.get("label"), t.get("amount"))
                 for t in _po.get("totals") or [] if isinstance(t, dict)]
        _nums = {_amt(t.get("amount")) for t in _po.get("totals") or [] if isinstance(t, dict)}
        if _vals and _est and _est not in _nums:
            find(14, "CLAIM_AMOUNT_RECONCILIATION", "claim_details",
                 "an order dated %s records its own amount(s); the intimated estimate is %s - an order "
                 "amount is never the formal claim, the figures require reconciliation" % (
                     _po.get("date") or "(undated)", fields.get("md_intimated_loss")), "",
                 values=_vals, evidence=[{"document": _po.get("document"), "label": "purchase / work order"}])
    # the insured's address printed is only the place of loss, while the policy schedule prints
    # the insured's own address: named for the surveyor, the case record's value never changed
    _ins_lines = [x.strip() for x in str(fields.get("insured") or "").split("\n") if x.strip()]
    _ins_addr = " ".join(_ins_lines[1:])
    _lol = str(fields.get("location_of_loss") or "").strip()
    if _ins_addr and _lol:
        from backend.rag.loc_match import location_match as _lm
        _sched = [c for c in _jl(fields.get("_party_candidates")) if isinstance(c, dict)
                  and c.get("party_role") == "insured" and c.get("relationship") == "primary_schedule"
                  and str(c.get("address") or "").strip()]
        if (_lm(_ins_addr, _lol)[0] and len(_ins_addr) <= len(_lol) + 3 and _sched
                and not _lm(_sched[0]["address"], _ins_addr)[0]):
            find(14, "INSURED_ADDRESS_IS_LOSS_LOCATION", "policy_particulars",
                 "the insured's address printed ('%s') is the place of loss; the policy schedule prints the "
                 "insured's address as '%s'" % (_ins_addr, _sched[0]["address"]), "",
                 values=[_ins_addr, _sched[0]["address"]],
                 evidence=[{"document": _sched[0].get("source_document"), "label": "policy schedule"}])
    from backend.api.report import not_a_date as _nad
    for _dk, _dl in (("date_of_loss", "DATE OF LOSS"), ("date_of_intimation", "DATE OF INTIMATION"),
                     ("date_of_survey", "DATE OF SURVEY")):
        if _nad(fields.get(_dk)):
            find(14, "DATE_FIELD_INVALID", "claim_details", "%s holds a value that is not a date "
                 "- it is not printed" % _dl, "", values=[str(fields.get(_dk))[:120]])
    excess_rows = [r for r in _jl(fields.get("fire_excess_rows")) if isinstance(r, dict)]
    # a percentage of "Sum Insured" names no base: with no affected-item value established (the
    # policy's totals disagree, or the schedule refers its value to an annexure) the base is open
    from backend.rag.policy_particulars import _REFERENCE_ROW_RE
    _si_open = bool(primary.get("total_si_conflict")) or any(
        _REFERENCE_ROW_RE.match(str(r.get("description") or ""))
        for r in _jl(fields.get("fire_si_rows")) if isinstance(r, dict))
    for row in excess_rows:
        _t = str(row.get("text") or "")
        if _si_open and re.search(r"%\s*of\s+(?:the\s+)?(?:s\.?\s?i\b|sum\s+insured)", _t, re.I):
            find(14, "EXCESS_BASIS_REVIEW", "purview",
                 "the excess is a percentage of 'Sum Insured' and the affected item's own sum insured is "
                 "not established in the schedule - the base requires confirmation; no excess is computed",
                 "", values=[_t], evidence=[{"document": primary.get("source_document"), "label": "policy excess"}])
            break
    if primary.get("recorded_excess") and not excess_rows:
        find(14, "POLICY_EXCESS_UNRESOLVED", "purview",
             "printed deductible provisions are retained, but none is decided for this loss",
             _flat(primary["recorded_excess"]), evidence=[{"document": primary.get("source_document"), "label": "policy excess provisions"}])
    if not re.search(r"burglary|theft|robbery", cause, re.I):
        for row in excess_rows:
            if re.search(r"burglary", str(row.get("claim_type") or row.get("section") or ""), re.I):
                find(14, "UNRELATED_EXCESS_APPLIED", "purview",
                     "a Burglary deductible is selected for a loss not recorded as burglary/theft",
                     _flat(row), evidence=[{"document": row.get("source_file"), "label": "selected excess"}])
    risk = str(fields.get("fire_risk_location") or primary.get("risk_location") or "")
    if re.fullmatch(r"\s*(?:as\s+per|see|refer\s+to)\s+(?:the\s+)?(?:attached\s+)?(?:annexure|schedule)\s*[.]?\s*", risk, re.I):
        find(14, "LOCATION_ANNEXURE_UNRESOLVED", "purview",
             "the risk address is a schedule reference, not an address; verify the referenced location details",
             risk, evidence=[{"document": primary.get("source_document"), "label": "policy location reference"}])

    # Inspect composed text, including deterministic fallbacks and surveyor edits.
    # Quotations retain their exact wording and policy provisions may be quoted.
    for section in sections or []:
        if not isinstance(section, dict):
            continue
        body = _flat(section)
        if re.search(r"\bto\s+be\s+filled\s+by\s+user\b", body, re.I):
            find(14, "UNRESOLVED_REPORT_PLACEHOLDER", str(section.get("key") or "report"),
                 "the composed section contains an unresolved user-fill placeholder", body)
    # The narrative is organised around the FACTS, never around document names (one
    # finding per sentence): a comparison of documents is MAJOR; document-led sentences are
    # MAJOR once routine (two or more in a section), a single one MINOR (it may be the one
    # indispensable reference). A policy / contractual reference is never one of them.
    narr = dict(text, about=_flat((sec.get("about") or {}).get("paras")))
    for key, body in narr.items():
        prose = re.sub(r"\bQuote\b.*?\bUnquote\b", "", body, flags=re.I | re.S)
        sents = [s for s in NG._sentences(prose) if s.strip()]
        led = [s for s in sents if _DOC_LED_RE.search(s)]
        for s in sents:
            if _DOC_COMPARE_RE.search(s):
                find(14, "DOCUMENT_COMPARISON_LEAKAGE", key,
                     "the narrative compares documents / transcriptions instead of stating the facts", s)
        for s in led:
            if not _DOC_COMPARE_RE.search(s):
                find(14, "ROUTINE_DOCUMENT_ATTRIBUTION" if len(led) >= 2 else "DOCUMENT_REFERENCE", key,
                     "the sentence is organised around a document's name: '%s'"
                     % _DOC_LED_RE.search(s).group(0), s)

    # 15. SURVEY VISITS: the narrative numbers only the visits the evidence establishes;
    # with two or more, Observations & Findings carries a point for each, under its own date
    visits = [v for v in (pkg or {}).get("visits") or [] if isinstance(v, dict) and v.get("display")]
    nv = len(visits)
    vdates = [{tuple(d) for d in v.get("dates") or []} for v in visits]
    for key in ("circumstances", "nature", "observations", "cause"):
        for s in NG._sentences(text[key]):
            for m in _VISIT_REF_RE.finditer(s):
                idx = _visit_index(m)
                if nv <= 1 or (idx is not None and idx >= nv):
                    find(15, "VISIT_REFERENCE_UNSUPPORTED", key, "the narrative refers to '%s' while %d survey "
                         "visit(s) are established%s" % (m.group(0), nv, (" (%s)" % "; ".join(
                             v["display"] for v in visits)) if visits else ""), s,
                         [m.group(0), "%d visit(s) on record" % nv])
                    break
                said = set(NG.dates_in(s))
                if idx is not None and said and not (said & vdates[idx]):
                    other = next((visits[j]["display"] for j, ds in enumerate(vdates) if said & ds), "")
                    find(15, "VISIT_DATE_MISMATCH", key, "'%s' is dated %s; that visit is on %s%s" % (
                        m.group(0), ", ".join("%02d-%02d-%d" % (d[2], d[1], d[0]) for d in sorted(said)),
                        visits[idx]["display"], ("; the date is the %s visit's" % visits[[
                            j for j, ds in enumerate(vdates) if said & ds][0]]["label"]) if other else ""), s,
                        [m.group(0), visits[idx]["display"]])
                    break
    if nv >= 2 and text["observations"].strip():
        # (an EMPTY section is the narrative's own state -- missing / stale -- never this finding)
        obs_sents = NG._sentences(text["observations"])
        for i, v in enumerate(visits):
            named = any(set(NG.dates_in(s)) & vdates[i] or any(_visit_index(m) == i for m in _VISIT_REF_RE.finditer(s))
                        for s in obs_sents)
            if not named:
                find(15, "VISIT_NOT_NARRATED", "observations", "the %s visit (%s), established by %s, has no "
                     "visit-wise point in Observations & Findings" % (v.get("label"), v["display"],
                                                                     "; ".join(v.get("sources") or []) or "the record"),
                     values=[v["display"]], evidence=[{"document": d, "label": "survey record"}
                                                      for d in v.get("records") or []])

    row_src = [_src_of(r) for r in rows or [] if isinstance(r, dict) and (r.get("source_document") or r.get("row_id"))]
    row_src = [dict(t) for t in {tuple(sorted(e.items(), key=lambda kv: kv[0])) for e in row_src}]

    # 1. identities, capacities and serial numbers agree across the report
    disputed: Dict[str, set] = {}
    for c in _jl(fields.get("fire_spec_conflicts")):
        for r in (c or {}).get("readings") or []:
            for u, vs in _ratings("%s %s" % (r.get("value"), c.get("unit"))).items():
                disputed.setdefault(u, set()).update(vs)
    table_r = _ratings(table_txt)
    seen_r: Dict[str, Dict[float, str]] = {}
    for k, t in text.items():
        for sent in NG._sentences(t):
            for u, vs in _ratings(sent).items():
                for v in vs:
                    if v in disputed.get(u, ()):
                        continue
                    if table_r.get(u) and v not in table_r[u]:
                        on_table = ", ".join("%g %s" % (x, u) for x in sorted(table_r[u]))
                        if _REPLACE_RE.search(sent):
                            # a replacement unit's own rating: never the damaged unit's -- confirm
                            find(1, "REPLACEMENT_REFERENCE", k, "the %s states %g %s for what it describes as "
                                 "replacement equipment; the affected-items table states %s" % (k, v, u, on_table),
                                 sent, ["%g %s (%s)" % (v, u, k), "%s (affected-items table)" % on_table], row_src)
                        else:
                            find(1, "CAPACITY_DIFFERS", k, "the %s states %g %s; the affected-items table states %s"
                                 % (k, v, u, on_table), sent,
                                 ["%g %s (%s)" % (v, u, k), "%s (affected-items table)" % on_table], row_src)
                    seen_r.setdefault(u, {}).setdefault(v, k)
    for u, vals in seen_r.items():
        if len(vals) > 1 and not table_r.get(u):
            find(1, "CAPACITY_DIFFERS", "narrative", "sections state different %s values: %s" % (
                u, "; ".join("%g %s in %s" % (v, u, k) for v, k in sorted(vals.items()))),
                values=["%g %s (%s)" % (v, u, k) for v, k in sorted(vals.items())])
    ref_ids = _idents(table_txt + "\n" + _flat((sec.get("claim_details") or {}).get("rows"))
                      + "\n" + _flat((sec.get("policy_particulars") or {}).get("rows")))
    ref_norm = {_norm_id(i): i for i in ref_ids}
    for k, t in text.items():
        for sent in NG._sentences(t):
            for i in _idents(sent):
                n = _norm_id(i)
                if n in ref_norm or len(n) < 5:
                    continue
                near = [r for rn, r in ref_norm.items()
                        if difflib.SequenceMatcher(None, n, rn).ratio() >= 0.8]
                if near:
                    find(1, "IDENTIFIER_VARIANT", k, "the %s reads '%s'; the report elsewhere reads '%s'"
                         % (k, i, near[0]), sent, ["%s (%s)" % (i, k), "%s (claim details / table)" % near[0]])

    # 2 / 3. components: the table vs the inventory and the other documents' damage lists
    row_words = [_words(r.get("item")) for r in rows or [] if isinstance(r, dict)]
    # A category summary represents its retained source rows, never an arbitrary
    # client-supplied nested list. Rebuild the expected presentation from server
    # evidence and accept members only when the summary itself matches it.
    from backend.rag.affected_items import consolidate_book_rows, rows_from_source
    expected = consolidate_book_rows(rows_from_source(_jl(fields.get("fire_item_rows_source"))), fields)
    for summary in expected:
        if summary.get("source_rows") and any(all(r.get(k) == summary.get(k) for k in
                ("row_id", "item", "specification", "quantity", "condition")) for r in rows or [] if isinstance(r, dict)):
            row_words.extend(_words(r.get("item")) for r in summary["source_rows"])
    for r in (pkg or {}).get("other_damage") or []:
        w = _words(r.get("item"))
        from backend.rag.repo_fill import _equip_same
        # one item named two ways ('PSO601' / 'PS0601 conversion kit') is in the table; a part
        # SUPPLIED for the repair (replacement) is never a missing damaged component
        if str(r.get("equipment_role") or "").upper() in ("REPLACEMENT", "UNAFFECTED") or any(
                _equip_same(str(r.get("item") or ""), str(x.get("item") or ""))
                for x in rows or [] if isinstance(x, dict)):
            continue
        if w and not _covered(w, row_words):
            find(3, "COMPONENT_NOT_IN_TABLE", "affected items",
                 "'%s'%s, recorded as damaged in the %s, is not in the affected-items table"
                 % (r.get("item"), (" (" + r["condition"] + ")") if r.get("condition") else "",
                    r.get("label") or "a claim document"), values=[r.get("item")], evidence=[_src_of(r)])
    names = {str(r.get("item") or ""): (_words(r.get("item")), r)
             for r in list((pkg or {}).get("other_damage") or []) + list((pkg or {}).get("inventory") or [])}
    for sent in NG._sentences(text["nature"]):
        sw = _words(sent)
        for nm, (w, r) in names.items():
            if w and w <= sw and not _covered(w, row_words) and not NG._ATTRIB_RE.search(sent):
                find(2, "NATURE_COMPONENT_NOT_IN_TABLE", "nature",
                     "'%s' is named in Nature & Extent but the affected-items table does not list it and "
                     "the sentence attributes it to no document" % nm, sent, [nm], [_src_of(r)])
    # a source row the untouched table no longer prints (a damaged component dropped)
    if not table_edited:
        for r in _jl(fields.get("fire_item_rows_source")):
            if not isinstance(r, dict):
                continue
            w = _words(r.get("item"))
            if w and row_words and not _covered(w, row_words):
                find(3, "AFFECTED_ROW_DROPPED", "affected items",
                     "'%s' (%s), a damaged-property row of the source list, is not printed in the affected-items "
                     "table" % (r.get("item"), r.get("row_id") or "source row"), values=[r.get("item")],
                     evidence=[_src_of(r)])
    # replacement equipment never sits in the affected-items table as the damaged unit
    for r in rows or []:
        if not isinstance(r, dict):
            continue
        cells = " ".join(str(r.get(k) or "") for k in ("item", "specification", "condition", "category"))
        if _REPLACE_ITEM_RE.match(str(r.get("item") or "")) or _REPLACE_ROW_RE.search(cells):
            find(3, "REPLACEMENT_IN_TABLE", "affected items",
                 "the affected-items row '%s' describes replacement equipment" % _one_line(r.get("item")),
                 cells, [r.get("item")], [_src_of(r)] if (r.get("source_document") or r.get("row_id")) else [])

    # 4. survey observations need our survey record; claimed / observed / verified stay apart
    allowed = bool(((pkg or {}).get("survey") or {}).get("our_observation_allowed"))
    for k in ("observations", "nature", "cause"):
        for sent in NG._sentences(text[k]):
            if NG._OUR_OBS_RE.search(sent) and not allowed and not NG._ATTRIB_RE.search(sent):
                find(4, "OBSERVATION_WITHOUT_SURVEY_RECORD", k,
                     "'%s' states our observation, but no reliable survey record of ours is on record"
                     % _one_line(sent)[:160], sent, evidence=[
                         {"document": "", "label": "no reliable survey record of ours", "page": None}])
    unverified = [(r, _words(r.get("item"))) for r in list(rows or []) + list(pkg.get("inventory") or [])
                  if isinstance(r, dict) and (str(r.get("verification_status") or "") == "NOT_PHYSICALLY_VERIFIED"
                                            or r.get("assertion_status") in ("UNVERIFIED", "CONFLICTED")
                                            or r.get("verification_conflicted"))]
    for k in ("observations", "nature"):
        for sent in NG._sentences(text[k]):
            if _NOT_VERIFIED_RE.search(sent) or not (NG._OUR_OBS_RE.search(sent) or _PHYS_VERIFIED_RE.search(sent)):
                continue
            sw = _words(sent)
            for r, w in unverified:
                if w and w <= sw:
                    find(4, "VERIFICATION_STATUS_CONFLICT", k,
                         "'%s' presents '%s' as observed / verified; the record lists it as not physically "
                         "verified" % (_one_line(sent)[:140], _one_line(r.get("item"))), sent,
                         [r.get("item"), "not physically verified (affected-items record)"], [_src_of(r)])

    # 5. a reported account is never an independent finding (the guard's located support)
    kinds = {}
    for e in list((pkg or {}).get("inventory") or []) + list((pkg or {}).get("chronology") or []) + \
            list((pkg or {}).get("mechanism") or []):
        if e.get("document"):
            kinds[e["document"]] = e.get("kind")
    for r in (pkg or {}).get("survey", {}).get("records") or []:
        kinds[r.get("document")] = OURS if r.get("reliable") else REPORTED
    support = _jd(fields.get(NG.SUPPORT_KEY)).get("sentences") or []
    circ_attrib = bool(NG._ATTRIB_RE.search(text["circumstances"]))
    for rec in support:
        if not isinstance(rec, dict) or rec.get("status") != "kept" or _heading_like(rec.get("text")):
            continue
        k = {"fire_nature_extent": "nature", "fire_observations": "observations",
             "fire_pp_cause": "cause", "fire_circumstances": "circumstances"}.get(rec.get("section"))
        if not k or (k == "circumstances" and circ_attrib):
            continue
        cl = [c for c in rec.get("claims") or [] if isinstance(c, dict)]
        if any(c.get("support_type") == "ATTRIBUTED_TESTIMONY" for c in cl):
            continue
        # where the sentence's claims are located, and which documents' own text records it
        docs = {str(c["source_document"]) for c in cl
                if c.get("support_type") == "SUPPORTED" and c.get("source_document")}
        docs |= {str(d) for d in rec.get("recorded_docs") or []}
        docs.discard("case record")
        _t = str(rec.get("text") or "")
        if docs and all(kinds.get(d, REPORTED) == REPORTED for d in docs) and \
                not (NG._ATTRIB_RE.search(_t) or _ACTOR_ATTRIB_RE.search(_t) or _DOC_HANDLING_RE.search(_t)
                     or _CAUSE_STATUS_RE.fullmatch(_t)
                     or _SURVEYED_RE.search(_t)):
            pages = {str(c["source_document"]): c.get("source_page") or c.get("page") for c in cl
                     if c.get("source_document")}
            find(5, "ALLEGATION_AS_FINDING", k, "'%s' rests only on a reported account (%s) and is not "
                 "attributed to it" % (_one_line(rec.get("text"))[:160], ", ".join(sorted(docs))),
                 str(rec.get("text") or ""),
                 evidence=[{"document": d, "label": "reported account", "page": pages.get(d)} for d in sorted(docs)])

    # 6. policy exclusions and material special conditions are accounted for
    pol = (pkg or {}).get("policy") or {}
    pw = _words(purview)
    for x in pol.get("scope_restrictions") or []:
        w = _words(x.get("subject"))
        if w and not w <= pw:
            find(6, "POLICY_TERM_NOT_ADDRESSED", "purview", "the schedule's restriction '%s' (page %s) is not "
                 "addressed in the policy purview" % (_one_line(x.get("text"))[:160], x.get("page")),
                 str(x.get("text") or ""), evidence=[{"document": str(x.get("document") or ""),
                                                       "label": "policy schedule", "page": x.get("page")}])
    for x in pol.get("applicable_terms") or []:
        w = _words(x.get("name"))
        if w and len(w & pw) < min(2, len(w)):
            find(6, "POLICY_TERM_NOT_ADDRESSED", "purview", "the %s '%s', judged to apply to this loss, is not "
                 "addressed in the policy purview" % (str(x.get("list") or "term").rstrip("s"), x.get("name")),
                 str(x.get("name") or ""), evidence=[{"document": "", "label": "policy (%s)" % (x.get("list") or "term"),
                                                       "page": None}])

    # 7. dates and quantities stay consistent (or are named as conflicting)
    dol = NG.dates_in(claim.get("DATE OF LOSS", "") or str(fields.get("date_of_loss") or ""))
    disputed_dates = bool(_jd(fields.get("_event_readings"))) or any(
        "date of loss" in n.lower() for n in _notes(fields, "_fact_conflicts"))
    if dol and not disputed_dates:
        for k, t in text.items():
            for sent in NG._sentences(t):
                if NG._OCCUR_RE.search(sent):
                    # a document's own date ('the statement dated ...') is never the occurrence's
                    other = [d for d in NG.dates_in(_DATED_RE.sub(" ", sent)) if d not in dol]
                    if other and not NG._INTIMATE_RE.search(sent):
                        find(7, "DATE_OF_LOSS_DIFFERS", k, "'%s' dates the occurrence differently from the date "
                             "of loss on record" % _one_line(sent)[:160], sent,
                             ["%02d-%02d-%d (%s)" % (other[0][2], other[0][1], other[0][0], k),
                              "%02d-%02d-%d (date of loss on record)" % (dol[0][2], dol[0][1], dol[0][0])])
    # incident, intimation, appointment and survey dates stay four events
    role_dates = {"loss": set(dol),
                  "intimation": set(NG.dates_in(claim.get("DATE OF INTIMATION TO US", "")
                                                or str(fields.get("date_of_intimation") or ""))),
                  "survey": set(NG.dates_in(claim.get("DATE OF SURVEY", "") or str(fields.get("date_of_survey") or "")))
                            | {d for ds in vdates for d in ds},      # every established visit is a survey date
                  "appointment": {d for a in _jl(fields.get("_appointment_evidence")) if isinstance(a, dict)
                                  for d in NG.dates_in(str(a.get("date") or ""))}}
    for k, t in text.items():
        for sent in NG._sentences(t):
            body = _DATED_RE.sub(" ", sent)
            roles = [r for r, rx in (("intimation", _INTIMATED_RE), ("survey", _SURVEYED_RE),
                                      ("appointment", _APPOINTED_RE), ("loss", NG._OCCUR_RE)) if rx.search(body)]
            ds = set(NG.dates_in(body))
            if len(roles) != 1 or len(ds) != 1 or roles[0] == "loss" or not role_dates[roles[0]]:
                continue
            d = next(iter(ds))
            if d in role_dates[roles[0]]:
                continue
            other = [r for r, s in role_dates.items() if r != roles[0] and d in s]
            if other:
                find(7, "DATE_ROLE_MISMATCH", k, "'%s' gives the %s the %s date on record" % (
                    _one_line(sent)[:140], roles[0], other[0]), sent,
                    ["%02d-%02d-%d (%s, as written)" % (d[2], d[1], d[0], roles[0]),
                     "%s date on record: %s" % (roles[0], ", ".join("%02d-%02d-%d" % (x[2], x[1], x[0])
                                                                   for x in sorted(role_dates[roles[0]])))])
    row_q = {}
    for r in rows or []:
        q = re.match(r"\s*(\d+)", str((r or {}).get("quantity") or ""))
        if q:
            row_q[_words(r.get("item"))] = (int(q.group(1)), r)
    for k, t in text.items():
        for sent in NG._sentences(t):
            _va = _visit_anchor(sent, visits) if nv >= 2 else None
            if _va is not None and _va < nv - 1:
                continue        # an EARLIER visit's own figure: history, never the table's current position
            sw = _words(sent)
            qm = list(_QTY_RE.finditer(sent))
            qs = {int(x.group(1)) for x in qm}
            low = sent.lower()
            named = [(0, w, q, r) for w, (q, r) in row_q.items() if w and w <= sw]
            if len(named) > 1 and qm:
                # one figure in a sentence naming several items belongs to the item it stands
                # beside ('... and 12 Nos solar PV modules'), never to every item named: the
                # item whose words follow the figure ('N Nos <item>'), else precede it, then
                # the nearest
                q0, q1 = qm[0].start(), qm[0].end()
                after, before = low[q1: q1 + 40], low[max(0, q0 - 40): q0]

                def near(t):
                    share = lambda span: sum(1 for x in t[1] if x in span) / max(1, len(t[1]))
                    dist = min((abs(m.start() - q0) for x in t[1] for m in re.finditer(re.escape(x), low)),
                               default=10 ** 6)
                    return (-share(after), -share(before), dist)
                named = [min(named, key=near)]
            for _pos, w, q, r in named:
                if qs and q not in qs and len(qs) == 1:
                    find(7, "QUANTITY_DIFFERS", k, "'%s' states %s for an item the table lists as %d"
                         % (_one_line(sent)[:160], next(iter(qs)), q), sent,
                         ["%s (%s)" % (next(iter(qs)), k), "%d (affected-items table)" % q],
                         [_src_of(r)] if (r.get("source_document") or r.get("row_id")) else [])

    # 8. one chronology, one inventory: a sentence of Nature / Observations that dates the
    # incident again (the date of loss), never one that dates another fact on that day -- a
    # replacement, or a document's own date ('the statement dated ...')
    loss_marks = {d for d in dol}
    for k in ("nature", "observations"):
        if not (loss_marks and text["circumstances"]):
            continue
        for sent in NG._sentences(text[k]):
            if any(d in loss_marks for d in NG.dates_in(_DATED_RE.sub(" ", sent))) and not _REPLACE_RE.search(sent):
                find(8, "CHRONOLOGY_REPEATED", k, "the %s restates the dated incident the Circumstances of Loss "
                     "already narrates" % k, sent)
                break
    named_rows = [w for w in row_words if len(w) >= 1]
    for k in ("circumstances", "nature", "observations", "cause"):
        # a visit-wise point names what THAT visit examined: it is no inventory re-list
        sw = _words(" ".join(s for s in NG._sentences(text[k])
                             if nv < 2 or _visit_anchor(s, visits) is None))
        hits = sum(1 for w in named_rows if w and w <= sw)
        if k == "nature" and re.search(r"\b(?:burnt|burned|charred|crack\w*|micro.crack\w*|soot|bent|"
                                       r"distort\w*|leak\w*|dismantl\w*|testing|unverified|unavailable)\b", text[k], re.I):
            # Nature owns the explanation of each affected component. Naming all
            # components with their condition/testing detail is not a table re-list.
            continue
        if len(named_rows) >= 4 and hits >= 4:
            find(8, "INVENTORY_REPEATED", k, "the %s names %d of the %d affected items the table already "
                 "lists" % (k, hits, len(named_rows)))

    # 8b. a section never opens by answering a sentence that is not there
    for k in ("circumstances", "nature", "cause"):
        first = next(iter(NG._sentences(text[k])), "")
        if first and _ORPHAN_OPEN_RE.match(first):
            find(8, "ORPHAN_CONNECTIVE", k, "the %s opens with '%s', answering a sentence that is not in the "
                 "section" % (k, _ORPHAN_OPEN_RE.match(first).group(0).strip(" ,")), first)

    # 9. the place of loss and the survey / inspection site stay two places
    sv = (pkg or {}).get("survey") or {}
    site, place = str(sv.get("survey_site") or ""), " ".join(
        str(sv.get(x) or "") for x in ("place_of_loss_documents", "place_of_loss_case_record"))
    site_only = {w for w in re.findall(r"[a-z]{4,}", site.lower())} - set(re.findall(r"[a-z]{4,}", place.lower())) \
        - {"near", "opposite", "behind", "road", "street", "district", "village", "block"}
    if site and len(site_only) >= 2:
        for k, t in text.items():
            for sent in NG._sentences(t):
                sl = set(re.findall(r"[a-z]{4,}", sent.lower()))
                if NG._OCCUR_RE.search(sent) and len(site_only & sl) >= 2:
                    find(9, "LOCATION_MERGED", k, "'%s' places the occurrence at the survey site '%s'" % (
                        _one_line(sent)[:140], site), sent,
                        ["%s (survey / inspection site)" % site, "%s (place of loss)" % _one_line(place)])

    # 10. a monetary figure keeps its role (estimate / formal claim / reserve / sum insured)
    si_rows = [r for r in _jl(fields.get("fire_si_rows")) if isinstance(r, dict)]
    by_role = _role_values(fields, si_rows)
    money_text = dict(text, purview=purview,
                      insured_claim=_flat((sec.get("insured_claim") or {}).get("paras")),
                      provision=_flat((sec.get("provision") or {}).get("paras")))
    for k, t in money_text.items():
        for sent in NG._sentences(t):
            figs = _money_in(sent)
            said = [r for r, rx in _ROLE_RES if rx.search(sent)]
            if not figs or len(said) != 1:
                continue
            role = said[0]
            for v in figs:
                if v in by_role.get(role, ()):
                    continue
                other = [r for r, s in by_role.items() if r != role and v in s]
                if other:
                    from backend.rag.report_text import fmt_money
                    find(10, "MONEY_ROLE_MISMATCH", k, "'%s' states %s as the %s; the report data holds it as "
                         "the %s" % (_one_line(sent)[:140], fmt_money(str(v)), role.replace("_", " "),
                                     other[0].replace("_", " ")), sent,
                         ["%s (%s, as written)" % (fmt_money(str(v)), role.replace("_", " ")),
                          "%s on record: %s" % (role.replace("_", " "), ", ".join(
                              fmt_money(str(x)) for x in sorted(by_role.get(role, ()))) or "none")])

    # 11. the persons a sentence says we MET, and a statement's maker, are on record (the
    # survey's meeting / inspection record, the statement record, the insured itself)
    from backend.rag.statement_fidelity import _ROLE_WORD_RE as _ROLE
    known = set()
    for a in _jl(fields.get("_survey_attendees")):
        if isinstance(a, dict):
            for x in ("name", "designation", "capacity"):
                known |= _person_words(a.get(x))
    for s in (pkg or {}).get("statements") or []:
        known |= _person_words(s.get("maker")) | _person_words(s.get("role"))
    known |= _person_words(re.sub(r"^M/s\.?\s*", "", str(fields.get("insured") or "").split("\n")[0], flags=re.I))
    stmt = sec.get("eyewitness") or {}
    intros = [(" ".join(b.get("intro") or []) if isinstance(b.get("intro"), list) else str(b.get("intro") or ""))
              for b in stmt.get("blocks") or [] if isinstance(b, dict)]
    for k, t in [("statement", s) for s in intros] + list(text.items()):
        for sent in NG._sentences(t):
            rests = [m.group("rest") for m in _MET_NAMES_RE.finditer(sent)]
            if k == "statement":
                rests += [m.group(1) for m in re.finditer(r"\bstatement\s+of\s+([^.:]{3,160})", sent, re.I)]
            for rest in rests:
                for nm in dict.fromkeys(re.findall(r"\b([A-Z][a-z]+(?:\s+[A-Z][a-z]+){1,3})\b", rest)):
                    w = _person_words(nm)
                    if w and not (w & known) and not _ROLE.search(nm):
                        find(11, "PERSON_UNSUPPORTED", k, "'%s' is named as met / as the statement's maker, but "
                             "no meeting / inspection record or statement on record names this person" % nm,
                             sent, [nm], [{"document": "", "label": "survey attendees on record: %s" % (
                                 _one_line(fields.get("_survey_attendees_text")) or "none"), "page": None}])
    return out


# ── 13. THE REPORT READS IN ENGLISH ─────────────────────────────────────────
# What the report PRINTS is read for text it does not give in English: a passage in a
# source script (UNTRANSLATED_TEXT), a name / term / numeral left in one inside English
# text (SOURCE_SCRIPT_TERM), a sentence of Hindi written in Latin letters
# (TRANSLITERATED_TEXT), and what the English backstop (report_text.english_split) dropped
# from a value the report prints (UNTRANSLATED_TEXT_OMITTED; a parenthetical gloss,
# SOURCE_GLOSS_OMITTED). An affected-item row read from a list printed in another language is
# compared with its own source reading: a figure the reading prints that the English row does
# not (TRANSLATION_FIGURE_MISSING), one the row adds (TRANSLATION_FIGURE_ADDED), the words the
# extraction could not render with certainty (TRANSLATION_UNCERTAIN). Nothing is translated or
# rewritten here, and a fluent English text is never taken as proof of its accuracy. The
# quotation between Quote and Unquote is the statement review's (statement_fidelity); an
# identifier in Latin letters is never a finding.
_LANG_SECTION = {"claim_details": "claim details", "policy_particulars": "policy particulars",
                 "preamble": "preamble", "about": "about the insured", "circumstances": "circumstances",
                 "construction": "construction", "newspaper_police": "newspaper / police",
                 "eyewitness": "statement", "nature": "nature", "observations": "observations",
                 "purview": "purview", "insured_claim": "insured's claim", "provision": "provision",
                 "status": "status"}
# Hindi function words written in Latin letters: three distinct ones, one of them a verb /
# conjunction no English sentence uses, in a sentence a quarter of whose words they are.
_ROMAN_HI_STRONG = frozenset("hai hain tha thi gaya gayi gaye nahi nahin aur mein kiya kiye hua hui hue "
                             "raha rahi rahe diya diye liye lagi laga gai".split())
_ROMAN_HI = _ROMAN_HI_STRONG | frozenset("bhi ka ki ke ko se wala wali wale".split())
# Hindi numerals written as words (one to ten): an English row giving the figure in digits
# translated the word, it added nothing. ponytail: one to ten only -- a larger number word is
# named for review (TRANSLATION_FIGURE_ADDED), never assumed.
_HI_NUMBER_WORDS = {"एक": 1, "दो": 2, "तीन": 3, "चार": 4, "पांच": 5, "पाँच": 5, "छह": 6, "छः": 6,
                    "सात": 7, "आठ": 8, "नौ": 9, "दस": 10}
_FIG_RE = re.compile(r"\d[\d,]*(?:\.\d+)?")             # \d: Devanagari digits included
_SERIAL_HEAD_RE = re.compile(r"^\W*\d{1,3}\s*[.):\-]\s+")


def _lang_kind(text: str) -> str:
    """UNTRANSLATED_TEXT for a passage in a source script, SOURCE_SCRIPT_TERM for a name,
    term or numeral left in one inside English text, '' for English."""
    from backend.rag.report_text import source_script_words
    src = source_script_words(text)
    if not src:
        return ""
    return ("UNTRANSLATED_TEXT" if len(src) >= 4 or len(src) > len(re.findall(r"[A-Za-z]{2,}", text))
            else "SOURCE_SCRIPT_TERM")


def _roman_hindi(sentence: str) -> List[str]:
    toks = re.findall(r"[a-z]+", str(sentence or "").lower())
    hits = [t for t in toks if t in _ROMAN_HI]
    return sorted(set(hits)) if (len(set(hits)) >= 3 and set(hits) & _ROMAN_HI_STRONG
                                 and len(hits) * 4 >= len(toks)) else []


def _figures(text: str) -> set:
    out = set()
    for m in _FIG_RE.finditer(str(text or "")):
        try:
            out.add(float(m.group(0).replace(",", "")))
        except ValueError:
            continue
    return out


def _fig(x: float) -> str:
    return "%d" % x if x == int(x) else ("%s" % x)


# Hindi words too common to tie a passage to one source on their own.
_HI_STOP = frozenset("को के की का में से ने है हैं था थी थे और भी पर तो यह वह एक हो कि".split())


def _source_of(text: str, records: Sequence[Tuple[str, Any, str]]) -> Optional[Dict[str, Any]]:
    """{document, page, excerpt} of the stored source reading (an item row's reading, a
    statement segment) that carries this text's source-script words -- three in a row (not
    all common words), or the whole of a shorter run such as a name -- else None."""
    import unicodedata
    from backend.rag.report_text import source_script_words
    words = source_script_words(text)
    n = min(3, len(words))
    probes = [" ".join(words[i:i + n]) for i in range(len(words) - n + 1)
              if not set(words[i:i + n]) <= _HI_STOP and len("".join(words[i:i + n])) >= 4] if n else []
    for doc, page, src in records or ():
        t = re.sub(r"\s+", " ", unicodedata.normalize("NFC", str(src or "")))
        seq = " %s " % " ".join(source_script_words(t))           # punctuation-blind word run
        for p in probes:
            if " %s " % p in seq:
                i = max(0, t.find(p.split(" ")[0]))
                return {"document": str(doc or ""), "page": page,
                        "excerpt": t[max(0, i - 60):i + len(p) + 60].strip()}
    return None


def _printed_units(sections: Sequence[Dict[str, Any]], page1: Optional[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """{section, field, text} of every value the report prints -- the quotation between Quote
    and Unquote excepted; an affected-items table row also carries its named `cells` and its
    1-based `row` (its S. No.)."""
    out: List[Dict[str, Any]] = []
    p1 = page1 if isinstance(page1, dict) else {}
    for lbl, v in (("REF. NO.", p1.get("ref_no")), ("INSURERS' CLAIM NO.", p1.get("claim_no")),
                   ("INSURER", "\n".join(str(x) for x in p1.get("insurer_lines") or []))):
        out.append({"section": "page 1", "field": lbl, "text": str(v or "")})
    for pair in p1.get("box") or []:
        if isinstance(pair, (list, tuple)) and len(pair) == 2:
            out.append({"section": "page 1", "field": str(pair[0]), "text": str(pair[1] or "")})
    for s in sections or []:
        if not isinstance(s, dict):
            continue
        key, title, kind = str(s.get("key") or ""), str(s.get("title") or ""), s.get("kind")
        sec = _LANG_SECTION.get(key) or ("custom" if key.startswith("custom") else key)

        def unit(field: str, text: Any, section: str = sec) -> None:
            out.append({"section": section, "field": field, "text": str(text or "")})
        unit(title + " (heading)", title)
        if s.get("intro") and kind == "table":
            unit(title, s["intro"])
        for r in (s.get("rows") or []) if kind == "table" else []:
            if not isinstance(r, dict):
                continue
            lab = str(r.get("label") or "")
            unit(lab + " (label)", lab)
            tb = r.get("items_table")
            if isinstance(tb, dict):
                cols, heads, n = list(tb.get("columns") or []), list(tb.get("headers") or []), 0
                for b in tb.get("body") or []:
                    if "group" in b:
                        unit("AFFECTED ITEMS (group heading)", b["group"], "affected items")
                        continue
                    n += 1
                    named = [(heads[i] if i < len(heads) else "", str(c)) for i, c in enumerate(b.get("cells") or [])
                             if i < len(cols) and cols[i] != "sno"]
                    out.append({"section": "affected items", "field": "AFFECTED ITEMS row %d" % n, "row": n,
                                "cells": named, "text": " | ".join(c for _, c in named)})
                continue
            if isinstance(r.get("table"), dict):
                for row in r["table"].get("rows") or []:
                    if row:
                        unit(lab, row[0])
            unit(lab, r.get("value"))
        for p in (s.get("paras") or []) if kind == "paras" else (s.get("items") or []) if kind == "bullets" else []:
            unit(title, p)
        for b in (s.get("blocks") or []) if kind == "statement" else []:
            for x in [b.get("intro")] if isinstance(b.get("intro"), str) else list(b.get("intro") or []):
                unit(title + " (introduction)", x)
            for x in b.get("note") or []:
                unit(title + " (note)", x)
        for sub in (s.get("subsections") or []) if kind == "subsections" else []:
            st = str(sub.get("title") or "")
            ssec = "cause" if "CAUSE" in st.upper() else sec
            unit("%s - %s" % (title, st), st, ssec)
            for p in sub.get("paras") or []:
                unit("%s - %s" % (title, st), p, ssec)
    return out


def language_check(sections: Sequence[Dict[str, Any]], page1: Optional[Dict[str, Any]] = None,
                   rows: Sequence[Dict[str, Any]] = (), omitted: Sequence[Tuple[str, str, Any]] = (),
                   records: Sequence[Tuple[str, Any, str]] = (),
                   withheld: Sequence[Dict[str, Any]] = ()) -> List[Dict[str, Any]]:
    """Check 13 over the report AS COMPOSED -- findings in check()'s shape, each with the
    printed text, the source reading where one is stored (document + page), and a `scope`
    bound to the exact text (finding_id reads Latin letters only). `rows`: the affected-item
    rows the table prints from the source list, in order (their `source_text`,
    `source_english`, `translation_uncertain`); `omitted`: [(section, field, raw value)] the
    composer printed through the English backstop; `records`: [(document, page, source text)]
    a passage is located in; `withheld`: claim-list rows left in another language, not read
    as affected property (repo_fill.untranslated_item_rows). Pure; names, never rewrites."""
    import hashlib
    import unicodedata
    from backend.rag.report_text import LANG_SEGMENT_RE, english_split, source_script_words, split_sentences
    out: List[Dict[str, Any]] = []

    def add(code: str, section: str, detail: str, text: str = "", values: Sequence[Any] = (),
            evidence: Sequence[Dict[str, Any]] = ()) -> None:
        vals = [_one_line(v) for v in values if _one_line(v)]
        f = {"check": 13, "code": code, "section": section, "detail": _one_line(detail)[:300],
             "severity": severity(code, section), "category": _RULES[code][1], "action": _RULES[code][2],
             "text": _one_line(text), "values": vals,
             "evidence": [e for e in evidence if isinstance(e, dict) and (e.get("document") or e.get("label"))],
             "scope": hashlib.sha256(unicodedata.normalize("NFC", "%s|%s|%s" % (
                 code, _one_line(text), "|".join(vals))).encode("utf-8")).hexdigest()[:12]}
        if not any(x["code"] == code and x["section"] == section and x["scope"] == f["scope"] for x in out):
            out.append(f)

    def located(text: str) -> Tuple[List[str], List[Dict[str, Any]]]:
        hit = _source_of(text, records)
        if not hit:
            return [], [{"document": "", "label": "no stored source reading carries this text", "page": None}]
        return (["source reading (%s, page %s): %s" % (hit["document"], hit["page"] or "-", hit["excerpt"])],
                [{"document": hit["document"], "label": "source reading", "page": hit["page"]}])

    units = _printed_units(sections, page1)
    printed = _one_line(unicodedata.normalize("NFC", "\n".join(u["text"] for u in units)))
    by_row = {i: r for i, r in enumerate(rows or (), 1) if isinstance(r, dict)}

    def row_where(r: Dict[str, Any]) -> Tuple[str, List[Dict[str, Any]]]:
        if not r.get("source_document"):
            return "", []
        return ("(%s, page %s)" % (r["source_document"], r.get("source_page") or "-"),
                [{"document": str(r["source_document"]), "label": "affected-items source list",
                  "page": r.get("source_page")}])

    for u in units:
        if u.get("cells") is not None:
            bad = [(h, c, k) for h, c in u["cells"] for k in [_lang_kind(c)] if k]
            if bad:
                r = by_row.get(u["row"]) or {}
                where, ev = row_where(r)
                vals = ["%s: %s" % (h, c) for h, c, _ in bad] + (
                    ["source reading %s: %s" % (where, r.get("source_text") or "as printed")] if where else [])
                add("UNTRANSLATED_TEXT" if any(k == "UNTRANSLATED_TEXT" for _, _, k in bad) else "SOURCE_SCRIPT_TERM",
                    "affected items", "%s: %s not in English" % (u["field"], ", ".join(
                        "'%s' (%s)" % (c, h) for h, c, _ in bad)), u["text"], vals, ev)
            continue
        for line in str(u["text"] or "").split("\n"):
            for seg in (x.strip() for x in LANG_SEGMENT_RE.split(line)):
                kind = _lang_kind(seg) if seg else ""
                if kind:
                    v, ev = located(seg)
                    add(kind, u["section"], "%s: '%s' %s" % (u["field"], seg[:160], (
                        "is not in English" if kind == "UNTRANSLATED_TEXT" else
                        "prints '%s' in the source script" % " ".join(source_script_words(seg)[:6]))),
                        seg, ["printed: " + seg] + v, ev)
                    continue
                for sent in split_sentences(seg) if seg else []:
                    hits = _roman_hindi(sent)
                    if hits:
                        add("TRANSLITERATED_TEXT", u["section"], "%s: '%s' reads as Hindi in Latin letters (%s)"
                            % (u["field"], sent[:160], ", ".join(hits)), sent, ["printed: " + sent])
    # what the English backstop dropped from a value the report prints (never silently)
    for section, field, raw in omitted or ():
        pieces = raw if isinstance(raw, list) else english_split(str(raw or ""))[1]
        for piece in (p for p in pieces if isinstance(p, dict)):
            t = re.sub(r"^[•◦➤*\-]\s*", "", _one_line(piece.get("text")))
            if not t or _one_line(t.strip("()[] ")) in printed:
                continue                                    # printed elsewhere in the report
            v, ev = located(t)
            add("SOURCE_GLOSS_OMITTED" if piece.get("gloss") else "UNTRANSLATED_TEXT_OMITTED", section,
                "%s: '%s' is not printed - the English report omits text in another language" % (field, t[:160]),
                t, ["not printed: " + t] + v, ev)
    # an affected-item row read from a list in another language, against its own source reading
    # (a row the report prints: a table the surveyor removed names nothing)
    shown = {u["row"] for u in units if u.get("cells") is not None}
    for i, r in by_row.items():
        if i not in shown:
            continue
        reading = _one_line(r.get("source_text"))
        english = _one_line(r.get("source_english")) or " | ".join(
            str(r.get(k) or "") for k in ("item", "specification", "quantity", "condition") if r.get(k))
        where, ev = row_where(r)
        unc = [_one_line(w) for w in r.get("translation_uncertain") or [] if isinstance(w, str) and w.strip()]
        if unc:
            add("TRANSLATION_UNCERTAIN", "affected items", "AFFECTED ITEMS row %d: the English rendering is "
                "uncertain for %s" % (i, ", ".join("'%s'" % w for w in unc[:6])), english,
                ["printed: " + english, "source reading %s: %s" % (where, reading or "-")], ev)
        if not reading:
            continue
        src_figs = _figures(_SERIAL_HEAD_RE.sub(" ", reading))
        words = {_HI_NUMBER_WORDS[w] for w in source_script_words(reading) if w in _HI_NUMBER_WORDS}
        row_figs = _figures(english + " " + str(r.get("category") or ""))
        missing, added = sorted(src_figs - row_figs), sorted(row_figs - src_figs - words)
        if missing:
            add("TRANSLATION_FIGURE_MISSING", "affected items", "AFFECTED ITEMS row %d: the source reading prints "
                "%s, its English rendering does not" % (i, ", ".join(_fig(x) for x in missing)), english,
                ["printed: " + english, "source reading %s: %s" % (where, reading)], ev)
        if added:
            add("TRANSLATION_FIGURE_ADDED", "affected items", "AFFECTED ITEMS row %d: the English rendering states "
                "%s, the source reading does not" % (i, ", ".join(_fig(x) for x in added)), english,
                ["printed: " + english, "source reading %s: %s" % (where, reading)], ev)
    # rows a claim list records in another language that were never translated: no damage
    # linkage could be read, so none of them is listed -- named, never silently lost
    for w in withheld or ():
        if isinstance(w, dict) and w.get("rows"):
            add("UNTRANSLATED_ROWS_WITHHELD", "affected items", "%d item row(s) of %s are recorded in another "
                "language and were not translated - their loss linkage could not be read, so they are not "
                "listed in the affected items" % (int(w.get("count") or len(w["rows"])), w.get("document")),
                " | ".join(str(x) for x in w["rows"]), ["source rows: " + " | ".join(str(x) for x in w["rows"])],
                [{"document": str(w.get("document") or ""), "label": "claim item list",
                  "page": w.get("page") or None}])
    return out


def note_lines(findings: Iterable[Dict[str, Any]]) -> List[str]:
    """One '; '-free surveyor note per finding (never printed in the client's report)."""
    return ["%s: %s - %s - %s" % (TAG, f.get("code"), f.get("section"),
                                  re.sub(r"[;\s]+", " ", str(f.get("detail") or "")).strip())
            for f in findings or [] if isinstance(f, dict)]


def with_notes(notes: str, findings: Iterable[Dict[str, Any]]) -> str:
    """`notes` (a '; '-joined surveyor note list) with this check's notes replaced."""
    keep = [n.strip() for n in str(notes or "").split(";") if n.strip() and not n.strip().startswith(TAG)]
    return "; ".join(keep + note_lines(findings))
