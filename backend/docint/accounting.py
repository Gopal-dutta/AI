"""Source accountability (DOCINT-1A/B/C): ONE record per source region, consumed by every calculation.

Staged, never circular:

  1. raw inventory        `region_records`: every non-empty source line (the SAME line inventory the
                          readers use, `invoice.text_lines`, numbered by RAW page line) and every grid row
  2. structural           how the extractor holds it (TABLE_HEADER / TABLE_DATA / POSSIBLE_HEADER /
                          LABELLED_LINE / ROW_LIKE_LINE / ROW_TEXT_LINE / TEXT_LINE / GRID_ROW_MIRROR ...)
  3. semantic             SUPPORTED / REVIEW / UNRESOLVED / NONE (independent of physical certainty)
  4. materiality          MATERIAL / POTENTIALLY_MATERIAL_UNRESOLVED / NOT_MATERIAL, always with a reason
  5. calculation scope    `scope_view`: a calculation (the invoice item set) names what it CONSUMED; every
                          other record in its scope is excluded only with a supported, scope-appropriate
                          reason -- otherwise it is UNRESOLVED and the calculation's coverage is PARTIAL
  6. arithmetic           (invoice) runs under the authorization the scope view's coverage feeds
  7. projection           `source_ledger`: the derived ledger IS these records with the scope view's
                          dispositions -- never a second classification that could disagree

A DERIVED view over the extraction -- never a second evidence store: records carry source references
(document, hash, page / sheet, line or table row, character span), not payloads. Raw text stays in
`full_extraction.pages`; GEF stays canonical.

Default rule: a region the interpreters cannot classify, that carries a figure or a delimited row shape,
is POTENTIALLY_MATERIAL_UNRESOLVED -- never non-material because it could not be read, never because its
text resembles metadata (a colon proves nothing). A page-text line that only mirrors a grid / HTML row is
GRID_ROW_MIRROR: one physical row, never two counted representations.
"""
from __future__ import annotations

import re
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from backend.docint.tables import _HTML_TABLE, _MD_SEP, cell_authority, is_numeric

ACCOUNTING_VERSION = "docint-accounting-2.7"
_SPLIT = re.compile(r"\s*\|\s*|\t+|\s{2,}")
_MONEY = re.compile(r"(?<![\w.])-?\d{1,3}(?:,\d{2,3})+(?:\.\d+)?(?![\w.])|(?<![\w.])-?\d+\.\d{2}(?![\w.])")
_LABEL_PAIR = re.compile(r"^[A-Za-z][^:]{0,48}:\s*\S")
# A value that NAMES a figure without stating it ('quantity pending', 'amount to be advised'): an open
# addend, never labelled metadata.
_OPEN_FIGURE = re.compile(r"(?i)\b(?:qty|quantity|amount|rate|value|price|cost|charges?|nos|units?|pending|awaiting|"
                          r"tbd|tbc|unconfirmed|not\s+stated|to\s+be\s+(?:confirmed|advised|determined|billed|charged))\b")
# Rules 1.9: a SHORT statement naming a financial component whose value is open ('Freight pending', 'Other charges
# applicable', 'Additional handling charges as agreed', 'Round-off awaited') is potentially material WITHOUT a
# figure -- in a text line, a one-cell grid / HTML row or a spreadsheet cell alike. Both a component and an
# open qualifier are required, and prose (more than _COMPONENT_MAX_WORDS words) is not a component statement.
_COMPONENT = re.compile(r"(?i)\b(?:charges?|freight|discounts?|round(?:ing)?[\s-]*off|rounding|packing|forwarding|"
                        r"handling|cartage|transport(?:ation)?|delivery|loading|unloading|insurance|installation|"
                        r"commissioning|tax|taxes|gst|[cis]gst|cess|tcs|surcharge|fees?|adjustments?|deductions?|"
                        r"amount|cost|price|rate|value)\b")
_OPEN = re.compile(r"(?i)\b(?:pending|awaiting|awaited|tbd|tbc|tba|unconfirmed|to\s+be\s+(?:confirmed|advised|"
                   r"determined|billed|charged|added|decided|intimated|informed|finali[sz]ed|calculated|levied)|"
                   r"as\s+(?:agreed|applicable|actuals?|per\s+actuals?)|at\s+actuals?|(?<!not\s)applicable|extra|"
                   r"additional|not\s+(?:yet\s+)?(?:stated|known|confirmed|determined|finali[sz]ed)|"
                   r"will\s+be\s+(?:added|charged|billed|levied)|subject\s+to\s+confirmation)\b")
_COMPONENT_MAX_WORDS = 10
# A value positively stated as nothing: explicit non-applicability, never an open addend ('-' is not one: it may
# be an unreadable or omitted figure).
_NIL = re.compile(r"(?i)^(?:nil|none|zero|not\s+applicable|n\.?\s*/?\s*a\.?)$")


def open_component(text: Any) -> bool:
    """The LEDGER LABEL (OPEN_COMPONENT_LINE vs TEXT_LINE) of a region outside any calculation. Never an authority
    boundary: inside a calculation scope `unit_disposition` applies `names_open_component` with no word limit."""
    t = str(text or "")
    return bool(_COMPONENT.search(t) and _OPEN.search(t)) and len(t.split()) <= _COMPONENT_MAX_WORDS


def names_open_component(text: Any) -> bool:
    """Rules 1.10: a financial component word AND an open qualifier, at any length (a 13-word pending-charge
    sentence is as open as 'Freight pending')."""
    t = str(text or "")
    return bool(_COMPONENT.search(t) and _OPEN.search(t))


