"""backend/rag/affected_items.py — the ONE affected-items table model.

Zero AI, deterministic, idempotent. Every department prints affected items as a
FULL-WIDTH table (Fire ILA, Engineering ILA / FSR), from one canonical row model:

    {item, specification, quantity, condition, location, category,
     source_document, source_page, confidence}

Values are never invented: a missing cell prints "—"; no "1 No.", "Nil" or "N/A"
is ever supplied. Provenance (source_document / page / confidence) is internal.

Columns are chosen ONCE per report from the data (rows never change schema):
  S. No. and Affected Item always; Specification / Particulars when any row has
  one; Quantity / Extent when any row has one; a fifth column Observed Condition /
  Damage when any row carries a sourced condition -- else Location, only when the
  table is location-driven. Never more than five. A location that is not its own
  column is folded into Specification / Particulars ("Main entrance, 20 × 80 mm").

`rows_from_text` converts the canonical item text (repo_fill: "• Name (spec) —
qty unit (context)", document group headings) conservatively: what it cannot
separate stays whole in the safest cell, so no fact is lost.
"""
from __future__ import annotations

import json
import os
import re
from typing import Any, Callable, Dict, List, Optional

ROWS_KEY = "affected_items_rows"          # the Builder's table (JSON), both departments
TITLE = "AFFECTED ITEMS / SPECIFICATION"
DASH = "—"
FIELDS = ("item", "specification", "quantity", "condition", "location")
HEADERS = {"sno": "S. No.", "item": "Affected Item", "specification": "Specification / Particulars",
           "quantity": "Quantity / Extent", "condition": "Observed Condition / Damage",
           "location": "Location"}
# proportional design targets (of the usable width); other variants renormalise them
_W4 = {"sno": 8, "item": 32, "specification": 42, "quantity": 18}
_W5 = {"sno": 7, "item": 27, "specification": 32, "quantity": 14, "condition": 20, "location": 20}
ALIGN = {"sno": "center", "item": "left", "specification": "left", "quantity": "center",
         "condition": "left", "location": "left"}

# A context phrase that states what HAPPENED to the item (a sourced condition).
_CONDITION_RE = re.compile(
    r"\b(?:damag\w*|broken|broke|crack\w*|burnt|burned|charred|scorch\w*|melt\w*|bent|"
    r"deform\w*|wet|water[\s-]*(?:affected|damaged|logged)|soaked|submerg\w*|destroy\w*|"
    r"missing|stolen|lost|non[\s-]*functional|not\s+working|inoperative|defective|"
    r"fail\w*|affected|shattered|torn|dent\w*|rust\w*|corrod\w*|smoke[\s-]*affected|"
    r"possibly\s+affected|requires?\s+(?:testing|inspection)|might\s+have\s+been\s+affected)\b",
    re.I)
# A context phrase that says WHERE the item was.
_LOCATION_RE = re.compile(
    r"^(?:kept|stored|located|installed|placed|lying)?\s*(?:in|at|inside|near|on|from)\s+"
    r"(?:the\s+)?[a-z]|\b(?:entrance|godown|warehouse|store\s*room|storeroom|floor|"
    r"room|shop|counter|yard|block|bay|hall|office|premises|site)\b", re.I)
_BULLET_RE = re.compile(r"^\s*([•◦➤*\-])\s*(.*)$")
_TAG_RE = re.compile(r"</?b>", re.I)


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(s or "").lower()).strip()


def _s(v: Any) -> str:
    t = re.sub(r"\s+", " ", str(v if v is not None else "")).strip()
    return "" if t in (DASH, "-", "–") else t


def _split_body(body: str) -> Dict[str, str]:
    """One canonical item line -> cells. 'Name (spec) — qty unit (context)'."""
    ctx, head = "", body.strip()
    m = re.search(r"\(([^()]*)\)\s*$", head)
    if m and (" — " in head[:m.start()] or "(" not in head[:m.start()]):
        ctx, head = m.group(1).strip(), head[:m.start()].rstrip()
    item, qty = head, ""
    if " — " in head:
        item, qty = [x.strip() for x in head.split(" — ", 1)]
        if not re.match(r"^[\d.,]", qty):
            # not a quantity: the phrase stays whole, beside the item
            item, qty = head, ""
    spec = ""
    sm = re.match(r"^(.*?)\s*\(([^()]+)\)\s*$", item)
    if sm and sm.group(1).strip():
        item, spec = sm.group(1).strip(), sm.group(2).strip()
    cond = loc = ""
    if ctx:
        if _CONDITION_RE.search(ctx):
            cond = ctx
        elif _LOCATION_RE.search(ctx):
            loc = ctx
        else:
            spec = "; ".join(x for x in (spec, ctx) if x)      # particulars, kept whole
    return {"item": item, "specification": spec, "quantity": qty, "condition": cond,
            "location": loc}


