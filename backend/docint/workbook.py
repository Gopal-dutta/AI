"""DOCINT-P2.2 universal multi-sheet / multi-table workbook representation (structure and CANDIDATES only).

Built once per spreadsheet document from what the loader, the table extractor and the provenance registry already
produced -- it is NOT a second extractor, store or authority:

  * worksheets      every sheet the package declares (order, original name, visibility, declared dimension, stored /
                    value / formula / blank counts, content state) -- a hidden or unfamiliar sheet is kept, never
                    selected or discarded, and visibility carries no authority;
  * regions         the native occupied regions of each sheet (blank-row bands split at fully blank columns; merge
                    ranges keep their anchor's rows / columns together), each with exact native bounds, row roles
                    (header / repeated header / summary / group label / data), its header path (the P2.1 hierarchy on
                    native coordinates) and kind CANDIDATES; the P1 extracted tables are mapped onto regions, never
                    re-segmented here;
  * role candidates worksheet roles from content evidence (the sheet name is a hint only: a name alone never makes a
                    candidate); competing candidates kept, no evidence -> UNKNOWN;
  * relationships   region / worksheet relationship CANDIDATES (possible continuation, separate table of the same
                    structure, repeated reporting period, shared template, formula reference, summary -> detail /
                    working sheet, lookup, supporting calculation, adjacency) with their basis, status and competing
                    targets; repeated headings never prove continuation, equal values never prove a relationship;
  * dependencies    formula-reference edges (local / cross-sheet / structured-table / defined-name / external / dynamic)
                    with range BOUNDS (never expanded), bounded scope-aware name traversal with cycle detection, and
                    candidate precedents / dependents. Nothing is evaluated, opened, refreshed or followed;
  * summary_correspondence / reconciliation_candidates   source-linked readings and UNVERIFIED diagnostics only.

Nothing here changes a value, a status, a fact identity or any calculation authorization: the P1 restrictions
(LINE_ARITHMETIC_AUTHORITY_RESTRICTED, DOCUMENT_WIDE_AUTHORITY_RESTRICTED) stay the one gate.
"""
from __future__ import annotations

import bisect
import re
from typing import Any, Dict, List, Optional, Tuple

from backend.docint import provenance as prov
from backend.docint import tables as tbl
from backend.docint.schemas import CSV_FIELD, SourceRef, TableCell, ExtractedTable, WORKSHEET_CELL, sha

# 1.2 (DOCINT-P2.2 final geometry closure): two COMMON gates around every structured-reference target -- the native
# table geometry is validated before any target is calculated (table_geometry) and every calculated target must lie
# inside the table, its validated section and its selected columns before it is ESTABLISHED (_containment)
WORKBOOK_VERSION = "docint-workbook-1.2"
MAX_ROWS, MAX_COLS = 1048576, 16384
MAX_NAME_DEPTH = 8                 # nested defined-name traversal bound
MAX_EDGES = 200000                 # dependency edges per document (beyond: stated, never silently dropped)
HEADER_ROWS = 12                   # rows of a region read for its header band (the P2.1 band reads <= 8 + 5)
NO_AUTHORITY = "NOT_ESTABLISHED"
_TOTAL = re.compile(r"(?i)\b(?:sub[\s-]*total|grand\s+total|total|net\s+(?:amount|total|payable|claim)|payable|"
                    r"sum\s+insured\s+total|summary|amount\s+claimed|claim\s+amount|balance)\b")
_PERIOD = re.compile(r"(?i)\b(?:(?:19|20)\d{2}(?:\s*[-/]\s*(?:19|20)?\d{2})?|fy\s*\d{2,4}(?:\s*-\s*\d{2,4})?|"
                     r"q[1-4]|h[12]|jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|"
                     r"sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?|week\s*\d+|month\s*\d+)\b")
_UNIT = re.compile(r"(?i)(?:\b(?:rs|inr|usd|eur|nos?|pcs|kg|kgs|mt|ton(?:ne)?s?|ltrs?|litres?|kwh|mwh|kw|mw|kva|"
                   r"sq\.?\s*m|sqft|m3|cum|hrs?|hours|days|lakh|lacs?|crore|units?)\b|%|₹)")
_LOOKUP = re.compile(r"(?i)\b(?:_xlfn\.)?(?:VLOOKUP|HLOOKUP|XLOOKUP|LOOKUP|INDEX|MATCH|XMATCH)\s*\(")

# Worksheet role vocabulary: label / structure evidence words per role. A CANDIDATE needs content evidence; the
# sheet name is recorded as a hint only and never creates or decides a candidate on its own.
ROLES: List[Tuple[str, str]] = [
    ("INVOICE_DETAILS", r"\b(?:tax\s+invoice|invoice\s+(?:no|number|date)|gstin|hsn|bill\s+to|ship\s+to)\b"),
    ("PURCHASE_REGISTER", r"\b(?:purchase\s+(?:register|book|order)|supplier|vendor|grn|po\s+no)\b"),
    ("SALES_REGISTER", r"\b(?:sales\s+(?:register|book)|customer|buyer|invoice\s+value)\b"),
    ("STOCK_REGISTER", r"\b(?:stock|inventory|opening\s+(?:stock|balance)|closing\s+(?:stock|balance)|godown|"
                       r"warehouse|qty\s+on\s+hand)\b"),
    ("GOODS_RECEIPT", r"\b(?:goods\s+receipt|grn|received\s+qty|receipt\s+(?:no|date))\b"),
    ("DISPATCH_REGISTER", r"\b(?:dispatch|despatch|delivery\s+challan|lr\s+no|consignee|e-?way)\b"),
    ("FIXED_ASSET_REGISTER", r"\b(?:fixed\s+asset|asset\s+(?:code|register|no)|capitali[sz]ation|wdv|"
                             r"accumulated\s+depreciation|date\s+of\s+(?:purchase|acquisition))\b"),
    ("CLAIM_BILL", r"\b(?:claim\s+(?:bill|amount|statement)|amount\s+claimed|claimed\s+(?:amount|qty|value)|"
                   r"loss\s+claimed)\b"),
    ("REPLACEMENT_QUOTATION", r"\b(?:quotation|quote|estimate|replacement\s+(?:cost|value)|offer)\b"),
    ("ASSESSMENT_WORKING", r"\b(?:assess(?:ed|ment)|admissible|depreciation|salvage|under[\s-]?insurance|"
                           r"deductible|excess|net\s+(?:loss|assessed))\b"),
    ("TAX_WORKING", r"\b(?:gst|cgst|sgst|igst|tax\s+(?:working|computation|amount)|input\s+tax|itc)\b"),
    ("FINANCIAL_STATEMENT", r"\b(?:balance\s+sheet|profit\s+(?:and|&)\s+loss|p\s*&\s*l|trial\s+balance|"
                            r"reserves|liabilities|assets|revenue\s+from\s+operations)\b"),
    ("SUMMARY_STATEMENT", r"\b(?:summary|abstract|grand\s+total|recap)\b"),
    ("GENERATION_REPORT", r"\b(?:generation|kwh|mwh|plf|cuf|daily\s+generation|dgr|export(?:ed)?\s+energy|"
                          r"irradiation|insolation)\b"),
    ("SCADA_OPERATIONAL", r"\b(?:scada|timestamp|alarm|inverter\s+(?:no|id)|wind\s+speed|availability|"
                          r"breakdown|downtime|tag\s+(?:id|name))\b"),
    ("REFERENCE_CONFIGURATION", r"\b(?:lookup|master|code\s+list|parameters?|settings|configuration|legend|"
                                r"mapping)\b"),
    ("SUPPORTING_CALCULATION", r"\b(?:calculation|working|computation|formula|basis\s+of)\b"),
]


NAME_HINTS: List[Tuple[str, str]] = [
    ("INVOICE_DETAILS", r"invoice|bill"), ("PURCHASE_REGISTER", r"purchase|\bpo\b"), ("SALES_REGISTER", r"sales"),
    ("STOCK_REGISTER", r"stock|inventory|godown"), ("GOODS_RECEIPT", r"\bgrn\b|receipt"),
    ("DISPATCH_REGISTER", r"dispatch|despatch|challan"), ("FIXED_ASSET_REGISTER", r"\bfar\b|asset"),
    ("CLAIM_BILL", r"claim"), ("REPLACEMENT_QUOTATION", r"quot|estimate|replacement"),
    ("ASSESSMENT_WORKING", r"assess|working|depreciation"), ("TAX_WORKING", r"\bgst\b|\btax\b"),
    ("FINANCIAL_STATEMENT", r"balance|p\s*&\s*l|profit|trial"), ("SUMMARY_STATEMENT", r"summary|abstract|recap"),
    ("GENERATION_REPORT", r"generation|\bdgr\b|\bgen\b"), ("SCADA_OPERATIONAL", r"scada|alarm|log"),
    ("REFERENCE_CONFIGURATION", r"master|lookup|config|setting|ref"), ("SUPPORTING_CALCULATION", r"calc|working")]


# ── small helpers ────────────────────────────────────────────────────────────────────────────────────────────────
def _col(n: int) -> str:
    return prov._col(n)


def _addr(c1: int, r1: int, c2: int, r2: int) -> str:
    return "%s%d" % (_col(c1), r1) if (c1, r1) == (c2, r2) else "%s%d:%s%d" % (_col(c1), r1, _col(c2), r2)


def _norm(t: Any) -> str:
    return re.sub(r"[\s:|.]+", " ", str(t or "")).strip().casefold()


def _union(intervals: List[Tuple[int, int]]) -> List[Tuple[int, int]]:
    out: List[List[int]] = []
    for a, b in sorted(intervals):
        if out and a <= out[-1][1] + 1:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return [(a, b) for a, b in out]


def _overlap(a: Dict[str, int], b: Dict[str, int]) -> bool:
    return a["r1"] <= b["r2"] and b["r1"] <= a["r2"] and a["c1"] <= b["c2"] and b["c1"] <= a["c2"]