# Rules 1.11: the VALUE a recognised metadata label may carry and still be furniture: one token (no space, ';' or ',')
# or a run of digits / phone punctuation. A free-text suffix ('Bank: Lark Bank; rebate awaits agreement') is never
# proved non-financial by its label -- it stays a unit to decide (normally UNRESOLVED).
_ONE_VALUE = r"(?:[^\s|;,]+|\+?\d[\d\s()/.+-]*)"
# Rules 1.10: POSITIVELY recognised non-financial furniture (whole unit). Recognition is the only route to a text
# exclusion inside the financial scope; failing to recognise a word is never irrelevance. Checked AFTER the
# component rule, so 'Terms: freight to pay' or 'Bank charges' is never furniture.
_FURNITURE = re.compile(
    r"(?i)^\W*(?:"
    r"(?:tax\s+|retail\s+|commercial\s+|pro[\s-]?forma\s+)?invoice|bill\s+of\s+supply|delivery\s+challan|"
    r"credit\s+note|debit\s+note|(?:original|duplicate|triplicate)(?:\s+(?:copy|for\s+(?:recipient|buyer|"
    r"supplier|transporter)))?|(?:duplicate\s+)?copy|"
    r"thank(?:s|\s+you)(?:\s+for\s+(?:your\s+)?(?:business|purchase|order))?|"
    r"terms\s*(?:and|&)\s*conditions(?:\s+apply)?|subject\s+to\s+[a-z .]{1,40}\s+jurisdiction(?:\s+only)?|"
    r"(?:payment\s+)?terms(?:\s+of\s+payment)?\s*[:\-]\s*" + _ONE_VALUE + r"|payment\s+(?:due|within)\s+\d{1,3}\s+days|"
    r"e\.?\s*&\s*o\.?\s*e\.?|authori[sz]ed\s+signatory|(?:receiver|customer|buyer)'?s?\s+signature|signature|"
    r"this\s+is\s+a\s+computer[\s-]generated\s+(?:invoice|document)(?:\s+and\s+does\s+not\s+require\s+(?:a\s+)?"
    r"signature)?|declaration|page\s+\d+(?:\s+of\s+\d+)?|cont(?:inue)?d\.?|"
    r"(?:bank\s*(?:name|details)?|a/?c\.?\s*(?:no\.?|number)|account\s+(?:no\.?|number|name|holder)|"
    r"ifsc(?:\s+code)?|branch|micr|swift)\s*[:\-]\s*" + _ONE_VALUE + r"|"
    r"(?:gstin|gst\s*(?:no\.?|number|reg\w*)|pan|cin|state(?:\s+code)?|e-?mail|phone|tel|mobile|website|"
    r"place\s+of\s+supply)\s*[:\-]\s*" + _ONE_VALUE +
    r")\W*$")
# Fixed statutory / restating wording that names a component word but is no addend (checked before that rule).
_FIXED_WORDING = re.compile(
    r"(?i)^\W*(?:we\s+declare\s+that\s+this\s+invoice\s+shows\s+the\s+actual\s+price\s+of\s+the\s+goods\s+"
    r"described\s+and\s+that\s+all\s+particulars\s+are\s+true\s+and\s+correct|"
    r"(?:amount\s+(?:chargeable\s+)?in\s+words\s*[:\-]?\s*)?(?:rupees|inr|rs\.?)\s+[a-z\s-]+\s+only)\W*$")
# Identifier labels carrying a tax word: an identity, never a tax component ('GST No: 27AAAPL1234C1Z5').
_ID_LABELS = re.compile(r"(?i)\btax\s+invoice\b|\bgstin\b|\bgst\s*(?:no\b\.?|number|reg\w*|identification(?:\s+number)?)|\bpan\b|"
                        r"\bhsn\b|\bsac\b|\bcin\b")
# Records whose ONE unit is plain text (never a row shape): the only records the identity region can exclude.
_PLAIN_TEXT = ("TEXT_LINE", "LABELLED_LINE", "OPEN_COMPONENT_LINE")


def unit_disposition(text: str, *, identity_region: bool, row: bool = False) -> Tuple[str, str]:
    """Rules 1.10: the disposition of ONE source unit (a cell / a delimited segment) that no reading consumed,
    inside a calculation scope. Order: a figure (in a row-shaped record: any digit) or an open component (any
    length) -> UNRESOLVED; fixed statutory wording -> excluded; any financial component word -> UNRESOLVED;
    recognised furniture -> excluded; anything else -> UNRESOLVED (rules 1.11: a position above the calculation's
    first financial evidence excludes nothing)."""
    t = str(text or "").strip()
    if not t:
        return ("EXCLUDED_EMPTY", "empty unit")
    if has_amount(t) or is_numeric(t) or (row and re.search(r"\d", t)):
        return ("UNRESOLVED_MATERIAL", "unit carries a figure no reading consumed: '%s'" % t[:60])
    bare = _ID_LABELS.sub(" ", t)
    if names_open_component(bare):
        return ("UNRESOLVED_MATERIAL", "unit names an open financial component: '%s'" % t[:60])
    if _FIXED_WORDING.match(t):
        return ("EXCLUDED_FURNITURE", "fixed statutory / restating wording, no addend: '%s'" % t[:40])
    if _COMPONENT.search(bare):
        return ("UNRESOLVED_MATERIAL", "unit names a financial component no reading consumed: '%s'" % t[:60])
    if _FURNITURE.match(t):
        return ("EXCLUDED_FURNITURE", "positively recognised non-financial furniture: '%s'" % t[:40])
    # rules 1.11: no positional exclusion -- text above the first financial evidence is decided like any other unit
    # (`identity_region` is accepted for call compatibility and decides nothing)
    return ("UNRESOLVED_MATERIAL", "unfamiliar text inside the financial scope; its applicability is not "
                                   "established: '%s'" % t[:60])


