"""backend/rag/fact_audit.py — the material-fact completeness check.

Every fact a document supplied must end up in exactly one state before a report
is generated from the prefetch:

  mapped          it reached a report field: that field's own source, or a
                  source that outranks it (the website API, the surveyor), or
                  -- for narrative evidence -- the narrative's reference bundle
  unresolved      the documents disagree about it and the disagreement is
                  reported to the surveyor (_fact_conflicts, _amount_discrepancies)
  not_applicable  this department's report has no place for it, or it is
                  policy content judged not to apply to this loss

Anything else is UNACCOUNTED: a material fact that vanished between extraction
and the report. Those are named to the surveyor (MATERIAL_FACT_UNACCOUNTED in
_coverage_notes). The whole audit is INTERNAL telemetry, stored beside the
prefetch and never printed in the client's report.

Department-aware: Fire and Engineering print different fields, so the same
fact can be mapped for one and not applicable to the other. Pure, offline,
deterministic; no AI.
"""
from __future__ import annotations

import json
import re
from typing import Any, Dict, Iterable, List

# Bookkeeping a document states that no report of either department prints
# and no reconciliation reads: not material to the report.
_ADMIN_KEYS = {"akg_ref", "broker", "internal_file_no", "supplier", "buyer",
               "consignor", "consignee", "lr_no", "lr_date", "transporter",
               "invoice_no", "invoice_date", "endorsement_no", "endorsement_date",
               "police_doc_type", "policy_structure"}

# Evidence the NARRATIVE sections write from (statements, observations,
# decisions, figures a quotation states): mapped when the document is in the
# narrative's reference bundle, since that bundle is what the narrative reads.
_NARRATIVE_EVIDENCE = {"statement_summary", "statement_by", "statement_date",
                       "key_values", "decisions", "attendees", "meeting_date",
                       "cause_of_loss_short", "reported_loss", "loss_site",
                       "incident_count", "police_ref_no", "police_date",
                       "police_station", "endorsement_effect", "line_items",
                       "invoice_amount", "reported_loss_amount"}

# Fire's own exact fields (repo_fill.fill_fire_fields). Locations list every
# field the same fact can legitimately land in.
_FIRE_MAP = {
    # the policy's risk location prints in the PLACE (RISK LOCATION) purview point
    "risk_location": ["fire_risk_location", "fire_pp_place"],
    # the Fire ILA prints the affected item in its AFFECTED ITEMS table only
    "affected_item_name": ["fire_affected_items", "affected_items_rows",
                           "affected_items_specification"],
    # no security section in the Fire format: CCTV evidence is narrative evidence
    "cctv_detail": ["fire_circumstances", "fire_observations", "fire_observations_final"],
    # the documents as recorded stay in their own fields: STATUS prints the one standard
    # LOR sentence, and a record contradicting it is a release-review item
    "documents_collected": ["documents_collected"],
    "documents_requested": ["documents_requested"],
    "fire_occupancy": ["fire_policy_occupancy"],
    "location_of_loss": ["fire_loss_location", "location_of_loss"],
    "place_held_at": ["fire_survey_location", "place_held_at", "fire_loss_location"],
    "repair_location": ["fire_repair_location", "fire_survey_location",
                        "fire_loss_location", "location_of_loss"],
    "stock_total_value": ["fire_stock_total"],
    "stock_damaged_value": ["fire_stock_damaged"],
    "stock_safe_value": ["fire_stock_safe"],
    "claimed_contents": ["fire_claimed_contents"],
    "time_of_loss": ["fire_time_of_loss"],
    "item_quantities": ["affected_items_specification", "item_quantity"],
}

# Which reconciliation note covers which fact.
_CONFLICT_TOPIC = {
    "affected_item_name": ("SPEC_CONFLICT", "OCR_VARIANT"),
    "item_quantities": ("SPEC_CONFLICT", "OCR_VARIANT", "ITEM_LIST_NOT_RECONCILED"),
    "line_items": ("SPEC_CONFLICT", "OCR_VARIANT"),
    "date_of_loss": ("FACT_CONFLICT: date of loss",),
    "policy_no": ("FACT_CONFLICT: policy number",),
    "akg_ref": ("FACT_CONFLICT: case reference",),
    "estimated_loss": ("", "AMOUNT_UNVERIFIED"), "reported_loss_amount": ("", "AMOUNT_UNVERIFIED"),
    "invoice_amount": ("", "AMOUNT_UNVERIFIED"), "repair_estimate": ("AMOUNT_UNVERIFIED",),
    "claim_bill_amount": ("AMOUNT_UNVERIFIED",),
    "location_of_loss": ("FIRE_LOSS_LOCATION",),
    "stock_total_value": ("FIRE_STOCK",), "stock_damaged_value": ("FIRE_STOCK",),
    "stock_safe_value": ("FIRE_STOCK",),
}


# An extractor's way of saying a document holds no value ('Not stated in this
# document'): a placeholder, never a fact. A sentence that SAYS something was not
# available ('the footage was not available') is a fact and is not matched here.
_PLACEHOLDER_RE = re.compile(
    r"^(?:not\s+(?:stated|mentioned|specified|given|found|available|provided|recorded|"
    r"legible|readable|known|applicable)(?:\s+(?:in|on|from)\s+(?:this|the)\s+"
    r"(?:document|record|report|page)s?)?|unknown|not\s+in\s+(?:this|the)\s+document)\.?$", re.I)


def _blank(v: Any) -> bool:
    s = str(v if v is not None else "").strip().lower()
    return s in ("", "none", "null", "n/a", "na", "[]", "{}") or bool(_PLACEHOLDER_RE.match(s))


def _preview(v: Any) -> str:
    s = v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)
    s = re.sub(r"\s+", " ", s).strip()
    return s[:80] + ("..." if len(s) > 80 else "")


def _field_map(fire: bool) -> Dict[str, List[str]]:
    from backend.rag.repo_fill import _FIELD_MAP
    m: Dict[str, List[str]] = {}
    for fkey, rkey, _pref, _kind in _FIELD_MAP:
        m.setdefault(rkey, []).append(fkey)
    m.setdefault("item_quantities", []).append("affected_items_specification")
    # the affected item is printed in the affected-items table in every department
    m["affected_item_name"] = list(dict.fromkeys(m.get("affected_item_name", []) + [
        "affected_items_rows", "affected_items_specification"]))
    if fire:
        for rkey, fkeys in _FIRE_MAP.items():
            m[rkey] = list(dict.fromkeys(fkeys + m.get(rkey, [])))
    return m


