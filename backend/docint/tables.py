"""Universal structured table / cell extraction with provenance (DOCINT-1B).

Sources, best first:
  * spreadsheet grids (xlsx): every cell keeps its sheet + A1 reference and typed value;
    a blank row ends a table block;
  * DOCX tables: every cell keeps t<n>r<r>c<c> (a merged cell counted once);
  * page TEXT (native PDF / cached OCR / TXT): HTML tables (cloud OCR markup), markdown
    pipe tables, ' | '-joined rows, and whitespace-ALIGNED columns (native PDF text
    layers). Each text cell keeps page + line + column.

Nothing is repaired: a ragged row keeps its own cell count and the table's quality says
so (`ragged_rows`, `empty_ratio`, status GOOD / PARTIAL / POOR). Header detection is
structural (a text row followed by rows carrying numbers), never by document type.
"""
from __future__ import annotations

import html
import re
from typing import Any, Dict, List, Optional, Sequence

from backend.docint.schemas import LAYOUT_INFERRED, ExtractedTable, SourceRef, TableCell

_NUMERIC = re.compile(r"^[\s(₹$€£-]*(?:rs\.?|inr)?\s*-?\d[\d,]*(?:\.\d+)?\.?\s*%?\)?\s*(?:/-)?\s*$", re.I)
_HTML_TABLE = re.compile(r"<table\b.*?</table>", re.I | re.S)
_HTML_ROW = re.compile(r"<tr\b[^>]*>(.*?)</tr>", re.I | re.S)
_HTML_CELL = re.compile(r"<t([hd])\b([^>]*)>(.*?)</t[hd]>", re.I | re.S)
_TAG = re.compile(r"<[^>]+>")
_MD_SEP = re.compile(r"^\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)*\|?\s*$")
_ALIGN_SPLIT = re.compile(r"\s{2,}|\t+")
# 1.17 (DOCINT-P2.1): every table also carries `quality.header_hierarchy` -- the header band's source cells, explicit
# (native merge / span) vs candidate (alignment / carry) column coverage and each column's complete candidate path.
# Structure only: no cell's semantic status, role or authority changes.
# 1.19 (universal analyser D-001): a native-PDF table found in the page's LAYOUT text locates its preceding line
# in that same layout text (it was looked up in the plain text by layout line numbers: wrong context or IndexError).
EXTRACTOR_VERSION = "docint-tables-1.20"

# Generic column-LABEL vocabulary (any domain: invoice, stock, inventory, measurement, survey).
# It CONFIRMS that an all-text line is a header; it never assigns a semantic role. A line it
# does not confirm is never promoted to a header in front of established columns -- it stays a
# row whose semantic placement requires review (POSSIBLE_HEADER), so an unknown header word can
# only cost an abstention, never a silently reinterpreted table. Value words (missing, pending,
# sound, available, damaged ...) are deliberately absent.
HEADER_TERMS = frozenset("""
item description descr particular product goods material service name detail component part
equipment machine asset unit uom qty quantity nos count number no sl sr serial code sku hsn sac batch
lot model make brand rate price mrp amount amt value total net gross taxable tax gst cgst sgst igst utgst vat cess
discount disc freight charge percent percentage pct opening closing received receipt issued issue
balance stock inward outward sale purchase date time day month year period shift hour hrs duration
location site place area zone station section level floor room store bin rack condition status state
remark observation note comment temperature temp voltage volt current amp ampere power kw kva kwh mw
frequency pressure speed rpm reading measurement meter flow capacity rating size dimension length width
height depth diameter thickness weight kg wt volume grade type category class group reference ref invoice
bill order po challan vehicle origin destination supplier vendor buyer customer party account ledger debit
credit cost expense claimed assessed loss damage extent depreciation salvage repair replacement age life
share operator inspector availability check result limit min max average avg difference variance id sno
tag load phase
""".split())


def _label_tokens(text: str) -> List[str]:
    return [re.sub(r"\d+$", "", w) for w in re.findall(r"[a-z]+\d*", str(text).casefold())]


def _is_label(text: str) -> bool:
    toks = [t for t in _label_tokens(text) if t]
    return any(t in HEADER_TERMS or (t.endswith("s") and t[:-1] in HEADER_TERMS) for t in toks)


def header_like(parts: Sequence[str]) -> bool:
    """>= 2 distinct all-text cells, at least half of them recognised column labels (a header may
    carry a domain word the vocabulary does not know; a value row carries none or few)."""
    cells = [_cell_text(p) for p in parts if _cell_text(p)]
    if len(cells) < 2 or any(is_numeric(c) for c in cells):
        return False
    if len({c.casefold() for c in cells}) != len(cells):
        return False        # a header never repeats a label; values repeat ('pending pending')
    return 2 * sum(1 for c in cells if _is_label(c)) >= len(cells)


# Words that join column labels without being one ('Rate per Unit', 'Amount in Rs', 'No. of Bags').
_LABEL_JOINERS = frozenset("of per in no and the to from at by for on rs inr usd or".split())


def _label_token(raw: str) -> bool:
    """One word of a header cell: a label term / joiner, optionally with an ordinal ('Reading2',
    'Shift 3'), or a bare initial ('S.No', 'U.O.M'). An identifier-like token ('Z240') is a value."""
    t = re.sub(r"\d+$", "", raw)
    if len(t) <= 1:
        return t == raw and bool(t)
    return t in HEADER_TERMS or t in _LABEL_JOINERS or (t.endswith("s") and t[:-1] in HEADER_TERMS)


def header_confirmed(parts: Sequence[str]) -> bool:
    """A NEW header printed after data rows (it would re-head every row below it) is confirmed only
    when it is `header_like`, at least half its cells are LABEL PHRASES (every word a column-label term
    or joiner) and NO cell is a VALUE PHRASE (several words, one of them not a label: 'Replacement kit',
    'Repair pending', 'Awaiting count'). A single unfamiliar word ('Gauge') is neutral. Otherwise the
    row is a data row whose role is unproved (POSSIBLE_HEADER): label words occur in ordinary data, so
    membership of SOME words is never header identity."""
    if not header_like(parts):
        return False
    full, phrases = 0, 0
    for c in (_cell_text(p) for p in parts if _cell_text(p)):
        words = re.findall(r"[a-z]+\d*", c.casefold())
        # the one word after 'per' is the pricing basis's unit ('Rate per piece', 'Price per MT'), never a value
        if words and all(_label_token(w) or (i and words[i - 1] == "per") for i, w in enumerate(words)):
            full += 1                   # a label phrase: 'Unit Price', 'Reading2', 'S.No'
        elif len(words) > 1:
            phrases += 1                # a multi-word VALUE phrase: 'Repair pending', 'Replacement kit'
    cells = len([p for p in parts if _cell_text(p)])
    # A single unfamiliar word ('Gauge', 'Feeder') is neutral; a value phrase is never a label.
    return phrases == 0 and 2 * full >= cells


def is_numeric(text: Any) -> bool:
    return bool(_NUMERIC.match(str(text or ""))) and any(ch.isdigit() for ch in str(text))


def _cell_text(v: Any) -> str:
    if v is None:
        return ""
    return re.sub(r"\s+", " ", str(v)).strip()


def _detect_header(rows: List[List[TableCell]], kind: str = "") -> Optional[int]:
    """The first row (within the first 4) whose filled cells are >= 2 and all text, while a
    later row carries a number. None when the table has no such row. An aligned table with no
    number at all (a wholly text register) is headed only by a confirmed label row."""
    if kind == "aligned" and rows and not any(is_numeric(c.text) for r in rows for c in r) \
            and header_like([c.text for c in rows[0]]):
        return 0
    first = None
    for i, row in enumerate(rows[:4]):
        filled = [c for c in row if c.text]
        if len(filled) < 2 or any(is_numeric(c.text) for c in filled):
            continue
        if any(any(is_numeric(c.text) for c in r) for r in rows[i + 1:i + 6]):
            first = i
            break
    below = _header_below_metadata(rows)
    if below is not None and (first is None or first < below):
        return below
    return first


# The two-row header the invoice reader joins (`invoice._header_texts`): a label row under a group row carrying
# at least two rate / amount labels ('CGST | SGST' over 'Rate | Amt | Rate | Amt'). ONE predicate for both.
_SUBHEADER_LABEL = re.compile(r"(?i)rate|%|amt|amount")
GROUPED_HEADER_UNRESOLVED = "GROUPED_HEADER_UNRESOLVED"
HEADER_CONTEXT_UNRESOLVED = "HEADER_CONTEXT_UNRESOLVED"      # header context without a supported parent label
SOURCE_ENCODING_UNCERTAIN = "SOURCE_ENCODING_UNCERTAIN"      # the source unit's character encoding is unproved


def subheader_joins(texts: Sequence[str]) -> bool:
    """A label row the two-row header join reads under its group row: no number, >= 2 rate / amount labels."""
    return not any(is_numeric(x) for x in texts) and sum(1 for x in texts if _SUBHEADER_LABEL.search(str(x))) >= 2


def _key_value_shape(filled: List[TableCell]) -> bool:
    """The SHAPE of a key / value line at the block's left margin: one text cell, or a key with its value in the very
    next column, the value not a column label ('Currency | INR', 'Invoice No: | KM-7'). Shape only -- it never
    proves what the row is; it only lets the row stand above a header without being read as data."""
    if not filled or filled[0].col != 0 or is_numeric(filled[0].text):
        return False
    return len(filled) == 1 or (len(filled) == 2 and filled[1].col == 1 and not _is_label(filled[1].text))


# P1 final exemption removal (rules 1.17): NO row above a label row is ever POSITIVELY metadata. Shape (two adjacent
# single-column cells, no merge, left margin), punctuation (':' / '：' / any delimiter), wording, a currency- or
# reference-like value, length and position all fit a parent heading over the columns to its right ('Gross: | Zorvex')
# as well as a key / value line, and the current architecture holds no independent evidence of which it is. Such a row
# directly above a label row is header CONTEXT (`_context_row_above`): exact cells kept, a candidate reading only,
# every column it may head withheld. Interpreting it is P2.1 work.