def segments(text: Any) -> List[Tuple[int, int, str]]:
    """The delimited segments of one logical line, with exact character spans (the record's own `_SPLIT`)."""
    t, out, pos = str(text or ""), [], 0
    for m in _SPLIT.finditer(t):
        if m.start() > pos:
            out.append((pos, m.start(), t[pos:m.start()]))
        pos = m.end()
    if pos < len(t):
        out.append((pos, len(t), t[pos:]))
    return [(s + len(x) - len(x.lstrip()), e - len(x) + len(x.rstrip()), x.strip()) for s, e, x in out if x.strip()]


def cell_key(ref: Any) -> Tuple[Any, ...]:
    """The exact identity of a table cell, from the SAME SourceRef fields a reading's cell reference carries."""
    g = (lambda k: ref.get(k)) if isinstance(ref, dict) else (lambda k: getattr(ref, k, None))
    return ("cell", g("table_id") or "", g("row"), g("column"), g("line"), g("cell") or g("source_cell") or "")


def _trail_ok(rest: str) -> bool:
    return bool(re.fullmatch(r"[^\w]*(?:(?:only|rs|inr)[^\w]*)?", rest or ""))


def claim_units(rec: Dict[str, Any], claim: Dict[str, Any]) -> List[int]:
    """Rules 1.10: the indices of the units of ONE text record a reading's claim consumes -- exactly its own
    segment(s), or nothing when that correspondence is not established (never the rest of the line)."""
    units = rec.get("units") or []
    if not units:
        return []
    segmented = units[0]["id"].startswith("seg")
    kind = claim["kind"]
    if kind == "statement":
        return [i for i, u in enumerate(units) if claim["statement_ok"](u["text"])]
    if kind == "value":
        v = str(claim.get("value") or "").strip()
        if not v:
            return []
        hits = [i for i, u in enumerate(units) if v.casefold() in u["text"].casefold()]
        if len(hits) != 1 or units[hits[0]]["text"].casefold().count(v.casefold()) != 1:
            return []
        i = hits[0]
        u = units[i]["text"]
        j = u.casefold().index(v.casefold())
        if not _trail_ok(u[j + len(v):]) or ";" in u[:j] or figure_beside_rate(u[:j]):
            return []                     # rules 1.11: a further clause / figure before the value is not its label
        if not re.search(r"[A-Za-z]", u[:j]) and i > 0 and not re.search(r"\d", units[i - 1]["text"]):
            return [i - 1, i]
        return [i]
    raw = str(claim.get("raw_text") or "").strip()
    if not raw:
        return []
    rx = re.compile(r"(?<![\d.,])%s(?!\d|[.,]\d)" % re.escape(raw))
    hits = [(i, m) for i, u in enumerate(units) for m in rx.finditer(u["text"])]
    if not hits:
        return []
    i, m = hits[-1]                       # the reader's own choice: the last printed occurrence
    full = rec.get("full", "")
    if segmented and full.rfind(raw) != units[i]["character_start"] + m.start():
        return []                         # the reader's figure is not this token: correspondence unproved
    u = units[i]["text"]
    if not _trail_ok(u[m.end():]):
        return []
    lab = u[:m.start()]
    if figure_beside_rate(lab) or ";" in lab:
        return []                         # rules 1.11: another figure / clause in front: the occurrence is unproved
    if claim["label_ok"](lab) and claim.get("label_exact", claim["label_ok"])(lab):
        return [i]
    if not re.search(r"[A-Za-z0-9]", lab) and i > 0 and claim["label_ok"](units[i - 1]["text"]) \
            and not has_amount(units[i - 1]["text"]):
        return [i - 1, i]
    return []


def explicit_nil(cells: Sequence[str]) -> bool:
    """'Other charges | Nil', 'Freight: Not applicable': a labelled component positively stated as nothing."""
    cells = [str(c).strip() for c in cells if str(c).strip()]
    if len(cells) == 1 and ":" in cells[0]:
        cells = [x.strip() for x in cells[0].split(":", 1)]
    return len(cells) >= 2 and all(_NIL.match(c.strip(" .")) for c in cells[1:]) and not any(
        has_amount(c) for c in cells)


def residue(text: Any, facts: Iterable[Tuple[str, str]]) -> str:
    """DIAGNOSTIC ONLY since rules 1.10 -- a string suggestion, never consumption authority (`scope_view` decides
    exact source units through `claim_units` / cell identity and never calls this). Historical contract (rules 1.9):
    what a consumed line / row / mirror still states once every consuming
    reading's own printed figure and label are taken out. A remaining figure (also one inside a reading's label,
    which the reading did not take as its value) or a named open component is unconsumed material content: the
    region is then only PARTIALLY consumed. Returns the reason, '' when the rest carries nothing material."""
    rest, label_figure = _norm(text), False
    for label, printed in facts:
        p, lab = _norm(printed), _norm(label)
        if p and p in rest:
            i = rest.rfind(p)
            rest = rest[:i] + " " + rest[i + len(p):]
        if lab and lab in rest:
            rest = rest.replace(lab, " ", 1)
            label_figure = label_figure or bool(p and has_amount(lab))
    rest = re.sub(r"\s+", " ", rest).strip(" |:-")
    if label_figure or has_amount(rest):
        return "a figure the consuming reading did not take remains: '%s'" % rest[:60]
    if any(open_component(seg) for seg in _SPLIT.split(rest) if seg.strip()) or open_component(rest):
        return "an open financial component remains unconsumed: '%s'" % rest[:60]
    return ""


_NOT_MATERIAL = {"TABLE_HEADER": "column labels of the table", "TABLE_HEADER_REPEAT": "the table's header printed again",
                 "TEXT_LINE": "text with no row structure, no figure and no named open financial component",
                 "TABLE_RULE": "markdown rule line of a table",
                 "GRID_ROW_MIRROR":
                 "page-text copy / markup of a grid or HTML table row accounted under that row"}