def rows_from_text(text: str, drop_line: Optional[Callable[[str], bool]] = None,
                   source: str = "") -> List[Dict[str, Any]]:
    """Canonical rows from the affected-items text. A heading line (a document's
    group) followed by items is the CATEGORY of those items; a sub-bullet ('◦')
    adds to the previous item's particulars; a line with no item structure is one
    row holding the whole line. `drop_line` names lines that are only a label
    of the block ('Loss Items Specifications:')."""
    lines = [ln for ln in str(text or "").split("\n") if ln.strip()]
    has_bullets = any(_BULLET_RE.match(_TAG_RE.sub("", ln)) for ln in lines)
    items_text = _norm(" ".join(_TAG_RE.sub("", ln) for ln in lines
                                if _BULLET_RE.match(_TAG_RE.sub("", ln))))
    rows: List[Dict[str, Any]] = []
    cat = ""
    for i, raw_ln in enumerate(lines):
        ln = _TAG_RE.sub("", raw_ln).strip()
        if drop_line and drop_line(raw_ln):
            continue
        m = _BULLET_RE.match(ln)
        if not m:
            nxt = next((_TAG_RE.sub("", x).strip() for x in lines[i + 1:] if x.strip()), "")
            if has_bullets and _BULLET_RE.match(nxt):
                names = [_norm(x) for x in re.split(r",|\band\b|/", ln) if _norm(x)]
                if not _TAG_RE.search(raw_ln) and names and all(n in items_text for n in names):
                    continue          # a summary of the item names below: they print as rows
                cat = ln.rstrip(":").strip()
                continue
            rows.append(dict(_split_body(ln), category=cat))
            continue
        marker, body = m.group(1), m.group(2).strip()
        if marker == "◦" and rows:
            prev = rows[-1]
            prev["specification"] = "; ".join(x for x in (prev["specification"], body) if x)
            continue
        rows.append(dict(_split_body(body), category=cat))
    for r in rows:
        r.update(source_document=source, source_page=None,
                 confidence="extracted" if source else "derived")
        if spec_is_ocr_noise(r.get("specification")):
            # never a guess at what the scan meant: the cell prints '—', the read
            # stays internal and the row asks the surveyor to confirm it
            r.update(specification="", specification_unverified=r["specification"],
                     requires_confirmation=True)
    return [r for r in rows if any(r.get(k) for k in FIELDS)]


# OCR read a price written by hand ('@ 5 RS', '@ 25 RS') as letters / a stray zero:
# '@ S RS', 'Q 10 RS', 'O SRS', '025 RS'. Only inside a MONEY context (RS / Rs / ₹ /
# '@'), so a specification such as 'Type S 400 kW' or 'Phase A' is never touched.
# ponytail: a lookalike-letter heuristic for price cells; a per-glyph OCR confidence
# from the engine would replace it if the OCR layer ever exposes one.
_LOOKALIKE = r"[OQSIlBZ]"
_SPEC_NOISE_RE = re.compile(
    rf"@\s*{_LOOKALIKE}\b"                                      # '@ S' (a digit read as a letter)
    rf"|(?:^|[\s(])[OQ]\s+(?:\d+\s*)?{_LOOKALIKE}?R[Ss]\b"      # 'O 2 RS', 'Q SRS' ('@' read as O / Q)
    rf"|\b{_LOOKALIKE}\s+R[Ss]\b"                               # 'S RS'
    rf"|\b0\d+\s*R[Ss]\b")                                      # '025 RS'
_MONEY_CTX_RE = re.compile(r"R[Ss]\b|₹|@|\bINR\b")      # 'SRS': a figure fused into RS