def parse_bounds(text: str) -> Optional[Dict[str, Any]]:
    """Native bounds of an A1 cell / range / whole-column / whole-row reference ('$A$1', 'A1:B5', 'A:A', '1:5'),
    arithmetic only -- a 1,048,576-row reference is four integers, never its cells."""
    t = str(text or "").replace("$", "").upper().strip()
    m = re.fullmatch(r"([A-Z]{1,3})(\d+)(?::([A-Z]{1,3})(\d+))?", t)
    if m:
        a = tbl._a1(m.group(1) + m.group(2))
        b = tbl._a1((m.group(3) or m.group(1)) + (m.group(4) or m.group(2)))
        if a and b:
            return dict(c1=min(a[0], b[0]), r1=min(a[1], b[1]), c2=max(a[0], b[0]), r2=max(a[1], b[1]), line=False)
    m = re.fullmatch(r"([A-Z]{1,3}):([A-Z]{1,3})", t)
    if m:
        a, b = tbl._a1(m.group(1) + "1"), tbl._a1(m.group(2) + "1")
        return dict(c1=min(a[0], b[0]), r1=1, c2=max(a[0], b[0]), r2=MAX_ROWS, line="COLUMNS")
    m = re.fullmatch(r"(\d+):(\d+)", t)
    if m:
        a, b = int(m.group(1)), int(m.group(2))
        return dict(c1=1, r1=min(a, b), c2=MAX_COLS, r2=max(a, b), line="ROWS")
    return None


def _cells_of(b: Dict[str, int]) -> int:
    return (b["r2"] - b["r1"] + 1) * (b["c2"] - b["c1"] + 1)


# ── inputs from the loaded document ──────────────────────────────────────────────────────────────────────────────
def _sheet_cells(g: Dict[str, Any]) -> Dict[Tuple[int, int], Dict[str, Any]]:
    """{(row, col): {ref, text, value, numeric, formula}} for every OCCUPIED stored cell of a grid (a value, a stored
    empty string excluded, or a formula with or without a stored result) -- explicit blanks are not occupancy."""
    printed = g.get("printed_cells") or {}
    fcells = g.get("formula_cells") or {}
    out = {}
    for row in list(g.get("rows") or []) + [g.get("overflow_cells") or []]:
        for ref, v in row:
            if v in (None, "") and ref not in fcells:
                continue
            p = tbl._a1(ref)
            if not p:
                continue
            text = printed.get(ref, "" if v is None else str(v))
            out[(p[1], p[0])] = dict(ref=ref, text=text, value=v, formula=ref in fcells,
                                     numeric=isinstance(v, (int, float)) and not isinstance(v, bool) or tbl.is_numeric(text))
    for ref in fcells:
        p = tbl._a1(ref)
        if p and (p[1], p[0]) not in out:
            out[(p[1], p[0])] = dict(ref=ref, text="", value=None, formula=True, numeric=False)
    return out