def _json_rows(v: Any) -> list:
    try:
        rows = json.loads(v) if isinstance(v, str) else v
    except (ValueError, TypeError):
        return []
    return rows if isinstance(rows, list) else []


# Facts compared by WHAT they are, not by their spelling: the same date printed
# '04-10-26' / '04.10.2026' / '04 Oct 2026' / '2026-10-04', the same company with
# or without 'M/s.' / 'Ltd.' vs 'Limited', the same person with or without an
# honorific / designation, the same place written by two documents. A different
# value is still NOT retained -- these comparisons only stop a format from
# counting as a loss.
_DATE_FACTS = {"date_of_loss", "date_of_survey", "date_of_intimation", "date_of_appointment",
               "meeting_date", "statement_date", "policy_period", "intimation_date",
               "invoice_date", "lr_date", "police_date", "repair_date", "estimate_date"}
_PARTY_FACTS = {"insured", "insurer", "insured_name", "insurer_name"}
_PERSON_FACTS = {"held_in_presence_of", "statement_by", "attendees", "appointed_by",
                 "intimate_person"}
_PLACE_FACTS = {"location_of_loss", "place_held_at", "risk_location", "repair_location",
                "place_of_loss", "loss_site"}
_DATE_FILLER = re.compile(r"\b(?:from|to|on|at|hours?|hrs|midnight|of|effective|policy|the|till|"
                          r"upto|and|period|w\.?e\.?f\.?|dated?)\b|[\d:.,/\-]+", re.I)
_LEGAL_WORDS = {"ltd": "limited", "pvt": "private", "co": "company", "corp": "corporation"}


def _party_core(v) -> str:
    from backend.rag.report_text import split_party
    name = split_party(str(v or ""))[0]
    words = re.findall(r"[a-z0-9]+", re.sub(r"(?i)^m\s*/\s*s\.?\s*", "", name).lower())
    return " ".join(_LEGAL_WORDS.get(w, w) for w in words)


def _semantic_retained(key: str, value, rendered) -> bool:
    """The same fact, compared by its kind (dates / parties / people / places)."""
    if isinstance(value, list):
        vals = [x for x in value if not _blank(x)]
        return bool(vals) and all(_semantic_retained(key, x, rendered) for x in vals)
    v = str(value or "")
    pool = [str(r or "") for r in rendered if str(r or "").strip()]
    if not v.strip() or not pool:
        return False
    from backend.rag.repo_fill import period_dates
    if key in _DATE_FACTS or (period_dates(v) and len(re.findall(r"[A-Za-z]{2,}",
                                                                 _DATE_FILLER.sub(" ", v))) <= 2):
        want = set(period_dates(v))
        return bool(want) and want <= {d for r in pool for d in period_dates(r)}
    if key in _PARTY_FACTS:
        core = _party_core(v)
        return bool(core) and any(_party_core(r) == core for r in pool)
    if key in _PERSON_FACTS:
        from backend.rag.report_text import person_name_core
        mine = {w for w in re.findall(r"[a-z]{2,}", person_name_core(v).lower())}
        # the printed name holds every word of the recorded one, or at least TWO of its
        # words (a designation the core keeps may be dropped); a shared surname alone
        # is not the person ('Kumar' never accounts for 'Ravi Kumar')
        return bool(mine) and any(
            (lambda o: o and (mine <= o or (o <= mine and len(o) >= 2)))(
                {w for w in re.findall(r"[a-z]{2,}", person_name_core(r).lower())}) for r in pool)
    if key in _PLACE_FACTS:
        from backend.rag.loc_match import location_match
        return any(location_match(v, r)[0] for r in pool)
    return False


def _retained(value, rendered, key: str = ""):
    """Conservative textual retention; a populated field is not a match.

    Ignore currency grouping, whitespace and markup, never letters or digits.
    Semantic paraphrases stay visible for review instead of receiving a PASS.
    With `key`, a date / party / person / place is also compared by what it is
    (_semantic_retained) -- a format is never a loss, a different value still is.
    """
    if key and _semantic_retained(key, value, rendered):
        return True
    def norm(v):
        text = re.sub(r'<[^>]+>', ' ', str(v)).casefold()
        text = re.sub(r'(?<=\d),(?=\d)', '', text)
        text = re.sub(r'(?<=\d)\s+%', '%', text)
        text = re.sub(r'(?:\binr\b|\brs\.?|₹)\s*(?=\d)', 'INR ', text)
        # the same figure: 'Rs. 2,98,000/-' is printed 'Rs. 2,98,000', '5,00,00,000.00'
        # is printed '5,00,00,000' (fmt_money drops a zero fraction); 2.50 stays 2.50
        text = re.sub(r'(?<=\d)\s*/-', '', text)
        text = re.sub(r'(?<=\d)\.0+(?![\d.])', '', text)
        # one date, three printed styles: 4/10/2026, 04.10.2026, 04-10-2026
        text = re.sub(r'(?<![\d.])(\d{1,2})[./-](\d{1,2})[./-](\d{4})(?![\d])',
                      lambda m: '%02d-%02d-%s' % (int(m.group(1)), int(m.group(2)), m.group(3)), text)
        # one separator, any dash style: 'Sec I - AOG perils' printed 'Sec I — AOG perils'
        text = re.sub(r'\s*[‐-―−-]\s*', '-', text)
        # punctuation and quotes are presentation ('and, therefore, the footage' is
        # printed 'and therefore the footage'; a quoted address): never a letter or
        # digit, and never the point of a decimal figure
        text = re.sub(r'(?<!\d)\.|\.(?!\d)|[,;:!?"“”‘’\'()\[\]{}]', ' ', text)
        return re.sub(r'\s+', ' ', text).strip()
    if isinstance(value, list):
        return all(_retained(v, rendered) for v in value)
    if isinstance(value, dict):
        return all(_retained(v, rendered) for k, v in value.items()
                   if k not in ('source', 'source_file', 'source_pages', 'page', 'relevance') and not _blank(v))
    target = norm(value)
    return bool(target) and any(re.search(r'(?<!\w)'+re.escape(target)+r'(?!\w)', norm(v)) for v in rendered)