_DISPOSITION = {"GRID_ROW_MIRROR": "MIRROR_OF_GRID_ROW", "UNSTRUCTURED_ALIGNED": "UNRESOLVED_REGION",
                "LABELLED_LINE": "LABELLED_FIELD", "ROW_LIKE_LINE": "UNACCOUNTED_FIGURES",
                "ROW_TEXT_LINE": "UNACCOUNTED_ROW", "TEXT_LINE": "NARRATIVE", "TABLE_RULE": "TABLE_FURNITURE",
                "OPEN_COMPONENT_LINE": "UNACCOUNTED_COMPONENT"}
_REASON = {"UNSTRUCTURED_ALIGNED": "aligned text no table holds",
           "OPEN_COMPONENT_LINE": "statement naming a financial component whose value is open; no reading accounts for it",
           "ROW_LIKE_LINE": "figure-bearing line no table or labelled reading accounts for",
           "ROW_TEXT_LINE": "delimited row no table or labelled reading accounts for"}


def _norm(text: Any) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip().casefold()


def has_amount(text: str) -> bool:
    """A monetary-looking figure (decimal places or digit grouping): what a calculation could add."""
    return bool(_MONEY.search(str(text or "")))


def figure_beside_rate(text: str) -> bool:
    """Rules 1.11: a monetary figure in a LABEL once its printed rates are set aside ('CGST @ 9.00%' carries none;
    'Subtotal: 60.00; rebate pending' does): another figure in front of a reading's own figure."""
    return has_amount(re.sub(r"\d+(?:\.\d+)?\s*%", " ", str(text or "")))


_CONTEXT_REASONS = {"GROUPED_HEADER_UNRESOLVED", "HEADER_CONTEXT_UNRESOLVED", "SOURCE_ENCODING_UNCERTAIN"}


def _row_structure(t, i: int, row) -> str:
    roles = (t.quality or {}).get("row_roles")
    if roles and i < len(roles):         # aligned tables: the extractor's own row accounting
        if roles[i] == "data" and any(c.review_reason == "BELOW_POSSIBLE_HEADER" for c in row if c.text):
            return "BELOW_POSSIBLE_HEADER"
        ctx = sorted({c.review_reason for c in row if c.text} & _CONTEXT_REASONS)
        if ctx:
            return ctx[0]
        return {"header": "TABLE_HEADER", "header_repeat": "TABLE_HEADER_REPEAT", "data": "TABLE_DATA",
                "wrap": "TABLE_WRAP", "sparse_review": "TABLE_SPARSE", "unresolved": "TABLE_UNRESOLVED_ROW",
                "possible_header": "POSSIBLE_HEADER"}.get(roles[i], "TABLE_DATA")
    filled = [c for c in row if c.text]
    if t.header_row is not None and i == t.header_row:
        return "TABLE_HEADER"
    if t.header_row is not None and [_norm(c.text) for c in filled] == [_norm(c.text) for c in t.rows[t.header_row] if c.text]:
        return "TABLE_HEADER_REPEAT"
    reasons = {c.review_reason for c in filled}
    if "POSSIBLE_HEADER" in reasons:
        return "POSSIBLE_HEADER"
    if "BELOW_POSSIBLE_HEADER" in reasons:
        return "BELOW_POSSIBLE_HEADER"
    if "CELL_COUNT_DIFFERS" in reasons:
        return "RAGGED_ROW"
    if reasons & _CONTEXT_REASONS:
        # P1 structural closure: a cell whose column role depends on unresolved header context or an unproved encoding
        # leaves its row potentially material and unresolved -- never STRUCTURED_DATA
        return sorted(reasons & _CONTEXT_REASONS)[0]
    if filled and all(c.col < 0 for c in filled):
        return "TABLE_UNRESOLVED_ROW"
    if any(c.status == "LAYOUT_INFERRED" for c in filled):
        return "TABLE_WRAP"
    if any(c.status == "REQUIRES_REVIEW" for c in filled):
        return "TABLE_SPARSE"
    return "TABLE_DATA"


def _semantic(row) -> str:
    states = {cell_authority(c) for c in row if c.text}      # the ONE cell authority (tables.cell_authority)
    if "UNRESOLVED" in states:
        return "UNRESOLVED"
    if "REVIEW" in states:
        return "REVIEW"
    return "SUPPORTED" if "SUPPORTED" in states else "NONE"


def _materiality(structural: str) -> str:
    if structural in _NOT_MATERIAL:
        return "NOT_MATERIAL"
    if structural in ("TABLE_DATA", "TABLE_WRAP", "LABELLED_LINE"):
        return "MATERIAL"
    return "POTENTIALLY_MATERIAL_UNRESOLVED"


def _text_structure(raw: str, cells: List[str], in_markup: bool, mirrored: bool, in_region: bool,
                    labelled: bool) -> str:
    numeric = any(is_numeric(c) for c in cells) or has_amount(raw)
    delimited = "|" in raw or "\t" in raw
    if mirrored or in_markup:
        return "GRID_ROW_MIRROR"
    if _MD_SEP.match(raw):
        return "TABLE_RULE"
    if in_region:
        return "UNSTRUCTURED_ALIGNED"
    if labelled or (len(cells) >= 2 and all(_LABEL_PAIR.match(c) for c in cells) and not numeric):
        return "LABELLED_LINE"
    if numeric and (len(cells) >= 2 or has_amount(raw)):
        return "ROW_LIKE_LINE"
    if (delimited and len(cells) >= 2) or len(cells) >= 3:
        # A delimiter proves a row shape ('Residual actuator | quantity pending'): figures stated in words
        # are still a row's figures. Unknown materiality is never irrelevance.
        return "ROW_TEXT_LINE"
    if open_component(raw):
        return "OPEN_COMPONENT_LINE"
    return "TEXT_LINE"