# ── regions ──────────────────────────────────────────────────────────────────────────────────────────────────────
def _regions(sheet_key: str, doc_sha: str, cells: Dict[Tuple[int, int], Dict[str, Any]],
             merges: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Occupied regions by interval arithmetic: row bands (a blank native row separates; a merge whose anchor is
    occupied joins the rows it spans), then column segments inside each band (a fully blank column separates; such a
    merge joins its columns). Never a coordinate-by-coordinate expansion of a range."""
    if not cells:
        return []
    live_merges = [m for m in merges if (m["r1"], m["c1"]) in cells]
    bands = _union([(r, r) for r, _ in cells] + [(m["r1"], m["r2"]) for m in live_merges])
    starts = [b[0] for b in bands]
    by_band: Dict[int, List[Tuple[int, int]]] = {}
    for (r, c) in cells:
        by_band.setdefault(bisect.bisect_right(starts, r) - 1, []).append((r, c))
    out = []
    for bi, (br1, br2) in enumerate(bands):
        members = by_band.get(bi) or []
        segs = _union([(c, c) for _, c in members] +
                      [(m["c1"], m["c2"]) for m in live_merges if br1 <= m["r1"] <= br2])
        # a blank column separates two regions only when BOTH sides are at least two columns wide: a label column
        # and its amounts across spacer columns stay one region (label / value rows are never torn apart)
        joined: List[Tuple[int, int]] = []
        for seg in segs:
            if joined and (joined[-1][1] == joined[-1][0] or seg[1] == seg[0]):
                joined[-1] = (joined[-1][0], seg[1])
            else:
                joined.append(seg)
        segs = joined
        sstarts = [s[0] for s in segs]
        groups: Dict[int, List[Tuple[int, int]]] = {}
        for (r, c) in members:
            groups.setdefault(bisect.bisect_right(sstarts, c) - 1, []).append((r, c))
        for si, (c1, c2) in enumerate(segs):
            mem = groups.get(si) or []
            if not mem:
                continue
            r1, r2 = min(r for r, _ in mem), max(r for r, _ in mem)
            for m in live_merges:
                if c1 <= m["c1"] <= c2 and br1 <= m["r1"] <= br2:
                    r2 = max(r2, m["r2"])
            prev_gap = (c1 - segs[si - 1][1] - 1) if si else None
            out.append(dict(region_id=sha(doc_sha, sheet_key, "region", r1, c1, r2, c2)[:16], r1=r1, c1=c1, r2=r2,
                            c2=c2, range=_addr(c1, r1, c2, r2), cells=sorted(mem), band=bi,
                            blank_columns_before=prev_gap,
                            blank_rows_before=(br1 - bands[bi - 1][1] - 1) if bi else None))
    return out


def _region_table(sheet: str, region: Dict[str, Any], cells, merged: List[str], rows_limit: int) -> ExtractedTable:
    """A lightweight native-coordinate view of a region's first rows for the P2.1 header hierarchy (exact cell text,
    A1 references, native rows, explicit merge spans) -- structure input only, never a P1 table."""
    spans = tbl._merged_spans(merged)
    rows = []
    for r in range(region["r1"], min(region["r2"], region["r1"] + rows_limit - 1) + 1):
        row = []
        for c in range(region["c1"], region["c2"] + 1):
            x = cells.get((r, c))
            ref = "%s%d" % (_col(c), r)
            row.append(TableCell(row=len(rows), col=c - region["c1"], text=(x or {}).get("text", ""),
                                 ref=SourceRef("", "", method="xlsx", sheet=sheet, row=r, column=c, cell=ref),
                                 col_span=spans.get(ref, 1)))
        rows.append(row)
        filled = [x for x in row if x.text]
        if filled and any(tbl.is_numeric(x.text) for x in filled) and any(
                sum(1 for y in prev if y.text and not tbl.is_numeric(y.text)) >= 2 for prev in rows[:-1]):
            break               # the first figure row under a heading closes the band: a later repeat is no leaf
    t = ExtractedTable(table_id=region["region_id"], document="", source_hash="", kind="xlsx", sheet=sheet, rows=rows)
    t.header_row = next((i for i, rw in enumerate(rows) if tbl.header_like([c.text for c in rw if c.text])), None)
    return t


def _row_roles(region, cells, leaf_native_row: Optional[int], band_rows=()) -> Dict[str, Any]:
    """Per native row of a region: HEADER (the header band), REPEATED_HEADER (a later row printing the same leaf
    labels), SUMMARY_ROW (a total-like label beside a figure / formula), GROUP_LABEL (one text cell, no figure),
    DATA. Item-like records are the DATA rows only: repeated headers and summary rows are never counted as items."""
    roles, header_key = {}, None
    rows: Dict[int, List[Dict[str, Any]]] = {}
    for (r, c) in region["cells"]:
        rows.setdefault(r, []).append(cells[(r, c)])
    for r in sorted(rows):
        xs = rows[r]
        texts = [x["text"] for x in xs if x["text"] and not x["numeric"]]
        key = tuple(_norm(t) for t in texts)
        if leaf_native_row is not None and (r in band_rows or r == leaf_native_row):
            roles[r] = "HEADER"
            if r == leaf_native_row:
                header_key = key
        elif header_key and len(key) >= 2 and key == header_key:
            roles[r] = "REPEATED_HEADER"
        elif texts and any(_TOTAL.search(t) for t in texts[:2]) and any(x["numeric"] or x["formula"] for x in xs):
            roles[r] = "SUMMARY_ROW"
        elif len(xs) == 1 and texts:
            roles[r] = "GROUP_LABEL"
        else:
            roles[r] = "DATA"
    counts: Dict[str, int] = {}
    for v in roles.values():
        counts[v] = counts.get(v, 0) + 1
    return dict(rows={str(k): v for k, v in roles.items()}, counts=counts, item_record_rows=counts.get("DATA", 0),
                basis="ROW_TEXT_STRUCTURE: candidate roles; repeated headers and summary rows are excluded from item "
                      "records, nothing is deleted from the source")


def _kind_candidates(region, cells, roles) -> Dict[str, Any]:
    xs = [cells[k] for k in region["cells"]]
    ncols = region["c2"] - region["c1"] + 1
    nrows = len({r for r, _ in region["cells"]})
    texts = [x["text"] for x in xs if x["text"] and not x["numeric"]]
    numeric = sum(1 for x in xs if x["numeric"])
    formulas = sum(1 for x in xs if x["formula"])
    out = []
    if len(xs) == 1:
        out.append(("SINGLE_CELL", "one occupied cell"))
    if formulas and formulas == len(xs):
        out.append(("FORMULA_ONLY", "every occupied cell holds a formula"))
    if ncols == 1 and texts and not numeric and (nrows <= 3 or sum(len(t) for t in texts) / len(texts) > 25):
        out.append(("NARRATIVE", "single-column text"))
    if ncols in (2, 3) and nrows >= 2:
        firsts = [cells[(r, c)] for (r, c) in region["cells"] if c == region["c1"]]
        if firsts and sum(1 for x in firsts if x["text"] and not x["numeric"]) >= max(2, len(firsts) * 0.6):
            out.append(("KEY_VALUE", "a text label column beside values"))
    if nrows >= 2 and ncols >= 2 and roles["counts"].get("HEADER"):
        out.append(("TABLE", "a header band above rows of cells"))
    if roles["counts"].get("SUMMARY_ROW") and nrows <= 12:
        out.append(("SUMMARY", "total-like labelled rows beside figures"))
    names = [k for k, _ in out]
    status = "UNCLASSIFIED" if not out else "CANDIDATE" if len(out) == 1 else "COMPETING_CANDIDATES"
    return dict(status=status, candidates=[dict(kind=k, basis=b) for k, b in out], primary=None,
                note="structural candidates; none is selected" if len(names) > 1 else "")


def _context_labels(region, cells, sheet_regions) -> List[Dict[str, Any]]:
    """Text a region's own context carries: single-text-cell regions in the 1-3 native rows directly above it whose
    columns overlap it (titles, period / location headings). Located cells only; never inferred."""
    out = []
    for o in sheet_regions:
        if o is region or o["r2"] >= region["r1"] or region["r1"] - o["r2"] > 3 or len(o["cells"]) > 2:
            continue                 # only a title-like region (<= 2 cells) directly above; never another table
        if o["c2"] < region["c1"] or o["c1"] > region["c2"]:
            continue
        for k in o["cells"]:
            x = cells[k]
            if x["text"] and not x["numeric"]:
                out.append(dict(cell=x["ref"], text=x["text"]))
    by_row: Dict[int, List[Tuple[int, int]]] = {}
    for k in region["cells"]:
        by_row.setdefault(k[0], []).append(k)
    for r in sorted(by_row):         # the region's own leading single-text rows (titles above its heading)
        ks = by_row[r]
        if len(ks) != 1 or not cells[ks[0]]["text"] or cells[ks[0]]["numeric"]:
            break
        out.append(dict(cell=cells[ks[0]]["ref"], text=cells[ks[0]]["text"], in_region=True))
    return out


# ── worksheet roles ──────────────────────────────────────────────────────────────────────────────────────────────
def _role_candidates(name: str, texts: List[Tuple[str, str]], formulas: int, numeric_share: float) -> Dict[str, Any]:
    cands = []
    for role, rx in ROLES:
        hits = [(ref, t) for ref, t in texts if re.search(rx, t, re.I)]
        if hits:
            cands.append(dict(role=role, evidence=[dict(cell=ref, text=t[:80]) for ref, t in hits[:5]],
                              evidence_cells=len(hits), basis="CONTENT_LABELS"))
    if formulas and not cands and numeric_share >= 0.5:
        cands.append(dict(role="SUPPORTING_CALCULATION", evidence=[], evidence_cells=formulas,
                          basis="FORMULA_DENSITY (structure only)"))
    cands.sort(key=lambda c: -c["evidence_cells"])
    hint = [role for role, rx in NAME_HINTS if re.search(rx, name or "", re.I)]
    status = "UNKNOWN" if not cands else "CANDIDATE" if len(cands) == 1 else "COMPETING_CANDIDATES"
    return dict(status=status, candidates=cands, selected=None, name_hint=hint,
                name_basis="the sheet name is a hint only: it never creates or decides a role",
                authority=NO_AUTHORITY)


# ── formula dependencies ─────────────────────────────────────────────────────────────────────────────────────────
def _split_qualified(text: str) -> Tuple[Optional[str], str]:
    m = re.match(r"^'((?:[^']|'')*)'!(.*)$", text)
    if m:
        return m.group(1).replace("''", "'"), m.group(2)
    if "!" in text:
        q, _, tail = text.rpartition("!")
        return q, tail
    return None, text


class _Ctx:
    def __init__(self, doc, sheets_by_name, regions_by_sheet, tables_by_name, names, ext_links, table_regions):
        self.doc, self.sheets, self.regions, self.tables = doc, sheets_by_name, regions_by_sheet, tables_by_name
        self.names, self.ext, self.table_regions = names, ext_links, table_regions


def _target(ctx: _Ctx, sheet: str, bounds: Optional[Dict[str, Any]], kind: str) -> Dict[str, Any]:
    if bounds is None:
        return dict(kind="UNKNOWN", sheet=sheet)
    regs = [r["region_id"] for r in ctx.regions.get(sheet, []) if _overlap(r, bounds)]
    tabs = [t for (s, t), b in ctx.table_regions.items() if s == sheet and _overlap(b, bounds)]
    out = dict(kind=kind, sheet=sheet, range=_addr(bounds["c1"], bounds["r1"], bounds["c2"], bounds["r2"]),
               bounds={k: bounds[k] for k in ("r1", "c1", "r2", "c2")}, cell_count=_cells_of(bounds),
               whole_line=bounds.get("line") or False, expanded=False, regions=regs, extracted_tables=sorted(tabs))
    h = ctx.sheets.get(sheet)
    if h and _cells_of(bounds) == 1:
        out["cell_id"] = prov.cell_id(h["document_sha256"], h["locator_kind"], h["sheet_index"], sheet,
                                      "%s%d" % (_col(bounds["c1"]), bounds["r1"]))
    return out


# P2.2 targeted closure: a structured reference's TARGET is read from the native table definition -- its range, its
# header / totals row counts and its declared columns -- through the selector the formula actually writes. Table
# identity (A, B) never establishes the target range (C) by itself: a section the table does not have, a current row
# outside the table's data body, several column areas or a selector this reader does not support stay UNRESOLVED with
# the table's own range, the selector and any candidate kept as evidence -- never a bounding rectangle, never the
# column's data body in place of a header or totals row.
_SECTIONS = {"#all": "ALL", "#data": "DATA", "#headers": "HEADERS", "#totals": "TOTALS", "#this row": "THIS_ROW"}
_SUPPORTED_SECTIONS = {frozenset(): "DATA", frozenset({"ALL"}): "ALL", frozenset({"DATA"}): "DATA",
                       frozenset({"HEADERS"}): "HEADERS", frozenset({"TOTALS"}): "TOTALS",
                       frozenset({"HEADERS", "DATA"}): "HEADERS_AND_DATA", frozenset({"DATA", "TOTALS"}): "DATA_AND_TOTALS",
                       frozenset({"THIS_ROW"}): "THIS_ROW"}
_ITEM = re.compile(r"\[((?:'.|[^\[\]'])*)\](?:\s*:\s*\[((?:'.|[^\[\]'])*)\])?$", re.S)


def _unescape(name: str) -> str:
    return re.sub(r"'(.)", r"\1", name, flags=re.S).strip()


def parse_selector(spec: str) -> Dict[str, Any]:
    """The bracketed selector of a structured reference ('[Amount]', '[[#Headers],[Amount]]', '[@Qty]',
    '[[#This Row],[A]:[C]]', '[]') -> {sections, columns: [(first, last)], error}. Syntax only, never evaluated."""
    if not (spec.startswith("[") and spec.endswith("]")):
        return dict(sections=[], columns=[], error="SELECTOR_SYNTAX_UNRECOGNISED")
    inner = spec[1:-1].strip()
    sections: List[str] = []
    if inner.startswith("@"):
        sections.append("THIS_ROW")
        inner = inner[1:].strip()
        if inner and not inner.startswith("["):
            return dict(sections=sections, columns=[(_unescape(inner),) * 2], error="")
    if not inner:
        return dict(sections=sections, columns=[], error="")
    if not inner.startswith("["):
        if inner.startswith("#"):
            key = inner.lower()
            return dict(sections=sections + [_SECTIONS[key]] if key in _SECTIONS else sections, columns=[],
                        error="" if key in _SECTIONS else "SPECIAL_ITEM_UNSUPPORTED")
        return dict(sections=sections, columns=[(_unescape(inner),) * 2], error="")
    items, cur, depth, i = [], "", 0, 0
    while i < len(inner):
        ch = inner[i]
        if ch == "'" and i + 1 < len(inner):
            cur, i = cur + inner[i:i + 2], i + 2
            continue
        depth += 1 if ch == "[" else -1 if ch == "]" else 0
        if ch == "," and depth == 0:
            items.append(cur)
            cur = ""
        else:
            cur += ch
        i += 1
    items.append(cur)
    if depth != 0:
        return dict(sections=sections, columns=[], error="SELECTOR_SYNTAX_UNRECOGNISED")
    cols: List[Tuple[str, str]] = []
    for it in items:
        m = _ITEM.match(it.strip())
        if not m:
            return dict(sections=sections, columns=cols, error="SELECTOR_SYNTAX_UNRECOGNISED")
        a, z = m.group(1), m.group(2)
        key = a.strip().lower()
        if key.startswith("#"):
            if key not in _SECTIONS or z is not None:
                return dict(sections=sections, columns=cols, error="SPECIAL_ITEM_UNSUPPORTED")
            sections.append(_SECTIONS[key])
        elif z is not None and z.strip().startswith("#"):
            return dict(sections=sections, columns=cols, error="SPECIAL_ITEM_UNSUPPORTED")
        else:
            cols.append((_unescape(a), _unescape(z if z is not None else a)))
    return dict(sections=sections, columns=cols, error="")


_TABLE_REF = re.compile(r"([A-Z]{1,3})([1-9][0-9]*)(?::([A-Z]{1,3})([1-9][0-9]*))?")


def table_geometry(t: Dict[str, Any], sheets: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """GATE 1 (P2.2 final geometry closure): is a native table definition internally consistent enough to calculate a
    target from? Read only from the definition as declared: its ref (exact A1 range syntax, rows from 1, columns within
    XFD, start <= end), its header / totals row counts (non-negative integers -- an absent attribute already took its
    ECMA-376 default in the loader, a malformed one is None), their sum within the table height (sections never
    overlap or extend past the range), one declared, named, distinct column per native column, the declared column
    count and ids, a unique table name and a known worksheet. Never repaired, clamped or defaulted here: any finding
    -> INVALID and no structured reference into the table establishes a target."""
    f: List[str] = []
    m = _TABLE_REF.fullmatch(str(t.get("ref") or ""))
    b = None
    if not m:
        f.append("TABLE_RANGE_SYNTAX_INVALID")
    else:
        a, z = tbl._a1(m.group(1) + m.group(2)), tbl._a1((m.group(3) or m.group(1)) + (m.group(4) or m.group(2)))
        b = dict(c1=a[0], r1=a[1], c2=z[0], r2=z[1])
        if max(b["c1"], b["c2"]) > MAX_COLS or max(b["r1"], b["r2"]) > MAX_ROWS:
            f.append("TABLE_RANGE_OUTSIDE_WORKSHEET")
        if b["c1"] > b["c2"] or b["r1"] > b["r2"]:
            f.append("TABLE_RANGE_REVERSED")
    hc, tc, cols = t.get("header_row_count"), t.get("totals_row_count"), t.get("columns")
    for key, v in (("HEADER_ROW_COUNT_INVALID", hc), ("TOTALS_ROW_COUNT_INVALID", tc)):
        if type(v) is not int or v < 0:
            f.append(key)
    height = width = None
    if b and not f:
        height, width = b["r2"] - b["r1"] + 1, b["c2"] - b["c1"] + 1
        if hc > height:
            f.append("HEADER_ROWS_EXCEED_TABLE_HEIGHT")
        if tc > height:
            f.append("TOTALS_ROWS_EXCEED_TABLE_HEIGHT")
        if hc + tc > height:
            f.append("HEADER_AND_TOTALS_ROWS_EXCEED_TABLE_HEIGHT")
    if not isinstance(cols, list) or not all(isinstance(c, str) for c in cols):
        f.append("TABLE_COLUMNS_INVALID")
    else:
        if width is not None and len(cols) != width:
            f.append("COLUMN_COUNT_NOT_TABLE_WIDTH")
        if any(not c.strip() for c in cols):
            f.append("COLUMN_NAME_MISSING")
        if len({c.strip().lower() for c in cols}) != len(cols):
            f.append("COLUMN_NAME_DUPLICATE")
        declared = (t.get("declared") or {}).get("tableColumns_count")
        if declared is not None and declared != str(len(cols)):
            f.append("COLUMN_COUNT_DECLARATION_MISMATCH")
        ids = t.get("column_ids")
        if ids is not None and (len(ids) != len(cols) or any(i is None or not re.fullmatch(r"[0-9]+", i) for i in ids)
                                or len(set(ids)) != len(ids)):
            f.append("COLUMN_IDS_INVALID")
    if t.get("status") != "DECLARED":
        f.append("TABLE_STATUS_NOT_DECLARED")
    if t.get("duplicate_name"):
        f.append("TABLE_NAME_NOT_UNIQUE")
    if sheets is not None and t.get("sheet") not in sheets:
        f.append("TABLE_WORKSHEET_NOT_ESTABLISHED")
    return dict(status="INVALID" if f else "VALID", findings=f, height=height, width=width,
                basis="the native table definition as declared; never repaired, clamped or defaulted")


def _containment(target: Dict[str, int], table: Dict[str, int], rows: Tuple[int, int], cols: Tuple[int, int],
                 target_sheet: str, table_sheet: str) -> List[str]:
    """GATE 2 (P2.2 final geometry closure): the findings that keep a calculated target from being ESTABLISHED -- a
    coordinate below 1 or past the worksheet, start after end, another worksheet, outside the native table, outside the
    validated selector rows, outside the selected columns. [] = contained."""
    f = []
    if min(target.values()) < 1 or target["c2"] > MAX_COLS or target["r2"] > MAX_ROWS:
        f.append("TARGET_COORDINATE_INVALID")
    if target["r1"] > target["r2"] or target["c1"] > target["c2"]:
        f.append("TARGET_RANGE_REVERSED")
    if target_sheet.lower() != table_sheet.lower():
        f.append("TARGET_WORKSHEET_NOT_TABLE_WORKSHEET")
    if not (table["r1"] <= target["r1"] and target["r2"] <= table["r2"] and table["c1"] <= target["c1"] and
            target["c2"] <= table["c2"]):
        f.append("TARGET_OUTSIDE_NATIVE_TABLE")
    if not (rows[0] <= target["r1"] and target["r2"] <= rows[1]):
        f.append("TARGET_OUTSIDE_SELECTOR_SECTION")
    if not (cols[0] <= target["c1"] and target["c2"] <= cols[1]):
        f.append("TARGET_OUTSIDE_SELECTED_COLUMNS")
    return f


def _structured_target(ctx: _Ctx, ref: Dict[str, Any], sheet: str, row: Optional[int] = None) -> Dict[str, Any]:
    name = ref.get("table") or ""
    text = ref.get("text", "")
    t = ctx.tables.get(name.lower())
    if not t:
        return dict(kind="NATIVE_TABLE_REFERENCE", table=name, status="UNRESOLVED", reason="TABLE_NOT_DECLARED",
                    table_identity="UNRESOLVED", target_range="NOT_ESTABLISHED")
    spec = text[text.index("["):] if "[" in text else ""
    sel = parse_selector(spec)
    sections = [x for i, x in enumerate(sel["sections"]) if x not in sel["sections"][:i]]
    geom = t.get("geometry") or table_geometry(t, ctx.sheets)
    base = dict(kind="NATIVE_TABLE_REFERENCE", sheet=t["sheet"], table=t["display_name"], table_range=t["ref"],
                selector=spec, sections=sections, columns=[c[0] if c[0] == c[1] else "%s:%s" % c for c in sel["columns"]],
                this_row="THIS_ROW" in sections,
                table_identity="UNRESOLVED" if "TABLE_NAME_NOT_UNIQUE" in geom["findings"] else "ESTABLISHED",
                target_range="NOT_ESTABLISHED", basis="NATIVE_TABLE_DEFINITION",
                table_metadata=dict(header_row_count=t.get("header_row_count"), totals_row_count=t.get("totals_row_count"),
                                    columns=list(t.get("columns") or []), declared=t.get("declared")),
                table_geometry=dict(status=geom["status"], findings=list(geom["findings"])))

    def unresolved(reason, candidates=()):
        return dict(base, status="UNRESOLVED", reason=reason, candidate_targets=list(candidates))

    if sel["error"]:
        return unresolved(sel["error"])
    if geom["status"] != "VALID":           # gate 1: nothing is calculated from an inconsistent definition
        return unresolved("TABLE_DEFINITION_NOT_ESTABLISHED")
    hc, tc, cols = t["header_row_count"], t["totals_row_count"], t["columns"]
    b = parse_bounds(t["ref"])
    section = _SUPPORTED_SECTIONS.get(frozenset(sections))
    if section is None:
        return unresolved("SELECTOR_COMBINATION_UNSUPPORTED")
    data = (b["r1"] + hc, b["r2"] - tc)
    spans = dict(HEADERS=(b["r1"], b["r1"] + hc - 1) if hc else None, DATA=data if data[0] <= data[1] else None,
                 TOTALS=(b["r2"] - tc + 1, b["r2"]) if tc else None, ALL=(b["r1"], b["r2"]))
    need = {"HEADERS_AND_DATA": ("HEADERS", "DATA"), "DATA_AND_TOTALS": ("DATA", "TOTALS"), "THIS_ROW": ("DATA",)}.get(
        section, (section,))
    missing = [x for x in need if spans[x] is None]
    if missing:
        return unresolved(dict(HEADERS="HEADER_ROW_NOT_PRESENT", TOTALS="TOTALS_ROW_NOT_PRESENT",
                               DATA="DATA_BODY_NOT_PRESENT")[missing[0]])
    lower = [c.lower() for c in cols]
    picked = []
    for first, last in sel["columns"]:
        if first.lower() not in lower or last.lower() not in lower:
            return unresolved("COLUMN_NOT_DECLARED")
        i, j = sorted((lower.index(first.lower()), lower.index(last.lower())))
        picked.append((b["c1"] + i, b["c1"] + j))
    c1, c2 = picked[0] if len(picked) == 1 else (b["c1"], b["c2"])
    r1, r2 = spans[need[0]][0], spans[need[-1]][1]
    if section == "THIS_ROW":
        if not (row and sheet.lower() == t["sheet"].lower() and data[0] <= row <= data[1]):
            cand = dict(kind="NATIVE_TABLE_COLUMN" if picked else "NATIVE_TABLE", sheet=t["sheet"],
                        range=_addr(c1, data[0], c2, data[1]), status="CANDIDATE",
                        note="the table's data body: the one row a current-row reference names is not established")
            return unresolved("THIS_ROW_CONTEXT_NOT_ESTABLISHED", [cand] if len(picked) <= 1 else [])
        r1 = r2 = row
    if len(picked) > 1:
        # several column areas: each is a candidate on its own; never one contiguous rectangle in their place
        return unresolved("MULTIPLE_COLUMN_AREAS_UNSUPPORTED", [
            dict(kind="NATIVE_TABLE_COLUMN", sheet=t["sheet"], range=_addr(a, r1, z, r2), status="CANDIDATE")
            for a, z in picked])
    tgt = dict(r1=r1, c1=c1, r2=r2, c2=c2)
    region = (data if section == "THIS_ROW" else (spans[need[0]][0], spans[need[-1]][1]))
    contained = _containment(tgt, b, region, (picked[0] if picked else (b["c1"], b["c2"])),
                             sheet if section == "THIS_ROW" else t["sheet"], t["sheet"])
    if picked and {lower[c1 - b["c1"]], lower[c2 - b["c1"]]} != {x.lower() for x in sel["columns"][0]}:
        contained.append("TARGET_COLUMNS_NOT_SELECTED_COLUMNS")
    if contained:                           # gate 2: a calculated target outside its table / section / columns
        return dict(unresolved("TARGET_CONTAINMENT_NOT_ESTABLISHED"), containment_findings=contained)
    out = _target(ctx, t["sheet"], tgt, "NATIVE_TABLE_COLUMN" if picked else "NATIVE_TABLE")
    out.update({k: v for k, v in base.items() if k not in ("kind", "sheet")}, section=section, status="ESTABLISHED",
               target_range="ESTABLISHED", columns=[cols[k - b["c1"]] for k in range(c1, c2 + 1)] if picked else [],
               note="the native cells the selector names in the table definition (section rows x selected columns)")
    return out


def _established_regions(e: Dict[str, Any]) -> List[str]:
    """The regions an edge's target occupies -- only for an ESTABLISHED edge: an unresolved / candidate target is never
    a dependency, a relationship or a summary reference (P2.2 targeted closure)."""
    return list((e.get("target") or {}).get("regions") or []) if e.get("status") == "ESTABLISHED" else []


def _name_chain(ctx: _Ctx, word: str, scope_sheet: Optional[str], stack: Tuple[str, ...], depth: int
                ) -> Dict[str, Any]:
    """Bounded, scope-aware traversal of a defined name: the containing sheet's scope first, else the workbook scope;
    a name already on the stack is a CYCLE; past MAX_NAME_DEPTH the traversal abstains. Definitions are classified by
    the loader's own syntax rules -- nothing evaluated, no linked workbook opened."""
    from backend.docint import loader
    defs = [d for d in ctx.names if d["name"].lower() == word.lower()]
    own = [d for d in defs if scope_sheet and d["scope"].lower() == scope_sheet.lower()]
    chosen = own or [d for d in defs if d["scope"] == loader.WORKBOOK_SCOPE]
    key = "%s@%s" % (word.lower(), (chosen[0]["scope"] if len(chosen) == 1 else "?"))
    if key in stack:
        return dict(name=word, status="UNRESOLVED", reason="CIRCULAR_NAME_REFERENCE", cycle=list(stack) + [key],
                    targets=[], external=None)
    if depth > MAX_NAME_DEPTH:
        return dict(name=word, status="UNRESOLVED", reason="NAME_DEPTH_LIMIT", targets=[], external=None)
    if len(chosen) != 1:
        return dict(name=word, status="UNRESOLVED", reason="NAME_SCOPE_NOT_ESTABLISHED" if defs else
                    "NAME_DEFINITION_UNAVAILABLE", targets=[], external=None)
    d = chosen[0]
    if not d.get("definition"):
        return dict(name=word, scope=d["scope"], status="UNRESOLVED", reason="NAME_DEFINITION_UNAVAILABLE",
                    targets=[], external=None)
    names_meta = dict(sheets={s.lower() for s in ctx.sheets}, tables=set(ctx.tables), names={x["name"].lower()
                      for x in ctx.names}, name_defs={}, external_links=len(ctx.ext))
    for x in ctx.names:
        names_meta["name_defs"].setdefault(x["name"].lower(), []).append(x)
    refs = loader.formula_references(d["definition"], names_meta, None, sheet=None, _nested=True)["references"]
    targets = [_resolve_reference(ctx, r, None, stack + (key,), depth + 1) for r in refs]
    statuses = [t["status"] for t in targets]
    exts = [t.get("external") for t in targets]
    status = ("NO_REFERENCES" if not refs else "ESTABLISHED" if all(x == "ESTABLISHED" for x in statuses) else
              "UNRESOLVED" if "UNRESOLVED" in statuses else "CANDIDATE")
    external = True if True in exts else None if None in exts else False
    return dict(name=word, scope=d["scope"], definition=d["definition"], depth=depth, status=status,
                targets=targets, external=external)


