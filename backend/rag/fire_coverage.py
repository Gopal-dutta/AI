"""Preliminary Fire property allocation. A category match is never a coverage verdict.

Keep schedule rows intact: parent/child values and overlapping categories must
not be added here. Definitions identify possible interests, not exclusions.
"""
import json
import re

SCHEDULE_KEY = "_fire_property_schedule"


def categories(text):
    rules = {
        "building": r"\b(?:building|roof|roofing|shed|wall|ceiling|structur\w*)\b",
        "stock": r"\b(?:stocks?|raw materials?|finished goods|goods in process|stock in process|merchandise)\b",
        "contents": r"\b(?:contents?|furniture|fixtures?|fittings?|partitions?|hand tools?|bookshelves|bookcases)\b",
        "plant/machinery": r"\b(?:plant|machiner\w*|machines?|computers?|printers?|keyboards?|servers?|equipment|inverters?|controllers?|panels?|modules?|wiring|cables?)\b",
    }
    return [name for name, pattern in rules.items() if re.search(pattern, str(text or ""), re.I)] or ["other assets"]


# FIRE-1: the affected item's CLASS, internal only (the canonical fact view; never printed, never a
# coverage verdict). Read from the row's OWN item / specification / group words; categories() above
# is unchanged (it feeds the approved purview text). One class word -> that class; none or several
# -> UNRESOLVED (never forced). Stock carries its sub-class only where the row names it.
_CLASS_RULES = (
    ("building", r"\b(?:building|roof(?:ing)?|shed|walls?|ceiling(?!\s+fans?)|structur\w*|floor(?:ing)?|plinth|"
                 r"compound\s+wall|godown\s+structure)\b"),
    ("electrical", r"\b(?:wir(?:e|es|ing)|cables?|switch(?:es|gear|board)?|MCB|ELCB|RCCB|distribution\s+board|"
                   r"DB\s+box|panel\s+board|LT\s+panel|HT\s+panel|bus\s*bar|transformer|meter(?:ing)?|"
                   r"lights?|lighting|fans?|sockets?|electrical\s+fittings?)\b"),
    ("plant_machinery", r"\b(?:plant|machiner\w*|machines?|motors?|pumps?|compressors?|generators?|DG\s+set|"
                        r"boilers?|inverters?|UPS|controllers?|lifts?|cranes?|conveyors?|equipment|"
                        r"solar\s+(?:panels?|modules?)|computers?|servers?|printers?|air\s+condition\w*|AC)\b"),
    ("stock", r"\b(?:stocks?|raw\s+materials?|finished\s+goods|goods\s+in\s+process|work[\s-]in[\s-]process|"
              r"work[\s-]in[\s-]progress|WIP|stock\s+in\s+process|merchandise|inventory|bales?|bags?\s+of)\b"),
    ("contents", r"\b(?:contents?|furniture|fixtures?|fittings?|partitions?|hand\s+tools?|almirah|racks?|"
                 r"shelves|bookshelves|cupboards?|office\s+equipment|tables?|chairs?)\b"),
)
_STOCK_SUB = (("raw_material", r"\braw\s+materials?\b"),
              ("wip", r"\b(?:goods\s+in\s+process|work[\s-]in[\s-]pro(?:cess|gress)|WIP|stock\s+in\s+process|semi[\s-]finished)\b"),
              ("finished_goods", r"\bfinished\s+(?:goods|products?)\b"))


def item_class(row):
    """{class, subclass, basis, status} of ONE affected-item row from its own words (internal)."""
    row = row if isinstance(row, dict) else {"item": row}
    text = " ".join(str(row.get(k) or "") for k in ("item", "specification", "group", "category"))
    hits = [name for name, pattern in _CLASS_RULES if re.search(pattern, text, re.I)]
    if "electrical" in hits and "plant_machinery" in hits and re.search(r"\b(?:panel|cables?|wiring)\b", text, re.I) \
            and not re.search(r"\bsolar\b", text, re.I):
        hits = ["electrical"]                       # an electrical panel / cable is electrical
    if len(hits) != 1:
        return {"class": "UNRESOLVED", "subclass": None, "basis": hits or [],
                "status": "UNRESOLVED" if hits else "NO_CLASS_WORD"}
    sub = None
    if hits[0] == "stock":
        subs = [n for n, p in _STOCK_SUB if re.search(p, text, re.I)]
        sub = subs[0] if len(subs) == 1 else None
    return {"class": hits[0], "subclass": sub, "basis": [hits[0]], "status": "DERIVED_FROM_ROW_WORDS"}


def _json(value, default):
    try:
        parsed = json.loads(value) if isinstance(value, str) else value
        return parsed if isinstance(parsed, type(default)) else default
    except (ValueError, TypeError):
        return default