def _group_label(text: str) -> bool:
    """The SHAPE of a parent / group column heading ('CGST', 'Gross Value', 'Tax'): a short figure-free label of at
    most four words. P1 structural closure: shape decides only whether a parent / child CANDIDATE label is shown, and
    whether the authority-granting two-row join may run; it never decides that a row is NOT header context."""
    t = " ".join(str(text or "").split())
    return bool(t) and len(t) <= 32 and len(t.split()) <= 4 and not re.search(r"[0-9:/@]", t)


def _may_head(filled: List[TableCell], head: List[TableCell]) -> bool:
    """The ONE test of a preceding source row that may be parent / group context of a label row: sparser than the label
    row and not a row of figures (rules 1.17: no wording, punctuation, span, merge or position exception)."""
    return bool(filled) and len(filled) < len(head) and not all(is_numeric(c.text) for c in filled)


def _context_row_above(rows: List[List[TableCell]], h: int) -> Optional[int]:
    """The non-blank row DIRECTLY above label row `h` (blank rows skipped) when it may be parent / group context of the
    columns below it: sparser than the label row and not a row of figures. Its length, wording, punctuation, figures,
    column-zero start or unfamiliar words never exclude it (no row is positively metadata, rules 1.17)."""
    head = [c for c in rows[h] if c.text]
    for j in range(h - 1, -1, -1):
        filled = [c for c in rows[j] if c.text]
        if not filled:
            continue
        if _may_head(filled, head):
            return j
        return None
    return None


def _context_cover(parent: List[TableCell], width: int) -> Dict[int, TableCell]:
    """The columns each context cell MAY head: its own column up to the next context cell (the carry rule of the
    two-row join) -- the upper bound, since an unmerged spreadsheet label may still be centred / overflow across its
    neighbours; an explicit merge never reaches past the next filled cell."""
    cover = {}
    for k, c in enumerate(parent):
        end = parent[k + 1].col if k + 1 < len(parent) else width
        for col in range(c.col, max(end, c.col + 1)):
            cover[col] = c
    return cover


def _joins(rows: List[List[TableCell]], g: int, j: int) -> bool:
    """The authority-granting two-row join (`invoice._header_texts`) is read only where the hierarchy is positively
    the tax sub-header the join was built for: the group row is the context row directly above label row `j`, every
    parent cell is heading-shaped, the label row `subheader_joins`, and EVERY column a parent may head carries a
    rate / amount child label ('CGST | SGST' over 'Rate | Amount'). A parent over S.No / Description / Qty, or a long /
    figure-bearing parent, is never joined (its columns stay UNRESOLVED)."""
    if _context_row_above(rows, j) != g:
        return False
    parent = [c for c in rows[g] if c.text]
    label = {c.col: c.text for c in rows[j] if c.text}
    if not all(_group_label(c.text) for c in parent) or not subheader_joins(list(label.values())):
        return False
    cover = _context_cover(parent, max(len(r) for r in rows))
    return all(_SUBHEADER_LABEL.search(label.get(col, "")) for col in cover)


def _header_below_metadata(rows: List[List[TableCell]]) -> Optional[int]:
    """A wide CONFIRMED column-label row printed below short rows of the same block ('TAX INVOICE', 'Currency | INR',
    'Invoice No: | KM-7', a parent heading) is the header; the rows above it stay table rows (exact text, no column
    role). A row above it may be anything that is not data: key / value shaped, or figure-free (P1 structural
    closure: a long, figure-bearing, unfamiliar or column-zero parent no longer stops the label row being found). A
    row starting with a figure, or holding a figure outside the key / value shape, is data: nothing is re-headed.
    When the existing two-row join positively reads the label row under the row directly above it (`_joins`), that
    group row is returned (the joined parent-child header); otherwise the label row is returned and `_table`
    decides the row directly above it (`_header_groups`: context whose columns are withheld; never metadata).
    A narrow table is never re-headed. (DOCINT-P1: the metadata row used to be joined into a two-row header,
    'Currency S.No', and the serial column lost its role.)"""
    widest = 0
    for j, row in enumerate(rows[:8]):
        filled = [c for c in row if c.text]
        if not filled:
            continue
        if len(filled) >= 3 and widest and len(filled) > widest and not any(is_numeric(c.text) for c in filled)                 and header_confirmed([c.text for c in filled])                 and any(any(is_numeric(c.text) for c in r) for r in rows[j + 1:j + 6]):
            g = _context_row_above(rows, j)
            return g if g is not None and _joins(rows, g, j) else j
        if is_numeric(filled[0].text) or not (_key_value_shape(filled)
                                              or not any(is_numeric(c.text) for c in filled)):
            return None             # a data row: nothing is re-headed
        widest = max(widest, len(filled))
    return None