def _resolve_reference(ctx: _Ctx, r: Dict[str, Any], sheet: Optional[str], stack: Tuple[str, ...], depth: int,
                       row: Optional[int] = None) -> Dict[str, Any]:
    from backend.docint import loader as L
    cls, text = r.get("reference_class"), r.get("text", "")
    e = dict(reference=text, reference_class=cls, status="UNRESOLVED", external=None)
    if cls in (L.LOCAL_CELL, L.LOCAL_RANGE):
        b = parse_bounds(text)
        if sheet is None:
            e.update(reason="SHEET_OF_DEFINITION_NOT_ESTABLISHED", target=dict(kind="UNKNOWN"))
        else:
            e.update(target=_target(ctx, sheet, b, "CELL" if b and _cells_of(b) == 1 else "RANGE"),
                     status="ESTABLISHED" if b else "UNRESOLVED", external=False)
    elif cls == L.INTERNAL_WORKSHEET:
        q, tail = _split_qualified(text)
        sheets = (q or "").split(":")
        b = parse_bounds(tail)
        if len(sheets) == 2:
            e.update(target=dict(kind="THREE_D_RANGE", sheets=sheets, range=tail, expanded=False),
                     status="CANDIDATE", external=False, reason="THREE_D_REFERENCE_SPANS_SHEETS")
        else:
            real = next((s for s in ctx.sheets if s.lower() == (q or "").lower()), q)
            e.update(target=_target(ctx, real, b, "CELL" if b and _cells_of(b) == 1 else "RANGE"),
                     status="ESTABLISHED" if b else "UNRESOLVED", external=False)
    elif cls == L.LOCAL_STRUCTURED_TABLE:
        tgt = _structured_target(ctx, r, sheet or "", row)
        # a declared local table is not external whether or not its target range is established
        e.update(target=tgt, status=tgt.get("status", "UNRESOLVED"), external=False if tgt.get("table_identity") ==
                 "ESTABLISHED" else None, reason=tgt.get("reason", ""))
    elif cls == L.LOCAL_DEFINED_NAME:
        word = r.get("name") or re.sub(r"^.*!", "", text)
        chain = _name_chain(ctx, word, r.get("qualifier") or sheet, stack, depth)
        # the first level is the accepted P2.1 reading; a target reached THROUGH a nested name is a candidate at most
        nested = any(t.get("reference_class") == L.LOCAL_DEFINED_NAME for t in chain["targets"])
        st = "ESTABLISHED" if chain["status"] == "NO_REFERENCES" else chain["status"]
        if nested and st == "ESTABLISHED":
            st = "CANDIDATE"
        e.update(target=dict(kind="DEFINED_NAME", name=word, chain=chain), status=st, external=chain.get("external"),
                 traversal="NESTED_NAME_TRAVERSAL" if nested else "ONE_LEVEL", reason=chain.get("reason", ""))
    elif cls == L.EXTERNAL_WORKBOOK:
        idx = r.get("external_link_index")
        link = next((x for x in ctx.ext if x.get("index") == idx), None) if idx else None
        e.update(target=dict(kind="EXTERNAL_WORKBOOK", qualifier=r.get("qualifier", ""), external_link_index=idx,
                             declared_targets=(link or {}).get("targets", []), opened=False, followed=False),
                 status="ESTABLISHED", external=True,
                 reason="EXTERNAL_DEPENDENCY_CONFIRMED_BY_SYNTAX: the linked workbook is never opened")
    elif cls == L.DYNAMIC_REFERENCE:
        e.update(target=dict(kind="DYNAMIC"), reason="TARGET_COMPUTED_AT_EVALUATION")
    else:
        e.update(target=dict(kind="UNKNOWN"), reason=r.get("reason", "REFERENCE_NOT_ESTABLISHED"))
    return e