def audit_facts(repo: Dict[str, Any], fields: Dict[str, Any], prov: Dict[str, Any],
                department: str, printed: Iterable[str],
                page_kinds: Dict[str, Dict[str, str]] = None) -> Dict[str, Any]:
    """The audit of one prefetch. `printed` = the field keys this department's
    report prints (its schema keys)."""
    fire = str(department or "").strip().lower() == "fire"
    dept_name = str(department or "").strip().title() or "this"
    fmap = _field_map(fire)
    printed = set(printed or ()) | {"affected_items_specification", "item_quantity",
                                    "si_ai_rows" if not fire else "fire_si_rows"}
    bundle = str(repo.get("_cache_bundle") or "")
    in_bundle = set(re.findall(r"===== DOCUMENT: (.+?) \(TYPE:", bundle))
    notes = [n.strip() for k in ("_fact_conflicts", "_amount_discrepancies")
             for n in str(fields.get(k) or "").split(";") if n.strip()]
    # Tagged reconciliation notes that are not amounts (FIRE_LOSS_LOCATION)
    # live in _coverage_notes; only TAGGED ones, so an untagged coverage line
    # can never pass for a loss-amount discrepancy.
    notes += [n.strip() for n in str(fields.get("_coverage_notes") or "").split(";")
              if re.match(r"^[A-Z_]+:", n.strip())]
    kinds = page_kinds or repo.get("_page_kinds") or {}

    def in_conflict(fn: str, topics) -> bool:
        """One reported note names this document under this fact's topic
        ("" = an untagged loss-amount discrepancy line)."""
        return any(fn in n and (t in n if t else not re.match(r"^[A-Z_]+:", n))
                   for n in notes for t in topics or ())

    docs_out, mapped, unresolved, not_app, unacc, awaiting = [], {}, [], [], [], []
    unsupported = []          # facts this report FORMAT has no field for (not missing evidence)
    from backend.rag.source_roles import property_evidence
    for fn, d in sorted((repo.get("documents") or {}).items()):
        facts = {k: v for k, v in (d.get("fields") or {}).items()
                 if k not in _ADMIN_KEYS and not _blank(v)}
        # rows a document records that are NOT affected property (an inventory, a
        # tally, a shortage, intact stock) never belong in the affected items: they
        # are withheld and named to the surveyor (PROPERTY_NOT_AFFECTED), not lost
        _rows = facts.get("item_quantities")
        _not_affected = (isinstance(_rows, list) and bool(_rows) and not any(
            isinstance(r, dict) and property_evidence(r, d)["relationship"] == "DAMAGED_PROPERTY"
            for r in _rows) and any(n.strip().startswith("PROPERTY_NOT_AFFECTED") and fn in n
                                    for n in str(fields.get("_coverage_notes") or "").split(";")))
        # pages read: this run's page reads, else the extraction windows' range
        pages = len(kinds.get(fn) or {}) or max(
            [int(x) for v in (d.get("field_pages") or {}).values()
             for x in re.findall(r"\d+", str(v))] or [0])
        docs_out.append({"file": fn, "type": d.get("doc_type"), "pages": pages,
                         "facts": len(facts)})
        for k, v in facts.items():
            fact = {"doc": fn, "key": k, "value": _preview(v)}
            fkeys = [f for f in fmap.get(k, []) if f in printed]
            if in_conflict(fn, _CONFLICT_TOPIC.get(k)):
                unresolved.append(fact)
            elif _not_affected and k in ("item_quantities", "line_items"):
                not_app.append(dict(fact, why="not affected property (inventory / tally / shortage) - "
                                              "withheld and named to the surveyor"))
            elif k == "insured_items":
                # policy items the claim did not name are policy content that
                # does not apply to this loss
                (mapped.setdefault(k, []).append(fn)
                 if not _blank(fields.get("fire_covered_items")) else
                 not_app.append(dict(fact, why="no listed item is named by the claim")))
            elif k in _NARRATIVE_EVIDENCE:
                # Being sent in a prompt is not evidence of surviving output.
                # Exact retention is deliberately conservative; a paraphrase
                # requires an explicit later semantic review, never a free PASS.
                destinations = narrative_destinations(k, department)
                _dest = [fields.get(f, '') for f in destinations if f in printed]
                if _retained(v, _dest, k):
                    mapped.setdefault(k, []).append(fn)
                elif fn in in_bundle and _dest and not any(str(x or "").strip() for x in _dest):
                    # this report's narrative that owns it is not written yet (a
                    # report-type narrative is generated on demand): it AWAITS its
                    # owner stage -- the lifecycle ledger decides it there, never
                    # here. No printed destination at all is still unaccounted.
                    awaiting.append(dict(fact, why="awaits the report narrative that owns it"))
                else:
                    unacc.append(dict(fact, why="narrative retention requires confirmation" if fn in in_bundle
                                      else "its document is not in the narrative bundle"))
            elif not fkeys:
                not_app.append(dict(fact, why="no %s report field" % dept_name))
                unsupported.append(fact)
            elif _retained(v, [fields.get(f, '') for f in fkeys], k):
                mapped.setdefault(k, []).append(fn)
            else:
                _src = sorted({str((prov.get(f) or {}).get("source") or "") for f in fkeys} & {
                    "website_api", "api", "manual"})
                unacc.append(dict(fact, why=(
                    "report field %s holds the %s value, which states it differently"
                    % ("/".join(fkeys), "/".join(_src)) if _src else
                    "report field %s does not retain the source value" % "/".join(fkeys))))

    # Policy rows: selected for the report vs held back (with the reason).
    if fire:
        sel = len(_json_rows(fields.get("fire_si_rows"))) + len(_json_rows(fields.get("fire_excess_rows")))
        held = _json_rows(fields.get("_fire_candidates"))
    else:
        sel = len(_json_rows(fields.get("si_ai_rows"))) + sum(
            1 for k in ("policy_clauses", "policy_warranties", "policy_conditions",
                        "policy_exclusions", "policy_addon_covers", "policy_excess")
            for ln in str(fields.get(k) or "").split("\n")
            if ln.strip()[:1] in ("•", "➤"))
        held = _json_rows(fields.get("_clause_candidates"))
    material = (sum(len(v) for v in mapped.values()) + len(unresolved) + len(not_app) + len(unacc)
                + len(awaiting))
    from backend.rag.report_contract import field_statuses
    supported = {f for doc in (repo.get('documents') or {}).values()
                 for key, value in (doc.get('fields') or {}).items() if not _blank(value)
                 for f in fmap.get(key, [])}
    return {
        "field_contract": field_statuses(fields, supported, 'POST_EXTRACTION'),
        "department": dept_name,
        "documents_processed": len(docs_out),
        "pages_processed": sum(x["pages"] for x in docs_out),
        "documents": docs_out,
        "material_facts": material,
        "counts": {"mapped": sum(len(v) for v in mapped.values()),
                   "unresolved": len(unresolved), "not_applicable": len(not_app),
                   "unaccounted": len(unacc), "awaiting_owner_stage": len(awaiting)},
        "mapped": mapped,
        "unresolved": unresolved[:50],
        "not_applicable": not_app[:50],
        "unaccounted": unacc[:50],
        "awaiting_owner_stage": awaiting[:50],
        "format_unsupported": unsupported,
        "policy_rows": {"selected": sel, "excluded": len(held),
                        "excluded_detail": [
                            {"name": _preview(r.get("name") or r.get("text") or ""),
                             "list": r.get("list"), "reason": _preview(r.get("reason") or "")}
                            for r in held[:30] if isinstance(r, dict)]},
    }