def spec_is_ocr_noise(spec: Any) -> bool:
    """True when a specification carries an obvious OCR misread of a price."""
    s = _s(spec)
    return bool(s and _MONEY_CTX_RE.search(s) and _SPEC_NOISE_RE.search(s))


def rows_from_json(raw: Any) -> List[Dict[str, Any]]:
    """The Builder's rows: every cell a plain string, unknown keys kept."""
    try:
        v = json.loads(raw) if isinstance(raw, str) and raw.strip() else (raw or [])
    except ValueError:
        return []
    out = []
    for r in v if isinstance(v, list) else []:
        if isinstance(r, dict):
            r = dict(r)
            for k in FIELDS + ("category",):
                r[k] = _s(r.get(k))
            if any(r[k] for k in FIELDS):
                out.append(r)
    return out


def rows_to_text(rows: List[Dict[str, Any]]) -> str:
    """The canonical item text of rows (for sentences and the item facts): one
    '• Name (spec) — qty (condition)' line per row under its group heading."""
    out, cat = [], None
    for r in rows:
        c = group_heading(r.get("category"))
        if c and c != cat:
            out.append(f"<b>{c}</b>")
        cat = c
        head = _s(r.get("item"))
        spec = "; ".join(x for x in (_s(r.get("location")), _s(r.get("specification"))) if x)
        if spec:
            head = f"{head} ({spec})" if head else spec
        line = head
        if _s(r.get("quantity")):
            line = f"{head} — {_s(r['quantity'])}" if head else _s(r["quantity"])
        if _s(r.get("condition")):
            line = f"{line} ({_s(r['condition'])})"
        if line:
            out.append("• " + line)
    return "\n".join(out)


def columns(rows: List[Dict[str, Any]]) -> List[str]:
    """The table's columns, chosen once for the whole table."""
    has = {k: any(_s(r.get(k)) for r in rows) for k in FIELDS}
    cols = ["sno", "item"]
    fifth = ""
    if has["condition"]:
        fifth = "condition"
    elif has["location"]:
        located = [r for r in rows if _s(r.get("location"))]
        distinct = {_s(r.get("location")).lower() for r in located}
        # location-driven: most rows placed, in more than one place, little else to say
        if len(located) * 2 >= len(rows) and len(distinct) > 1 and not has["specification"]:
            fifth = "location"
    spec = has["specification"] or (has["location"] and fifth != "location")
    if spec:
        cols.append("specification")
    if has["quantity"]:
        cols.append("quantity")
    if fifth:
        cols.append(fifth)
    return cols


def widths(cols: List[str]) -> List[float]:
    """Fractions of the usable width (they add up to 1)."""
    base = _W5 if len(cols) == 5 or any(c in ("condition", "location") for c in cols) else _W4
    w = [base[c] for c in cols]
    w = [x / sum(w) for x in w]
    # 'S. No.' never wraps: at least SNO_MIN of the width, taken from Affected Item
    if cols[0] == "sno" and w[0] < SNO_MIN and "item" in cols:
        w[cols.index("item")] -= SNO_MIN - w[0]
        w[0] = SNO_MIN
    return w


SNO_MIN = 0.09


def cell(r: Dict[str, Any], col: str, cols: List[str], normalize_count_units: bool = False) -> str:
    if col == "specification":
        loc = _s(r.get("location")) if "location" not in cols else ""
        v = ", ".join(x for x in (loc, _s(r.get("specification"))) if x)
    else:
        v = _s(r.get(col))
    if col == "quantity" and normalize_count_units:
        v = display_count_units(v)
    return v or DASH


def table(rows: List[Dict[str, Any]], headers: Optional[Dict[str, str]] = None,
          normalize_count_units: bool = False) -> Dict[str, Any]:
    """{'title', 'columns', 'headers', 'widths', 'align', 'body'} -- body items are
    {'cells': [...]} or {'group': heading}. S. No. runs through the groups.
    `headers` renames a column for one profile (the Fire ILA's recorded condition)."""
    cols = columns(rows)
    body, cat, n = [], None, 0
    for r in rows:
        c = _s(r.get("category"))
        if c and c != cat:
            body.append({"group": c})
        cat = c
        n += 1
        body.append({"cells": [str(n) if k == "sno" else cell(r, k, cols, normalize_count_units) for k in cols]})
    names = dict(HEADERS, **(headers or {}))
    return {"title": TITLE, "columns": cols, "headers": [names[c] for c in cols],
            "widths": widths(cols), "align": [ALIGN[c] for c in cols], "body": body}