# ── the workbook representation ──────────────────────────────────────────────────────────────────────────────────
def analyse(doc: Dict[str, Any], tables: List[ExtractedTable]) -> Optional[Dict[str, Any]]:
    grids = [g for g in doc.get("grids") or [] if g.get("kind") in ("xlsx", "csv")]
    if not grids and not doc.get("package_sheets"):
        return None
    doc_sha = doc.get("sha256", "")
    headers = prov.native_sheets(doc)
    by_name = {h["sheet"]: h for h in headers.values()}
    limitations: List[Dict[str, Any]] = []
    sheets_out, regions_by_sheet, cells_by_sheet = [], {}, {}
    table_regions: Dict[Tuple[str, str], Dict[str, int]] = {}
    for t in tables:
        pts = [tbl._a1(c.ref.cell) for r in t.rows for c in r if c.ref.cell and t.kind in ("xlsx", "csv")]
        pts = [p for p in pts if p]
        if pts:
            table_regions[(t.sheet, t.table_id)] = dict(c1=min(p[0] for p in pts), r1=min(p[1] for p in pts),
                                                        c2=max(p[0] for p in pts), r2=max(p[1] for p in pts))
    native_tables: Dict[str, Dict[str, Any]] = {}
    for g in grids:
        for nt in g.get("native_tables") or []:
            if nt.get("display_name"):
                key = nt["display_name"].lower()
                prev = native_tables.get(key)   # a workbook table name is unique: a repeat establishes no identity
                native_tables[key] = dict(nt, sheet=g.get("sheet", ""), duplicate_name=prev is not None)
                if prev is not None:
                    native_tables[key]["duplicate_of"] = dict(sheet=prev["sheet"], ref=prev.get("ref"))
    for nt in native_tables.values():
        nt["geometry"] = table_geometry(nt, by_name)
    region_list: List[Dict[str, Any]] = []
    for g in grids:
        sheet = g.get("sheet", "")
        h = by_name.get(sheet) or {}
        skey = prov.sheet_key(doc_sha, h.get("locator_kind", WORKSHEET_CELL), h.get("sheet_index"), sheet)
        cells = _sheet_cells(g)
        cells_by_sheet[sheet] = cells
        merges = h.get("merges") or []
        regs = _regions(skey, doc_sha, cells, merges)
        for reg in regs:
            leaf_row, columns, hh, band_native = None, [], None, ()
            if len({r for r, _ in reg["cells"]}) >= 2 and reg["c2"] > reg["c1"]:
                view = _region_table(sheet, reg, cells, g.get("merged_ranges") or [], HEADER_ROWS)
                hh = tbl.header_hierarchy(view, g.get("merged_ranges") or [])
                if hh:
                    leaf_row = view.rows[hh["leaf_row"]][0].ref.row
                    band_native = tuple(view.rows[i][0].ref.row for i in hh["band_rows"])
                    for col in hh["columns"]:
                        cl = [dict(cell=p.get("cell"), line=None) for p in col["path"]] + \
                             ([dict(cell=col["leaf"].get("cell"), line=None)] if col["leaf"] else [])
                        sem = prov.candidate_semantics(col["path_labels"], cl, col["relationship_status"])
                        ident = prov.mapping_identity(doc, view, col, cl)
                        columns.append(dict(column=_col(reg["c1"] + col["column"]), path_labels=col["path_labels"],
                                            header_cells=[c["cell"] for c in cl],
                                            relationship_status=col["relationship_status"],
                                            unresolved=col["unresolved"],
                                            units=sorted({m.group(0).strip().lower() for lab in col["path_labels"]
                                                          for m in _UNIT.finditer(lab)}),
                                            periods=sorted({m.group(0).lower() for lab in col["path_labels"]
                                                            for m in _PERIOD.finditer(lab)}),
                                            mapping_id=ident.get("mapping_id", ""),
                                            measure_candidates=sem["measure_candidates"],
                                            qualifier_candidates=[q["qualifier"] for q in sem["qualifier_candidates"]],
                                            semantic_status=sem["status"]))
            roles = _row_roles(reg, cells, leaf_row, band_native)
            reg.update(sheet=sheet, sheet_key=skey, occupied_cells=len(reg["cells"]),
                       numeric_cells=sum(1 for k in reg["cells"] if cells[k]["numeric"]),
                       formula_cells=sum(1 for k in reg["cells"] if cells[k]["formula"]),
                       row_roles=roles, header=dict(leaf_native_row=leaf_row, columns=columns,
                                                    levels=(hh or {}).get("levels", 0),
                                                    repeated_labels=(hh or {}).get("repeated_labels", []),
                                                    basis="P2.1 header hierarchy on native coordinates (structure "
                                                          "only)") if hh else None)
            reg["kind"] = _kind_candidates(reg, cells, roles)
            reg["merges"] = [m["range"] for m in merges if _overlap(reg, m)]
            reg["native_tables"] = [dict(name=nt["display_name"], ref=nt["ref"],
                                         relation=("EQUAL" if parse_bounds(nt["ref"]) and all(
                                             parse_bounds(nt["ref"])[k] == reg[k] for k in ("r1", "c1", "r2", "c2"))
                                             else "OVERLAPS"))
                                    for nt in native_tables.values() if nt["sheet"] == sheet and parse_bounds(nt["ref"])
                                    and _overlap(reg, parse_bounds(nt["ref"]))]
            reg["extracted_tables"] = []
            for (s, tid), b in table_regions.items():
                if s == sheet and _overlap(reg, b):
                    rel = ("EQUAL" if all(b[k] == reg[k] for k in ("r1", "c1", "r2", "c2")) else
                           "TABLE_INSIDE_REGION" if b["r1"] >= reg["r1"] and b["r2"] <= reg["r2"] and
                           b["c1"] >= reg["c1"] and b["c2"] <= reg["c2"] else "OVERLAPS")
                    reg["extracted_tables"].append(dict(table_id=tid, relation=rel))
        for reg in regs:
            reg["context_labels"] = _context_labels(reg, cells, regs)
            reg["periods"] = sorted({m.group(0).lower() for x in reg["context_labels"] for m in _PERIOD.finditer(x["text"])})
        regions_by_sheet[sheet] = regs
        region_list += regs
        # an extracted (P1) table that spans several blank-column-separated regions is named, never re-segmented
        for (s, tid), b in table_regions.items():
            hit = [r["region_id"] for r in regs if s == sheet and _overlap(r, b)]
            if len(hit) > 1:
                limitations.append(dict(code="EXTRACTED_TABLE_SPANS_SEPARATED_REGIONS", sheet=sheet, table_id=tid,
                                        regions=hit, note="the P1 table extractor ends a table at blank rows only; "
                                                          "the regions keep the side-by-side structure (P1 tables are "
                                                          "not re-segmented in P2.2)"))
        texts = [(x["ref"], x["text"]) for x in cells.values() if x["text"] and not x["numeric"]]
        numeric_share = (sum(1 for x in cells.values() if x["numeric"]) / len(cells)) if cells else 0.0
        fcount = len(g.get("formula_cells") or {})
        filled = sum(1 for x in cells.values() if not x["formula"])
        content = ("EMPTY" if not cells else "FORMULAS_ONLY" if fcount and not filled else
                   "VALUES_AND_FORMULAS" if fcount else "VALUES")
        if content == "EMPTY" and g.get("cell_presence_known") is False:
            content = "EMPTY_PRESENCE_UNKNOWN"
        used = (_addr(min(c for _, c in cells), min(r for r, _ in cells), max(c for _, c in cells),
                      max(r for r, _ in cells)) if cells else "")
        budget = g.get("grid_budget") or {}
        lims = []
        if budget.get("status") == "EXCEEDED":
            lims.append(dict(code="GRID_POSITION_BUDGET_EXCEEDED", first_row_outside_grid=budget.get("first_row_outside_grid"),
                             overflow_stored_cells=budget.get("overflow_stored_cells"),
                             note="rows from this native row are kept in the native registry and the regions, not in "
                                  "the positional grid / page text / P1 tables"))
        sheets_out.append(dict(
            sheet_id=skey, index=g.get("sheet_index", g.get("page")), name=sheet, kind=g.get("kind"),
            visibility=g.get("sheet_state", "") or ("visible" if g.get("kind") == "xlsx" else ""),
            visibility_authority="NONE: visibility is retained, never a reason to select, discard or trust a sheet",
            dimension_declared=g.get("dimension", ""), used_range=used, stored_cells=g.get("stored_cell_count"),
            occupied_cells=len(cells), formula_cells=fcount, explicit_blank_cells=len(g.get("explicit_blank_cells") or []),
            merged_ranges=len(g.get("merged_ranges") or []), native_tables=[t.get("display_name") for t in
                                                                           g.get("native_tables") or []],
            content=content, traversal=g.get("traversal", "RECORDS" if g.get("kind") == "csv" else "DENSE_ROWS"),
            regions=[r["region_id"] for r in regs],
            extracted_tables=sorted({tid for (s, tid) in table_regions if s == sheet}),
            role=_role_candidates(sheet, texts, fcount, numeric_share), limitations=lims))
    # sheets the package declares that are not readable worksheets stay listed
    read = {s["name"] for s in sheets_out}
    limited = doc.get("resource_limited") or {}
    pre = {x.get("sheet"): x for x in (limited.get("preflight") or {}).get("sheets") or []}
    if limited:
        limitations.append(dict(code="RESOURCE_LIMITED", stage=limited.get("stage"), preflight=dict(
            {k: v for k, v in (limited.get("preflight") or {}).items() if k != "sheets"}), review_required=True,
            note="worksheet cells were not read (resource gate before allocation); the sheets are listed, never empty"))
    for ps in doc.get("package_sheets") or []:
        if ps.get("name") not in read and limited and ps.get("part_kind") == "worksheet":
            sheets_out.append(dict(sheet_id=sha(doc_sha, "package-sheet", ps.get("position"), ps.get("name"))[:16],
                                   index=ps.get("position"), name=ps.get("name"), kind="xlsx",
                                   visibility=ps.get("state"), content="NOT_READ_RESOURCE_LIMITED",
                                   dimension_declared=(pre.get(ps.get("name")) or {}).get("dimension", ""),
                                   visibility_authority="NONE", regions=[], extracted_tables=[],
                                   role=dict(status="UNKNOWN", candidates=[], selected=None, name_hint=[]),
                                   limitations=[dict(code="RESOURCE_LIMITED", part=ps.get("part"),
                                                     preflight=pre.get(ps.get("name")),
                                                     note="the worksheet's cells were not read: not empty, not "
                                                          "complete")]))
        elif ps.get("name") not in read:
            sheets_out.append(dict(sheet_id=sha(doc_sha, "package-sheet", ps.get("position"), ps.get("name"))[:16],
                                   index=ps.get("position"), name=ps.get("name"), kind=ps.get("part_kind"),
                                   visibility=ps.get("state"), content="NOT_READ_AS_WORKSHEET",
                                   visibility_authority="NONE", regions=[], extracted_tables=[],
                                   role=dict(status="UNKNOWN", candidates=[], selected=None, name_hint=[]),
                                   limitations=[dict(code="SHEET_NOT_READ", part=ps.get("part"),
                                                     part_present=ps.get("part_present"),
                                                     note="a %s part is listed but carries no worksheet cells" %
                                                          ps.get("part_kind"))]))
    sheets_out.sort(key=lambda s: (s.get("index") or 0))
    ctx = _Ctx(doc, by_name, regions_by_sheet, native_tables, doc.get("defined_names") or [],
               doc.get("external_links") or [], table_regions)
    deps, edge_count = _dependencies(ctx, grids, limitations)
    region_of = {(reg["sheet"], k): reg["region_id"] for reg in region_list for k in reg["cells"]}
    rels = _relationships(region_list, deps, sheets_out, cells_by_sheet, region_of)
    summaries, recon = _summaries(region_list, deps, cells_by_sheet, region_of, rels)
    for reg in region_list:
        reg["cells"] = len(reg["cells"])          # the occupied cells themselves stay in the native registry
    wb = dict(version=WORKBOOK_VERSION, workbook_id=sha(doc_sha, "workbook")[:24], content_hash=doc_sha,
              identity_basis="CONTENT_HASH: the immutable workbook content; document-instance / version binding is "
                             "recorded separately (binding) and never merged by equal content",
              binding=None, sheet_count=len(sheets_out), sheets=sheets_out, regions=region_list,
              native_tables=[dict(name=t["display_name"], sheet=t["sheet"], ref=t["ref"], columns=t["columns"],
                                  header_row_count=t.get("header_row_count"), totals_row_count=t.get("totals_row_count"),
                                  status=t.get("status"), declared=t.get("declared"),
                                  geometry=dict(status=t["geometry"]["status"], findings=t["geometry"]["findings"]))
                             for t in native_tables.values()],
              defined_names=[dict(name=d["name"], scope=d["scope"], definition=d.get("definition"))
                             for d in doc.get("defined_names") or []],
              external_links=doc.get("external_links") or [],
              dependencies=deps, relationships=rels, summary_correspondence=summaries,
              reconciliation_candidates=recon, limitations=limitations,
              counts=dict(sheets=len(sheets_out), hidden_sheets=sum(1 for s in sheets_out if s.get("visibility") in
                                                                    ("hidden", "veryHidden")),
                          regions=len(region_list), edges=edge_count, relationships=len(rels),
                          unresolved_relationships=sum(1 for r in rels if r["status"] == "UNRESOLVED"),
                          unresolved_edges=sum(1 for e in deps["edges"] if e["status"] == "UNRESOLVED")),
              authority=dict(financial=NO_AUTHORITY, selection=None,
                             note="structure and candidates only; the P1 restrictions remain the one gate"))
    return wb


