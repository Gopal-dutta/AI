"""Preliminary Fire property allocation. A category match is never a coverage verdict.

Keep schedule rows intact: parent/child values and overlapping categories must
not be added here. Definitions identify possible interests, not exclusions.
"""
import json
import re

SCHEDULE_KEY = "_fire_property_schedule"


def categories(text):
    rules = {
        "building": r"\b(?:building|roof|roofing|shed|wall|structur\w*)\b",
        "stock": r"\b(?:stocks?|raw materials?|finished goods|goods in process|stock in process|merchandise)\b",
        "contents": r"\b(?:contents?|furniture|fixtures?|fittings?|partitions?|hand tools?)\b",
        "plant/machinery": r"\b(?:plant|machiner\w*|machines?|computers?|servers?|equipment|inverters?|controllers?|panels?|modules?|wiring|cables?)\b",
    }
    return [name for name, pattern in rules.items() if re.search(pattern, str(text or ""), re.I)] or ["other assets"]


def schedule(repo):
    rows = []
    for document, doc in (repo.get("documents") or {}).items():
        if not isinstance(doc, dict):
            continue
        ps = (doc.get("fields") or {}).get("policy_structure") or {}
        if not isinstance(ps, dict):
            continue
        for row in ps.get("sum_insured_rows") or []:
            if not isinstance(row, dict):
                continue
            terms = [t.get("text", "") for t in ps.get("section_terms") or []
                     if isinstance(t, dict) and t.get("section") == row.get("section") and t.get("kind") == "cover_wording"]
            rows.append(dict(row, document=row.get("source_file") or document, property_wording="; ".join(terms)))
    return rows


def assessment(fields, item_names, fallback_rows=()):
    raw = fields.get(SCHEDULE_KEY) or []
    try:
        rows = json.loads(raw) if isinstance(raw, str) else raw
    except (ValueError, TypeError):
        rows = []
    rows = rows if isinstance(rows, list) else []
    rows = rows or list(fallback_rows)
    out = []
    for item in item_names:
        cats = categories(item)
        candidates = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            if row.get("applies_to_loss") is False:
                continue
            label = str(row.get("description") or row.get("section") or "")
            pool = categories(label + " " + str(row.get("property_wording") or ""))
            if set(cats) & (set(pool) - {"other assets"}):
                candidates.append(label)
        out.append({"item": item, "property_categories": cats,
                    "potential_schedule_entries": list(dict.fromkeys(candidates)),
                    "status": "REQUIRES_REVIEW",
                    "interest": "Confirm ownership, tenancy, trust or other insured responsibility for this item.",
                    "location": "Confirm that this item at the affected location is scheduled or extended.",
                    "contract": "Verify the responding section, applicable extensions, exclusions and conditions."})
    return out


def preliminary_text(fields, item_names, fallback_rows=(), label_formatter=None):
    mapped = assessment(fields, item_names, fallback_rows)
    if not mapped:
        return ""
    lines = []
    for row in mapped:
        possible = [label_formatter(label) if label_formatter else label
                    for label in row["potential_schedule_entries"]]
        lines.append("%s (%s): %s" % (row["item"], ", ".join(row["property_categories"]),
                     "potentially relevant scheduled cover is " + ", ".join(possible) if possible
                     else "allocation to a scheduled insured category requires confirmation"))
    return ("The preliminary property allocation is as follows: " + "; ".join(lines) + ". "
            "For each item, the insured interest, cover at the affected location and response of the "
            "applicable section remain subject to verification of the schedule and wording, including "
            "any relevant extensions, exclusions and conditions. A property definition alone does not "
            "establish an exclusion. No final coverage conclusion is drawn pending that review.")