def book_item(fields, item):
    """Identify books from their name or source inventory, never a guessed title."""
    name = str(item or "").strip().casefold()
    if re.search(r"\b(?:reference|library|personal) books?\b|not for sale", name):
        return False
    if categories(name) not in (["other assets"], ["stock"]):
        return False
    if re.search(r"\bbooks?\b", name):
        return True
    rows = _json(fields.get("fire_item_rows_source"), [])
    sem = _json(fields.get("fire_semantic"), {})
    business = " ".join(str(fields.get(k) or "") for k in ("fire_policy_occupancy", "insured_business"))
    if isinstance(sem, dict):
        business += " " + str(sem.get("insured_business_short") or "") + " " + str(sem.get("actual_premises_use") or "")
    trade = bool(re.search(r"book\s*(?:shop|store|seller)|books?\s+(?:retail|trade)|sale of books", business, re.I))
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict) or str(row.get("item") or "").strip().casefold() != name:
            continue
        heading = str(row.get("group") or row.get("category") or "")
        if re.search(r"\bbooks?\b", heading, re.I) or (trade and "stock" in categories(heading)):
            return True
    return False


def book_stock_evidence(fields, item):
    if not book_item(fields, item):
        return False
    business = str(fields.get("fire_policy_occupancy") or "") + " " + str(fields.get("insured_business") or "")
    sem = _json(fields.get("fire_semantic"), {})
    if isinstance(sem, dict):
        business += " " + str(sem.get("insured_business_short") or "") + " " + str(sem.get("actual_premises_use") or "")
    if re.search(r"book\s*(?:shop|store|seller)|books?\s+(?:retail|trade)|sale of books", business, re.I):
        return True
    return any(isinstance(r, dict) and str(r.get("item") or "").strip().casefold() == str(item).strip().casefold()
               and "stock" in categories(str(r.get("group") or r.get("category") or ""))
               for r in _json(fields.get("fire_item_rows_source"), []))


def verified_book_count(repo):
    """A JIR's explicit population count, corroborated by accepted native text.

    OCR-only readings need the surveyor's existing manual-review flow. Never
    add invoice lines or treat the expected count of a reference case as data.
    """
    readings = []
    bundle = str(repo.get("_cache_bundle") or "")
    for name, doc in (repo.get("documents") or {}).items():
        if not isinstance(doc, dict) or str(doc.get("doc_type") or "").upper() != "JIR":
            continue
        # Native page identity and its text must both belong to this JIR.
        pattern = r"===== DOCUMENT: " + re.escape(name) + r" \(TYPE: [^\n]+\) =====\s*\n(.*?)(?=\n===== DOCUMENT:|\Z)"
        match = re.search(pattern, bundle, re.S)
        if not match:
            continue
        for page in re.finditer(r"\[p(\d+)\]\s*\n(.*?)(?=\[p\d+\]|\Z)", match.group(1), re.S):
            if (repo.get("_page_kinds", {}).get(name) or {}).get(page.group(1)) != "digital":
                continue
            # Require an explicit count of damaged/presented books, not all
            # stock or a title's edition, page count, price or invoice amount.
            for found in re.finditer(r"(?<![\d,])(\d[\d,]*)\s+(?:damaged|water[- ]affected|wet)\s+books\b", page.group(2), re.I):
                if not re.fullmatch(r"\d+|\d{1,3}(?:,\d{3})+|\d{1,2}(?:,\d{2})*,\d{3}", found.group(1)):
                    continue
                sentence_start = max(page.group(2).rfind(c, 0, found.start()) for c in (".", "\n", ";")) + 1
                sentence_end = re.search(r"[.\n;]", page.group(2)[found.end():])
                end = found.end() + sentence_end.start() if sentence_end else len(page.group(2))
                context = page.group(2)[sentence_start:end]
                if re.search(r"\b(?:not|no|approximately|about|around|estimated|unconfirmed|unverified)\b", context, re.I):
                    continue
                value = int(found.group(1).replace(",", ""))
                if value > 0:
                    readings.append({"count": value, "document": name, "page": int(page.group(1)),
                                     "quote": found.group(0), "state": "SOURCE_VERIFIED"})
    return readings[0] if len({r["count"] for r in readings}) == 1 else {}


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
        # An inventory identifies the goods; only the schedule can identify a
        # potentially responding stock section. Neither establishes coverage.
        if book_stock_evidence(fields, item) and any(
                isinstance(r, dict) and r.get("applies_to_loss") is not False
                and "stock" in categories(str(r.get("description") or r.get("section") or "")
                                          + " " + str(r.get("property_wording") or "")) for r in rows):
            cats = ["stock"]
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
    groups = {}
    for row in mapped:
        signature = (tuple(row["property_categories"]), tuple(row["potential_schedule_entries"]))
        groups.setdefault(signature, []).append(row["item"])
    for (cats, entries), names in groups.items():
        possible = [label_formatter(label) if label_formatter else label
                    for label in entries]
        names = list(dict.fromkeys(str(n).strip().rstrip('.').strip() for n in names))
        label = ", ".join(names) if len(names) <= 3 else "%s (%d affected items)" % (
            "Book stock" if all(book_item(fields, n) for n in names) and cats == ("stock",)
            else ", ".join(cats).capitalize(), len(names))
        lines.append("%s (%s): %s" % (label, ", ".join(cats),
                     "potentially relevant scheduled cover is " + ", ".join(possible) if possible
                     else "allocation to a scheduled insured category requires confirmation"))
    return ("The preliminary property allocation is as follows: " + "; ".join(lines) + ". "
            "For each item, the insured interest, cover at the affected location and response of the "
            "applicable section remain subject to verification of the schedule and wording, including "
            "any relevant extensions, exclusions and conditions. A property definition alone does not "
            "establish an exclusion. No final coverage conclusion is drawn pending that review.")