def _dependencies(ctx: _Ctx, grids, limitations) -> Tuple[Dict[str, Any], int]:
    edges, precedents, dependents = [], {}, {}
    for g in grids:
        sheet = g.get("sheet", "")
        h = ctx.sheets.get(sheet) or {}
        for ref, f in sorted((g.get("formula_cells") or {}).items(), key=lambda kv: (kv[1].get("row") or 0,
                                                                                    kv[1].get("column") or 0)):
            src_id = prov.cell_id(h.get("document_sha256", ""), h.get("locator_kind", WORKSHEET_CELL),
                                  h.get("sheet_index"), sheet, ref)
            lookup = bool(_LOOKUP.search(str(f.get("formula") or "")))
            for k, r in enumerate(f.get("references") or []):
                if len(edges) >= MAX_EDGES:
                    limitations.append(dict(code="DEPENDENCY_EDGE_BUDGET_EXCEEDED", budget=MAX_EDGES,
                                            first_unrecorded=dict(sheet=sheet, cell=ref)))
                    return dict(edges=edges, precedents=precedents, dependents=dependents,
                                complete=False), len(edges)
                e = _resolve_reference(ctx, r, sheet, (), 0, f.get("row"))
                e.update(edge_id=sha(src_id, k, r.get("text", ""))[:16],
                         source=dict(sheet=sheet, cell=ref, cell_id=src_id, formula=f.get("formula"),
                                     stored_result=f.get("stored_result"), cached_value=f.get("cached_value")),
                         function_context="LOOKUP" if lookup else "", evaluated=False)
                edges.append(e)
                precedents.setdefault(src_id, []).append(e["edge_id"])
                for rid in _established_regions(e):
                    dependents.setdefault(rid, []).append(e["edge_id"])
    return dict(edges=edges, precedents=precedents, dependents=dependents, complete=True,
                note="candidate precedents (by formula cell id) and dependents (by target region id); references are "
                     "syntax, never verified arithmetic"), len(edges)


