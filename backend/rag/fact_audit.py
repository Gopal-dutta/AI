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
    "risk_location": ["fire_risk_location"],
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
    "estimated_loss": ("",), "reported_loss_amount": ("",), "invoice_amount": ("",),
    "location_of_loss": ("FIRE_LOSS_LOCATION",),
    "stock_total_value": ("FIRE_STOCK",), "stock_damaged_value": ("FIRE_STOCK",),
    "stock_safe_value": ("FIRE_STOCK",),
}


def _blank(v: Any) -> bool:
    s = str(v if v is not None else "").strip().lower()
    return s in ("", "none", "null", "n/a", "na", "[]", "{}")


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


def _retained(value, rendered):
    """Conservative textual retention; a populated field is not a match.

    Ignore currency grouping, whitespace and markup, never letters or digits.
    Semantic paraphrases stay visible for review instead of receiving a PASS.
    """
    def norm(v):
        text = re.sub(r'<[^>]+>', ' ', str(v)).casefold()
        text = re.sub(r'(?<=\d),(?=\d)', '', text)
        text = re.sub(r'\b(\d{1,2})/(\d{1,2})/(\d{4})\b', r'\1-\2-\3', text)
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

    docs_out, mapped, unresolved, not_app, unacc = [], {}, [], [], []
    for fn, d in sorted((repo.get("documents") or {}).items()):
        facts = {k: v for k, v in (d.get("fields") or {}).items()
                 if k not in _ADMIN_KEYS and not _blank(v)}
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
                value = re.sub(r"\s+", " ", str(v)).strip().casefold()
                rendered = " ".join(re.sub(r"\s+", " ", str(fields.get(f) or "")).casefold()
                                    for f in printed)
                if value and value in rendered:
                    mapped.setdefault(k, []).append(fn)
                else:
                    unacc.append(dict(fact, why="narrative retention requires confirmation" if fn in in_bundle
                                      else "its document is not in the narrative bundle"))
            elif not fkeys:
                not_app.append(dict(fact, why="no %s report field" % (
                    "Fire" if fire else "Engineering")))
            elif _retained(v, [fields.get(f, '') for f in fkeys]):
                mapped.setdefault(k, []).append(fn)
            else:
                unacc.append(dict(fact, why="report field %s does not retain the source value" % "/".join(fkeys)))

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
    material = sum(len(v) for v in mapped.values()) + len(unresolved) + len(not_app) + len(unacc)
    from backend.rag.report_contract import field_statuses
    supported = {f for doc in (repo.get('documents') or {}).values()
                 for key, value in (doc.get('fields') or {}).items() if not _blank(value)
                 for f in fmap.get(key, [])}
    return {
        "field_contract": field_statuses(fields, supported, 'POST_EXTRACTION'),
        "department": "Fire" if fire else "Engineering",
        "documents_processed": len(docs_out),
        "pages_processed": sum(x["pages"] for x in docs_out),
        "documents": docs_out,
        "material_facts": material,
        "counts": {"mapped": sum(len(v) for v in mapped.values()),
                   "unresolved": len(unresolved), "not_applicable": len(not_app),
                   "unaccounted": len(unacc)},
        "mapped": mapped,
        "unresolved": unresolved[:50],
        "not_applicable": not_app[:50],
        "unaccounted": unacc[:50],
        "policy_rows": {"selected": sel, "excluded": len(held),
                        "excluded_detail": [
                            {"name": _preview(r.get("name") or r.get("text") or ""),
                             "list": r.get("list"), "reason": _preview(r.get("reason") or "")}
                            for r in held[:30] if isinstance(r, dict)]},
    }


def unaccounted_notes(audit: Dict[str, Any]) -> List[str]:
    """Surveyor notes for the facts that reached no report field."""
    # ';' separates notes in the reconciliation panel -- never inside one
    return ["MATERIAL_FACT_UNACCOUNTED: %s states %s = '%s' but %s"
            % (f["doc"], f["key"], f["value"].replace(";", ","), f["why"])
            for f in audit.get("unaccounted") or []]
