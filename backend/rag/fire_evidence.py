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

Every finding carries its SEVERITY for the release gate (evidence_reconcile.release_review):
CRITICAL blocks a FINAL issue until the text is corrected or the surveyor records the
evidence that supports it; MAJOR needs the surveyor's documented review; MINOR never
blocks. It also carries the exact sentence, the values that disagree, the evidence (document
label + page) and the action the surveyor takes."""
import json
import re
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

VERSION = "fe2"
PACKAGE_KEY = "_fire_evidence_package"
FINDINGS_KEY = "_narrative_consistency"
TAG = "NARRATIVE_CONSISTENCY"
SURVEY_TYPES = ("JIR", "MOM")
OURS, REPORTED, RECORD = "our survey record", "reported", "case record"
CRITICAL, MAJOR, MINOR = "critical", "major", "minor"

# code -> (severity, problem category, the action the surveyor takes). ALLEGATION_AS_FINDING
# is CRITICAL in the cause section (an unsupported cause conclusion), MAJOR elsewhere.
_RULES = {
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
    "ORPHAN_CONNECTIVE": (
        MAJOR, "Narrative coherence",
        "The section opens by answering a sentence that is not there: complete or remove the sentence."),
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

# B. What each model-written section is FOR (the prompts and the check read the same text)
RESPONSIBILITY = {
    "fire_circumstances": (
        "the reported incident in date order: the initiating event, then each subsequent event, "
        "every material assertion with its source ('as reported in the claim intimation', 'the "
        "insured stated that ...'). No damage inventory, no survey findings, no cause analysis."),
    "fire_nature_extent": (
        "the affected equipment, its damaged components, quantities, conditions and their "
        "verification status (recorded at our joint inspection, or as reported by the insured), "
        "grouped by equipment. Every component named is in the INVENTORY below or attributed to "
        "the document that records it. No incident chronology; replacement equipment installed "
        "after the loss is never the damaged equipment."),
    "fire_observations": (
        "our own survey findings (only where OUR SURVEY RECORD below allows them), then the "
        "documentary findings, each attributed to its document, what the insured reports "
        "(attributed), what could not be verified, and the technical investigations still pending. "
        "Never the insured's account as our finding; no chronology; no item-by-item inventory; "
        "replacement equipment is never the damaged unit."),
    "fire_pp_cause": (
        "the mechanism as the documents report it, what the evidence establishes, what remains "
        "only reported and what needs confirmation (two to five sentences). No chronology, no "
        "inventory, no coverage conclusion -- never an exclusion inferred for an asset from a related "
        "line, structure or component."),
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
                                       survey_attendees, attendees_text, _fire_source_item_rows)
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
    inv = [{"item": r.get("item"), "specification": r.get("specification"), "quantity": r.get("quantity"),
            "unit": r.get("unit"), "condition": r.get("condition"), "group": r.get("group"),
            "verification_status": r.get("verification_status"),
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
        for r in c["value"]:
            if isinstance(r, dict) and property_evidence(r, docs.get(s) or {})["relationship"] == "DAMAGED_PROPERTY":
                other.append({"item": _one_line(r.get("item") or r.get("name") or r.get("description")),
                              "condition": _one_line(r.get("condition") or r.get("damage")),
                              "quantity": _one_line(r.get("quantity") or r.get("qty")), **src(s, c.get("pages"))})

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
    return {"version": VERSION, "chronology": chrono, "mechanism": mech, "statements": stm,
            "survey": survey, "inventory": inv, "other_damage": other, "policy": policy,
            "conflicts": list(dict.fromkeys(conf))}


def _src_txt(e: Dict[str, Any]) -> str:
    if e.get("kind") == RECORD:
        return str(e.get("label") or RECORD)
    s = str(e.get("label") or "a claim document")
    if e.get("document"):
        s += " - file '%s'" % e["document"]
    if e.get("page"):
        s += ", page %s" % e["page"]
    return s + " [%s]" % e.get("kind")


def render(pkg: Dict[str, Any], key: str) -> str:
    """The package as the prompt of ONE section reads it, with the section's job. '' for a
    section the package does not serve."""
    parts = _PARTS.get(key)
    if not parts or not isinstance(pkg, dict):
        return ""
    out = ["\nEVIDENCE PACKAGE (deterministic, from the case's own records). Each line names its "
           "source by what the document IS; a FILE NAME IS AN UPLOAD LABEL, NEVER EVIDENCE of a "
           "document's role, a party, a date, a cause or a finding. [reported] = what the document's "
           "author reports (the insured, a complainant, a repairer, an authority): attribute it. Only "
           "[our survey record] is what was seen at our survey. Never add a fact neither this package "
           "nor the documents record; where they are silent, say nothing or say it is not established.",
           "SECTION RESPONSIBILITY: " + RESPONSIBILITY.get(key, "")]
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
    if "inventory" in parts and pkg.get("inventory"):
        out.append("INVENTORY (the affected-items table, as extracted; the table prints it - group it, "
                   "never re-list it):")
        out += ["- %s%s%s%s (%s)" % (
            r.get("item") or "", (" | " + r["specification"]) if r.get("specification") else "",
            (" | qty " + " ".join(x for x in (str(r.get("quantity") or ""), str(r.get("unit") or "")) if x))
            if r.get("quantity") else "", (" | condition as recorded: " + r["condition"]) if r.get("condition") else "",
            _src_txt(r)) for r in pkg["inventory"]]
        if pkg.get("other_damage"):
            out.append("OTHER DAMAGE RECORDED (another document's list; attribute it, never merge it):")
            out += ["- %s%s (%s)" % (r.get("item"), (" - " + r["condition"]) if r.get("condition") else "",
                                     _src_txt(r)) for r in pkg["other_damage"]]
    if "conflicts" in parts and pkg.get("conflicts"):
        out.append("UNRESOLVED CONFLICTS (state each reading with its source or leave the value out; "
                   "never choose one):")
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
    return frozenset(_tkey(w) for w in re.findall(r"[a-z]{3,}", str(s or "").lower()) if w not in _STOP)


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
_DOC_HANDLING_RE = re.compile(r"\b(?:certificate|documents?|cop(?:y|ies)|invoices?|bills?|forms?|reports?|"
                              r"statements?|letters?|mails?|registers?|photographs?)\b[^.;]{0,120}\b(?:was|were|"
                              r"has\s+been|have\s+been|is|are)\s+(?:collected|obtained|received|furnished|submitted|"
                              r"requested|provided|awaited)\b", re.I)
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
    for r in (pkg or {}).get("other_damage") or []:
        w = _words(r.get("item"))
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
    unverified = [(r, _words(r.get("item"))) for r in rows or [] if isinstance(r, dict)
                  and str(r.get("verification_status") or "") == "NOT_PHYSICALLY_VERIFIED"]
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
                  "survey": set(NG.dates_in(claim.get("DATE OF SURVEY", "") or str(fields.get("date_of_survey") or ""))),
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
            sw = _words(sent)
            qs = {int(x) for x in _QTY_RE.findall(sent)}
            for w, (q, r) in row_q.items():
                if w and w <= sw and qs and q not in qs and len(qs) == 1:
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
        sw = _words(text[k])
        hits = sum(1 for w in named_rows if w and w <= sw)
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


def note_lines(findings: Iterable[Dict[str, Any]]) -> List[str]:
    """One '; '-free surveyor note per finding (never printed in the client's report)."""
    return ["%s: %s - %s - %s" % (TAG, f.get("code"), f.get("section"),
                                  re.sub(r"[;\s]+", " ", str(f.get("detail") or "")).strip())
            for f in findings or [] if isinstance(f, dict)]


def with_notes(notes: str, findings: Iterable[Dict[str, Any]]) -> str:
    """`notes` (a '; '-joined surveyor note list) with this check's notes replaced."""
    keep = [n.strip() for n in str(notes or "").split(";") if n.strip() and not n.strip().startswith(TAG)]
    return "; ".join(keep + note_lines(findings))