def _relationships(regions, deps, sheets, cells_by_sheet, region_of) -> List[Dict[str, Any]]:
    by_id = {r["region_id"]: r for r in regions}
    sheet_of = {s["name"]: s for s in sheets}
    out: List[Dict[str, Any]] = []

    def add(kind, a, b, status, basis, **extra):
        out.append(dict(relationship_id=sha(kind, a, b, basis)[:16], type=kind, source_region=a, target_region=b,
                        status=status, basis=basis, financial_authority=NO_AUTHORITY, **extra))

    # formula references between regions (aggregated per region pair)
    pairs: Dict[Tuple[str, str], List[Dict[str, Any]]] = {}
    for e in deps["edges"]:
        src = region_of.get((e["source"]["sheet"], tuple(_rc(e["source"]["cell"]))))
        for tid in _established_regions(e):
            if src and tid != src:
                pairs.setdefault((src, tid), []).append(e)
    for (a, b), es in pairs.items():
        ra, rb = by_id[a], by_id[b]
        cross = ra["sheet"] != rb["sheet"]
        add("FORMULA_REFERENCE", a, b, "ESTABLISHED", "NATIVE_FORMULA_REFERENCE",
            cross_sheet=cross, edges=[e["edge_id"] for e in es[:50]], edge_count=len(es),
            example_cells=[e["source"]["cell"] for e in es[:5]],
            interpretation="CANDIDATE: a reference is syntax; what the dependency means is unresolved")
        kinds_a = {c["kind"] for c in ra["kind"]["candidates"]}
        kinds_b = {c["kind"] for c in rb["kind"]["candidates"]}
        if any(e.get("function_context") == "LOOKUP" for e in es):
            add("LOOKUP_RELATIONSHIP", a, b, "CANDIDATE", "LOOKUP_FUNCTION_OVER_TARGET")
        if "SUMMARY" in kinds_a or ra["row_roles"]["counts"].get("SUMMARY_ROW"):
            tgt_roles = {c["role"] for c in (sheet_of.get(rb["sheet"], {}).get("role") or {}).get("candidates", [])}
            kind = ("SUMMARY_TO_WORKING_SHEET" if tgt_roles & {"ASSESSMENT_WORKING", "TAX_WORKING",
                                                              "SUPPORTING_CALCULATION"} or
                    sheet_of.get(rb["sheet"], {}).get("visibility") in ("hidden", "veryHidden")
                    else "SUMMARY_TO_DETAIL")
            add(kind, a, b, "CANDIDATE", "FORMULA_REFERENCE_FROM_SUMMARY_REGION",
                competing_targets=sorted({t for (x, t) in pairs if x == a and t != b}))
        if cross and sheet_of.get(rb["sheet"], {}).get("visibility") in ("hidden", "veryHidden") and \
                sheet_of.get(ra["sheet"], {}).get("visibility") in ("visible", ""):
            add("SUPPORTING_CALCULATION", a, b, "CANDIDATE", "VISIBLE_SHEET_REFERENCES_HIDDEN_SHEET",
                visibility=sheet_of[rb["sheet"]]["visibility"],
                note="visibility is retained as evidence only: it never makes the hidden sheet authoritative")
    # adjacency (geometry fact, never a dependency)
    by_sheet: Dict[str, List[Dict[str, Any]]] = {}
    for r in regions:
        by_sheet.setdefault(r["sheet"], []).append(r)
    for sheet, regs in by_sheet.items():
        for r in regs:
            if r.get("blank_columns_before") is not None:
                left = next((o for o in regs if o["band"] == r["band"] and o["c2"] == r["c1"] - r["blank_columns_before"] - 1), None)
                if left:
                    add("ADJACENT_REGIONS", left["region_id"], r["region_id"], "ESTABLISHED", "NATIVE_GEOMETRY",
                        direction="HORIZONTAL", separation_columns=r["blank_columns_before"],
                        dependency="NOT_ESTABLISHED: adjacency is never a verified dependency",
                        same_table_hypothesis="CANDIDATE" if r["blank_columns_before"] == 1 else "UNRESOLVED")
    # repeated / continued tables and shared templates
    tables_ = [r for r in regions if r.get("header") and r["header"]["columns"]]
    for i, a in enumerate(tables_):
        for b in tables_[i + 1:]:
            pa = [tuple(_norm(x) for x in c["path_labels"]) for c in a["header"]["columns"]]
            pb = [tuple(_norm(x) for x in c["path_labels"]) for c in b["header"]["columns"]]
            leaf_a = [p[-1] for p in pa if p]
            leaf_b = [p[-1] for p in pb if p]
            if len(leaf_a) < 2 or leaf_a != leaf_b:
                continue
            same_paths = pa == pb
            ctx_a = [_norm(x["text"]) for x in a["context_labels"]]
            ctx_b = [_norm(x["text"]) for x in b["context_labels"]]
            reasons_for, reasons_against = [], []
            if a["sheet"] == b["sheet"]:
                between = [r for r in by_sheet[a["sheet"]] if r is not a and r is not b and
                           a["r2"] < r["r1"] < b["r1"] and _overlap(dict(r1=0, r2=MAX_ROWS, c1=a["c1"], c2=a["c2"]), r)]
                if not between:
                    reasons_for.append("CONSECUTIVE_REGIONS_SAME_SHEET")
                else:
                    reasons_against.append("OTHER_REGIONS_BETWEEN")
            else:
                reasons_against.append("DIFFERENT_SHEETS")
            if a["row_roles"]["counts"].get("SUMMARY_ROW"):
                reasons_against.append("FIRST_REGION_CLOSED_BY_SUMMARY_ROW")
            if ctx_a and ctx_b and ctx_a != ctx_b:
                reasons_against.append("DISTINCT_CONTEXT_LABELS")
            if a["periods"] and b["periods"] and a["periods"] != b["periods"]:
                reasons_against.append("DIFFERENT_PERIODS")
            if not same_paths:
                reasons_against.append("HEADER_PATHS_DIFFER_ABOVE_LEAF")
            hyps = ["POSSIBLE_CONTINUATION", "SEPARATE_TABLE_SIMILAR_STRUCTURE"]
            if a["periods"] and b["periods"] and a["periods"] != b["periods"]:
                kind = "REPEATED_REPORTING_PERIOD"
            elif a["sheet"] != b["sheet"]:
                kind = "SHARED_STRUCTURAL_TEMPLATE"
            elif reasons_for and not reasons_against:
                kind = "POSSIBLE_CONTINUATION"
            else:
                kind = "SEPARATE_TABLE_SIMILAR_STRUCTURE"
            add(kind, a["region_id"], b["region_id"], "CANDIDATE" if kind != "SEPARATE_TABLE_SIMILAR_STRUCTURE"
                or reasons_against else "UNRESOLVED", "MATCHING_HEADER_LEAF_LABELS",
                competing_hypotheses=hyps, evidence_for_continuation=reasons_for,
                evidence_against_continuation=reasons_against, periods=dict(source=a["periods"], target=b["periods"]),
                context=dict(source=[x["text"] for x in a["context_labels"]][:4],
                             target=[x["text"] for x in b["context_labels"]][:4]),
                tables_kept_separate=True, concatenated=False,
                note="matching headings never prove continuation; both table identities are kept and nothing is "
                     "concatenated, merged or counted twice",
                column_alignment=align_columns(a, b))
    return out


def _rc(ref: str) -> Tuple[int, int]:
    p = tbl._a1(ref) or (0, 0)
    return p[1], p[0]