def region_records(doc: Dict[str, Any], tables: List[Any], unstructured: Iterable[Dict[str, Any]] = (),
                   labelled_lines: Iterable[Any] = ()) -> List[Dict[str, Any]]:
    """Stages 1-4: the document's source regions, each classified ONCE (structure, semantics, candidate
    materiality). Every consumer -- the invoice item-set scope, the ledger, the card -- reads these."""
    from backend.docint.invoice import text_lines           # the readers' own line inventory
    by_line: Dict[Any, Dict[str, Any]] = {}
    grid_rows: List[Dict[str, Any]] = []
    for t in tables:
        for i, row in enumerate(t.rows):
            filled = [c for c in row if c.text]
            if not filled:
                continue
            st = _row_structure(t, i, row)
            mat = _materiality(st)
            ref = filled[0].ref
            rec = dict(ref=dict(document=doc["name"], source_hash=doc["sha256"], page=ref.page, sheet=ref.sheet,
                                line=ref.line, table_id=t.table_id, row=i + 1,
                                character_start=filled[0].ref.character_start,
                                character_end=filled[-1].ref.character_end),
                       structural=st, semantic=_semantic(row), materiality=mat, amount=any(
                           is_numeric(c.text) or has_amount(c.text) for c in filled),
                       disposition="HEADER" if st in ("TABLE_HEADER", "TABLE_HEADER_REPEAT") else "STRUCTURED_DATA"
                       if mat == "MATERIAL" else "UNRESOLVED_TABLE_ROW",
                       reason=_NOT_MATERIAL.get(st, "" if mat == "MATERIAL" else
                                                "row retained with unproved column placement or role (%s)" % st),
                       table_id=t.table_id, excerpt=" | ".join(c.text for c in filled)[:60],
                       text=" | ".join(c.text for c in filled)[:200], full=" | ".join(c.text for c in filled),
                       cells=len(filled), open_component=open_component(" ".join(c.text for c in filled)),
                       # rules 1.10: each populated cell is its own source unit, identified by its own SourceRef
                       units=[dict(id="cell:%s:%s:%s" % (t.table_id, i + 1, c.ref.column or c.col + 1),
                                   key=cell_key(c.ref), column=c.ref.column or c.col + 1,
                                   cell=c.ref.cell or c.ref.source_cell or "", text=c.text,
                                   character_start=c.ref.character_start, character_end=c.ref.character_end)
                              for c in filled])
            if ref.line is not None and t.kind != "html" and (ref.page, ref.line) not in by_line:
                by_line[(ref.page, ref.line)] = rec
            else:
                rec["mirror"] = _norm(" | ".join(c.text for c in row))
                # a grid / HTML row: located by table + row; its source position (an HTML table's start line, else
                # its page-text copy's line, set below) only orders it against a calculation's start
                rec["anchor"] = ref.line
                rec["ref"]["line"] = None
                grid_rows.append(rec)
    regions = {(u["page"], n) for u in unstructured for n in range(u["first_line"], u["last_line"] + 1)}
    # HTML table rows share their table's start line: they are accounted per ROW (grid entries), and the
    # markup lines the table spans are accounted to it.
    markup: Dict[Any, str] = {}
    html_tables = [t for t in tables if t.kind == "html"]
    if html_tables:
        for p in doc.get("pages") or []:
            text = str(p.get("text") or "")
            for m in _HTML_TABLE.finditer(text):
                first = text.count(chr(10), 0, m.start()) + 1
                owner = next((t.table_id for t in html_tables if t.rows and t.rows[0] and t.rows[0][0].ref.page
                              == p.get("page") and t.rows[0][0].ref.line == first), "")
                for k in range(m.group(0).count(chr(10)) + 1):
                    markup[(p.get("page"), first + k)] = owner
    labelled = set(labelled_lines)
    # Identical rows are distinct source rows: each page-text copy pairs with the next unpaired grid row of the
    # same text, in order (a second copy never re-accounts the first row; an unpaired row keeps its own record).
    mirrors: Dict[Any, List[Dict[str, Any]]] = {}
    for g in grid_rows:
        mirrors.setdefault((g["ref"]["page"], g["ref"]["sheet"], g["mirror"]), []).append(g)

    def _pair(key):
        # rules 1.10: strictly one-to-one in source order -- a grid row is never the mirror of two lines
        lst = mirrors.get(key) or []
        return lst.pop(0) if lst else None
    out: List[Dict[str, Any]] = []
    for ln in text_lines(doc):
        page, no, part = ln["page"], ln["line"], ln.get("part", 0)
        k = (page, no)
        if k in by_line and not part:
            rec = dict(by_line[k], ref=dict(by_line[k]["ref"]))
            rec["part"] = 0
            out.append(rec)
            continue
        raw = ln["text"]
        cells = [c for c in _SPLIT.split(raw) if c.strip()]
        mkey = (page, ln.get("sheet", ""), _norm(" | ".join(cells)))
        mirror = _pair(mkey) if mirrors.get(mkey) else _pair((page, ln.get("sheet", ""), _norm(raw)))
        st = _text_structure(raw, cells, k in markup, mirror is not None, k in regions, k in labelled)
        mat = _materiality(st)
        rec = dict(ref=dict(document=doc["name"], source_hash=doc["sha256"], page=page, sheet=ln.get("sheet", ""),
                            line=no, table_id="", row=None, character_start=None, character_end=None),
                   structural=st, semantic="NONE", materiality=mat, amount=any(is_numeric(c) for c in cells)
                   or has_amount(raw), open_figure=bool(_OPEN_FIGURE.search(raw)), disposition=_DISPOSITION[st],
                   reason=_NOT_MATERIAL.get(st, _REASON.get(st, "")), excerpt=raw.strip()[:60], part=part, text=raw.strip()[:200],
                   table_id=(mirror or {}).get("table_id") or markup.get(k, ""), full=raw.strip(), cells=len(cells),
                   open_component=open_component(raw),
                   # rules 1.10: each delimited segment is its own source unit (span inside this logical line)
                   units=[dict(id="seg:%s:%s:%s:%s:%s" % (page, ln.get("sheet", ""), no, part, j), segment=j,
                               character_start=s, character_end=e, text=x.strip())
                          for j, (s, e, x) in enumerate(segments(raw.strip()))])
        if mirror is not None:
            rec["mirror_of"] = dict(table_id=mirror["table_id"], row=mirror["ref"]["row"])
            if mirror.get("anchor") is None:
                mirror["anchor"] = no
        out.append(rec)
    for g in grid_rows:
        out.append({key: v for key, v in g.items() if key != "mirror"})
    return out