def align_of(col: str, value: str) -> str:
    """Quantity: a money figure right, anything else centred; the rest per ALIGN."""
    if col == "quantity" and re.match(r"^\s*Rs\.", value or ""):
        return "right"
    return ALIGN.get(col, "left")


_QTY_MENTION_RE = re.compile(r"\b\d[\d,.]*\s*(?:kg|kgs|g|gm|grams?|pcs|pieces?|nos?\.?|numbers?|"
                             r"packets?|pkts?|pouch(?:es)?|bags?|cartons?|boxes|bottles?|units?|"
                             r"sets?|metres?|meters?|mtrs?|litres?|ltrs?|sq\.?\s*(?:ft|m)|ft)\b", re.I)


def drop_inventory(points: List[str], min_items: int = 4) -> tuple:
    """(points, dropped sentences): an observation SENTENCE that is an item
    inventory (>= `min_items` quantities listed) is the table's content, not a
    finding -- it goes; a point left empty goes. Every other sentence stays."""
    kept, dropped = [], []
    for p in points:
        sents = re.split(r"(?<=[.!?])\s+(?=[A-Z0-9])", str(p or "").strip())
        keep = []
        for s in sents:
            (dropped if len(_QTY_MENTION_RE.findall(s)) >= min_items else keep).append(s)
        if keep:
            kept.append(" ".join(keep))
    return kept, dropped


def dumps(rows: List[Dict[str, Any]]) -> str:
    return json.dumps(rows, ensure_ascii=False)


# ── Fire ILA: rows carried STRUCTURED from extraction (never re-parsed from text) ──
# repo_fill._fire_source_item_rows hands every row of the printed list with its own
# identity (document#position), group, quantity + unit as recorded, the condition AS
# RECORDED and the verification status the list states. Two entries of the same
# name are two rows; a group heading is a group, never a cell; a missing quantity
# stays missing; 'not verified' is a status, never a specification.
STATUS_LABEL = {"NOT_PHYSICALLY_VERIFIED": "not physically verified",
                "PARTLY_VERIFIED": "partly verified", "PHYSICALLY_VERIFIED": "physically verified"}
RECORDED_CONDITION_HEADER = "Condition / Damage (as recorded)"
OTHER_GROUP = "Other affected items"
_UNIT_DISPLAY = {"pc": "Pcs", "pcs": "Pcs", "pcs.": "Pcs", "piece": "Pcs", "pieces": "Pcs",
                 "no": "Nos.", "no.": "Nos.", "nos": "Nos.", "nos.": "Nos.", "number": "Nos.",
                 "numbers": "Nos.", "kg": "kg", "kgs": "kg", "kg.": "kg", "set": "Sets", "sets": "Sets",
                 "unit": "Units", "units": "Units", "mtr": "m", "mtrs": "m", "meter": "m", "meters": "m",
                 "metre": "m", "metres": "m", "ltr": "L", "ltrs": "L", "litre": "L", "litres": "L"}
_VERIFY_WORDS_RE = re.compile(r"\bverified\b|\bverification\b", re.I)
# an OCR misreading inside an item NAME: a symbol where a letter or digit belongs
_NAME_NOISE_RE = re.compile(r"^[&£€¥§#@~^]|[£€¥§]|[^\x00-\x7fऀ-ॿ–—×]")


def _cap(v: str) -> str:
    """A table cell starts with a capital ('oil Leaked (All)' -> 'Oil Leaked (All)'); the
    rest of the reading is untouched."""
    return v[:1].upper() + v[1:] if v[:1].islower() else v


def display_quantity(qty: Any, unit: Any) -> str:
    """'30 Pcs' from ('30', 'PC'): the unit named one way for display; the raw
    quantity and unit stay in the row. No quantity -> '' (never '1')."""
    q, u = _s(qty), _s(unit)
    if not q:
        return ""
    if not u:
        return q
    return display_count_units("%s %s" % (q, _UNIT_DISPLAY.get(u.lower(), u)))