def align_columns(a: Dict[str, Any], b: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Column correspondence between two regions on COMPLETE header paths. An identical full path is a structural
    path match (a candidate, never an equivalence of values); an equal leaf under different parents is LEAF_ONLY
    (kept apart: 'Original Cost / Qty' is not 'Replacement Cost / Qty'); several targets compete; none -> UNMATCHED.
    Units, periods and candidate measure / qualifier readings travel with each side; no financial equivalence."""
    out = []
    for ca in a["header"]["columns"]:
        pa = [_norm(x) for x in ca["path_labels"]]
        full = [cb for cb in b["header"]["columns"] if [_norm(x) for x in cb["path_labels"]] == pa]
        leaf = [cb for cb in b["header"]["columns"] if cb not in full and cb["path_labels"] and pa and
                _norm(cb["path_labels"][-1]) == pa[-1]]
        st = ("STRUCTURAL_PATH_MATCH" if len(full) == 1 else "COMPETING_PATH_MATCHES" if len(full) > 1 else
              "LEAF_ONLY_MATCH" if leaf else "UNMATCHED")
        out.append(dict(source_column=ca["column"], source_path=ca["path_labels"], source_mapping_id=ca["mapping_id"],
                        status=st, targets=[dict(column=c["column"], path=c["path_labels"], mapping_id=c["mapping_id"],
                                                 units=c["units"], periods=c["periods"],
                                                 measure_candidates=c["measure_candidates"],
                                                 qualifier_candidates=c["qualifier_candidates"])
                                            for c in (full or leaf)],
                        source_units=ca["units"], source_periods=ca["periods"],
                        source_measure_candidates=ca["measure_candidates"],
                        source_qualifier_candidates=ca["qualifier_candidates"],
                        uncertainty=([] if len(full) == 1 else ["DIFFERENT_PARENT_PATH"] if leaf and not full
                                     else ["SEVERAL_TARGETS"] if len(full) > 1 else ["NO_TARGET"]),
                        financial_equivalence=NO_AUTHORITY))
    return out


def _summaries(regions, deps, cells_by_sheet, region_of, rels) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Summary cells (figures / formulas in SUMMARY_ROW rows or SUMMARY-candidate regions), each with: DIRECT formula
    references to other regions (their edges), equal values elsewhere WITHOUT a reference (COINCIDENT_VALUE, never a
    relationship), or UNRESOLVED. Competing readings of one label across sheets kept side by side; none selected."""
    by_src: Dict[str, List[Dict[str, Any]]] = {}
    for e in deps["edges"]:
        by_src.setdefault(e["source"]["cell_id"], []).append(e)
    total_cells: List[Tuple[Dict[str, Any], Dict[str, Any], str]] = []
    for reg in regions:
        roles = reg["row_roles"]["rows"]
        summary_region = any(c["kind"] == "SUMMARY" for c in reg["kind"]["candidates"])
        cells = cells_by_sheet[reg["sheet"]]
        rows: Dict[int, List[Dict[str, Any]]] = {}
        for (r, c) in sorted(reg["cells"]):
            rows.setdefault(r, []).append(cells[(r, c)])
        for r, xs in rows.items():
            if roles.get(str(r)) != "SUMMARY_ROW" and not summary_region:
                continue
            label = next((x["text"] for x in xs if x["text"] and not x["numeric"]), "")
            for x in xs:
                if x["numeric"] or x["formula"]:
                    total_cells.append((reg, x, label))
    values: Dict[str, List[Tuple[Dict[str, Any], Dict[str, Any]]]] = {}
    for reg, x, _ in total_cells:
        if x["value"] is not None and not isinstance(x["value"], bool):
            values.setdefault(str(x["value"]), []).append((reg, x))
    out, recon = [], []
    src_of = {(e["source"]["sheet"], e["source"]["cell"]): e["source"]["cell_id"] for e in deps["edges"]}
    for reg, x, label in total_cells:
        h_id = src_of.get((reg["sheet"], x["ref"]))
        edges = by_src.get(h_id, []) if h_id else []
        outside = [e for e in edges if any(t != reg["region_id"] for t in _established_regions(e))]
        coincident = [dict(sheet=o["sheet"], cell=y["ref"], region=o["region_id"])
                      for o, y in values.get(str(x["value"]), []) if y is not x and o["region_id"] != reg["region_id"]] \
            if x["value"] is not None else []
        status = ("DIRECT_FORMULA_REFERENCE" if outside else "COINCIDENT_VALUE_ONLY" if coincident and not x["formula"]
                  else "LOCAL_FORMULA" if edges else "UNRESOLVED")
        rec = dict(sheet=reg["sheet"], cell=x["ref"], region=reg["region_id"], label=label, value=x["value"],
                   printed=x["text"], origin="FORMULA" if x["formula"] else "LITERAL", status=status,
                   references=[dict(edge=e["edge_id"], target=(e.get("target") or {}).get("range"),
                                    target_sheet=(e.get("target") or {}).get("sheet"),
                                    target_regions=(e.get("target") or {}).get("regions")) for e in outside],
                   coincident_values=coincident[:10],
                   note=("equal values elsewhere WITHOUT a formula reference: never a proven relationship"
                         if status == "COINCIDENT_VALUE_ONLY" else ""),
                   formula_correctness="NOT_VERIFIED", selected=None, financial_authority=NO_AUTHORITY)
        out.append(rec)
        for e in outside:
            tgt = e.get("target") or {}
            if tgt.get("cell_count") == 1:
                tcells = cells_by_sheet.get(tgt.get("sheet"), {})
                b = tgt.get("bounds") or {}
                y = tcells.get((b.get("r1"), b.get("c1")))
                recon.append(dict(comparison_id=sha("summary-cell", x["ref"], e["edge_id"])[:16],
                                  kind="SUMMARY_TO_REFERENCED_CELL", left=dict(sheet=reg["sheet"], cell=x["ref"],
                                                                               value=x["value"], printed=x["text"]),
                                  right=dict(sheet=tgt.get("sheet"), cell=tgt.get("range"),
                                             value=(y or {}).get("value"), printed=(y or {}).get("text")),
                                  observation=("EQUAL_AS_STORED" if y is not None and str(y.get("value")) == str(x["value"])
                                               else "DIFFERENT_AS_STORED" if y is not None else "TARGET_NOT_OCCUPIED"),
                                  status="UNVERIFIED_DIAGNOSTIC", resolution=None, financial_authority=NO_AUTHORITY,
                                  note="stored values side by side; no formula is evaluated and no discrepancy is "
                                       "resolved"))
            else:
                recon.append(dict(comparison_id=sha("summary-range", x["ref"], e["edge_id"])[:16],
                                  kind="SUMMARY_TO_REFERENCED_RANGE", left=dict(sheet=reg["sheet"], cell=x["ref"],
                                                                                value=x["value"]),
                                  right=dict(sheet=tgt.get("sheet"), range=tgt.get("range"),
                                             cell_count=tgt.get("cell_count")),
                                  observation="NOT_COMPUTED: a range result would need formula evaluation",
                                  status="UNVERIFIED_DIAGNOSTIC", resolution=None, financial_authority=NO_AUTHORITY))
        if status == "COINCIDENT_VALUE_ONLY":
            recon.append(dict(comparison_id=sha("coincident", x["ref"], reg["sheet"])[:16], kind="EQUAL_VALUE_NO_REFERENCE",
                              left=dict(sheet=reg["sheet"], cell=x["ref"], value=x["value"]), right=coincident[:10],
                              observation="EQUAL_VALUES_WITHOUT_PROVEN_RELATIONSHIP", status="UNVERIFIED_DIAGNOSTIC",
                              resolution=None, financial_authority=NO_AUTHORITY))
    groups: Dict[str, List[Dict[str, Any]]] = {}
    for rec in out:
        if rec["label"]:
            groups.setdefault(_norm(rec["label"]), []).append(rec)
    for g in groups.values():
        if len({r["sheet"] for r in g}) > 1:
            vals = {str(r["value"]) for r in g}
            for r in g:
                r["competing_readings"] = dict(status="COMPETING_UNRESOLVED" if len(vals) > 1 else
                                               "SAME_LABEL_EQUAL_VALUES_UNPROVEN",
                                               readings=[dict(sheet=x["sheet"], cell=x["cell"], value=x["value"])
                                                         for x in g], selected=None)
    for r in rels:
        if r["type"] in ("POSSIBLE_CONTINUATION", "SEPARATE_TABLE_SIMILAR_STRUCTURE", "REPEATED_REPORTING_PERIOD",
                         "SHARED_STRUCTURAL_TEMPLATE"):
            matched = [c for c in r.get("column_alignment") or [] if c["status"] == "STRUCTURAL_PATH_MATCH"]
            if matched:
                recon.append(dict(comparison_id=sha("repeated", r["relationship_id"])[:16], kind="REPEATED_TABLE_COLUMNS",
                                  relationship=r["relationship_id"], columns=[(c["source_column"], c["targets"][0]["column"])
                                                                               for c in matched],
                                  observation="COLUMNS_AVAILABLE_FOR_COMPARISON (no totals computed, nothing "
                                              "deduplicated)", status="UNVERIFIED_DIAGNOSTIC", resolution=None,
                                  deduplication="NOT_PERFORMED", financial_authority=NO_AUTHORITY))
    return out, recon


def compact(wb: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """The card-level workbook view: identity, each sheet's order / name / visibility / content / role candidates and
    counts, relationship counts by type -- the full structures stay in full_extraction.workbook (by id)."""
    if not wb:
        return None
    rel_types: Dict[str, int] = {}
    for r in wb["relationships"]:
        rel_types[r["type"]] = rel_types.get(r["type"], 0) + 1
    return dict(version=wb["version"], workbook_id=wb["workbook_id"], content_hash=wb["content_hash"],
                binding=wb.get("binding"), counts=wb["counts"], relationship_types=rel_types,
                sheets=[dict(index=s["index"], name=s["name"], visibility=s.get("visibility"), content=s.get("content"),
                             regions=len(s.get("regions") or []), role_status=(s.get("role") or {}).get("status"),
                             role_candidates=[c["role"] for c in (s.get("role") or {}).get("candidates", [])],
                             limitations=[x["code"] for x in s.get("limitations") or []]) for s in wb["sheets"]],
                limitations=[x["code"] for x in wb["limitations"]], detail="full_extraction.workbook",
                authority=wb["authority"])


def regions_by_sheet(wb: Optional[Dict[str, Any]]) -> Dict[str, List[Dict[str, Any]]]:
    """{sheet: regions} for locating a native cell's region by bounds (no cell expansion)."""
    if not wb:
        return {}
    by_sheet: Dict[str, List[Dict[str, Any]]] = {}
    for r in wb["regions"]:
        by_sheet.setdefault(r["sheet"], []).append(r)
    return by_sheet


def region_of_cell(by_sheet: Dict[str, List[Dict[str, Any]]], sheet: str, ref: str) -> Optional[str]:
    p = tbl._a1(ref)
    if not p:
        return None
    for r in by_sheet.get(sheet, []):
        if r["r1"] <= p[1] <= r["r2"] and r["c1"] <= p[0] <= r["c2"]:
            return r["region_id"]
    return None