def format_limitation_notes(audit: Dict[str, Any]) -> List[str]:
    """REPORT_FORMAT_LIMITATION, one note per document: what it records that THIS
    report format has no field for (a custody / shipment reference on a Fire ILA
    template, say). A format limitation, NOT missing evidence: nothing is invented
    to hold it; the surveyor decides whether it belongs in a custom field."""
    by: Dict[str, List[str]] = {}
    for f in audit.get("format_unsupported") or []:
        by.setdefault(f["doc"], [])
        if f["key"] not in by[f["doc"]]:
            by[f["doc"]].append(f["key"])
    dept = audit.get("department") or "this"
    # ';' separates notes in the reconciliation panel -- never inside one
    return ["REPORT_FORMAT_LIMITATION: %s records %s - the %s report format has no field "
            "for %s (a format limitation, not missing evidence) - add a custom field if material"
            % (doc, ", ".join(k.replace("_", " ") for k in keys), dept,
               "it" if len(keys) == 1 else "them")
            for doc, keys in sorted(by.items())]


def unaccounted_notes(audit: Dict[str, Any]) -> List[str]:
    """Surveyor notes for the facts that reached no report field."""
    # ';' separates notes in the reconciliation panel -- never inside one
    return ["MATERIAL_FACT_UNACCOUNTED: %s states %s = '%s' but %s"
            % (f["doc"], f["key"], f["value"].replace(";", ","), f["why"])
            for f in audit.get("unaccounted") or []]


# ═════════════════════════════════════════════════════════════════════════════
# The canonical fact ledger and the lifecycle gates
# ═════════════════════════════════════════════════════════════════════════════
# One record per recorded fact (a list fact: one per row), each with ONE owner,
# the lifecycle stage that owner completes at, and its report destination(s).
# A fact is accounted only by a DISPOSITION the report actually shows:
#   STRUCTURED_FIELD    its value sits in its own labelled field
#   OWNER_NARRATIVE     its value sits in the narrative section that owns it
#   CONFLICT_SURFACED   a reconciliation note naming the value and its source is
#                       in the Builder's panel (_fact_conflicts / amounts)
#   SAFETY_WITHHELD     deliberately not printed -- unverified testimony, a row
#                       that is not affected property, a policy row not judged
#                       to apply -- and named to the surveyor where they decide
#                       (the statement record, PROPERTY_NOT_AFFECTED, the policy
#                       candidate lists); a withheld value printed in an
#                       artifact is a failure, never a credit
#   REQUIRES_CONFIRMATION  an explicit disposition record whose reason and value
#                       are visible in its named destination
# Being sent in a prompt, a similar value in another field, raw JSON and a cover
# line are never retention. Facts whose owner stage has not run yet AWAIT it.
#   PRESENTATION_EXCLUDED  a value the approved Fire ILA presentation deliberately does
#                       not print (the documentary estimates and the formal claim beside
#                       LOSS CLAIMED, the recorded excess provisions, the documents
#                       recorded as collected / requested): retained internally in its own canonical
#                       field (Report Builder, audit, policy reasoning) -- never
#                       credited as printed, never treated as lost evidence; a value
#                       its field no longer holds stays UNACCOUNTED
DISPOSITIONS = ('STRUCTURED_FIELD', 'OWNER_NARRATIVE', 'CONFLICT_SURFACED',
                'REQUIRES_CONFIRMATION', 'SAFETY_WITHHELD', 'NOT_APPLICABLE_TO_REPORT',
                'PRESENTATION_EXCLUDED')
# Fire ILA: canonical fields retained internally and not printed as rows of their own
_FIRE_PRESENTATION_EXCLUDED = ('initial_estimate', 'repair_estimate', 'policy_excess_inventory',
                               'claim_bill_amount', 'documents_collected', 'documents_requested')
# The Builder's reconciliation panel (frontend/views/report/_reconciliation):
# surveyor-only, never printed in the client's report.
_CONFLICT_SURFACES = ('_fact_conflicts', '_amount_discrepancies')
_CONFLICT_TAGS = ('FACT_CONFLICT', 'SPEC_CONFLICT', 'OCR_VARIANT', 'ITEM_LIST_NOT_RECONCILED',
                  'FIRE_LOSS_LOCATION', 'FIRE_STOCK', 'CLAIM_NO_CONFLICT', 'POLICY_TYPE_CONFLICT',
                  'INSURED_IDENTITY_CONFLICT', 'INSURER_ADDRESS_CONFLICT', 'IDENTIFIER_CONFLICT',
                  'IDENTIFIER_VARIANT_SUPERSEDED', 'AMOUNT_UNVERIFIED')
_WITHHELD_TAGS = ('PROPERTY_NOT_AFFECTED',)
# Amount roles: each to its own field, never another role's.
_AMOUNT_DESTINATIONS = {'estimated_loss': ['initial_estimate'], 'claim_bill_amount': ['claim_bill_amount'],
                        'reported_loss_amount': ['md_intimated_loss']}