def _quality(rows: List[List[TableCell]], kind: str, header_row: Optional[int] = None) -> Dict[str, Any]:
    width = max((len(r) for r in rows), default=0)
    cells = sum(len(r) for r in rows)
    empty = sum(1 for r in rows for c in r if not c.text)
    ragged = sum(1 for r in rows if len(r) != width)
    empty_ratio = round(empty / cells, 3) if cells else 1.0
    status = "GOOD"
    if kind == "aligned" or ragged > max(1, len(rows) // 4) or empty_ratio > 0.5:
        status = "PARTIAL"
    if len(rows) < 2 or width < 2:
        status = "POOR"
    q = dict(status=status, ragged_rows=ragged, empty_ratio=empty_ratio, cells=cells,
             inferred_columns=(kind == "aligned"))
    if kind == "aligned":
        # Source-row accounting: every source line of the table is exactly one of these.
        head = _norm_header(c.text for c in rows[header_row] if c.text) if header_row is not None else None
        q["row_roles"] = ["header" if i == header_row else
                          "header_repeat" if head and i > header_row and
                          _norm_header(c.text for c in r if c.text) == head else _row_role(r)
                          for i, r in enumerate(rows)]
        # Completeness of the table's INTERPRETATION (raw source is always complete): rows whose
        # column placement or role is unproved are retained, counted and named here.
        unresolved = sum(1 for x in q["row_roles"] if x in ("unresolved", "sparse_review", "possible_header"))
        q["unresolved_rows"] = unresolved
        q["completeness"] = "PARTIAL" if unresolved else "COMPLETE"
    return q


def _row_role(row: List[TableCell]) -> str:
    filled = [c for c in row if c.text]
    if filled and all(c.review_reason == POSSIBLE_HEADER for c in filled):
        return "possible_header"
    if any(c.status == LAYOUT_INFERRED for c in filled):
        return "wrap"
    if filled and all(c.col < 0 for c in filled):
        return "unresolved"
    if any(c.status == "REQUIRES_REVIEW" for c in filled):
        return "sparse_review"
    return "data"


def _table(doc: Dict[str, Any], tid: str, kind: str, rows: List[List[TableCell]],
           page=None, sheet="", above: Optional[List[TableCell]] = None) -> ExtractedTable:
    t = ExtractedTable(table_id=tid, document=doc["name"], source_hash=doc["sha256"], kind=kind,
                       page=page, sheet=sheet, rows=rows)
    t.context_above = above     # the nearest preceding row of the SAME cell structure outside this block (rules 1.17)
    # A table whose first row the extractor left a CANDIDATE header only (contested in context) has no
    # authoritative header: its rows keep their exact text, their semantics stay unresolved.
    contested = bool(rows) and any(c.text for c in rows[0]) and all(
        c.review_reason == POSSIBLE_HEADER for c in rows[0] if c.text)
    h = None if contested else _detect_header(rows, kind)
    if h is not None and all(c.review_reason == POSSIBLE_HEADER for c in rows[h] if c.text) and any(
            c.text for c in rows[h]):
        h = None            # the row the detector would pick is a candidate only (document header context)
    t.header_row = h
    headers = t.header()
    # metadata lines above a header found below them keep their exact text and NO column label
    metadata = h if h is not None and h == _header_below_metadata(rows) else 0
    for i, row in enumerate(rows):
        for cell in row:
            cell.raw_text = cell.raw_text or cell.text
            if 0 <= cell.col < len(headers) and i >= metadata:
                cell.semantic_header = headers[cell.col]
    if kind != "aligned":           # aligned runs are qualified while anchoring (_aligned_rows)
        _qualify_rows(rows, t.header_row, kind)
    uncertain = _encoding_uncertain(doc, page, sheet)
    if uncertain:
        # P1 structural closure: the unit's character encoding is unproved, so its header wording, column mapping,
        # labels and even its delimiter / record boundaries rest on a decoding the file does not prove. Every cell
        # keeps its exact transcription; NO cell of the unit carries a semantic role (no reliable dependency
        # attribution exists between a numeric cell and the labels that give it meaning).
        for r in rows:
            for c in r:
                if c.text:
                    c.review_reason = c.review_reason or SOURCE_ENCODING_UNCERTAIN
    _semantic_authority(rows, t.header_row)
    groups = _header_groups(rows, h, above) if h is not None else []
    t.quality = _quality(rows, kind, t.header_row)
    if uncertain:
        t.quality["semantic_withheld"] = SOURCE_ENCODING_UNCERTAIN
    if metadata:
        t.quality["metadata_rows"] = [i for i in range(metadata) if any(c.text for c in rows[i])
                                      and not any(g["row"] == i for g in groups)]
    if groups:
        t.quality["header_groups"] = groups
    return t


def _encoding_uncertain(doc: Dict[str, Any], page, sheet: str) -> bool:
    return any("SOURCE_ENCODING_UNCERTAIN" in (p.get("flags") or []) for p in doc.get("pages") or []
               if p.get("page") == page and (p.get("sheet") or "") == (sheet or ""))


def _header_groups(rows: List[List[TableCell]], h: int,
                   above: Optional[List[TableCell]] = None) -> List[Dict[str, Any]]:
    """The parent / group header context of a table, kept with the exact source cells. JOINED: the header row IS the
    group row and the two-row join positively reads the label row under it (`_joins`), so every child column keeps
    its parent ('CGST Rate', 'SGST Amount'). UNRESOLVED (P1 structural closure): the row directly above the label row
    is header context that is not positively metadata (`_context_row_above`) -- a merged parent at column zero, two
    adjacent parents, a long or figure-bearing parent, a single caption-like cell, prose. Which columns it heads (and
    what it means for them) is unproved, so every cell below the header in a column it MAY head (`_context_cover`)
    keeps its exact text and is UNRESOLVED: never read as an item under the bare child label, its arithmetic
    withheld. A parent / child CANDIDATE label is shown only for a heading-shaped parent (GROUPED_HEADER_UNRESOLVED;
    an explicit merge proves the span it covers, never that prose spanning the columns heads them); otherwise the
    context is recorded without a fabricated label (HEADER_CONTEXT_UNRESOLVED). The context row itself is header context, never
    data (no column label of its own).

    Rules 1.17: blank rows never separate context. Where the label row is the first non-blank row of its block, the
    nearest preceding non-blank source row outside the block (`above`: the previous grid row of the sheet / CSV, the
    previous page line of a text table -- a plain line too, as one cell -- or the page line above a ruled PDF table)
    is decided by the same `_may_head` test; an unlocated table (`_UNLOCATED`) withholds every column. Such an
    EXTERNAL group has row None; its cells keep their own table / locator and are not modified here."""
    if h + 1 < len(rows) and _joins(rows, h, h + 1):
        parent = [c for c in rows[h] if c.text]
        return [dict(row=h, child_row=h + 1, status="JOINED",
                     cells=[dict(col=c.col, text=c.text, cell=c.ref.cell, line=c.ref.line, col_span=c.col_span)
                            for c in parent])]
    g = _context_row_above(rows, h)
    if g is not None:
        parent = [c for c in rows[g] if c.text]
        for c in parent:
            c.semantic_header, c.semantic_status = "", ""
    elif above == _UNLOCATED and not any(c.text for r in rows[:h] for c in r):
        width = max(len(r) for r in rows)
        for r in rows[h + 1:]:
            for c in r:
                if c.text:
                    c.review_reason = c.review_reason or HEADER_CONTEXT_UNRESOLVED
                    c.semantic_status = "UNRESOLVED"
        return [dict(row=None, child_row=h, status="UNRESOLVED", covered_columns=list(range(width)), external=True,
                     cells=[], reason="the table's position in its page text is not located: what precedes its label "
                                      "row is unknown, so every column's role is unresolved and its arithmetic "
                                      "withheld")]
    elif above and not any(c.text for r in rows[:h] for c in r) \
            and _may_head([c for c in above if c.text], [c for c in rows[h] if c.text]):
        parent = [c for c in above if c.text]
    else:
        return []
    cover = _context_cover(parent, max(len(r) for r in rows))
    child = {c.col: c.text for c in rows[h] if c.text}
    # a candidate parent / child label only for a heading-SHAPED parent: an explicit merge proves the span, never
    # that prose / an address / a 'Name: value' line spanning the columns is their heading (no fabricated label)
    labelled = {id(c): _group_label(c.text) for c in parent}
    for r in rows[h + 1:]:
        for c in r:
            if not c.text or c.col not in cover:
                continue
            p = cover[c.col]
            if labelled[id(p)]:
                c.candidate_header = "%s / %s" % (p.text, child[c.col]) if child.get(c.col) else p.text
                c.review_reason = c.review_reason or GROUPED_HEADER_UNRESOLVED
            else:
                c.candidate_header = c.candidate_header or child.get(c.col, "")
                c.review_reason = c.review_reason or HEADER_CONTEXT_UNRESOLVED
            c.semantic_status = "UNRESOLVED"
    return [dict(row=g, child_row=h, status="UNRESOLVED", covered_columns=sorted(cover), external=g is None,
                 cells=[dict(col=c.col, text=c.text, cell=c.ref.cell, line=c.ref.line, col_span=c.col_span,
                             candidate_parent_label=labelled[id(c)]) for c in parent],
                 reason="a row directly above the label row is not positively metadata; the columns it may head and "
                        "what it means for them are unproved, so those columns' roles are unresolved and their "
                        "arithmetic withheld")]


# Row-level structural doubts that withdraw a cell's SEMANTIC placement (its text stays exact).
CELL_COUNT_DIFFERS = "CELL_COUNT_DIFFERS"
BELOW_POSSIBLE_HEADER = "BELOW_POSSIBLE_HEADER"
UNRESOLVED_SEMANTIC_REASONS = frozenset({"POSSIBLE_HEADER", BELOW_POSSIBLE_HEADER, CELL_COUNT_DIFFERS,
                                         GROUPED_HEADER_UNRESOLVED, HEADER_CONTEXT_UNRESOLVED,
                                         SOURCE_ENCODING_UNCERTAIN})


def _qualify_rows(rows: List[List[TableCell]], header_row: Optional[int], kind: str) -> None:
    """Delimited / native tables get the same semantic safety as aligned runs: a cell separator proves
    physical cell boundaries, never which header a cell belongs to.
      * a delimited row whose cell count differs from its header (`CELL_COUNT_DIFFERS`): positions
        cannot be paired with header columns;
      * an all-text row after data rows that does not repeat the header and puts text under a column
        the rows above fill with numbers (`POSSIBLE_HEADER`): data or a new header is unproved, and
        every row below it (`BELOW_POSSIBLE_HEADER`) is not read under the old header. A repeat of the
        original header re-establishes it."""
    if header_row is None:
        return
    head = rows[header_row]
    head_n = _norm_header(c.text for c in head if c.text)
    numeric_cols, below = set(), False
    for r in rows[header_row + 1:]:
        filled = [c for c in r if c.text]
        if not filled:
            continue
        texts = [c.text for c in filled]
        if _norm_header(texts) == head_n:
            below = False
            continue
        if kind in ("pipe", "markdown") and len(r) != len(head):
            for c in filled:
                c.status, c.review_reason = "REQUIRES_REVIEW", c.review_reason or CELL_COUNT_DIFFERS
            continue
        if below:
            for c in filled:
                c.review_reason = c.review_reason or BELOW_POSSIBLE_HEADER
            continue
        if (len(filled) >= 2 and not any(is_numeric(x) for x in texts)
                and len({x.casefold() for x in texts}) == len(texts)
                and numeric_cols and any(c.col in numeric_cols for c in filled)):
            for c in filled:
                c.status, c.review_reason = "REQUIRES_REVIEW", POSSIBLE_HEADER
            below = True
            continue
        numeric_cols |= {c.col for c in filled if is_numeric(c.text)}


def _semantic_authority(rows: List[List[TableCell]], header_row: Optional[int]) -> None:
    """Semantic AUTHORITY is `semantic_status` (+ `review_reason`), separate from the physical column label
    a cell sits under. `candidate_header` always keeps that label. A cell whose ROW role is unproved (a
    possible header, a row below one) keeps the physical label in `semantic_header` (its column position
    is exact) but is UNRESOLVED; a cell whose column PAIRING is unproved (a delimited row whose cell count
    differs from its header) has an EMPTY `semantic_header`. Consumers (invoice roles, GEF projection)
    read authority, never the bare label.

    Below an unproved label row (POSSIBLE_HEADER that the vocabulary confirms), two readings are retained and
    NEITHER is authoritative: `semantic_header` names that NEAREST label row above the cell (the candidate) and
    `candidate_header` keeps the established header's label (the alternative); `semantic_status` stays
    UNRESOLVED."""
    possible: Dict[int, str] = {}
    for r in rows:
        if any(c.text and c.review_reason == "POSSIBLE_HEADER" for c in r):
            # only a row the label vocabulary confirms is a candidate header; a value row ('TextStock |
            # Available') leaves the established label as the nearest label row
            possible = {c.col: c.text for c in r if c.text and c.col >= 0} \
                if header_confirmed([c.text for c in r if c.text]) else {}
            continue
        for c in r:
            if c.text and c.review_reason == BELOW_POSSIBLE_HEADER and c.col in possible:
                c.candidate_header = c.semantic_header or c.candidate_header
                c.semantic_header, c.semantic_status = possible[c.col], "UNRESOLVED"
    for r in rows:
        for c in r:
            if not c.semantic_header or (c.review_reason == BELOW_POSSIBLE_HEADER and c.semantic_status == "UNRESOLVED"):
                continue
            c.candidate_header = c.semantic_header
            if c.review_reason == CELL_COUNT_DIFFERS:
                c.semantic_header, c.semantic_status = "", "UNRESOLVED"
            elif c.review_reason in UNRESOLVED_SEMANTIC_REASONS:
                c.semantic_status = "UNRESOLVED"
            elif c.status != "SOURCE_EXACT":
                c.semantic_status = "REVIEW"
            else:
                c.semantic_status = "SUPPORTED"


def _merged_spans(ranges: Sequence[str]) -> Dict[str, int]:
    """{top-left cell: columns} of a sheet's explicit merged ranges ('A4:E4' -> {'A4': 5})."""
    out = {}
    for rg in ranges:
        m = re.fullmatch(r"\$?([A-Z]+)\$?(\d+):\$?([A-Z]+)\$?\d+", str(rg).upper())
        if m:
            a, b = (sum((ord(ch) - 64) * 26 ** i for i, ch in enumerate(reversed(x))) for x in (m.group(1), m.group(3)))
            out["%s%s" % (m.group(1), m.group(2))] = abs(b - a) + 1
    return out


def _grid_spans(method: str, row, merged: Dict[str, int]) -> List[Optional[int]]:
    """The proved column span of each grid cell (TableCell.col_span): xlsx an explicit merge, else 1; csv always 1 (a
    CSV field cannot span); docx the run of positions one physical cell repeats (a merged cell keeps one physical id);
    ruled PDF table the run of None positions pdfplumber leaves after a merged cell. Unknown -> None."""
    n = len(row)
    if method == "xlsx":
        return [merged.get(ref, 1) for ref, _ in row]
    if method == "csv":
        return [1] * n
    out: List[Optional[int]] = [None] * n
    if method in ("docx", "pdf_table"):
        for i, (ref, v) in enumerate(row):
            k = i + 1
            if method == "docx":
                while k < n and row[k][0] == ref:
                    k += 1
            else:
                while k < n and row[k][1] is None:
                    k += 1
            out[i] = k - i
    return out


# ── structured grids ─────────────────────────────────────────────────────────
def _grid_tables(doc: Dict[str, Any], grid: Dict[str, Any], start: int) -> List[ExtractedTable]:
    """grid rows: [[(cell_ref, value), ...]] in source order (a None row = blank row)."""
    out, block, n = [], [], start
    prev, above = None, None        # the previous non-blank grid row / the one before the current block (rules 1.17)
    method = grid.get("kind", "")
    ref_method = grid.get("method") or method

    def flush():
        nonlocal n, block
        if len([r for r in block if any(c.text for c in r)]) >= 2:
            n += 1
            tid = ("s%d" % n if method in ("xlsx", "csv") else "p%st%d" % (grid.get("page"), n) if method == "pdf_table"
                   else "t%d" % n)
            for r in block:
                for c in r:
                    c.ref.table_id = tid
            ctx = above
            if method == "pdf_table" and ctx is None:
                ctx = _grid_above(doc, grid, block)     # the ruled table's own page text (rules 1.17)
            t = _table(doc, tid, method, block, grid.get("page"), grid.get("sheet", ""), ctx)
            # spreadsheet structure kept beside the cached values (DOCINT-P1): formula TEXT (never evaluated) and
            # the sheet's merged ranges
            refs = {c.ref.cell for r in block for c in r}
            formulas = {k: v for k, v in (grid.get("formulas") or {}).items() if k in refs}
            if formulas:
                t.quality["formulas"] = formulas
            if grid.get("merged_ranges"):
                t.quality["sheet_merged_ranges"] = list(grid["merged_ranges"])
            out.append(t)
        block = []

    merged = _merged_spans(grid.get("merged_ranges") or [])
    for rno, row in enumerate(grid["rows"], start=1):
        if not row or all(_cell_text(v) == "" for _, v in row):
            if method in ("xlsx", "csv", "pdf_table"):
                flush()
            continue
        cells = []
        # a CSV record's explicit trailing empty fields stay in the native grid (and its row_widths); the table
        # reads a CSV record through its last filled field exactly as the P1 reader handed it over (P1 closure:
        # structure retained in the source representation, never a reason to re-segment a table). Other grids
        # are unchanged (the xlsx loader already ends a row at its last filled cell).
        while method == "csv" and row and _cell_text(row[-1][1]) == "" and row[-1][0] not in grid.get("printed_cells", {}):
            row = row[:-1]
        spans = _grid_spans(method, row, merged)
        for cno, (ref, v) in enumerate(row, start=1):
            txt = grid.get("printed_cells", {}).get(ref, _cell_text(v))
            src_row = grid.get("row_numbers", [None] * len(grid["rows"]))[rno - 1] or rno
            cells.append(TableCell(row=len(block), col=cno - 1, text=txt, value=v,
                                   number_format=grid.get("number_formats", {}).get(ref, grid.get("default_number_format", "")),
                                   source_value_type=type(v).__name__,
                                   status="REQUIRES_REVIEW" if ref in grid.get("review_cells", []) else "SOURCE_EXACT",
                                   ref=SourceRef(document=doc["name"], source_hash=doc["sha256"], method=ref_method,
                                                 page=grid.get("page"), sheet=grid.get("sheet", ""), row=src_row,
                                                 column=cno, cell=ref, source_cell=ref,
                                                 logical_document_position=grid.get("logical_document_position"),
                                                 page_kind="PHYSICAL" if method == "pdf_table" else "LOGICAL",
                                                 verified_page=grid.get("page") if method == "pdf_table" else None,
                                                 excerpt=txt[:120]), col_span=spans[cno - 1]))
        if not block:
            above = prev
        block.append(cells)
        prev = cells
    flush()
    return out


# ── text tables ──────────────────────────────────────────────────────────────
def _text_cells(doc, page, method, lno, values: Sequence[str], rowi: int) -> List[TableCell]:
    return [TableCell(row=rowi, col=i, text=_cell_text(v), raw_text=str(v),
                      ref=SourceRef(document=doc["name"], source_hash=doc["sha256"], method=method, page=page,
                                    line=lno, row=rowi + 1, column=i + 1, excerpt=_cell_text(v)[:120]))
            for i, v in enumerate(values)]


def _html_tables(doc, page, method, text) -> List[tuple]:
    out = []
    for m in _HTML_TABLE.finditer(text):
        lno = text.count("\n", 0, m.start()) + 1
        rows, pending = [], {}      # pending: column -> rows a rowspan still covers
        declared = False            # the first row is DECLARED a header: every one of its cells is a <th>
        for r in _HTML_ROW.finditer(m.group(0)):
            vals, col, spans = [], 0, []
            kinds = [c.group(1).lower() for c in _HTML_CELL.finditer(r.group(1))]

            def fill():
                nonlocal col
                while pending.get(col, 0) > 0:      # a cell spanning down from a row above
                    pending[col] -= 1
                    vals.append("")
                    spans.append(None)
                    col += 1

            for c in _HTML_CELL.finditer(r.group(1)):
                fill()
                attrs = c.group(2) or ""
                cs = re.search(r"colspan\s*=\s*['\"]?(\d+)", attrs, re.I)
                rs = re.search(r"rowspan\s*=\s*['\"]?(\d+)", attrs, re.I)
                span = int(cs.group(1)) if cs else 1
                for k in range(span):
                    vals.append(html.unescape(_TAG.sub(" ", c.group(3))) if k == 0 else "")
                    spans.append(span if k == 0 else None)      # an explicit colspan is a proved span
                    if rs and int(rs.group(1)) > 1:
                        pending[col] = int(rs.group(1)) - 1
                    col += 1
            fill()
            if any(_cell_text(v) for v in vals):
                if not rows:
                    declared = bool(kinds) and all(k == "h" for k in kinds)
                cells = _text_cells(doc, page, method, lno, vals, len(rows))
                for c, sp in zip(cells, spans):
                    c.col_span = sp
                rows.append(cells)
        if rows:
            out.append((rows, declared))
    return out


def _line_tables(doc, page, method, text) -> List[tuple]:
    """(kind, rows, declared) for markdown / pipe-joined / aligned runs of >= 2 lines; `declared` is True only when
    the first row carries a markdown header rule (an independent, printed header declaration)."""
    lines = _HTML_TABLE.sub(lambda m: "\n" * m.group(0).count("\n"), text).splitlines()
    out, i = [], 0
    page_header = None      # (anchors, texts) of the last aligned header on this page
    pipe_width = None       # cell count of the last pipe / markdown table on this page
    pipe_head = None        # (width, normalised header, has data rows, header texts) of that table
    contest = None          # header texts an aligned run was split from at a same-width label row
    prev_aligned = []       # rows of the last aligned table on this page (the established schema)
    while i < len(lines):
        ln = lines[i]
        if ln.count("|") >= 2 or (ln.count("|") >= 1 and " | " in ln):
            run = []
            while i < len(lines) and (lines[i].count("|") >= 2 or " | " in lines[i]):
                run.append((i + 1, lines[i]))
                i += 1
            md = any(_MD_SEP.match(x) for _, x in run)
            body_lines = [x.strip() for _, x in run if not _MD_SEP.match(x)]
            # Framing is a property of the RUN, never of one row: an outer '|' is framing only when
            # every row of the run prints it. Otherwise a leading / trailing '|' separates an EMPTY
            # edge cell, so a row missing its first value can never shift its figures one role left.
            left = bool(body_lines) and all(b.startswith('|') for b in body_lines)
            right = bool(body_lines) and all(b.endswith('|') for b in body_lines)
            rows, ruled, ruled_lines = [], set(), set()
            for n_, (lno, x) in enumerate(run):
                if _MD_SEP.match(x):
                    continue
                if n_ + 1 < len(run) and _MD_SEP.match(run[n_ + 1][1]):
                    ruled.add(len(rows))        # a markdown header rule follows this row
                    ruled_lines.add(lno)
                body = x.strip()
                if left:
                    body = body[1:]
                if right and body.endswith('|'):
                    body = body[:-1]
                parts = body.split('|')  # edge blanks inside the framing are cells
                rows.append(_text_cells(doc, page, method, lno, parts, len(rows)))
            # Segmentation: a confirmed label row printed after data rows starts a NEW block. Its header
            # IDENTITY needs structure, never vocabulary alone (label words occur in ordinary item / stock /
            # equipment data: 'Replacement | Repair | Stock'): see the contest below.
            blocks, cur = [], []
            for ri_, r in enumerate(rows):
                texts = [c.text for c in r if c.text]
                if cur and any(is_numeric(c.text) for rr in cur[1:] for c in rr) and header_confirmed(texts) \
                        and _norm_header(texts) != _norm_header(c.text for c in cur[0] if c.text):
                    blocks.append(cur)
                    cur = []
                for c in r:
                    c.row = len(cur)
                    c.ref.row = len(cur) + 1
                cur.append(r)
            blocks.append(cur)
            for bi_, rows in enumerate(blocks):
                # One pipe row after a break is still a row when this page already printed a pipe
                # table of the same width (a blank line inside a table never discards its rows).
                if len(rows) >= 2 or (len(rows) == 1 and pipe_width == len(rows[0])):
                    first = [c.text for c in rows[0] if c.text]
                    # Header identity needs STRUCTURE: an all-text first row of the SAME width as this
                    # page's established pipe table (which has data rows), differing from its header, with no
                    # markdown header rule under it -- after a break or inside the run -- is a CANDIDATE
                    # header only: data or a new header is unproved (a different width or a rule supports it).
                    if pipe_head and len(rows[0]) == pipe_head[0] and pipe_head[2] and len(first) >= 2 \
                            and not any(is_numeric(x) for x in first) and _norm_header(first) != pipe_head[1] \
                            and rows[0][0].ref.line not in ruled_lines:
                        _contest(rows, pipe_head[3])
                    out.append(("markdown" if md else "pipe", rows, rows[0][0].ref.line in ruled_lines))
                    pipe_width = len(rows[0])
                    heads = [c.text for c in rows[0]]
                    if not any(is_numeric(x) for x in heads if x) and not any(
                            c.review_reason == POSSIBLE_HEADER for c in rows[0]):
                        pipe_head = (len(rows[0]), _norm_header(x for x in heads if x),
                                     any(is_numeric(c.text) for r in rows[1:] for c in r), heads, rows)
            continue
        parts = _parts(ln)
        # A run opens on >= 3 cells, on a confirmed two-column label row, or on a two-cell row
        # that anchors to this page's established header (a row after a break).
        if len(parts) >= 3 or (len(parts) == 2 and (header_like(parts) or (
                page_header is not None and _row_follows(ln, page_header[0])))):
            # Segmentation only: which source lines belong to this table. Column alignment and
            # semantic roles are decided later (_aligned_rows / the analysers), so a line whose
            # columns cannot be proved never ends the table in front of rows that can.
            run, pending_contest, contest = [], contest, None
            while i < len(lines):
                ps = _parts(lines[i])
                head = _header_anchors(run)
                anchors = head if head is not None else (page_header[0] if page_header else None)
                if len(ps) >= 2:
                    # Header identity: an all-text line after data rows whose text differs
                    # from the established header is a NEW header, whatever its geometry --
                    # identical column positions never make two headers the same columns.
                    if run and _new_header(ps, run, head):
                        # segmentation only: whether this label row is a header is decided by structure
                        if head is not None and len(ps) == len(head):
                            contest = [m.group() for m in head]
                        break
                    run.append((i + 1, ps, lines[i], None))
                    i += 1
                    continue
                # tables 1.20 (D-002): blank layout lines between anchored rows are spacing, never a table end --
                # the next non-blank line stays in the table only when it anchors to these columns (a figure row).
                if not ps and run and anchors is not None:
                    j = i
                    while j < len(lines) and not lines[j].strip():
                        j += 1
                    ahead = anchors
                    if len(run) == 1 and head is not None and j < len(lines):
                        # a header line alone so far: its columns are tested against the contiguous rows below the blank
                        la, k = [], j
                        while k < len(lines) and len(_parts(lines[k])) >= 2 and len(la) < 8:
                            la.append((k + 1, _parts(lines[k]), lines[k], None))
                            k += 1
                        ahead = _split_header(_spans(run[0][2]), run + la) or anchors
                    if j < len(lines) and len(_parts(lines[j])) >= 2 and _row_follows(lines[j], ahead) \
                            and not _new_header(_parts(lines[j]), run, head):
                        i = j
                        continue
                # Short line(s) followed by an anchored row of this table stay in the table:
                # a wrap when it provably continues a text column of the row above, otherwise
                # unresolved source evidence (UNRESOLVED_LINE). A short line followed by
                # anything else (footer, prose, blank) ends the table.
                j, cols = i, []
                while j < len(lines) and anchors is not None and len(_spans(lines[j])) == 1:
                    col = _wrap_col(lines[j], run, anchors, head is not None)
                    cols.append(UNRESOLVED_LINE if col is None else col)
                    j += 1
                if cols and j < len(lines) and _row_follows(lines[j], anchors):
                    run += [(i + 1 + k, _parts(lines[i + k]), lines[i + k], cols[k]) for k in range(len(cols))]
                    i = j
                    continue
                break
            numeric = any(any(is_numeric(p) for p in ps) for _, ps, _, _ in run)
            # A lone row is still a table row when it anchors to this page's established header
            # (a row after a break, a narrative line or an unresolved row is never discarded).
            lone = len(run) == 1 and page_header is not None and _row_follows(run[0][2], page_header[0])
            # A wholly text register is a table only under a confirmed label row whose columns
            # every following line anchors to.
            text_table = (not numeric and len(run) >= 2 and header_like(run[0][1]) and all(
                w is not None or _anchor(_spans(raw), _spans(run[0][2])) is not None for _, _, raw, w in run[1:]))
            # Two cells are a table only under a confirmed label row or an established header.
            wide = len(run[0][1]) >= 3 or header_like(run[0][1]) or page_header is not None
            if (len(run) >= 2 or lone) and (numeric or text_table) and wide:
                arows = _aligned_rows(doc, page, method, run, page_header)
                if not pending_contest and page_header is not None and _header_anchors(run) is not None \
                        and any(is_numeric(c.text) for r in prev_aligned[1:] for c in r) \
                        and _norm_header(run[0][1]) != _norm_header(page_header[1]):
                    pending_contest = page_header[1]     # after a break: the same contest as inside a run
                if pending_contest and _header_anchors(run) is not None and len(run[0][1]) == len(pending_contest):
                    # A label row at the SAME column count as the header it follows: data or a new header is
                    # unproved -- a candidate table head, never an authoritative one, whatever its geometry.
                    _contest(arows, pending_contest)
                out.append(("aligned", arows, False))
                prev_aligned = arows
                h_ = _header_anchors(run)
                if h_ is not None:
                    page_header = (h_, [m.group() for m in h_])
            elif len(run) > 1:
                # tables 1.20 (D-002): a run that is NOT a table never consumes the lines after its first -- a
                # double-spaced title ('PURCHASE  ORDER') must not swallow the real header line below it
                i = run[0][0]
            continue
        contest = None          # the label row did not open a run: nothing to contest
        i += 1
    return out


# ── aligned text: header anchors, wrapped descriptions, sparse rows ──────────
def _parts(raw: str) -> List[str]:
    return [p for p in _ALIGN_SPLIT.split(raw.strip()) if p]


def _spans(raw: str) -> List[Any]:
    """Token spans keep the whitespace that carries column identity."""
    return list(re.finditer(r"\S+(?: \S+)*", raw))


def _header_anchors(run) -> Optional[List[Any]]:
    """The run's own header spans: its first line, when that line is all text."""
    if run and run[0][3] is None and not any(is_numeric(p) for p in run[0][1]):
        spans = _spans(run[0][2])
        return _split_header(spans, run) or spans
    return None


class _Span:
    """A header span cut from a wider printed span (same interface as a regex match)."""
    split = True

    def __init__(self, text: str, start: int):
        self._t, self._s = text, start

    def start(self) -> int:
        return self._s

    def end(self) -> int:
        return self._s + len(self._t)

    def group(self) -> str:
        return self._t


HEADER_SPLIT = "HEADER_SPLIT_AT_DATA_COLUMNS"


def _split_header(spans, run) -> Optional[List[Any]]:
    """tables 1.20 (D-002): a layout line glues two header labels with ONE space ('Item Code Description') while the
    data rows print one more column. The header span is cut only at a word that starts EXACTLY where a column starts
    in EVERY fullest data row (the rows of the largest token count), and only when each of them then anchors to the
    cut header in every column; a single such row proves the cut only when every one of its tokens starts or ends
    exactly on a cut header column (strict alignment). Otherwise the printed spans stand (columns unproved, as before)."""
    rows = [_spans(raw) for _, ps, raw, w in run[1:] if w is None and any(is_numeric(p) for p in ps)]
    n = max((len(r) for r in rows), default=0)
    data = [r for r in rows if len(r) == n]          # the fullest rows (a sparse total row proves no column)
    if not data or n <= len(spans):
        return None
    strict = len(data) == 1      # ONE row proves a cut only when every token starts or ends exactly on a header column
    starts = set.intersection(*[{t.start() for t in r} for r in data])
    out: List[Any] = []
    for s in spans:
        text, base = s.group(), s.start()
        cuts = [m.start() for m in re.finditer(r"(?<= )\S", text) if base + m.start() in starts]
        if not cuts:
            out.append(s)
            continue
        for a, b in zip([0] + cuts, cuts + [len(text)]):
            out.append(_Span(text[a:b].rstrip(), base + a))
    if len(out) != len(data[0]) or any(_anchor(r, out) is None or len(_anchor(r, out)) != len(out) for r in data):
        return None
    if strict and not all(t.start() == a.start() or t.end() == a.end() for t, a in zip(data[0], out)):
        return None
    return out


def _anchor(tokens, anchors) -> Optional[Dict[int, int]]:
    """{header column: token index} when EVERY token falls in exactly one free header column
    (same start / same end, else strictly inside the gap between its neighbours); else None."""
    mapped: Dict[int, int] = {}
    for ti, token in enumerate(tokens):
        cand = [j for j, a in enumerate(anchors) if token.start() == a.start() or token.end() == a.end()]
        if not cand:
            # Header spans bound a column even when numeric values are wider or right-aligned differently.
            cand = [j for j in range(len(anchors))
                    if (j == 0 or token.start() > anchors[j - 1].end())
                    and (j + 1 == len(anchors) or token.end() < anchors[j + 1].start())]
        if len(cand) != 1 or cand[0] in mapped:
            return None
        # A token printed across another header's own span belongs to neither column provably.
        if any(k != cand[0] and token.start() < a.end() and token.end() > a.start() for k, a in enumerate(anchors)):
            return None
        mapped[cand[0]] = ti
    return mapped


def _region(pos: int, anchors) -> int:
    """The header column whose region [its start, the next column's start) holds pos; -1 before the first."""
    col = -1
    for j, a in enumerate(anchors):
        if pos >= a.start():
            col = j
    return col


UNRESOLVED_LINE = -1        # run marker: a source line kept as unresolved table evidence
# Review reason of an all-text row printed after data rows that neither repeats the header nor
# is a confirmed label row, with text under a column the rows above fill with numbers: its text
# and position are exact, whether it is data or a new header is unproved.
POSSIBLE_HEADER = "POSSIBLE_HEADER"


def _possible_header(ps, k, run, head) -> bool:
    if k == 0 or head is None or len(ps) < 2 or any(is_numeric(p) for p in ps):
        return False
    if _norm_header(ps) == _norm_header(m.group() for m in head):
        return False
    numeric_cols = set()
    for _, rps, raw, w in run[:k]:
        if w is None and any(is_numeric(p) for p in rps):
            m = _anchor(_spans(raw), head)
            if m:
                numeric_cols |= {j for j, ti in m.items() if is_numeric(_spans(raw)[ti].group())}
    if len({_cell_text(p).casefold() for p in ps}) != len(ps):
        return False        # repeated text ('pending pending') is a data row, never a header
    m = _anchor(_spans(run[k][2]), head)
    return bool(numeric_cols) and m is not None and any(j in numeric_cols for j in m)


def _contest(rows, established) -> None:
    """A same-width label row after an established table with data is a CANDIDATE header only: its row is
    POSSIBLE_HEADER, the rows below BELOW_POSSIBLE_HEADER, every cell UNRESOLVED with the established label
    kept as `candidate_header`. Vocabulary, changed column geometry (spacing / alignment) and a data-type change
    below it ('AX-713' -> '98142') are SUPPORTING observations only -- alone or together they never confirm
    header identity: a shifted material data row prints exactly those. A header after data is confirmed only by
    independent structure decided upstream: a repeat of the established header, a markdown header rule, a
    native grid header, or a different cell count (a new table, never this contest)."""
    for k, r in enumerate(rows):
        for c in r:
            if c.text:
                c.candidate_header = established[c.col] if 0 <= c.col < len(established) else ""
                c.semantic_status = "UNRESOLVED"
                if k == 0:
                    c.status, c.review_reason = "REQUIRES_REVIEW", POSSIBLE_HEADER
                else:
                    c.review_reason = c.review_reason or BELOW_POSSIBLE_HEADER


def _norm_header(texts) -> List[str]:
    return [re.sub(r"\s+", " ", str(t)).strip().casefold() for t in texts]


def _new_header(ps: List[str], run, head) -> bool:
    """An all-text line after this run's data rows that does not repeat the run's own header
    text AND is a confirmed label row (`header_like`). Geometry is deliberately not consulted:
    a different header at the same column positions heads different columns. An all-text line
    that is NOT confirmed stays in this table as a POSSIBLE_HEADER row (review): it never takes
    over the semantics of the rows below it."""
    if len(ps) < 2 or any(is_numeric(p) for p in ps):
        return False
    if not any(any(is_numeric(p) for p in r[1]) for r in run if r[3] is None):
        return False
    if head is not None and _norm_header(ps) == _norm_header(m.group() for m in head):
        return False
    return header_confirmed(ps)


def _wrap_col(raw: str, run, anchors, has_header: bool = True) -> Optional[int]:
    """The text column a single-token line continues, or None. The token must be text, start
    inside one header column, and that column must hold text in the last data row above."""
    toks = _spans(raw)
    if len(toks) != 1 or is_numeric(toks[0].group()) or '\t' in raw:
        return None
    col = _region(toks[0].start(), anchors)
    if col < 0:
        return None
    # A wrapped cell may overhang into its neighbour's column, never across two or more
    # further columns: a line spanning the table is a line of its own (narrative, a note).
    if col + 2 < len(anchors) and toks[0].end() > anchors[col + 2].start():
        return None
    first = 1 if has_header else 0
    last = next((run[k] for k in range(len(run) - 1, first - 1, -1) if run[k][3] is None), None)
    if last is None:
        return None
    m = _anchor(_spans(last[2]), anchors)
    if m is None or col not in m:
        return None
    above = _spans(last[2])[m[col]].group()
    return None if is_numeric(above) else col


def _row_follows(raw: str, anchors) -> bool:
    toks = _spans(raw)
    return len(toks) >= 2 and any(is_numeric(t.group()) for t in toks) and _anchor(toks, anchors) is not None


def _aligned_rows(doc, page, method, run, page_header) -> List[List[TableCell]]:
    head = _header_anchors(run)
    anchors, texts = (head, [m.group() for m in head]) if head is not None else (page_header or (None, None))
    data = [r for r in run if r[3] is None]
    # Without a header, ordinal columns need every row to print the same token count at the
    # same character boundaries; otherwise no precise column is claimed.
    ordinal = anchors is None and len({len(_spans(r[2])) for r in data}) == 1 and all(
        all(t.start() == a.start() or t.end() == a.end() for t, a in zip(_spans(r[2]), _spans(data[0][2])))
        for r in data)
    width = len(anchors) if anchors is not None else len(_spans(run[0][2]))
    rows: List[List[TableCell]] = []
    logical = None
    below_possible = False
    for k, (lno, ps, raw, wrap) in enumerate(run):
        tokens = head if k == 0 and head is not None else _spans(raw)
        cells = _text_cells(doc, page, method, lno, [m.group() for m in tokens], k)
        if k == 0 and head is not None:
            for c, t in zip(cells, tokens):
                if getattr(t, "split", False):          # a label cut by data-column alignment: a layout inference
                    c.status, c.review_reason = LAYOUT_INFERRED, HEADER_SPLIT
        if wrap == UNRESOLVED_LINE:
            # Kept as source evidence: neither its column nor the row it belongs to is proved.
            for c in cells:
                c.col, c.ref.column, c.status = -1, None, "REQUIRES_REVIEW"
        elif wrap is not None:
            # Continuation of the logical row above: its column is a layout inference.
            cell = cells[0]
            cells = []
            for j in range(width):
                c = cell if j == wrap else _text_cells(doc, page, method, lno, [''], k)[0]
                c.col, c.ref.column, c.status = j, j + 1, LAYOUT_INFERRED
                c.logical_row = logical
                if texts:
                    c.semantic_header = texts[j]
                cells.append(c)
        elif '\t' in raw:
            # A tab is a delimiter; consecutive tabs represent blanks.
            cells = _text_cells(doc, page, method, lno, raw.split('\t'), k)
            logical = k
        elif k == 0 and head is not None:
            logical = k                     # the header row defines the anchors
        elif anchors is None:
            if not ordinal:
                for c in cells:
                    c.col, c.ref.column, c.status = -1, None, "REQUIRES_REVIEW"
            logical = k
        else:
            mapped = _anchor(tokens, anchors)
            if mapped is not None:
                full = []
                for j in range(width):
                    c = cells[mapped[j]] if j in mapped else _text_cells(doc, page, method, lno, [''], k)[0]
                    c.col, c.ref.column = j, j + 1
                    if head is None and texts:
                        c.semantic_header = texts[j]
                    full.append(c)
                cells = full
                if len(ps) != width or len(mapped) != width:
                    for c in cells:
                        c.status = "REQUIRES_REVIEW"
                if _possible_header(ps, k, run, head):
                    for c in cells:
                        if c.text:
                            c.status, c.review_reason = "REQUIRES_REVIEW", POSSIBLE_HEADER
                    below_possible = True
                elif below_possible:
                    for c in cells:
                        if c.text and not c.review_reason:
                            c.review_reason = "BELOW_POSSIBLE_HEADER"
            else:
                for c in cells:
                    c.col, c.ref.column, c.status = -1, None, "REQUIRES_REVIEW"
            logical = k
        for c, token in zip([c for c in cells if c.text], tokens):
            c.ref.character_start, c.ref.character_end = token.start(), token.end()
        rows.append(cells)
    return rows


def extract_tables(doc: Dict[str, Any]) -> List[ExtractedTable]:
    """Every table of one loaded document (`loader.load_document` shape), in source order."""
    tables: List[ExtractedTable] = []
    declared_of: List[bool] = []
    grid_pages = set()
    merges_of: Dict[str, List[str]] = {}       # P2.1: a grid table's native merged ranges (by table id)
    for g in doc.get("grids") or []:
        new = _grid_tables(doc, g, len(tables))
        tables += new
        declared_of += [False] * len(new)
        grid_pages.add((g.get("page"), g.get("sheet", "")))
        for t in new:
            merges_of[t.table_id] = list(g.get("merged_ranges") or [])
    for p in doc.get("pages") or []:
        if (p.get("page"), p.get("sheet", "")) in grid_pages or p.get("structured"):
            continue
        text, method = str(p.get("text") or ""), str(p.get("method") or "")
        found = [("html", r, d) for r, d in _html_tables(doc, p.get("page"), method, text)]
        found += _line_tables(doc, p.get("page"), method, text)
        located = text      # the text a table's line refs were read from (its preceding line is located in it)
        if not found and p.get("layout_text"):      # native PDF: columns keep their spacing here
            found = [f for f in _line_tables(doc, p.get("page"), method, p["layout_text"]) if f[0] == "aligned"]
            located = p["layout_text"]
        elif found and p.get("layout_text") and all(f[0] == "aligned" for f in found):
            # tables 1.20 (D-002): the plain text layer collapses column spacing, so an aligned reading of it can lose a
            # table's header and total rows; the layout reading of the same page is kept when it captures MORE source
            # rows (row coverage decides, never vocabulary)
            lay = [f for f in _line_tables(doc, p.get("page"), method, p["layout_text"]) if f[0] == "aligned"]
            if sum(len(f[1]) for f in lay) > sum(len(f[1]) for f in found):
                found, located = lay, p["layout_text"]
        for kind, rows, declared in found:
            tid = "p%st%d" % (p.get("page"), len(tables) + 1)
            for r in rows:
                for c in r:
                    if kind in ("pipe", "markdown"):
                        c.col_span = 1          # a delimited field cannot span columns
                    c.ref.table_id = tid
                    c.ref.cell = "%sr%dc%d" % (tid, c.row + 1, c.col + 1) if c.col >= 0 else ""
            tables.append(_table(doc, tid, kind, rows, p.get("page"),
                                 above=_line_above(doc, p.get("page"), method, located, kind, rows)))
            declared_of.append(declared)
    # RESTRICTION C: the document header context is applied in SOURCE order (page, then first located line; a
    # grid's rows by page), never in extraction order -- an HTML table found first on a page but printed after a
    # pipe table with data is "after data". Table ids keep their extraction order.
    def pos(i):
        t = tables[i]
        lines = [c.ref.line for r in t.rows for c in r if c.ref.line is not None]
        return (t.page or 0, min(lines) if lines else 0, i)
    context = dict(data=False, heads=set())
    for i in sorted(range(len(tables)), key=pos):
        tables[i] = _header_context(doc, tables[i], declared_of[i], context)
    for t in tables:
        hh = header_hierarchy(t, merges_of.get(t.table_id, ()))
        if hh:
            t.quality["header_hierarchy"] = hh
    return tables


# ── P2.1 hierarchical header structure (structure only, never a role or an authority) ─────────────────────────────
HH_ESTABLISHED = "ESTABLISHED"        # a native merge / explicit span covers the column (structure printed by the file)
HH_CANDIDATE = "CANDIDATE"            # alignment / carry suggests it; no native structure establishes it
HH_UNRESOLVED = "UNRESOLVED"
_A1 = re.compile(r"^\$?([A-Z]+)\$?(\d+)$")


def _a1(ref: str) -> Optional[tuple]:
    m = _A1.match(str(ref or "").upper())
    if not m:
        return None
    return sum((ord(ch) - 64) * 26 ** i for i, ch in enumerate(reversed(m.group(1)))), int(m.group(2))


def merge_bounds(ranges: Sequence[str]) -> List[Dict[str, Any]]:
    """Native merged ranges as {range, anchor, c1, r1, c2, r2} (1-based native columns / rows)."""
    out = []
    for rg in ranges or ():
        a, _, b = str(rg).partition(":")
        p, q = _a1(a), _a1(b or a)
        if p and q:
            out.append(dict(range=str(rg), anchor=a.replace("$", "").upper(), c1=min(p[0], q[0]), r1=min(p[1], q[1]),
                            c2=max(p[0], q[0]), r2=max(p[1], q[1])))
    return out


def _leaf_row(rows: List[List[TableCell]]) -> Optional[int]:
    """The lowest header row of the band: the last row (within the first 8) of >= 2 filled, figure-free cells whose
    next non-empty row prints a figure."""
    leaf = None
    for i, row in enumerate(rows[:8]):
        filled = [c for c in row if c.text]
        if len(filled) < 2 or any(is_numeric(c.text) for c in filled):
            continue
        nxt = next((r for r in rows[i + 1:] if any(c.text for c in r)), None)
        if nxt is not None and any(is_numeric(c.text) for c in nxt if c.text):
            leaf = i
    return leaf


def _loc(c: TableCell) -> Dict[str, Any]:
    return dict(text=c.text, cell=c.ref.cell, line=c.ref.line, page=c.ref.page, native_row=c.ref.row
                if c.ref.sheet or c.ref.method in ("xlsx", "csv") else None)


def header_hierarchy(t: ExtractedTable, merged: Sequence[str] = ()) -> Optional[Dict[str, Any]]:
    """The table's header BAND (the leaf label row and the figure-free rows directly above it in the block) as a
    parent / child structure over the columns. Every header cell keeps its exact text and source cell. Coverage of a
    parent over a column is ESTABLISHED only by native structure (a worksheet merged range, an explicit DOCX / HTML /
    ruled-PDF span); vertical alignment and the carry rule (a label's column up to the next label) are CANDIDATE
    coverage; context outside the band (rows with figures above it, the row before the block, a page line) is never
    part of a path and stays UNRESOLVED. Each column keeps its complete candidate path, so a label repeated under two
    parents ('Original Cost / Qty', 'Replacement Cost / Qty') stays two columns; a repeated label no path distinguishes
    is UNRESOLVED. No semantic role, status or authority of any cell is changed here."""
    rows = t.rows
    if not rows:
        return None
    leaf = _leaf_row(rows)
    if leaf is None:
        leaf = t.header_row
    if leaf is None or leaf >= len(rows):
        return None
    band, j = [leaf], leaf - 1
    while j >= 0 and len(band) < 5:
        filled = [c for c in rows[j] if c.text]
        if filled and any(is_numeric(c.text) for c in filled):
            break                               # a row of figures above the band is context, never a parent
        if filled:
            band.insert(0, j)
        j -= 1
    in_block_context = [i for i in range(0, band[0]) if any(c.text for c in rows[i])]
    width = max(len(r) for r in rows)
    bounds = merge_bounds(merged)
    by_anchor = {b["anchor"]: b for b in bounds}
    native = t.kind in ("xlsx", "csv")
    can_merge = t.kind in ("xlsx", "docx", "html", "pdf_table")
    # P2.1 conservative closure: native merge coverage is read in NATIVE worksheet coordinates (each cell's own A1
    # reference), never from band levels, extracted row counts or table positions: a native column maps to the one
    # table column every located cell of it occupies (a native column seen in two table columns maps to none)
    seen_cols: Dict[int, set] = {}
    for r in rows:
        for x in r:
            p = _a1(x.ref.cell) if native and x.col >= 0 else None
            if p:
                seen_cols.setdefault(p[0], set()).add(x.col)
    col_of = {nc: next(iter(tc)) for nc, tc in seen_cols.items() if len(tc) == 1}
    nodes, node_of = [], {}
    for level, ri in enumerate(band):
        filled = [c for c in rows[ri] if c.text and c.col >= 0]
        for k, c in enumerate(filled):
            explicit, basis, rows_span, nm = [c.col], "OWN_COLUMN", 1, None
            b = by_anchor.get(str(c.ref.cell).upper()) if native else None
            if b:
                explicit = sorted({col_of[nc] for nc in range(b["c1"], b["c2"] + 1) if nc in col_of} | {c.col})
                basis, rows_span = "NATIVE_MERGED_RANGE", b["r2"] - b["r1"] + 1
                nm = dict(c1=b["c1"], r1=b["r1"], c2=b["c2"], r2=b["r2"])
            elif c.col_span and c.col_span > 1:
                explicit, basis = list(range(c.col, c.col + c.col_span)), "EXPLICIT_SPAN"
            end = filled[k + 1].col if k + 1 < len(filled) else width
            carry = [x for x in range(c.col, max(end, c.col + 1)) if x not in explicit]
            node = dict(node=len(nodes), level=level, row=ri, column=c.col, span_basis=basis,
                        explicit_columns=explicit, candidate_columns=carry, merged_range=b["range"] if b else "",
                        vertical_rows=rows_span, can_express_merge=can_merge, **_loc(c))
            if nm:
                node["native_merge"] = nm
            node_of[id(c)] = node
            nodes.append(node)
    leaf_cells = {c.col: c for c in rows[leaf] if c.text and c.col >= 0}
    columns = []
    for col in range(width):
        path, reasons = [], []
        label = None
        lc = leaf_cells.get(col)
        if lc is not None:
            label = dict(node=node_of[id(lc)]["node"], text=lc.text, cell=lc.ref.cell, line=lc.ref.line,
                         status=HH_ESTABLISHED, basis="LEAF_CELL")
        for level, ri in enumerate(band[:-1]):
            hit = None
            for n in (x for x in nodes if x["row"] == ri):
                if col in n["explicit_columns"] and (n["span_basis"] != "OWN_COLUMN" or n["column"] == col):
                    # a merge ACROSS columns establishes its coverage of them; a single-column merge covers only its
                    # own column, so what it says about the label below is alignment, never native structure
                    est = n["span_basis"] != "OWN_COLUMN" and len(n["explicit_columns"]) > 1
                    hit = (n, HH_ESTABLISHED if est else HH_CANDIDATE, n["span_basis"] if est else "VERTICAL_ALIGNMENT")
                    break
                if col in n["candidate_columns"]:
                    hit = (n, HH_CANDIDATE, "CARRY_INFERRED")
            if not hit:
                continue
            n, st, why = hit
            if label is None and n["vertical_rows"] > 1 and n["span_basis"] == "NATIVE_MERGED_RANGE" \
                    and n["column"] == col:
                # a label merged DOWN through the leaf row is this column's own label, never its parent -- ONLY when
                # the leaf row's own cell of this column lies inside the native merge range (its A1 reference against
                # the range's start / end), never inferred from band levels or how many rows were extracted
                leaf_cell = next((x for x in rows[leaf] if x.col == col), None)
                pos, m = (_a1(leaf_cell.ref.cell) if leaf_cell is not None else None), n["native_merge"]
                if pos and m["c1"] <= pos[0] <= m["c2"] and m["r1"] <= pos[1] <= m["r2"]:
                    label = dict(node=n["node"], text=n["text"], cell=n["cell"], line=n["line"], status=HH_ESTABLISHED,
                                 basis="VERTICAL_MERGED_LABEL", native_merge=n["merged_range"],
                                 leaf_row_cell=leaf_cell.ref.cell)
                    continue
                reasons.append("NATIVE_MERGE_DOES_NOT_REACH_LEAF_ROW" if pos else "LEAF_ROW_NATIVE_LOCATION_UNKNOWN")
            path.append(dict(node=n["node"], level=n["level"], text=n["text"], cell=n["cell"], line=n["line"],
                             status=st, basis=why))
        if label is None and not path:
            continue
        if label is None:
            reasons.append("NO_LEAF_LABEL")
        status = (HH_UNRESOLVED if label is None else
                  HH_CANDIDATE if any(p["status"] != HH_ESTABLISHED for p in path) else HH_ESTABLISHED)
        columns.append(dict(column=col, leaf=label, path=path,
                            path_labels=[p["text"] for p in path] + ([label["text"]] if label else []),
                            relationship_status=status, unresolved=reasons))
    seen: Dict[str, List[Dict[str, Any]]] = {}
    for c in columns:
        if c["leaf"]:
            seen.setdefault(_norm_header([c["leaf"]["text"]])[0], []).append(c)
    repeated = []
    for lab, cols in seen.items():
        if len(cols) < 2:
            continue
        paths = [tuple(_norm_header(c["path_labels"])) for c in cols]
        distinct = len(set(paths)) == len(paths)
        for c in cols:
            if not distinct and paths.count(tuple(_norm_header(c["path_labels"]))) > 1:
                c["relationship_status"] = HH_UNRESOLVED
                c["unresolved"].append("REPEATED_LABEL_NOT_DISTINGUISHED_BY_PATH")
        repeated.append(dict(label=cols[0]["leaf"]["text"], columns=[c["column"] for c in cols],
                             distinguished_by_path=distinct))
    context = []
    above = getattr(t, "context_above", None)
    if above == _UNLOCATED:
        context.append(dict(position="BEFORE_TABLE", association=HH_UNRESOLVED, cells=[],
                            reason="the table's position in its page text is not located"))
    elif above and band[0] == 0 and not in_block_context:
        first_row = next((c.ref.row for c in rows[0] if c.ref.row is not None), None)
        prev_row = next((c.ref.row for c in above if c.ref.row is not None and c.ref.row > 0), None)
        gap = (first_row - prev_row - 1) if native and first_row and prev_row else None
        context.append(dict(position="BEFORE_TABLE", association=HH_UNRESOLVED,
                            separated_by_blank_rows=gap, cells=[_loc(c) for c in above if c.text],
                            reason="a row outside the table's block: whether it is document metadata or a parent of "
                                   "the columns is unproved"))
    for i in in_block_context:
        context.append(dict(position="IN_BLOCK_ABOVE_BAND", association=HH_UNRESOLVED, row=i,
                            cells=[_loc(c) for c in rows[i] if c.text],
                            reason="a row above the header band holding figures: context, never a column parent"))
    others = [i for i in range(leaf + 1, len(rows))
              if any(c.text for c in rows[i]) and all(c.review_reason == POSSIBLE_HEADER for c in rows[i] if c.text)]
    return dict(leaf_row=leaf, band_rows=band, levels=len(band), p1_header_row=t.header_row,
                p1_header_row_differs=t.header_row != leaf, nodes=nodes, columns=columns, repeated_labels=repeated,
                context=context, other_candidate_header_rows=others,
                merges_known=native and t.kind == "xlsx" or t.kind in ("docx", "html", "pdf_table"),
                note="source structure only: ESTABLISHED coverage is a native merge / explicit span; CANDIDATE is "
                     "alignment / carry; no column meaning, amount role or authority follows from it")


def _line_above(doc, page, method, text, kind, rows) -> Optional[List[TableCell]]:
    """The nearest non-blank page line above a text table's first line, blank lines skipped (rules 1.17, strict
    extraction-first boundary). Whether it belongs to the table's cell structure is NOT a reason to exclude it: a
    delimited line keeps its fields, an aligned line its parts, any other (plain) line is ONE source cell. None only
    when the table opens its page; a table with no located line is `_UNLOCATED`."""
    lines_ = [c.ref.line for r in rows for c in r if c.ref.line is not None]
    if not lines_:
        return _UNLOCATED
    lines = _HTML_TABLE.sub(lambda m: "\n" * m.group(0).count("\n"), text).splitlines()
    return _preceding_line(doc, page, method, lines, min(lines_) - 2)


# A table whose position in its page's text cannot be located: what precedes it is unknown, never "nothing".
_UNLOCATED = "UNLOCATED"


def _preceding_line(doc, page, method, lines: List[str], k: int) -> Optional[List[TableCell]]:
    while k >= 0 and not lines[k].strip():
        k -= 1
    if k < 0:
        return None
    ln = lines[k]
    if (ln.count("|") >= 2 or " | " in ln) and not _MD_SEP.match(ln):
        parts = ln.strip().strip("|").split("|")
    else:
        parts = _parts(ln) or [ln.strip()]
    return _text_cells(doc, page, method, k + 1, parts, -1)


def _grid_above(doc, grid: Dict[str, Any], block: List[List[TableCell]]):
    """A native PDF ruled table's preceding context: the page-text line above the first page-text line carrying the
    table's first row's cell texts in order (exact text, located, never interpreted); unlocated -> `_UNLOCATED`."""
    first = next(([c.text for c in r if c.text] for r in block if any(c.text for c in r)), [])
    page = next((p for p in doc.get("pages") or [] if p.get("page") == grid.get("page")), {})
    lines = str(page.get("text") or "").splitlines()
    for k, ln in enumerate(lines):
        pos = 0
        for x in first:
            pos = ln.find(x, pos)
            if pos < 0:
                break
            pos += len(x)
        else:
            if first:
                return _preceding_line(doc, grid.get("page"), str(page.get("method") or ""), lines, k - 1)
    return _UNLOCATED if any(x.strip() for x in lines) else None


def _header_context(doc, t: ExtractedTable, declared: bool, context: Dict[str, Any]) -> ExtractedTable:
    """RESTRICTION C (rules 1.8): header authority in the DOCUMENT's context, never a page's or a parser block's.
    Once ANY earlier table of the document holds a data row, a later table's detected header is authoritative only
    when it is DECLARED (a markdown header rule, an HTML row of <th> cells) or an exact repeat of a header already
    authoritative in this document. Otherwise -- whatever its width, page, trailing empty cell, vocabulary, geometry
    or the block the parser cut -- it is a CANDIDATE: its row is POSSIBLE_HEADER, the rows below
    BELOW_POSSIBLE_HEADER, every cell kept exactly with the candidate labels (`_contest`), semantics UNRESOLVED.
    The document-initial context -- before any figure-bearing table row -- keeps the existing detector (a named
    limitation, see the capability register)."""
    h = t.header_row
    if h is not None:
        head = tuple(_norm_header(c.text for c in t.rows[h] if c.text))
        if context["data"] and not declared and head not in context["heads"]:
            labels = [c.text for c in t.rows[h]]
            for r in t.rows[h:]:
                for c in r:
                    c.semantic_header, c.semantic_status, c.candidate_header = "", "", ""
            _contest(t.rows[h:], labels)
            t = _table(doc, t.table_id, t.kind, t.rows, t.page, t.sheet, getattr(t, "context_above", None))
        else:
            context["heads"].add(head)
    # The document context is "after data" once any table printed a FIGURE in a non-header row -- the same
    # "established table with data rows" the page-level contests already use (pipe_head / prev_aligned). A block of
    # label / value metadata with no figure ('Invoice No | GRE-221') does not yet establish one (named limitation).
    if any(is_numeric(c.text) for i, r in enumerate(t.rows) if i != t.header_row for c in r):
        context["data"] = True
    return t


def unstructured_regions(doc: Dict[str, Any], tables: List[ExtractedTable]) -> List[Dict[str, Any]]:
    """Runs of >= 3 consecutive page-text lines printed in >= 2 whitespace-separated columns that
    no extracted table holds (e.g. a text register whose header is not confirmed). Their text is
    retained verbatim in the page text; this names them so their absence from the structured /
    GEF rows is an explicit, reviewable state rather than a silent one."""
    held = {(c.ref.page, c.ref.line) for t in tables for r in t.rows for c in r if c.ref.line is not None}
    out = []
    for p in doc.get("pages") or []:
        if p.get("structured"):
            continue
        lines = str(p.get("text") or "").splitlines()
        run: List[int] = []
        for no, ln in enumerate(lines + [""], start=1):
            if no <= len(lines) and len(_parts(ln)) >= 2 and ln.count("|") < 2 and (p.get("page"), no) not in held:
                run.append(no)
                continue
            if len(run) >= 3:
                out.append(dict(page=p.get("page"), first_line=run[0], last_line=run[-1], lines=len(run),
                                reason="ALIGNED_TEXT_NOT_STRUCTURED: columns or header not confirmed; "
                                       "retained as page text only"))
            run = []
    return out


UNPROVED_PLACEMENT = "UNPROVED_COLUMN_PLACEMENT"     # reported reason of a located cell with no proved column


def cell_authority(c: TableCell) -> str:
    """The ONE semantic authority of a source cell, from its existing fields (never from a missing value):
      ''          an empty cell (no evidence, nothing to account)
      UNRESOLVED  `semantic_status` UNRESOLVED, an unresolved review reason, or NO PROVED COLUMN (col < 0: the
                  extractor kept the text exactly but could not place it -- an unplaced row / unresolved line)
      REVIEW      `semantic_status` REVIEW, or a physically non-exact cell (REQUIRES_REVIEW / LAYOUT_INFERRED)
                  that no proved header supports
      SUPPORTED   placed under a proved header
      ''          placed (col >= 0) in a table with no header: ordinal evidence, no semantic claim either way."""
    if not c.text:
        return ""
    if c.semantic_status == "UNRESOLVED" or c.review_reason in UNRESOLVED_SEMANTIC_REASONS or c.col < 0:
        return "UNRESOLVED"
    if c.semantic_status == "REVIEW" or (c.status != "SOURCE_EXACT" and c.semantic_status != "SUPPORTED"):
        return "REVIEW"
    return c.semantic_status


def semantic_summary(t: ExtractedTable) -> Dict[str, Any]:
    """Semantic reliability of a table, separate from its PHYSICAL quality: a structurally GOOD table may
    hold rows whose column meaning is unproved. Every projection of the table carries this. Each cell is
    counted once (`cell_authority`), each source row once."""
    states = [(c, cell_authority(c)) for r in t.rows for c in r if c.text]
    unresolved = [c for c, a in states if a == "UNRESOLVED"]
    review = [c for c, a in states if a == "REVIEW"]
    rows = sorted({c.row for c in unresolved})
    status = ("UNRESOLVED" if unresolved else "REVIEW" if review
              else "NO_HEADER" if t.header_row is None else "SUPPORTED")
    reasons = {c.review_reason or (UNPROVED_PLACEMENT if c.col < 0 else "") for c in unresolved + review}
    return dict(status=status, unresolved_cells=len(unresolved), review_cells=len(review),
                unresolved_rows=[r + 1 for r in rows], review_rows=sorted({c.row + 1 for c in review}),
                review_reasons=sorted(x for x in reasons if x),
                note="physical quality is not semantic verification" if unresolved or review else "")


def table_summary(t: ExtractedTable, max_rows: int = 0) -> Dict[str, Any]:
    """A view for the analysis card: header, size, PHYSICAL quality, SEMANTIC reliability, provenance;
    rows only on request."""
    d = dict(table_id=t.table_id, kind=t.kind, page=t.page, sheet=t.sheet, rows=t.n_rows, cols=t.n_cols,
             header=t.header(), quality=t.quality, semantic=semantic_summary(t))
    if max_rows:
        d["sample"] = [[c.text for c in r] for r in t.rows[:max_rows]]
    return d