def display_count_units(value: str) -> str:
    """Inflect ordinary count units only, preserving numbers and technical units.

    Applied to display cells too, so legacy/API/manual rows receive the same
    presentation without rewriting their saved values or source terminology.
    """
    def replace(match):
        number, unit = match.group(1), match.group(2).lower().rstrip(".")
        singular = float(number.replace(",", "")) == 1
        forms = {"no": ("No.", "Nos."), "nos": ("No.", "Nos."),
                 "set": ("Set", "Sets"), "sets": ("Set", "Sets")}
        return number + " " + forms[unit][0 if singular else 1]
    return re.sub(r"(?<![\w.,/-])(\d+(?:,\d{2,3})*(?:\.\d+)?)\s+(nos?\.?|sets?)(?![\w./-])",
                  replace, value, flags=re.I)


def consolidate_book_rows(rows: List[Dict[str, Any]], fields: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Presentation only. Keep every source cell; never sum overlapping inventories.

    A total already recorded as a separate JIR row remains separate. No total
    (including a case-specific expected count) is manufactured from title rows.
    Manual tables do not call this function.
    """
    from backend.rag.fire_coverage import book_stock_evidence
    groups = {}
    for i, row in enumerate(rows):
        if book_stock_evidence(fields, row.get("item")) and not re.search(
                r"\b(?:total|all books|books presented)\b", str(row.get("item") or ""), re.I):
            key = (row.get("source_document"), row.get("category"), row.get("verification_status"))
            groups.setdefault(key, []).append(i)
    replacements, skipped = {}, set()
    for indices in groups.values():
        if len(indices) < 4:
            continue
        members = [dict(rows[i]) for i in indices]
        conditions = list(dict.fromkeys(str(r.get("condition") or "").strip() for r in members if r.get("condition")))
        replacements[indices[0]] = dict(members[0], item="Book stock", specification=(
            "%d title entries; individual descriptions and quantities retained in the source inventory." % len(members)),
            quantity="As detailed in source inventory", quantity_raw="", unit_raw="",
            condition="; ".join(conditions), source_rows=members,
            source_row_ids=[r.get("row_id") for r in members], row_id="books:" + str(members[0].get("row_id") or indices[0]))
        try:
            count = json.loads(fields.get("_fire_book_count") or "{}")
        except (TypeError, ValueError):
            count = {}
        count = count if isinstance(count, dict) else {}
        has_total_row = any(re.search(r"\b(?:total|all books|books presented)\b", str(r.get("item") or ""), re.I)
                            and book_stock_evidence(fields, r.get("item")) for r in rows)
        if (len(groups) == 1 and not has_total_row and count.get("state") == "SOURCE_VERIFIED"
                and isinstance(count.get("count"), int) and count["count"] > 0):
            replacements[indices[0]]["quantity"] = "%s books (JIR record)" % format(count["count"], ",")
            replacements[indices[0]]["count_evidence"] = count
        skipped.update(indices[1:])
    return [replacements.get(i, r) for i, r in enumerate(rows) if i not in skipped]


# ── FIRE-1 real-document correction: SEMANTIC ROW ROLES ─────────────────────────────────────
# A source table / form carries structure as well as property: a form's field label ('Type of
# loss', 'Nature of Loss'), a section label ('Observations & Findings', 'Inspection Findings',
# 'Damage Details', 'Equipment Details', 'Remarks'), a total, a note. Only an ITEM-like row is
# affected property, and only a PROPERTY group ('Godown stock', 'Electrical items') heads a group
# of rows. The extracted value is never changed: the role decides presentation only.
ROW_ROLES = ("HEADER", "SECTION_LABEL", "FIELD_LABEL", "ITEM", "SUBTOTAL", "TOTAL", "NOTE",
             "OBSERVATION", "UNKNOWN")
_TOTAL_LABEL_RE = re.compile(r"^\W*(?:grand\s+|net\s+|sub[\s-]?)?totals?\b", re.I)
_FIELD_LABEL_RE = re.compile(
    r"\b(?:type|nature|kind|extent|cause|date|time|place|mode|details?|description|particulars|name|"
    r"list|value|amount|quantity|condition|status|summary)\s+of\b|"
    r"\b(?:details?|particulars|description|observations?|findings?|remarks?|notes?|summary|inspection|"
    r"information|comments?|(?:s|sr|serial)\.?\s*no\b\.?(?!\s*[:.\-#]?\s*[A-Z]{0,3}\d)|annexure|schedule|questionnaire|"
    r"(?:yes|no)\s*/\s*(?:yes|no))\b|[:?]\s*$", re.I)
_HEADER_CELL_RE = re.compile(r"^\W*(?:items?|description|particulars|qty|quantity|unit|rate|amount|remarks?|"
                             r"specification|make|model|condition|s\.?\s*no\.?)\W*$", re.I)
_NOTE_RE = re.compile(r"^\W*(?:note|n\.?b\.?|remark)s?\s*[:\-]", re.I)
_OBS_RE = re.compile(r"\b(?:was|were|is|are)\s+(?:found|observed|noticed|seen)\b|\bit\s+was\s+observed\b", re.I)


def label_role(label: Any) -> str:
    """The role of a GROUP label: 'TOTAL', 'FIELD_LABEL' (a form's question / section label --
    never a property group), 'PROPERTY_GROUP', or '' for a blank. A verification status beside a
    property word stays a property group ('Godown stock -- not physically verified')."""
    t = re.sub(r"\s*[—–-]\s*(?:not\s+)?(?:physically\s+)?(?:verified|unverified|reported).*$", "",
               _s(label), flags=re.I).strip()
    if not t:
        return ""
    if _TOTAL_LABEL_RE.match(t):
        return "TOTAL"
    if _FIELD_LABEL_RE.search(t):
        return "FIELD_LABEL"
    return "PROPERTY_GROUP"


def row_role(row: Dict[str, Any]) -> str:
    """One of ROW_ROLES for a source row (presentation only; nothing is dropped from evidence)."""
    name = _s((row or {}).get("item") or (row or {}).get("name") or (row or {}).get("description"))
    if not name:
        return "UNKNOWN"
    if _TOTAL_LABEL_RE.match(name):
        return "SUBTOTAL" if re.match(r"^\W*sub", name, re.I) else "TOTAL"
    if _HEADER_CELL_RE.match(name):
        return "HEADER"
    if _NOTE_RE.match(name):
        return "NOTE"
    if label_role(name) == "FIELD_LABEL" and not _s((row or {}).get("quantity")) and len(name.split()) <= 5:
        return "SECTION_LABEL" if not re.search(r"\bof\b|[:?]\s*$", name) else "FIELD_LABEL"
    if _OBS_RE.search(name) and len(name.split()) > 6:
        return "OBSERVATION"
    return "ITEM"


def group_heading(label: Any) -> str:
    """The label as a printable property-group heading, '' when it is form structure."""
    return _s(label) if label_role(label) == "PROPERTY_GROUP" else ""


def rows_from_source(src_rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Canonical table rows from structured source rows, in source order. The group
    shown is the source's own heading; when the heading does not state the rows'
    verification status, the status is added to it ('Stock — not physically
    verified'), so claimed / unverified rows never sit under a verified heading."""
    out: List[Dict[str, Any]] = []
    for r in src_rows or []:
        if not isinstance(r, dict) or not (_s(r.get("item")) or _s(r.get("quantity"))):
            continue
        if row_role(r) in ("HEADER", "SECTION_LABEL", "FIELD_LABEL", "NOTE") and not _s(r.get("quantity")):
            continue                   # form structure, never affected property (a total keeps its own handling)
        st = str(r.get("verification_status") or "")
        grp = group_heading(r.get("group"))
        if st and not _VERIFY_WORDS_RE.search(grp):
            label = STATUS_LABEL.get(st, "").capitalize()
            grp = "%s — %s" % (grp, label[:1].lower() + label[1:]) if grp else label
        if not grp and out and out[-1]["category"]:
            grp = OTHER_GROUP          # never left under the previous row's heading / status
        row = {"item": _cap(_s(r.get("item"))), "specification": _s(r.get("specification")),
               "quantity": display_quantity(r.get("quantity"), r.get("unit")),
               "condition": _cap(_s(r.get("condition"))), "location": "", "category": grp,
               "row_id": str(r.get("row_id") or ""), "source_document": str(r.get("source_document") or ""),
               "source_page": r.get("source_page"), "verification_status": st,
               "quantity_raw": _s(r.get("quantity")), "unit_raw": _s(r.get("unit")),
               "condition_basis": str(r.get("condition_basis") or "as_recorded"),
               "reading_uncertain": [w for w in r.get("reading_uncertain") or [] if isinstance(w, str)],
               "confidence": "extracted"}
        # a row read from a list printed in another language keeps its source reading
        # (internal, never printed): the report-language check compares the two
        row.update({k: r[k] for k in TRANSLATION_KEYS if r.get(k)})
        out.append(row)
    return out


# The source reading of a row extracted from a list in another language (internal):
# the row as printed in its own script, the extraction's English cells before any
# reconciliation, and the words it could not render in English with certainty.
TRANSLATION_KEYS = ("source_text", "source_english", "translation_uncertain")


UNCLEAR = "[unclear]"
_STATUS_PREFIX_RE = re.compile(r"^(?:reported(?:;\s*not\s+physically\s+verified)?|observed|physically\s+verified|"
                               r"disputed|unaffected|extent\s+unverified)\s*:?\s*", re.I)


def condition_unrecognised(cond: Any) -> bool:
    """A recorded condition cell that states no condition at all ('Range', 'Range & next
    Shauum'): a handwritten word OCR misread. Never true for a cell naming a damage,
    an intact state or a verification status."""
    from backend.rag.source_roles import _NEGATIVE, _STATE_DAMAGE
    from backend.rag.report_text import has_non_english
    c = _s(cond).replace(UNCLEAR, "").strip()
    # FIRE-1 real-document correction: a STATUS LABEL the pipeline wrote ('Extent unverified',
    # 'Reported: ...') is no source reading -- only the source words after it can be unreadable,
    # and a label standing alone states the row's status, never an unreadable condition
    c = _STATUS_PREFIX_RE.sub("", c).strip()
    # a cell in another language is untranslated, not unreadable: the report-language
    # check names it with its source reading (fire_evidence.language_check)
    return bool(c) and not has_non_english(c) and not (
        _STATE_DAMAGE.search(c) or _NEGATIVE.search(c) or _CONDITION_RE.search(c)
        or _VERIFY_WORDS_RE.search(c) or re.search(r"\b(?:ok|good|fine|intact|safe|normal|new|used|old)\b",
                                                   c, re.I))


def mark_unclear(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Rows from a source list with every reading that cannot be relied on marked in
    place ('Range [unclear]'): a condition cell that states no condition, and a word the
    extraction itself flagged as a probable misreading (`reading_uncertain`). The reading
    is kept, never replaced by a guess; the surveyor's own table is never marked."""
    out = []
    for r in rows or []:
        r = dict(r)
        flagged = [w for w in (r.get("reading_uncertain") or []) if isinstance(w, str) and w.strip()]
        for col in ("item", "specification", "condition"):
            v = _s(r.get(col))
            if not v or UNCLEAR in v:
                continue
            if (col == "condition" and condition_unrecognised(v)) or any(
                    re.search(r"(?<!\w)" + re.escape(w.strip()) + r"(?!\w)", v, re.I) for w in flagged):
                r[col] = "%s %s" % (v, UNCLEAR)
                r.setdefault("unclear_cells", []).append(col)
        out.append(r)
    return out


def validate_rows(rows: List[Dict[str, Any]]) -> List[Dict[str, str]]:
    """Visible review issues of a table before it renders: a quantity cell holding
    a heading or a phrase, a verification status in a specification cell, an item
    name with an OCR misreading, a reading marked unclear, one item spelled two ways
    in the same list, a cell not in English, a translation the extraction marked
    uncertain. Pure; nothing is changed or dropped."""
    from difflib import SequenceMatcher
    from backend.rag.report_text import has_non_english
    issues = []
    words: Dict[str, List[int]] = {}
    for i, r in enumerate(rows or [], 1):
        for w in re.findall(r"[A-Za-z]{5,}", _s(r.get("item"))):
            words.setdefault(w.lower(), []).append(i)
    for i, r in enumerate(rows or [], 1):
        q, spec, name = _s(r.get("quantity")), _s(r.get("specification")), _s(r.get("item"))
        if q and (len(q.split()) > 4 or not re.match(r"^[\d.,/]", q)):
            issues.append({"row": str(i), "code": "QUANTITY_CELL_INVALID",
                           "detail": "the quantity cell of '%s' holds '%s'" % (name, q[:80])})
        if _VERIFY_WORDS_RE.search(spec):
            issues.append({"row": str(i), "code": "STATUS_IN_SPECIFICATION",
                           "detail": "'%s' carries a verification status as its specification" % name})
        if _NAME_NOISE_RE.search(name):
            issues.append({"row": str(i), "code": "ITEM_READING_UNCERTAIN",
                           "detail": "'%s' reads like an OCR misreading - printed as recorded, confirm it "
                                     "against the source" % name})
        for col in ("item", "specification", "condition"):
            if UNCLEAR in _s(r.get(col)):
                issues.append({"row": str(i), "code": "READING_UNCLEAR",
                               "detail": "the %s of '%s' ('%s') is not a reliable reading of the source - "
                                         "printed as read and marked %s; correct it against the source"
                                         % (col, name.replace(UNCLEAR, "").strip(),
                                            _s(r.get(col)).replace(UNCLEAR, "").strip(), UNCLEAR)})
        for w in dict.fromkeys(x.lower() for x in re.findall(r"[A-Za-z]{5,}", name)):
            # 'Brether' / 'Breather' -- never an inflection ('Battery' / 'Batteries')
            alt = [o for o in words if o != w and abs(len(o) - len(w)) <= 2
                   and SequenceMatcher(None, w, o).ratio() >= 0.85
                   and len(os.path.commonprefix([w, o])) < min(len(w), len(o)) - 2]
            if alt:
                issues.append({"row": str(i), "code": "ITEM_SPELLING_VARIANT",
                               "detail": "'%s' and '%s' are spelled differently in the same list - one may "
                                         "be an OCR misreading; confirm against the source" % (w, alt[0])})
    # the report is English: a cell left in another language, a translation the extraction
    # itself marked uncertain (the release review names both with the source reading)
    for i, r in enumerate(rows or [], 1):
        cells = [c for c in ("item", "specification", "quantity", "condition") if has_non_english(_s(r.get(c)))]
        if cells:
            issues.append({"row": str(i), "code": "NOT_IN_ENGLISH",
                           "detail": "the %s of row %d %s not in English ('%s') - translate it from the source "
                                     "reading" % (", ".join(cells), i, "is" if len(cells) == 1 else "are",
                                                  " | ".join(_s(r.get(c)) for c in cells)[:120])})
        unc = [w for w in r.get("translation_uncertain") or [] if isinstance(w, str) and w.strip()]
        if unc:
            issues.append({"row": str(i), "code": "TRANSLATION_UNCERTAIN",
                           "detail": "the English of row %d is uncertain for %s - compare it with the source "
                                     "reading ('%s')" % (i, ", ".join("'%s'" % w for w in unc[:6]),
                                                         _s(r.get("source_text"))[:120])})
    return issues


if __name__ == "__main__":                                   # self-check, offline
    t = ("<b>Shop</b>\n• Glass Door (20 × 80 mm) — 1 No. (cracked)\n• Wooden Rack — 2 Nos.\n"
         "<b>Godown</b>\n• Atta — 125 kg\n• Arhar dal\n◦ Make: X")
    rs = rows_from_text(t)
    assert [r["item"] for r in rs] == ["Glass Door", "Wooden Rack", "Atta", "Arhar dal"]
    assert rs[0]["specification"] == "20 × 80 mm" and rs[0]["condition"] == "cracked"
    assert rs[3]["specification"] == "Make: X" and rs[2]["category"] == "Godown"
    assert columns(rs) == ["sno", "item", "specification", "quantity", "condition"]
    assert rows_from_text(rows_to_text(rs)) == rs, "round trip"
    assert columns([{"item": "Door"}]) == ["sno", "item"]
    assert abs(sum(widths(["sno", "item", "specification", "quantity"])) - 1) < 1e-9
    tb = table(rs)
    assert tb["body"][0] == {"group": "Shop"} and tb["body"][2]["cells"][4] == DASH
    # a row with no status / group never sits under the previous row's status heading
    src = rows_from_source([{"item": "Modules", "verification_status": "NOT_PHYSICALLY_VERIFIED"},
                            {"item": "Structure"}, {"item": "Controller"}])
    assert [r["category"] for r in src] == ["Not physically verified", OTHER_GROUP, OTHER_GROUP]
    assert [r["category"] for r in rows_from_source([{"item": "A"}, {"item": "B"}])] == ["", ""]
    print("affected_items self-check OK")