# The Marine cargo report's shipment particulars (report_schema.SECTION_SHIPMENT).
_MARINE_DESTINATIONS = {'consignor': ['consignor'], 'supplier': ['consignor'], 'consignee': ['consignee'],
                        'buyer': ['consignee'], 'transporter': ['transporter'], 'lr_no': ['lr_no'],
                        'lr_date': ['lr_date'], 'invoice_no': ['invoice_no'], 'invoice_date': ['invoice_date'],
                        'invoice_amount': ['consignment_value'], 'vehicle_no': ['vehicle_no'],
                        'cargo_description': ['cargo_description'], 'transit_from': ['transit_from'],
                        'transit_to': ['transit_to'], 'packages': ['packages'],
                        'salvage': ['salvage_details']}
_MARINE_MATERIAL = {'consignor', 'consignee', 'lr_no', 'lr_date', 'transporter', 'invoice_no',
                    'invoice_date', 'supplier', 'buyer'}


def narrative_destinations(key, department):
    """Explicit semantic owners, never a search across unrelated report fields."""
    fire = str(department).lower() == 'fire'
    if key == 'statement_by':
        # the statement's own record of its author: the Fire statement section
        # names them ('the statement of the security guard ...')
        return ['fire_statement_by', 'fire_eyewitness'] if fire else ['ila_occurrence', 'our_observations']
    if key.startswith('statement_'):
        return ['fire_eyewitness'] if fire else ['ila_occurrence', 'our_observations', 'incident_in_brief',
                                                  'observation_and_findings']
    if key in ('cause_of_loss_short',):
        return ['fire_circumstances', 'fire_pp_cause'] if fire else ['cause_of_loss', 'incident_in_brief',
                                                                     'ila_occurrence']
    if key in ('reported_loss', 'loss_site', 'incident_count'):
        return ['fire_circumstances'] if fire else ['incident_in_brief', 'occurrence_of_loss', 'ila_occurrence']
    if key in ('police_ref_no', 'police_date', 'police_station') and fire:
        # a police record's own particulars print in NEWSPAPER CUTTING / POLICE REPORT
        return ['fire_newspaper_police_report', 'fire_observations', 'fire_observations_final']
    if key in ('invoice_amount', 'reported_loss_amount', 'line_items'):
        return ['fire_insured_claim', 'insured_claim'] if fire else ['insured_claim', 'insureds_claim']
    return ['fire_observations', 'fire_observations_final'] if fire else [
        'our_observations', 'occurrence_of_loss', 'ila_occurrence', 'observation_and_findings']


# A recorded key/value entry that is the record's own furniture (who printed it,
# when, which screen button): not a fact of the loss.
_KV_ADMIN_RE = re.compile(r"\bprint(?:ed)?\s*(?:date|by|time|on)\b|\buser\s*(?:name|id)\b|"
                          r"\bgenerated\s*(?:on|by)\b|\bpage\s*(?:no|number)?\b|\bdisplay\b|"
                          r"\bcancel\b|\bkpi\b", re.I)
_KV_EVENT_RE = re.compile(r"date|time|arriv|destuff|deliver|dispatch|depart|activity|seal\s*cut|"
                          r"\beta\b|\betd\b", re.I)
_KV_IDENTITY_RE = re.compile(r"\bno\b|number|container|vessel|voyage|\bvsl\b|\bigm\b|\bbl\b|"
                             r"b/l|\bjob\b|\bjo\b|\bvg\b|\bref|\bseal\b|\bline\b|agent|\bcha\b", re.I)


_RECORD_ENTRY_TYPES = ('event_record', 'identifier', 'shipment_detail')

# What the Fire ILA prints besides its own fire_* keys (report.compose_fire_ila):
# a destination outside this set is no place in a Fire report.
_FIRE_COMMON_PRINTED = {
    'date_of_loss', 'date_of_intimation', 'date_of_survey', 'location_of_loss', 'insured',
    'insurer', 'policy_no', 'type_of_policy', 'policy_period', 'md_intimated_loss',
    'initial_estimate', 'repair_estimate', 'claim_bill_amount', 'affected_items_rows',
    'affected_items_specification', 'about_the_insured', 'policy_excess_inventory',
    'policy_reference_values', 'applicable_excess', 'insured_claim', 'cause_of_loss_brief',
    'documents_collected', 'documents_requested'}


def _printable(destinations, department):
    if str(department or '').strip().lower() != 'fire':
        return list(destinations)
    return [d for d in destinations if d.startswith('fire_') or d in _FIRE_COMMON_PRINTED]


def _kv_label(label) -> str:
    return re.sub(r'[_\W]+', ' ', str(label or '')).strip()        # 'Container_Job_No'


def _kv_type(label, value) -> str:
    """'event_record' (a dated event), 'identifier' or 'shipment_detail'."""
    from backend.rag.repo_fill import period_dates
    lab = _kv_label(label)
    if _KV_EVENT_RE.search(lab) and period_dates(str(value)):
        return 'event_record'
    return 'identifier' if _KV_IDENTITY_RE.search(lab) else 'shipment_detail'


# A document whose line items ARE claim lines (a claim bill, an estimate, an
# invoice). A tally sheet / movement record / survey record lists cargo or stock.
_CLAIM_LINE_ROLES = {'FORMAL_CLAIM', 'REPAIR_ESTIMATE', 'FINANCIAL_DOCUMENT'}
_CLAIM_LINE_TYPES = {'INVOICE', 'CLAIM_FORM', 'CLAIM_BILL', 'ESTIMATE', 'QUOTATION', 'BILL'}


def _claim_lines(doc) -> bool:
    roles = set(doc.get('source_roles') or [])
    return (not roles or bool(roles & _CLAIM_LINE_ROLES)
            or str(doc.get('doc_type') or '').upper() in _CLAIM_LINE_TYPES)


def _excess_fact(row):
    """What a recorded excess provision must show to be retained: its section,
    its own label and every figure it prints (as printed)."""
    from backend.rag.repo_fill import excess_section
    t = re.sub(r'(?<=\d),(?=\d)', '', str(row.get('condition') or ''))
    figures = sorted({re.sub(r'\s+', '', m) for m in re.findall(r'\d+(?:\.\d+)?\s*%?', t)})
    out = {'section': excess_section(row) or None, 'label': row.get('label') or None,
           'figures': figures or [str(row.get('condition') or '')]}
    return {k: v for k, v in out.items() if v}