def _pos(rec) -> Tuple[int, int, int]:
    r = rec["ref"]
    return (r["page"] or 0, r["line"] if r["line"] is not None else -1, rec.get("part", 0))


def row_key(table_id: Any, row: Any) -> Tuple[str, Any, Any]:
    """The consumption / disposition key of a canonical grid / HTML row (it has no page line)."""
    return ("row", table_id or "", row)


def _label_cells(units: List[Dict[str, Any]], claimed: Dict[int, str], cells: Dict[Tuple[Any, ...], Any]) -> None:
    """A summary reading read from a table cell also consumes its row's label: the nearest populated cell before
    the figure, only when it is a recognised financial label carrying no figure (exact cell identity)."""
    for i in sorted(claimed):
        claim = cells.get(units[i].get("key")) or {}
        if claim.get("label_ok") and i > 0 and (i - 1) not in claimed:
            t = units[i - 1]["text"]
            if claim["label_ok"](t) and claim.get("label_exact", claim["label_ok"])(t) and not has_amount(t) \
                    and not is_numeric(t):
                claimed[i - 1] = claimed[i]


def scope_view(records: Sequence[Dict[str, Any]], *, scope: str, start: Optional[Tuple[int, int]],
               cells: Optional[Dict[Tuple[Any, ...], Dict[str, Any]]] = None,
               texts: Optional[Dict[Tuple[Any, ...], List[Dict[str, Any]]]] = None,
               separate_tables: Iterable[str] = (), copy_tables: Iterable[str] = (),
               identity_before: Optional[Tuple[int, int]] = None) -> Dict[str, Any]:
    """Stage 5: the ONE scope decision of a document-wide calculation, read from the shared records, decided per
    SOURCE UNIT (rules 1.10: a populated cell, a delimited segment of a line).

    The scope runs from `start` (the calculation's first consumed source position) to the END of the document --
    a printed total never proves that no billable evidence follows it. A unit is consumed ONLY by a claim of its
    own exact identity: `cells` (cell identity -> the claim of the reading / item line that read that cell) and
    `texts` ((page, line) -> the readings' claims on that line, resolved to their own segment(s) by `claim_units`;
    a claim that resolves in more than one markup part of the line consumes nothing). Every other unit is decided
    by `unit_disposition` -- excluded only on a positive reason, otherwise UNRESOLVED (coverage PARTIAL).
    Record-level positive exclusions: table header / rule rows, a row of a duplicate copy table (`copy_tables`), an
    explicit nil ('Freight | Nil'), a figure of a SEPARATE table whose confirmed header carries no role of this
    calculation (its component wording is still unresolved). Table ownership is NEVER a consumption.

    Mirrors: a page-text copy is a representation (never a second blocker). Its readings reach the canonical row
    only cell for cell, when the copy's segments and the row's populated cells correspond exactly (same count, same
    normalised text, in order); otherwise nothing transfers and the canonical cells are decided on their own."""
    cells, texts = cells or {}, texts or {}
    separate, copies = set(separate_tables), set(copy_tables)
    dispositions: Dict[Tuple[Any, Any, int], Tuple[str, str]] = {}
    unit_out: Dict[Tuple[Any, Any, int], List[List[str]]] = {}
    unresolved: List[Dict[str, Any]] = []
    if start is None:
        return dict(scope=scope, status="NOT_APPLICABLE", dispositions={}, unresolved=[], units={})
    begin = (start[0] or 0, start[1])

    # text claims, resolved once per record; a figure / value claim found in two markup parts of one line is
    # ambiguous and consumes nothing
    claimed_text: Dict[int, Dict[int, str]] = {}
    by_line: Dict[Tuple[Any, Any], List[Dict[str, Any]]] = {}
    for rec in records:
        if rec["ref"]["line"] is not None:
            by_line.setdefault((rec["ref"]["page"], rec["ref"]["line"]), []).append(rec)
    for key, recs in by_line.items():
        for claim in texts.get(key, []):
            hits = [(rec, claim_units(rec, claim)) for rec in recs]
            hits = [(rec, idx) for rec, idx in hits if idx]
            if len(hits) > 1 and claim["kind"] != "statement":
                continue
            for rec, idx in hits:
                got = claimed_text.setdefault(id(rec), {})
                for i in idx:
                    got.setdefault(i, claim["kind_label"])

    def flag(rec, why):
        unresolved.append(dict(rec, scope_reason=why))
        return ("UNRESOLVED_MATERIAL", why)

    def decide(rec, pos, claimed, note=""):
        units = rec.get("units") or []
        st, tid = rec["structural"], rec.get("table_id") or ""
        if not claimed and st in ("TABLE_HEADER", "TABLE_HEADER_REPEAT", "TABLE_RULE"):
            return ("EXCLUDED_" + st, rec["reason"]), [[u["id"], "EXCLUDED_" + st, rec["reason"]] for u in units]
        if tid in copies:
            why = "row of a duplicate copy of an interpreted item table (copy marker + row correspondence)"
            return ("EXCLUDED_DUPLICATE_TABLE", why), [[u["id"], "EXCLUDED_DUPLICATE_TABLE", why] for u in units]
        plain = st in _PLAIN_TEXT or (rec["ref"]["line"] is None and len(units) == 1)
        ident = plain and identity_before is not None and pos is not None and pos < identity_before
        if len(units) == 1 and rec["ref"].get("sheet") and units[0]["text"] == "[Sheet: %s]" % rec["ref"]["sheet"]:
            why = "the loader's own sheet marker of this sheet (loader.py), not source content"
            return ("EXCLUDED_LOADER_MARKER", why), [[units[0]["id"], "EXCLUDED_LOADER_MARKER", why]]
        rest = [i for i in range(len(units)) if i not in claimed]
        nil = len(rest) >= 2 and explicit_nil([units[i]["text"] for i in rest]) or (
            len(rest) == 1 and explicit_nil([units[rest[0]]["text"]]))
        per = []
        for i, u in enumerate(units):
            if i in claimed:
                per.append([u["id"], claimed[i], "consumed by its own reading"])
            elif nil:
                per.append([u["id"], "EXCLUDED_EXPLICIT_NIL", "component positively stated as nil / not applicable"])
            elif tid in separate and rec["semantic"] in ("SUPPORTED", "NONE") and st in ("TABLE_DATA", "TABLE_WRAP") \
                    and not _COMPONENT.search(u["text"]) and not _OPEN.search(u["text"]):
                per.append([u["id"], "EXCLUDED_SEPARATE_TABLE", "cell of a separate table whose own confirmed header "
                                                                "carries no role of %s" % scope])
            else:
                per.append([u["id"]] + list(unit_disposition(u["text"], identity_region=ident, row=not plain)))
        open_units = [p for p in per if p[1] == "UNRESOLVED_MATERIAL"]
        retained = [p for p in per if p[1] == "INVOICE_ITEM_UNRESOLVED"]
        if open_units:
            return flag(rec, "%s: %d of %d source unit(s) not consumed by any reading and not positively excluded "
                             "(%s)%s" % (st.lower().replace("_", " "), len(open_units), len(per),
                                         "; ".join(p[2] for p in open_units)[:240], note)), per
        if retained:
            return ("INVOICE_ITEM_UNRESOLVED", "item row retained unresolved (counted in item coverage)"), per
        used = [p for p in per if not p[1].startswith("EXCLUDED_")]
        if used:
            return (used[0][1], "every unit consumed by its own reading or positively excluded%s" % note), per
        return (per[0][1], per[0][2]) if per else ("EXCLUDED_EMPTY", "no populated unit"), per

    copy_of: Dict[Tuple[Any, Any], Dict[str, Any]] = {}
    for rec in records:
        if rec.get("mirror_of") and rec["ref"]["line"] is not None:
            copy_of.setdefault((rec["mirror_of"]["table_id"], rec["mirror_of"]["row"]), rec)
    for rec in records:
        r = rec["ref"]
        if r["line"] is None:
            continue                     # canonical grid rows: decided by table + row below
        pos = _pos(rec)
        if pos[:2] < begin:
            continue
        k3 = (r["page"], r["line"], rec.get("part", 0))
        if rec["structural"] == "GRID_ROW_MIRROR":
            d, per = ("MIRROR_OF_GRID_ROW", rec["reason"]), [
                [u["id"], "MIRROR_OF_GRID_ROW", "representation; decided on its canonical row"]
                for u in rec.get("units") or []]
        else:
            claimed = dict(claimed_text.get(id(rec), {}))
            for i, u in enumerate(rec.get("units") or []):     # a text-table row: its cells by exact identity
                if u.get("key") in cells:
                    claimed.setdefault(i, cells[u["key"]]["kind_label"])
            _label_cells(rec.get("units") or [], claimed, cells)
            d, per = decide(rec, pos[:2], claimed)
        dispositions[k3], unit_out[k3] = d, per
    for rec in records:
        r = rec["ref"]
        if r["line"] is not None:
            continue
        anchor = rec.get("anchor")
        if anchor is not None and ((r["page"] or 0), anchor) < begin:
            continue                     # positioned before this calculation's start; unknown position stays IN
        tid, row = rec.get("table_id") or "", r["row"]
        units = rec.get("units") or []
        claimed = {i: cells[u["key"]]["kind_label"] for i, u in enumerate(units) if u.get("key") in cells}
        _label_cells(units, claimed, cells)
        note = ""
        copy = copy_of.get((tid, row))
        if copy is not None:
            got = claimed_text.get(id(copy), {})
            if got:
                cu = copy.get("units") or []
                if len(cu) == len(units) and all(_norm(a["text"]) == _norm(b["text"]) for a, b in zip(cu, units)):
                    for i, kind in got.items():
                        claimed.setdefault(i, kind)
                    note = "; page-text copy readings transferred cell for cell (exact correspondence)"
                else:
                    note = "; page-text copy readings NOT transferred: copy / cell correspondence unproved"
        pos = ((r["page"] or 0), anchor) if anchor is not None else None
        d, per = decide(rec, pos, claimed, note)
        k3 = (r["page"], "%s#%s" % (tid, row), 0)
        dispositions[k3], unit_out[k3] = d, per
    return dict(scope=scope, status="PARTIAL" if unresolved else "COMPLETE", dispositions=dispositions,
                unresolved=unresolved, units=unit_out)