def canonical_ledger(repo, department):
    """Lossless source-fact inventory. Status is never inferred from prompt use.

    Unknown material keys remain unaccounted. Policy lists, excess provisions and
    item lists use one record per row, so one retained row never credits its
    siblings. Department-aware: Fire / Engineering / Marine print different
    fields, so the same fact has a different destination in each."""
    import hashlib
    from backend.rag.report_contract import OWNERS, OWNER_STAGE
    from backend.rag.source_roles import property_evidence
    dept = str(department or '').strip().lower()
    marine = dept == 'marine'
    fmap = _field_map(dept == 'fire')
    fmap.update(_AMOUNT_DESTINATIONS)
    if marine:
        fmap.update(_MARINE_DESTINATIONS)
    admin = _ADMIN_KEYS - (_MARINE_MATERIAL if marine else set()) - {'policy_structure'}
    contracts = None
    ledger = []

    def add(source, page, key, value, path, destinations, owner=None):
        owner = owner or (OWNERS.get(destinations[0], 'extraction') if destinations else 'extraction')
        # only a place THIS department's report prints is a destination
        destinations = _printable(destinations, department)
        if dept == 'fire' and destinations and destinations[0] in ('initial_estimate', 'md_intimated_loss'):
            # the Fire ILA states the estimate in its Insured's Claim sentence
            destinations = destinations + ['fire_insured_claim']
        stable = json.dumps([source, page, key, path, value], ensure_ascii=False, sort_keys=True, default=str)
        fact = dict(fact_id=hashlib.sha256(stable.encode()).hexdigest()[:24],
            semantic_type=key, value=value, source=source, page=page,
            epistemic_status='recorded', owner=owner, lifecycle_stage=OWNER_STAGE[owner],
            report_destination=destinations, status='UNACCOUNTED')
        excluded = [d for d in destinations if dept == 'fire' and d in _FIRE_PRESENTATION_EXCLUDED]
        if excluded:
            fact['presentation_excluded'] = excluded
        ledger.append(fact)
    for source, doc in sorted((repo.get('documents') or {}).items()):
        # the documentary excess inventory of a contract document (doc_repo,
        # deterministic): every located provision prints in the inventory row
        if isinstance(doc.get('excess_candidates'), list) and doc['excess_candidates']:
            if contracts is None:
                from backend.rag.repo_fill import _schedule_docs
                contracts = set(_schedule_docs(repo))
            if source in contracts:
                for i, row in enumerate(doc['excess_candidates']):
                    if isinstance(row, dict) and row.get('condition'):
                        add(source, row.get('page'), 'policy_excess_candidate', _excess_fact(row),
                            str(row.get('candidate_id') or i), ['policy_excess_inventory'], 'policy')
        for key, value in (doc.get('fields') or {}).items():
            if _blank(value) or key.startswith('_') or key in admin:
                continue
            page = (doc.get('field_pages') or {}).get(key)
            if key == 'policy_structure':
                for group, rows in value.items():
                    if group.startswith('_') or _blank(rows) or group == 'policy_excess_candidates':
                        continue
                    destinations = {
                        'excess': ['policy_excess_inventory', 'policy_excess', 'fire_excess_rows'],
                        'sum_insured_rows': ['fire_si_rows', 'si_ai_rows', 'sum_insured_table',
                                             'policy_reference_values', 'fire_total_sum_insured'],
                        'co_insurance': ['co_insurance_rows'], 'covers': ['policy_addon_covers'],
                        'facts': []}.get(group, ['policy_' + group])
                    if not destinations:
                        continue            # the core facts are mapped through their own keys
                    for i, row in enumerate(rows if isinstance(rows, list) else [rows]):
                        material = {k: v for k, v in row.items() if k not in (
                            'level', 'value_kind', 'source_file', 'source_pages', 'selected',
                            'applies_to_loss', 'relevance', 'sl_no', 'candidate_id', 'source_label',
                            'code', 'reason', 'section_evidence', 'role', 'office')} if isinstance(row, dict) else row
                        add(source, row.get('source_pages', page) if isinstance(row, dict) else page,
                            group, material, str(i), destinations, 'policy')
                continue
            destinations = fmap.get(key, [])
            owner = None
            if key == 'item_quantities' and isinstance(value, list):
                for i, row in enumerate(value):
                    if not isinstance(row, dict):
                        add(source, page, key, {'item': str(row)}, str(i), ['affected_items_rows'], 'affected_items')
                        continue
                    relationship = property_evidence(row, doc)['relationship']
                    name = row.get('item') or row.get('name') or row.get('description')
                    if relationship in ('DAMAGED_PROPERTY', 'GROUP_PARENT'):
                        # a group parent prints as the heading of its damaged parts
                        detail = {k: row.get(k) for k in ('item', 'name', 'quantity', 'condition', 'damage')
                                  if not _blank(row.get(k))}
                        add(source, page, key, detail, str(i),
                            ['affected_items_rows', 'affected_items_specification', 'fire_affected_items'],
                            'affected_items')
                    elif marine and relationship == 'SHORTAGE':
                        add(source, page, 'shortage', {'item': name, 'quantity': row.get('quantity')},
                            str(i), ['shortage_details'], 'affected_items')
                    elif marine and relationship in ('CARGO_CONTENT', 'TALLY', 'UNAFFECTED_PROPERTY'):
                        add(source, page, 'cargo_condition', {'item': name, 'quantity': row.get('quantity')},
                            str(i), ['cargo_condition'], 'affected_items')
                    else:
                        # never affected property: withheld, named to the surveyor
                        add(source, page, 'property_not_affected', {'item': name}, str(i), [],
                            'affected_items')
                continue
            if key == 'key_values' and isinstance(value, dict):
                # one fact per recorded entry, typed: a whole record is never credited
                # by one narrative span, and an event / identifier keeps its own state
                for label, entry in value.items():
                    if _blank(entry) or _KV_ADMIN_RE.search(_kv_label(label)):
                        continue
                    add(source, page, _kv_type(label, entry), entry, 'kv:%s' % label,
                        narrative_destinations(key, department), 'narrative')
                continue
            if key == 'line_items' and isinstance(value, list) and not _claim_lines(doc):
                # a tally / movement record's lines are cargo or stock rows, never the
                # insured's claim: they keep the item-row relationships
                for i, row in enumerate(value):
                    name = (row.get('description') or row.get('item') or row.get('name')
                            if isinstance(row, dict) else str(row))
                    qty = row.get('quantity') if isinstance(row, dict) else None
                    if marine:
                        add(source, page, 'cargo_condition', {'item': name, 'quantity': qty},
                            'li:%d' % i, ['cargo_condition'], 'affected_items')
                    else:
                        add(source, page, 'property_not_affected', {'item': name}, 'li:%d' % i, [],
                            'affected_items')
                continue
            if key in _NARRATIVE_EVIDENCE and key not in _AMOUNT_DESTINATIONS and not (
                    marine and key in _MARINE_DESTINATIONS):
                destinations = narrative_destinations(key, department)
                owner = 'statement' if key.startswith('statement_') else 'narrative'
            if isinstance(value, list):
                for i, row in enumerate(value):
                    add(source, page, key, row, str(i), destinations, owner)
            else:
                add(source, page, key, value, '', destinations, owner)
    return ledger


def _notes(fields, keys, tags):
    out = []
    for k in keys:
        out += [n.strip() for n in str(fields.get(k) or '').split(';') if n.strip()]
    if tags:
        out += [n.strip() for n in str(fields.get('_coverage_notes') or '').split(';')
                if n.strip().startswith(tags)]
    return out


def _withheld_candidates(fields):
    """The policy rows the Builder lists as available but not printed, each with
    the reason it was held back (the surveyor's one-click candidate lists)."""
    out = []
    for key in ('_policy_selection', '_clause_candidates', '_fire_candidates'):
        for e in _json_rows(fields.get(key)):
            if not isinstance(e, dict):
                continue
            # decisions are stored lower-case ('applicable'): an APPLICABLE row is not
            # held back, and one that failed to print must stay a failure
            if key == '_policy_selection' and str(e.get('decision') or '').strip().lower() == 'applicable':
                continue
            text = ' '.join(str(e.get(k) or '') for k in ('section', 'name', 'text', 'wording', 'amount', 'limit'))
            if text.strip() and str(e.get('reason') or e.get('decision') or '').strip():
                out.append(text)
    return out


def _status(fact, fields, actual, decisions, stage, artifact_text):
    from backend.rag.report_contract import STAGES
    if STAGES.index(stage) < STAGES.index(fact['lifecycle_stage']):
        return 'AWAITING_OWNER_STAGE', None
    value, destinations = fact['value'], fact['report_destination']
    # The statement contract (statement_fidelity): a genuine statement is PRINTED --
    # as a labelled draft until its text is verified -- so its facts are accounted
    # where the report prints them; nothing of a statement is withheld.
    printed = any(_retained(value, [actual.get(k, '')], fact.get('semantic_type') or '')
                  for k in destinations)
    if printed:
        return 'RETAINED', 'OWNER_NARRATIVE' if fact['owner'] in ('narrative', 'statement') else 'STRUCTURED_FIELD'
    source = str(fact.get('source') or '')
    flat = value if not isinstance(value, dict) else ' '.join(str(v) for v in value.values() if not _blank(v))
    # a reconciliation note naming this value and its own source (surveyor panel)
    for note in _notes(fields, _CONFLICT_SURFACES, _CONFLICT_TAGS):
        if (not source or source in note) and _retained(value, [note]):
            return 'CONFLICT_SURFACED', 'CONFLICT_SURFACED'
    withheld = False
    if fact['semantic_type'] == 'property_not_affected':
        withheld = any(source in n and _retained(flat, [n])
                       for n in _notes(fields, (), _WITHHELD_TAGS))
    elif fact['owner'] == 'policy':
        withheld = any(_retained(value, [c]) for c in _withheld_candidates(fields))
    if withheld:
        return 'SAFETY_WITHHELD', 'SAFETY_WITHHELD'
    # deliberately not printed by the approved presentation, still held internally by
    # its own canonical field (never by a similar value elsewhere) -- unless a PRINTED
    # destination of this report holds the same value: printing it there is then the
    # obligation, and an artefact without it is an omission, never an exclusion
    _excl, _st = fact.get('presentation_excluded') or (), fact.get('semantic_type') or ''
    if _excl and not any(_retained(value, [fields.get(k, '')], _st) for k in destinations if k not in _excl) \
            and any(_retained(value, [fields.get(k, '')], _st) for k in _excl):
        return 'PRESENTATION_EXCLUDED', 'PRESENTATION_EXCLUDED'
    decision = decisions.get(fact['fact_id'], {})
    target = decision.get('report_destination')
    if decision.get('status') in ('CONFLICT', 'REQUIRES_CONFIRMATION', 'SAFETY_WITHHELD') and target \
            and decision.get('reason'):
        visible = fields.get(target, '') if str(target).startswith('_') else actual.get(target, '')
        if _retained(value, [visible]) and _retained(decision['reason'], [visible]):
            st = {'CONFLICT': 'CONFLICT_SURFACED'}.get(decision['status'], decision['status'])
            return st, st
    # A policy fact is never excluded by inference: a lexical mismatch with the affected
    # property, or one monetary row of its section found not to apply, does not decide
    # whether a contractual term or schedule item is material. Without a printed value,
    # a surfaced conflict, a withheld candidate or an explicit visible disposition it
    # stays UNACCOUNTED -- named to the surveyor, never a silent pass.
    return 'UNACCOUNTED', None


# WHY a fact is still unaccounted -- a classification for the surveyor and the
# audit, never a credit: every one of these stays UNACCOUNTED.
#   REPORT_OMISSION              this report has a place for it and does not print it
#   POLICY_RELEVANCE_UNRESOLVED  policy content no decision tied to (or ruled out
#                                for) this loss: a materiality question, not an omission
#   PROFILE_UNSUPPORTED          this report format has no field for it: a format
#                                limitation, not missing evidence
#   PARAPHRASE_REVIEW            its owner prints it in other words (or an OCR
#                                variant): lexical comparison cannot certify meaning
#   SOURCE_INCOMPLETE            the record is a designation / fragment, not an
#                                identified fact (never completed by invention)
REVIEW_CLASSES = ('REPORT_OMISSION', 'POLICY_RELEVANCE_UNRESOLVED', 'PROFILE_UNSUPPORTED',
                  'PARAPHRASE_REVIEW', 'SOURCE_INCOMPLETE')
_STOP = {'the', 'and', 'with', 'that', 'this', 'was', 'were', 'has', 'had', 'have', 'been', 'for',
         'from', 'its', 'their', 'into', 'are', 'which', 'said', 'due', 'subject', 'any', 'all'}