def source_ledger(doc: Dict[str, Any], tables: List[Any], unstructured: Iterable[Dict[str, Any]] = (),
                  labelled_lines: Iterable[Any] = (), inv: Optional[Dict[str, Any]] = None,
                  records: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    """Stage 7: the ledger = the shared records + the calculation scope's own dispositions. Lines outside a
    calculation scope keep their record classification (+ the invoice's reading dispositions)."""
    records = records if records is not None else region_records(doc, tables, unstructured, labelled_lines)
    overlay: Dict[Any, tuple] = {}
    scope: Dict[Any, tuple] = {}
    units: Dict[Any, list] = {}
    if inv:
        for ln in inv.get("lines", []):
            # An interpreted item whose amount is unsupported is consumed but NOT complete calculation input.
            item = ("INVOICE_ITEM_INPUT_UNRESOLVED", "POTENTIALLY_MATERIAL_UNRESOLVED",
                    "item line %s interpreted; required amount input unresolved (%s)" % (
                        ln.get("line_no"), ", ".join(ln["unresolved_inputs"]))) if ln.get("unresolved_inputs") \
                else ("INVOICE_ITEM", "MATERIAL", "")
            for r in ln.get("refs", []):
                overlay[(r.get("page"), r.get("line"))] = item
        for f in inv.get("source_readings", []):
            r = f.get("ref") or {}
            if f.get("key") == "tax.applicability":
                overlay[(r.get("page"), r.get("line"))] = ("TAX_APPLICABILITY_UNRESOLVED", "POTENTIALLY_MATERIAL_UNRESOLVED",
                                                           "tax applicability unresolved; tax-dependent checks wait")
            elif str(f.get("key", "")).startswith(("total.", "tax.")):
                overlay.setdefault((r.get("page"), r.get("line")), ("INVOICE_SUMMARY", "MATERIAL", ""))
            else:
                overlay.setdefault((r.get("page"), r.get("line")), ("LABELLED_FIELD", "MATERIAL", ""))
        for f in (inv.get("header") or {}).values():
            r = f.get("ref") or {}
            overlay.setdefault((r.get("page"), r.get("line")), ("LABELLED_FIELD", "MATERIAL", ""))
        for u in (inv.get("item_coverage") or {}).get("unresolved_rows", []):
            for r in u.get("refs", []):
                overlay[(r.get("page"), r.get("line"))] = ("INVOICE_ITEM_UNRESOLVED", "POTENTIALLY_MATERIAL_UNRESOLVED",
                                                           u.get("reason", "")[:160])
        for k, v in ((inv.get("item_coverage") or {}).get("scope_dispositions") or {}).items():
            page, rest = k.split(":", 1)
            line, part = rest.rsplit(":", 1)
            scope[(None if page == "None" else int(page), line if "#" in line else int(line), int(part))] = tuple(v)
        for k, v in ((inv.get("item_coverage") or {}).get("unit_dispositions") or {}).items():
            page, rest = k.split(":", 1)
            line, part = rest.rsplit(":", 1)
            units[(None if page == "None" else int(page), line if "#" in line else int(line), int(part))] = v
    entries: List[Dict[str, Any]] = []
    for rec in records:
        e = {k: v for k, v in rec.items() if k not in ("amount", "open_figure", "table_id", "mirror_of", "text",
                                                       "full", "cells", "anchor", "open_component")}
        if rec.get("mirror_of"):
            e["mirror_of"] = rec["mirror_of"]
        r = rec["ref"]
        k3 = (r["page"], r["line"], rec.get("part", 0)) if r["line"] is not None else (
            r["page"], "%s#%s" % (rec.get("table_id") or "", r["row"]), 0)
        if k3 in units:
            e["units"] = units[k3]           # rules 1.10: [unit id, disposition, reason] per source unit
        if k3 in scope:
            disp, why = scope[k3]
            if disp == "UNRESOLVED_MATERIAL":
                e["disposition"], e["materiality"], e["reason"] = ("INVOICE_SCOPE_UNRESOLVED",
                                                                   "POTENTIALLY_MATERIAL_UNRESOLVED", why)
            elif disp.startswith("EXCLUDED_"):
                e["disposition"], e["reason"] = disp, why or e["reason"]
                if disp in ("EXCLUDED_SEPARATE_TABLE", "EXCLUDED_LABELLED_METADATA"):
                    e["scope_exclusion"] = why
        if r["line"] is not None and (r["page"], r["line"]) in overlay and e["disposition"] != "INVOICE_SCOPE_UNRESOLVED":
            e["disposition"], e["materiality"], why = overlay[(r["page"], r["line"])]
            e["reason"] = why or ("" if e["materiality"] == "MATERIAL" else e["reason"])
        entries.append(e)
    lines_total = sum(1 for e in entries if e["ref"]["line"] is not None)
    count = lambda key: {v: sum(1 for e in entries if e[key] == v) for v in sorted({e[key] for e in entries})}
    keys = [(e["ref"]["page"], e["ref"]["sheet"], e["ref"]["line"], e.get("part", 0), e["ref"]["table_id"],
             e["ref"]["row"]) for e in entries]
    from backend.docint.invoice import text_lines
    expected_lines = len(text_lines(doc))
    return dict(version=ACCOUNTING_VERSION, source_lines=expected_lines, grid_rows=len(entries) - lines_total,
                entries=entries, by_materiality=count("materiality"), by_disposition=count("disposition"),
                unresolved=[dict(e["ref"], reason=e["reason"]) for e in entries
                            if e["materiality"] == "POTENTIALLY_MATERIAL_UNRESOLVED"],
                invariants=dict(every_line_once=lines_total == expected_lines and len(set(keys)) == len(keys),
                                exclusions_have_reason=all(e["reason"] for e in entries if e["materiality"] != "MATERIAL")))