_DESIGNATION = {'dy', 'deputy', 'asst', 'assistant', 'sr', 'senior', 'jr', 'junior', 'manager',
                'operation', 'operations', 'officer', 'engineer', 'supervisor', 'guard', 'security',
                'representative', 'operator', 'head', 'incharge', 'in', 'charge', 'executive',
                'director', 'staff', 'owner', 'proprietor', 'partner', 'accountant', 'clerk',
                'technician', 'general', 'gm', 'agm', 'dgm', 'ceo', 'site', 'plant', 'store',
                'keeper', 'admin', 'administration', 'accounts', 'account', 'of', 'the', 'and'}


def _review_class(fact, fields, actual):
    """(class, reason) of an UNACCOUNTED fact."""
    value = fact.get('value')
    flat = value if not isinstance(value, dict) else ' '.join(str(v) for v in value.values()
                                                             if not _blank(v))
    words = [w for w in re.findall(r'[a-z0-9]{3,}', str(flat).lower()) if w not in _STOP]
    if fact.get('semantic_type') in _PERSON_FACTS and words and all(
            w in _DESIGNATION for w in re.findall(r'[a-z]+', str(flat).lower())):
        return 'SOURCE_INCOMPLETE', 'a designation, not an identified person'
    dests = [d for d in fact.get('report_destination') or []]
    if fact.get('owner') == 'policy':
        applicable = any(_retained(value, [' '.join(str(e.get(k) or '') for k in ('section', 'name', 'text',
                                                                                 'amount', 'limit'))])
                         for e in _json_rows(fields.get('_policy_selection'))
                         if isinstance(e, dict) and str(e.get('decision') or '').lower() == 'applicable')
        if not applicable:
            return 'POLICY_RELEVANCE_UNRESOLVED', 'no decision ties this policy content to the loss'
    if not dests:
        return 'PROFILE_UNSUPPORTED', 'this report format has no field for it'
    # a year or a day number shared with a printed line is not the fact printed
    stems = {w[:5] for w in words if not re.fullmatch(r'\d{1,4}', w)}
    need = len(stems) if len(stems) <= 2 else max(2, 0.6 * len(stems))
    for d in dests:
        for line in str(actual.get(d) or '').split('\n'):
            have = {w[:5] for w in re.findall(r'[a-z0-9]{3,}', line.lower())}
            if stems and len(stems & have) >= need:
                return 'PARAPHRASE_REVIEW', 'printed in other words, or in part, under %s' % d
    if fact.get('semantic_type') in _RECORD_ENTRY_TYPES:
        # an entry of a document's own key/value record: no report field holds it
        # in any format (the narrative may choose to state it)
        return 'PROFILE_UNSUPPORTED', 'a record entry no report field holds'
    return 'REPORT_OMISSION', 'not printed at its destination (%s)' % ', '.join(dests)


def evaluate_ledger(ledger, fields, stage, *, dispositions=(), rendered_fields=None, artifact_text=''):
    """Account facts only at their owners' destinations, using actual stage state.

    At POST_RENDER callers supply the fields re-read from the artifact itself
    (render_fact_audit); the canonical fields alone never certify a renderer.
    Surveyor surfaces (reconciliation notes, the statement record, candidate
    lists) are read from the canonical fields: they are never printed."""
    from backend.rag.report_contract import STAGES
    if stage not in STAGES:
        raise ValueError('unknown lifecycle stage')
    actual = (rendered_fields or {}) if stage == 'POST_RENDER' else fields
    decisions = {d['fact_id']: d for d in dispositions if isinstance(d, dict) and d.get('fact_id')}
    facts = []
    for original in ledger:
        fact = dict(original)
        status, disposition = _status(fact, fields, actual, decisions, stage, artifact_text)
        fact.update(status=status, disposition=disposition, evaluated_stage=stage)
        if status == 'UNACCOUNTED':
            fact['review_class'], fact['review_reason'] = _review_class(fact, fields, actual)
        facts.append(fact)
    pending = sum(f['status'] == 'AWAITING_OWNER_STAGE' for f in facts)
    failed = [f for f in facts if f['status'] in ('UNACCOUNTED', 'WITHHELD_BUT_PRINTED')]
    by, why = {}, {}
    for f in facts:
        if f['disposition']:
            by[f['disposition']] = by.get(f['disposition'], 0) + 1
        if f.get('review_class'):
            why[f['review_class']] = why.get(f['review_class'], 0) + 1
    return dict(stage=stage, material_facts=len(facts), accounted=len(facts) - pending - len(failed),
                unaccounted=len(failed), pending=pending, dispositions=by, unaccounted_by_class=why,
                withheld_but_printed=sum(f['status'] == 'WITHHELD_BUT_PRINTED' for f in facts),
                supported_fields_missing=len({d for f in failed for d in f['report_destination']}),
                facts=facts)


def gate_summary(result):
    """What a lifecycle gate keeps: counts and the facts that failed (capped) --
    never the whole ledger again for every stage."""
    return {k: v for k, v in result.items() if k != 'facts'} | {
        'failed': [{k: f.get(k) for k in ('fact_id', 'semantic_type', 'source', 'page', 'status',
                                          'report_destination', 'review_class')}
                   for f in result.get('facts') or [] if f['status'] in ('UNACCOUNTED', 'WITHHELD_BUT_PRINTED')][:50]}


def record_gate(repo, fields, department, stage):
    """Evaluate the ledger at `stage` into fields['_lifecycle_gates'] (summary per
    stage) and fields['_canonical_fact_ledger']. Telemetry: never raises, never
    blocks the report; a failure is recorded as the gate's own error."""
    try:
        ledger = canonical_ledger(repo or {}, department)
        fields['_canonical_fact_ledger'] = json.dumps(ledger, ensure_ascii=False)
        result = evaluate_ledger(ledger, fields, stage,
                                 dispositions=_json_rows(fields.get('_fact_dispositions')))
        summary = gate_summary(result)
    except Exception as e:                 # telemetry never blocks the report
        result, summary = None, {'stage': stage, 'error': '%s: %s' % (type(e).__name__, e)}
    try:
        gates = json.loads(fields.get('_lifecycle_gates') or '{}')
        gates = gates if isinstance(gates, dict) else {}
    except (TypeError, ValueError):
        gates = {}
    if (repo or {}).get('_ingest_gate'):
        gates['POST_INGEST'] = repo['_ingest_gate']
    gates[stage] = summary
    fields['_lifecycle_gates'] = json.dumps(gates, ensure_ascii=False)
    return result
