"""DOCINT-P2.1 exact native source provenance (additive; no provider, no evaluation, no authority).

Extends the existing SourceRef / DocumentFact / GEF chain -- it is NOT a second evidence store. It annotates what
the loader and the extractors already produced:

  * `native_cells(doc)`      one canonical record per stored worksheet / CSV cell (document hash, sheet + index +
                             visibility, address, native type, raw value, displayed text, number format, formula and
                             stored-result state, merge role). Persisted in the card's full extraction.
  * `annotate_tables`        candidate column meanings on each `quality.header_hierarchy` column (vocabulary
                             candidates only; structure is never upgraded into meaning, meaning never into authority)
                             and the locator kind of each context region.
  * `annotate_card`          `source_provenance` on every fact (locator kind, value layer, one / many / unknown
                             correspondence to native cells -- a text-mirror reading is linked to its cell by the
                             loader's construction record and the reading's POSITION in that line, never by an equal
                             value elsewhere), summary label / value cell binding with formula vs literal origin and
                             competing readings kept apart, the cell -> representations index, and a summary count.

Nothing here changes a fact's value, status, semantic status, identity (fact_id) or any calculation authorization:
the P1 restrictions (LINE_ARITHMETIC_AUTHORITY_RESTRICTED, DOCUMENT_WIDE_AUTHORITY_RESTRICTED) stay the one gate.
"""
from __future__ import annotations

import re
from datetime import date, datetime, time
from typing import Any, Dict, List, Optional, Tuple

from backend.docint import tables as tbl
from backend.docint.schemas import (CSV_FIELD, CSV_TEXT_MIRROR_LINE, DOCX_TABLE_CELL, DOCX_TEXT_LINE,
                                    NATIVE_LOCATOR_KINDS, OCR_TEXT_LINE, PDF_RULED_TABLE_CELL, PDF_TEXT_LINE,
                                    TEXT_LINE, TEXT_TABLE_CELL, WORKSHEET_CELL, WORKSHEET_TEXT_MIRROR_LINE,
                                    canonical_json, sha)

# 1.2 (DOCINT-P2.2-A): the registry holds STORED cells only (a merge-covered coordinate the file does not store is
# resolved through the sheet's merge index, never materialised); per-sheet facts move to `native_sheets`; a fact's
# provenance references registry records by id (no copied native detail); mapping identity is structural (no version)
# 1.3: a text-mirror reading's native correspondence by text COLUMN needs that cell to print the reading (a unit-scoped
# reading's column counts the unit's own segments, never the whole line's: WB-719 was placed on WA-313's cell)
# 1.4 (P2.3 common validation): a DOCX table-cell reading's native correspondence needs the named cell to be one of the
# document's own physical cells AND its own text to print the raw reading -- never the row, another cell or the page
# 1.5 (P2.3 strict equivalence): that printing is the units 1.4 typed test (`units.reading_printed`: whole printed tokens,
# a numeric reading one exact numeric token) -- never a substring with its punctuation removed ('39' of '339')
PROVENANCE_VERSION = "docint-provenance-1.5"
LEGACY_PROVENANCE_VERSION = "docint-provenance-1.1"
ESTABLISHED, AMBIGUOUS, UNRESOLVED, NOT_APPLICABLE = "ESTABLISHED", "AMBIGUOUS", "UNRESOLVED", "NOT_APPLICABLE"


# ── native cell registry ─────────────────────────────────────────────────────────────────────────────────────────
def _plain(v: Any) -> Any:
    if v is None or isinstance(v, (str, int, float, bool)):
        return v
    if isinstance(v, (date, datetime, time)):
        return v.isoformat()
    return str(v)


def cell_id(doc_sha: str, kind: str, sheet_index: Any, sheet: str, ref: str) -> str:
    return sha(doc_sha, kind, sheet_index, sheet, ref)[:24]


def _value_state(v: Any, native_type: str, formula: Optional[Dict[str, Any]]) -> str:
    if formula is not None:
        stored = formula.get("stored_result")
        if stored == "STORED_EMPTY":
            return "FORMULA_EMPTY_RESULT"
        if stored == "ERROR" or native_type == "e":
            return "FORMULA_ERROR_RESULT"
        if formula.get("cached_value_available"):
            return "FORMULA_WITH_STORED_RESULT"
        return "FORMULA_NO_STORED_RESULT" if stored in ("NOT_STORED", "UNKNOWN", None) else "FORMULA_EMPTY_RESULT"
    if v is None:
        return "EXPLICIT_BLANK"
    if native_type == "e":
        return "ERROR_VALUE"
    if isinstance(v, bool):
        return "BOOLEAN"
    if isinstance(v, (int, float)):
        return "NUMERIC_ZERO" if v == 0 else "NUMBER"
    if isinstance(v, (date, datetime, time)):
        return "DATE_TIME"
    return "TEXT" if str(v) != "" else "EMPTY_TEXT"


def sheet_key(doc_sha: str, kind: str, sheet_index: Any, sheet: str) -> str:
    return sha(doc_sha, kind, sheet_index, sheet, "sheet")[:16]


def native_sheets(doc: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    """{sheet key: the facts every cell of one worksheet / CSV unit shares} -- document hash, locator kind, native
    index / name / visibility, the package's declared dimension, how the unit was traversed and its positional-grid
    budget, and the MERGE INDEX (each native merged range once: anchor, bounds, anchor cell id). A covered coordinate
    is resolved against this index (`resolve_cell`), never stored as a record of its own."""
    out = {}
    doc_sha = doc.get("sha256", "")
    for g in doc.get("grids") or []:
        kind = g.get("kind")
        if kind not in ("xlsx", "csv"):
            continue
        lk = WORKSHEET_CELL if kind == "xlsx" else CSV_FIELD
        sheet, page = g.get("sheet", ""), g.get("page")
        sidx = g.get("sheet_index", page)
        merges = []
        for b in sorted(tbl.merge_bounds(g.get("merged_ranges") or []), key=lambda b: (b["r1"], b["c1"])):
            merges.append(dict(range=b["range"], anchor=b["anchor"], r1=b["r1"], c1=b["c1"], r2=b["r2"], c2=b["c2"],
                               anchor_cell_id=cell_id(doc_sha, lk, sidx, sheet, b["anchor"]),
                               area=(b["r2"] - b["r1"] + 1) * (b["c2"] - b["c1"] + 1)))
        out[sheet_key(doc_sha, lk, sidx, sheet)] = dict(
            sheet=sheet, page=page, sheet_index=sidx, sheet_state=g.get("sheet_state", "") if kind == "xlsx" else "",
            locator_kind=lk, document_sha256=doc_sha, cell_presence_known=g.get("cell_presence_known", kind == "csv"),
            dimension=g.get("dimension", ""), traversal=g.get("traversal", "DENSE_ROWS" if kind == "xlsx" else "RECORDS"),
            stored_cell_count=g.get("stored_cell_count"), grid_budget=g.get("grid_budget"), merges=merges,
            merge_representation="ANCHOR_AND_RANGE")
    return out


def native_cells(doc: Dict[str, Any]) -> Tuple[Dict[str, Dict[str, Any]], Dict[tuple, str]]:
    """({cell_id: record}, {(page, sheet, A1): cell_id}) for every cell a worksheet / CSV grid STORES: each value
    cell, each stored empty string, each formula cell (with or without a stored result) and each explicit blank. A
    stored cell inside a merged range carries its merge role (ANCHOR / COVERED, the anchor's id, NO copy of the
    anchor's value). P2.2-A: a coordinate a merge covers that the file does NOT store has no record -- it resolves
    through the sheet's merge index (`resolve_cell` -> MERGE_COVERED); any other absent coordinate is MISSING."""
    reg: Dict[str, Dict[str, Any]] = {}
    index: Dict[tuple, str] = {}
    doc_sha = doc.get("sha256", "")
    for g in doc.get("grids") or []:
        kind = g.get("kind")
        if kind not in ("xlsx", "csv"):
            continue
        lk = WORKSHEET_CELL if kind == "xlsx" else CSV_FIELD
        sheet, page = g.get("sheet", ""), g.get("page")
        sidx = g.get("sheet_index", page)
        printed = g.get("printed_cells") or {}
        formats = g.get("number_formats") or {}
        types = g.get("cell_types") or {}
        fcells = g.get("formula_cells") or {}
        review = set(g.get("review_cells") or [])
        evidence = g.get("empty_cell_evidence") or {}
        bounds = sorted(tbl.merge_bounds(g.get("merged_ranges") or []), key=lambda b: (b["r1"], b["c1"]))

        def add(ref, value, present):
            if (page, sheet, ref) in index:
                return
            p = tbl._a1(ref) or (None, None)
            f = fcells.get(ref)
            b = _merge_at(bounds, p[1], p[0]) if p[0] else None
            cid = cell_id(doc_sha, lk, sidx, sheet, ref)
            nt = types.get(ref, "") if kind == "xlsx" else ("s" if value not in (None, "") else "")
            disp = printed.get(ref, "" if value is None else str(value))
            rec = dict(cell_id=cid, sheet=sheet, sheet_index=sidx, sheet_key=skey,
                       sheet_state=g.get("sheet_state", "") if kind == "xlsx" else "",
                       address=("%s!%s" % (sheet, ref)) if sheet else ref, cell=ref, row=p[1], column=p[0],
                       presence=present, native_type=nt, raw_value=_plain(value), display_text=disp,
                       display_basis=("NUMBER_FORMAT_APPLIED" if ref in printed else "FORMAT_REQUIRES_REVIEW"
                                      if ref in review else "RAW_VALUE_TEXT"),
                       number_format=formats.get(ref, ""),
                       value_state=_value_state(value, nt, f) if present != "MERGE_COVERED" else "MERGE_COVERED")
            ev = evidence.get(ref)
            if ev is not None:
                # P2.1 closure: the package's own physical evidence for a cell holding no non-empty value. A string
                # type with NO value element (<c t="inlineStr"/>) cannot tell a blank from an empty string: UNRESOLVED
                rec["xml_type"], rec["xml_value_element"] = ev.get("xml_type", ""), ev.get("value_element")
                if rec["value_state"] == "EXPLICIT_BLANK" and ev.get("xml_type") in ("s", "str", "inlineStr"):
                    rec["value_state"] = "BLANK_OR_EMPTY_TEXT_UNRESOLVED"
            if f is not None:
                # reference classes: P2.1 closure (external_reference True = a confirmed external workbook reference,
                # False = every reference established local, None = not established -- never a guess either way)
                rec["formula"] = dict(formula=f.get("formula"), stored_result=f.get("stored_result", "UNKNOWN"),
                                      cached_value=_plain(f.get("cached_value")),
                                      cached_value_available=f.get("cached_value_available"),
                                      cached_value_type=f.get("cached_value_type", ""),
                                      external_reference=f.get("external_reference"),
                                      reference_status=f.get("reference_status", "UNRESOLVED"),
                                      reference_classes=f.get("reference_classes", []),
                                      references=f.get("references", []),
                                      interpretation="NOT_EVALUATED")
            if b is not None:
                anchor = b["anchor"]
                rec["merge"] = dict(range=b["range"], anchor=anchor, role="ANCHOR" if ref == anchor else "COVERED",
                                    anchor_cell_id=cell_id(doc_sha, lk, sidx, sheet, anchor),
                                    columns=b["c2"] - b["c1"] + 1, rows=b["r2"] - b["r1"] + 1)
            reg[cid] = rec
            index[(page, sheet, ref)] = cid

        skey = sheet_key(doc_sha, lk, sidx, sheet)
        for row in list(g.get("rows") or []) + [g.get("overflow_cells") or []]:
            for ref, v in row:
                if v not in (None, "") or ref in fcells:
                    add(ref, v, "STORED")
        for ref in fcells:                       # a formula with no stored result is absent from the value rows
            add(ref, None, "STORED")
        for ref in g.get("explicit_blank_cells") or []:
            add(ref, None, "STORED_EMPTY")
        for ref in g.get("empty_text_cells") or []:   # a stored empty STRING is a stored value (EMPTY_TEXT)
            add(ref, "", "STORED")
        if kind == "csv":
            for row in g.get("rows") or []:
                for ref, v in row:
                    if v == "":
                        add(ref, "", "EXPLICIT_EMPTY_FIELD")
    return reg, index


def _merge_at(bounds: List[Dict[str, Any]], row: Optional[int], col: Optional[int]) -> Optional[Dict[str, Any]]:
    """The merged range containing (row, col): bounds sorted by first row, scanned only while a range can still start
    at or above the row -- a bounded interval lookup, never an expanded coordinate set."""
    if row is None or col is None:
        return None
    for b in bounds:
        if b["r1"] > row:
            break
        if b["r2"] >= row and b["c1"] <= col <= b["c2"]:
            return b
    return None


def resolve_cell(source: Dict[str, Any], sheet: str, ref: str) -> Optional[Dict[str, Any]]:
    """ONE native coordinate of a loaded document or of a card (its persisted registry + sheet index): the stored
    record (by its deterministic cell id, no scan), or -- for a coordinate a merge covers that the file does not store
    -- a RESOLVED view (presence MERGE_COVERED, the anchor's id and range, NO value, `materialized` False), or None
    (MISSING / unknown). Bounded: one id computation plus one interval lookup over the sheet's merges."""
    fe = source.get("full_extraction") if "full_extraction" in source else None
    if fe is not None:
        reg, sheets = fe.get("native_cells") or {}, fe.get("native_sheets") or {}
    else:
        reg, _ = native_cells(source)
        sheets = native_sheets(source)
    ref = str(ref or "").replace("$", "").upper()
    for h in sheets.values():
        if h.get("sheet", "") != sheet:
            continue
        cid = cell_id(h["document_sha256"], h["locator_kind"], h["sheet_index"], sheet, ref)
        if cid in reg:
            return reg[cid]
        p = tbl._a1(ref)
        b = _merge_at(h.get("merges") or [], p[1], p[0]) if p else None
        if b is not None and b["anchor"] != ref:
            return dict(cell_id=cid, sheet=sheet, sheet_index=h["sheet_index"], sheet_key=None,
                        sheet_state=h.get("sheet_state", ""), address=("%s!%s" % (sheet, ref)) if sheet else ref,
                        cell=ref, row=p[1], column=p[0], presence="MERGE_COVERED", native_type="", raw_value=None,
                        display_text="", value_state="MERGE_COVERED", materialized=False,
                        basis="SHEET_MERGE_INDEX",
                        merge=dict(range=b["range"], anchor=b["anchor"], role="COVERED", anchor_cell_id=b["anchor_cell_id"],
                                   columns=b["c2"] - b["c1"] + 1, rows=b["r2"] - b["r1"] + 1))
        return None
    return None


def _col(n: int) -> str:
    out = ""
    while n:
        n, r = divmod(n - 1, 26)
        out = chr(65 + r) + out
    return out


def cell_state(doc: Dict[str, Any], sheet: str, ref: str) -> str:
    """STORED / STORED_EMPTY / EXPLICIT_EMPTY_FIELD / MERGE_COVERED / MISSING / UNKNOWN for one native address."""
    rec = resolve_cell(doc, sheet, ref)
    if rec is not None:
        return rec["presence"]
    for g in doc.get("grids") or []:
        if g.get("sheet", "") == sheet and g.get("kind") == "xlsx" and not g.get("cell_presence_known"):
            return "UNKNOWN"
    return "MISSING"


# ── candidate column semantics on the header hierarchy ──────────────────────────────────────────────────────────
# Candidate vocabulary for insurance item tables. A match is a CANDIDATE reading of the label's words only: it never
# assigns a role to a cell, never selects among competing readings and never creates a deduction or an assessment.
_MEASURES = [("quantity", r"\b(?:qty|quantity|nos?|count)\b"), ("rate", r"\b(?:rate|price|unit\s*cost)\b"),
             ("amount", r"\b(?:amount|amt|value|total|cost)\b"), ("description", r"\b(?:desc\w*|particulars?|item|material|goods)\b"),
             ("uom", r"\b(?:uom|unit)\b"), ("percentage", r"%|\bpercent\w*\b")]
_QUALIFIERS = [("ORIGINAL_PURCHASE", r"\b(?:original|purchase\w*|historical|book|invoice)\b"),
               ("CLAIMED", r"\bclaim\w*\b"), ("REPLACEMENT", r"\b(?:replacement|reinstatement|new|current\s+market)\b"),
               ("INSURED_ASSESSMENT", r"\binsured\w*\b.*\bassess\w*\b|\bassess\w*\b.*\binsured\w*\b"),
               ("SURVEYOR_ASSESSMENT", r"\bsurveyor\w*\b|\bassess(?:ed|ment)\b"),
               ("GROSS", r"\bgross\b"), ("NET", r"\bnet\b"), ("GST", r"\b(?:gst|cgst|sgst|igst|tax)\b"),
               ("DISCOUNT", r"\b(?:discount|disc)\b"), ("SALVAGE", r"\bsalvage\b"),
               ("DEPRECIATION", r"\b(?:depreciation|dep)\b"), ("OTHER_ADJUSTMENT", r"\b(?:adjust\w*|deduct\w*|less)\b")]
_EXCLUSIVE = [{"ORIGINAL_PURCHASE", "REPLACEMENT"}, {"INSURED_ASSESSMENT", "SURVEYOR_ASSESSMENT"}, {"GROSS", "NET"},
              {"CLAIMED", "SURVEYOR_ASSESSMENT"}]


def candidate_semantics(path_labels: List[str], path_cells: List[Dict[str, Any]], structural_status: str
                        ) -> Dict[str, Any]:
    leaf = path_labels[-1] if path_labels else ""
    measures = [k for k, rx in _MEASURES if re.search(rx, leaf, re.I)]
    quals = []
    for lab, cell in zip(path_labels, path_cells):
        for q, rx in _QUALIFIERS:
            if re.search(rx, lab, re.I):
                if q == "SURVEYOR_ASSESSMENT" and re.search(_QUALIFIERS[3][1], lab, re.I):
                    continue                       # 'Insured's assessment' is the insured's, never the surveyor's
                quals.append(dict(qualifier=q, from_label=lab, cell=cell.get("cell"), line=cell.get("line")))
    names = {q["qualifier"] for q in quals}
    conflicts = [sorted(s) for s in _EXCLUSIVE if s <= names]
    status = ("UNMAPPED" if not measures and not quals else
              "CONFLICTING_CANDIDATES" if conflicts or len(measures) > 1 else "CANDIDATE")
    return dict(measure_candidates=measures, qualifier_candidates=quals, conflicts=conflicts, status=status,
                structural_status=structural_status, basis="LABEL_VOCABULARY_CANDIDATE",
                interpretation="UNRESOLVED", financial_authority="NOT_ESTABLISHED")


def _text_kind(method: str) -> str:
    return PDF_TEXT_LINE if method == "native_pdf" else OCR_TEXT_LINE if method == "ocr_cache" else \
        DOCX_TEXT_LINE if method == "docx" else TEXT_LINE


def annotate_tables(doc: Dict[str, Any], tables: List[Any]) -> None:
    """Candidate semantics + a source-bound mapping identity on every header-hierarchy column, and the locator kind
    (with explicit 'no bounding box') of every context region. Structure and authority are not touched."""
    for t in tables:
        hh = (t.quality or {}).get("header_hierarchy")
        if not hh:
            continue
        for col in hh["columns"]:
            cells = [dict(cell=p.get("cell"), line=p.get("line")) for p in col["path"]] + \
                    ([dict(cell=col["leaf"].get("cell"), line=col["leaf"].get("line"))] if col["leaf"] else [])
            sem = candidate_semantics(col["path_labels"], cells, col["relationship_status"])
            sem.update(mapping_identity(doc, t, col, cells))
            sem["rules_version"] = PROVENANCE_VERSION
            sem["interpretation_revision"] = sha(sem["mapping_id"], PROVENANCE_VERSION, sem["measure_candidates"],
                                                 [q["qualifier"] for q in sem["qualifier_candidates"]], sem["status"],
                                                 col["relationship_status"])[:16]
            col["candidate_semantics"] = sem
        native = t.kind in ("xlsx", "csv")
        for ctx in hh.get("context") or []:
            ctx["locator_kind"] = (WORKSHEET_CELL if t.kind == "xlsx" else CSV_FIELD if t.kind == "csv"
                                   else _text_kind(_method_of(t)))
            ctx["native_coordinates"] = native
            ctx["bounding_box"] = None if native else "NOT_AVAILABLE"


def _native_column(t, col: int) -> str:
    """The native column letter a table column occupies (every located cell of it in ONE native column), '' when the
    table has no native coordinates or the column is not uniquely located."""
    letters = set()
    for r in t.rows:
        for c in r:
            if c.col == col and c.ref.cell:
                m = re.match(r"^\$?([A-Z]+)\$?\d+$", str(c.ref.cell).upper())
                if not m:
                    return ""
                letters.add(m.group(1))
    return next(iter(letters)) if len(letters) == 1 else ""


def mapping_identity(doc: Dict[str, Any], t, col: Dict[str, Any], cells: List[Dict[str, Any]]) -> Dict[str, Any]:
    """P2.2-A stable mapping identity, kept apart from its interpretation:
      mapping_id               STRUCTURAL identity -- document content, unit (sheet / page), the column's native letter
                               and the exact header cells + printed labels of its path. No rules / provenance version and
                               no extraction-order table id: a compatible upgrade keeps it.
      interpretation_revision  the candidate reading under THIS provenance version (changes when the reading does).
      legacy_mapping_ids       the id the accepted P2.1 provenance (1.1) gave the same column: old -> new correspondence.
    Equal labels in two places are two identities (sheet, native column and cells differ); equal values never are."""
    doc_sha = doc.get("sha256", "")
    header_cells = [c["cell"] for c in cells]
    native_col = _native_column(t, col["column"]) if t.kind in ("xlsx", "csv") else ""
    unit = (t.sheet, None) if t.kind in ("xlsx", "csv") else ("", t.page)
    mid = sha("docint-mapping", doc_sha, unit, native_col or ("table-column", t.table_id, col["column"]),
              header_cells, col["path_labels"])[:24]
    legacy = sha(doc_sha, t.sheet, t.page, t.table_id, col["column"], col["path_labels"], header_cells,
                 LEGACY_PROVENANCE_VERSION)[:24]
    return dict(mapping_id=mid, native_column=native_col,
                identity_basis="NATIVE_COLUMN+HEADER_CELLS" if native_col else "TABLE_COLUMN+HEADER_CELLS",
                legacy_mapping_ids={LEGACY_PROVENANCE_VERSION: legacy})


def _method_of(t) -> str:
    return next((c.ref.method for r in t.rows for c in r if c.ref.method), "")


# ── per-fact provenance and correspondence ───────────────────────────────────────────────────────────────────────
def _line_layout(doc: Dict[str, Any]) -> Dict[tuple, Dict[str, Any]]:
    """{(page, sheet, text line): {row, cells: [(ref, start, end, text)], text}} for every page-text line the loader
    WROTE from native cells, with each cell's exact character span in the raw line -- rebuilt from the loader's own
    construction record and verified against the stored line (a line that does not rebuild exactly is skipped)."""
    from backend.docint.loader import _one_line
    out = {}
    pages = {(p.get("page"), p.get("sheet", "")): str(p.get("text") or "").splitlines() for p in doc.get("pages") or []}
    for g in doc.get("grids") or []:
        if not g.get("text_line_cells"):
            continue
        page, sheet = g.get("page"), g.get("sheet", "")
        values = {ref: v for r in g.get("rows") or [] for ref, v in r}
        printed = g.get("printed_cells") or {}
        lines = pages.get((page, sheet)) or []
        for line, rec in g["text_line_cells"].items():
            line = int(line)
            texts = [_one_line(printed.get(ref, "" if values.get(ref) is None else str(values.get(ref))))
                     for ref in rec["cells"]]
            raw = " | ".join(texts)
            if line < 1 or line > len(lines) or lines[line - 1] != raw:
                continue
            spans, pos = [], 0
            for ref, x in zip(rec["cells"], texts):
                spans.append((ref, pos, pos + len(x), x))
                pos += len(x) + 3
            out[(page, sheet, line)] = dict(row=rec["row"], cells=spans, text=raw)
    return out


def _occurrences(text: str, needle: str) -> List[int]:
    out, i = [], text.find(needle) if needle else -1
    while i >= 0:
        out.append(i)
        i = text.find(needle, i + 1)
    return out


def _cells_at(spans, start: int, end: int) -> List[str]:
    return [ref for ref, a, b, _ in spans if a < end and start < b]


def _prints(cell_text: str, f: Dict[str, Any]) -> bool:
    """The cell's printed text carries the reading (its raw text or value, whitespace / punctuation-insensitive): a
    position never stands in for the value it is supposed to locate."""
    nw = lambda x: re.sub(r"[\W_]+", "", str(x)).casefold()
    t = nw(cell_text)
    return any(nw(n) and nw(n) in t for n in (f.get("raw_text"), f.get("value")) if n is not None)


def _mirror(f: Dict[str, Any], lay: Dict[str, Any], index, page, sheet) -> Dict[str, Any]:
    """Correspondence of a text-mirror reading to the native cell(s) it was read from: by the reading's text COLUMN
    (the line's segments are exactly its non-empty cells in order) when THAT cell prints the reading, or by the
    reading's printed text occurring inside exactly ONE cell's span of that line. Several cells -> AMBIGUOUS (every
    candidate kept); none -> UNRESOLVED (the text-mirror locator stays the reading's source)."""
    ref = f.get("ref") or {}
    spans = lay["cells"]
    filled = [(r, a, b, x) for r, a, b, x in spans if x]
    cid = lambda r: index.get((page, sheet, r))
    col = ref.get("column")
    from backend.docint.invoice import _CELL_SPLIT
    segs = [c.strip() for c in _CELL_SPLIT.split(lay["text"].strip().strip("|")) if c.strip()]
    if isinstance(col, int) and 1 <= col <= len(filled) and segs == [x for _, _, _, x in filled] and \
            _prints(filled[col - 1][3], f):
        r = filled[col - 1][0]
        return dict(status=ESTABLISHED, cardinality="ONE", basis="LOADER_LINE_RECORD+TEXT_COLUMN_POSITION",
                    source_cell_ids=[cid(r)], cells=[r], native_row=lay["row"])
    needles = [str(f.get("raw_text") or ""), str(f.get("value") if f.get("value") is not None else "")]
    for needle in [n for n in needles if n]:
        occ = _occurrences(lay["text"], needle)
        hits = []
        for o in occ:
            cells = _cells_at(spans, o, o + len(needle))
            if len(cells) == 1 and cells[0] not in hits:
                hits.append(cells[0])
            elif len(cells) > 1:
                hits = hits + [c for c in cells if c not in hits]
        if len(hits) == 1:
            return dict(status=ESTABLISHED, cardinality="ONE", basis="LOADER_LINE_RECORD+UNIQUE_SEGMENT_POSITION",
                        source_cell_ids=[cid(hits[0])], cells=hits, native_row=lay["row"])
        if hits:
            return dict(status=AMBIGUOUS, cardinality="MANY", basis="LOADER_LINE_RECORD+SEVERAL_SEGMENT_POSITIONS",
                        source_cell_ids=[], candidate_cell_ids=[cid(r) for r in hits], cells=[], candidates=hits,
                        native_row=lay["row"],
                        limitation="the reading's printed text occurs in several cells of its line; which cell it was "
                                   "read from is not proved (equal text never proves identity)")
    return dict(status=UNRESOLVED, cardinality="UNKNOWN", basis="LOADER_LINE_RECORD", source_cell_ids=[],
                candidate_cell_ids=[cid(r) for r, _, _, x in filled], cells=[], candidates=[r for r, _, _, x in filled],
                native_row=lay["row"],
                limitation="the reading's printed text is not located inside one cell of its line (normalised or "
                           "composed reading); its row's cells are candidates only")


def _kind_of(ref: Dict[str, Any]) -> str:
    m = str(ref.get("method") or "")
    if m == "xlsx":
        return WORKSHEET_CELL if ref.get("cell") else WORKSHEET_TEXT_MIRROR_LINE
    if m == "csv":
        return CSV_FIELD if ref.get("cell") else CSV_TEXT_MIRROR_LINE
    if m == "docx":
        return DOCX_TABLE_CELL if ref.get("cell") else DOCX_TEXT_LINE
    if ref.get("cell"):
        if m == "native_pdf" and ref.get("line") is None:
            return PDF_RULED_TABLE_CELL
        return TEXT_TABLE_CELL
    return _text_kind(m)


def _value_layer(f: Dict[str, Any]) -> str:
    key = str(f.get("key") or "")
    if f.get("status") == "DERIVED":
        return "CALCULATED"
    if key.startswith("table."):
        return "SOURCE_CELL_NORMALIZED" if str(f.get("value")) != str(f.get("raw_text") or f.get("value")) \
            else "SOURCE_CELL_TEXT"
    if key.startswith("label."):
        return "SOURCE_TEXT_SEGMENT"
    return "INTERPRETED_READING"


def _fact_groups(card: Dict[str, Any]) -> List[List[Dict[str, Any]]]:
    inv = card.get("invoice") or {}
    return [card.get("facts") or [], list((inv.get("header") or {}).values()), list((inv.get("totals") or {}).values()),
            [f for ln in inv.get("lines") or [] for f in (ln.get("fields") or {}).values()],
            inv.get("source_readings") or [], [f for fs in (inv.get("conflicts") or {}).values() for f in fs]]


def _header_index(tables: List[Any]) -> Dict[tuple, Dict[str, Any]]:
    out = {}
    for t in tables:
        for col in ((t.quality or {}).get("header_hierarchy") or {}).get("columns") or []:
            out[(t.table_id, col["column"])] = col
    return out


def annotate_card(doc: Dict[str, Any], card: Dict[str, Any], tables: List[Any]) -> None:
    reg, index = native_cells(doc)
    layout = _line_layout(doc)
    heads = _header_index(tables)
    rowcells, docx_cells = {}, {}
    for t in tables:
        is_docx = _method_of(t) == "docx"
        for r in t.rows:
            for c in r:
                if c.ref.cell:
                    rowcells[(t.table_id, c.ref.cell)] = r
                    if is_docx:
                        # a merged physical cell is named once (its repeats ''): its own text is its first reading
                        text = str(c.raw_text or c.text or "")
                        if c.ref.cell not in docx_cells or (text and not docx_cells[c.ref.cell]):
                            docx_cells[c.ref.cell] = text
    memo: Dict[str, Dict[str, Any]] = {}
    reps: Dict[str, List[str]] = {}

    def provenance(f):
        fid = f.get("fact_id", "")
        if fid in memo:
            return memo[fid]
        ref = f.get("ref") or {}
        kind = _kind_of(ref)
        page, sheet = ref.get("page"), ref.get("sheet") or ""
        # P2.2-A compact form: the version, native-locator flag and printed text live once (provenance_summary /
        # NATIVE_LOCATOR_KINDS / the fact's own raw_text); native detail is referenced by cell id, never copied
        rec = dict(locator_kind=kind, value_layer=_value_layer(f))
        if kind in (WORKSHEET_CELL, CSV_FIELD):
            cid = index.get((page, sheet, ref.get("cell")))
            rec["correspondence"] = (dict(status=ESTABLISHED, cardinality="ONE", basis="NATIVE_CELL_LOCATOR",
                                          source_cell_ids=[cid], cells=[ref.get("cell")])
                                     if cid else dict(status=UNRESOLVED, cardinality="UNKNOWN",
                                                      basis="NATIVE_CELL_NOT_STORED", source_cell_ids=[], cells=[]))
        elif kind in (WORKSHEET_TEXT_MIRROR_LINE, CSV_TEXT_MIRROR_LINE):
            lay = layout.get((page, sheet, ref.get("line")))
            rec["text_line"] = ref.get("line")
            rec["correspondence"] = (_mirror(f, lay, index, page, sheet) if lay else
                                     dict(status=NOT_APPLICABLE, cardinality="UNKNOWN", basis="LINE_NOT_WRITTEN_FROM_CELLS",
                                          source_cell_ids=[], cells=[]))
        elif kind == DOCX_TABLE_CELL:
            # 1.4: the named physical cell must exist and its OWN text must print the raw reading (the units gateway
            # decides the value's support); otherwise the locator stays a candidate, never an established cell
            from backend.docint import units
            text = docx_cells.get(str(ref.get("cell") or ""))
            # 1.5: printed as whole tokens / one exact numeric token (`units.reading_printed`), never a substring
            ok = text is not None and units.reading_printed(f, [text])
            rec["correspondence"] = (dict(status=ESTABLISHED, cardinality="ONE", basis="DOCX_PHYSICAL_CELL",
                                          source_cell_ids=[], cells=[ref.get("cell")]) if ok else
                                     dict(status=UNRESOLVED, cardinality="UNKNOWN", source_cell_ids=[], cells=[],
                                          candidate_cells=[ref.get("cell")],
                                          basis="DOCX_CELL_NOT_FOUND" if text is None else
                                          "DOCX_CELL_DOES_NOT_PRINT_READING"))
        else:
            rec["correspondence"] = dict(status=NOT_APPLICABLE, cardinality="UNKNOWN", source_cell_ids=[], cells=[],
                                         basis="NO_NATIVE_CELL_COORDINATES: %s" % kind)
            rec["position"] = dict(page=page, line=ref.get("line"), table_cell=ref.get("cell") or "",
                                   bounding_box="NOT_AVAILABLE")
        corr = rec["correspondence"]
        ids = [i for i in corr.get("source_cell_ids") or [] if i]
        if ids:
            rec["native"] = [dict(cell_id=i, address=reg[i]["address"]) for i in ids]
        cands = [i for i in corr.get("candidate_cell_ids") or [] if i]
        if cands:
            rec["candidate_native"] = [dict(cell_id=i, address=reg[i]["address"]) for i in cands]
        if f.get("formula_origin"):
            rec["p1_formula_origin"] = (f["formula_origin"] or {}).get("correspondence")
        col = ref.get("column")
        h = heads.get((ref.get("table_id"), col - 1)) if ref.get("table_id") and isinstance(col, int) else None
        if h is not None:
            rec["header_path"] = dict(labels=h["path_labels"], relationship_status=h["relationship_status"],
                                      mapping_id=(h.get("candidate_semantics") or {}).get("mapping_id", ""))
        memo[fid] = rec
        return rec

    for group in _fact_groups(card):
        for f in group:
            f["source_provenance"] = provenance(f)
    for f in card.get("facts") or []:
        for i in (f["source_provenance"]["correspondence"].get("source_cell_ids") or []):
            if i:
                reps.setdefault(i, [])
                if f.get("fact_id") not in reps[i]:
                    reps[i].append(f.get("fact_id"))
    by_ref = {(f.get("key"), canonical_json(f.get("ref"))): f["source_provenance"] for f in card.get("facts") or []}
    for k in card.get("key_facts") or []:
        p = by_ref.get((k.get("key"), canonical_json(k.get("ref"))))
        if p:
            k["source_provenance"] = _compact(p)
    card["summary_correspondence"] = _summaries(card, layout, index, reg, rowcells)
    fe = card.setdefault("full_extraction", {})
    fe["native_cells"] = reg
    fe["native_sheets"] = native_sheets(doc)
    fe["representations"] = reps
    card["provenance_summary"] = _summary_counts(card, reg, reps, tables)


def _compact(p: Dict[str, Any]) -> Dict[str, Any]:
    c = p.get("correspondence") or {}
    return dict(locator_kind=p["locator_kind"], correspondence=c.get("status"),
                native=[n["address"] for n in p.get("native") or []],
                candidates=[n["address"] for n in p.get("candidate_native") or []],
                header_path=(p.get("header_path") or {}).get("labels", []))


def _summaries(card, layout, index, reg, rowcells) -> List[Dict[str, Any]]:
    """Summary readings (subtotal, discount, tax, freight / charges, grand / net / payable totals ...) grouped by the
    reader's key, each bound to its value cell, its label cell(s) and its formula vs literal origin. Competing
    readings stay side by side; NOTHING is selected here, and no financial meaning is added to a reading."""
    seen, groups = set(), {}
    for f in [x for g in _fact_groups(card) for x in g]:
        if not str(f.get("key") or "").startswith("total.") or f.get("fact_id") in seen:
            continue
        seen.add(f.get("fact_id"))
        p = f.get("source_provenance") or {}
        ref = f.get("ref") or {}
        corr = p.get("correspondence") or {}
        label = _label_cells(f, p, ref, layout, rowcells)
        values = [reg[i] for i in corr.get("source_cell_ids") or [] if i in reg]
        groups.setdefault(f["key"], []).append(dict(
            fact_id=f.get("fact_id"), value=f.get("value"), printed=f.get("raw_text"), status=f.get("status"),
            semantic_role=f.get("semantic_role", ""), raw_label=f.get("raw_label", ""),
            locator_kind=p.get("locator_kind"), value_correspondence=corr.get("status"),
            value_cells=[v["address"] for v in values],
            candidate_value_cells=[n["address"] for n in p.get("candidate_native") or []],
            label_cells=label, region=dict(table_id=ref.get("table_id") or "", text_line=ref.get("line"),
                                           native_row=corr.get("native_row") or (values[0]["row"] if values else None)),
            origin=("FORMULA" if any("formula" in v for v in values) else "LITERAL" if values else "UNLOCATED"),
            formula=[v["formula"] for v in values if "formula" in v]))
    out = []
    for key, rs in groups.items():
        cells = [tuple(r["value_cells"]) for r in rs if r["value_cells"]]
        distinct_cells = set(cells)
        distinct_values = {str(r["value"]) for r in rs}
        if len(rs) == 1:
            st = "SINGLE_READING"
        elif len(distinct_values) > 1:
            st = "COMPETING_UNRESOLVED"
        elif len(distinct_cells) == 1 and len(cells) == len(rs):
            st = "SAME_SOURCE_CELL_REPRESENTATIONS"
        elif len(distinct_cells) > 1:
            st = "SEPARATE_SOURCE_CELLS_EQUAL_VALUE"
        else:
            st = "MULTIPLE_READINGS_CORRESPONDENCE_UNRESOLVED"
        out.append(dict(key=key, status=st, readings=rs, selected=None,
                        note="summary readings are source evidence; none is selected, the largest is never preferred "
                             "and no financial meaning or authority follows from proximity or wording"))
    return out


def _label_cells(f, p, ref, layout, rowcells) -> Dict[str, Any]:
    lab = str(f.get("raw_label") or "").strip()
    kind = p.get("locator_kind")
    if kind in (WORKSHEET_CELL, CSV_FIELD, TEXT_TABLE_CELL, PDF_RULED_TABLE_CELL, DOCX_TABLE_CELL) and ref.get("cell"):
        row = rowcells.get((ref.get("table_id"), ref.get("cell"))) or []
        first = next((c for c in row if c.text and not tbl.is_numeric(c.text)), None)
        if first is None:
            return dict(status=UNRESOLVED, cells=[], basis="NO_TEXT_CELL_IN_SUMMARY_ROW")
        same = re.sub(r"[\s:|]+", " ", first.text).strip().casefold() == re.sub(r"[\s:|]+", " ", lab).strip().casefold()
        return dict(status=ESTABLISHED if same else "CANDIDATE", cells=[first.ref.cell], text=first.text,
                    basis="SUMMARY_ROW_FIRST_TEXT_CELL" + ("" if same else " (label text differs from the reading's)"))
    if kind in (WORKSHEET_TEXT_MIRROR_LINE, CSV_TEXT_MIRROR_LINE):
        lay = layout.get((ref.get("page"), ref.get("sheet") or "", ref.get("line")))
        corr = p.get("correspondence") or {}
        if not lay or corr.get("status") != ESTABLISHED or not lab:
            return dict(status=UNRESOLVED, cells=[], basis="VALUE_CELL_NOT_ESTABLISHED" if lay else "NO_LINE_RECORD")
        vstart = next((a for r, a, b, x in lay["cells"] if r in corr.get("cells", [])), None)
        occ = [o for o in _occurrences(lay["text"], lab) if vstart is not None and o + len(lab) <= vstart]
        if len(occ) != 1:
            return dict(status=UNRESOLVED, cells=[], basis="LABEL_POSITION_NOT_UNIQUE")
        # an empty cell between the label and the value contributes no label text (separators only)
        cells = _cells_at([x for x in lay["cells"] if x[3]], occ[0], occ[0] + len(lab))
        return dict(status=ESTABLISHED if len(cells) == 1 else AMBIGUOUS, cells=cells, text=lab,
                    basis="LOADER_LINE_RECORD+LABEL_POSITION")
    return dict(status=NOT_APPLICABLE, cells=[], basis="NO_NATIVE_CELL_COORDINATES", text=lab)


def _summary_counts(card, reg, reps, tables) -> Dict[str, Any]:
    facts = card.get("facts") or []
    by_kind, by_corr = {}, {}
    for f in facts:
        p = f.get("source_provenance") or {}
        by_kind[p.get("locator_kind")] = by_kind.get(p.get("locator_kind"), 0) + 1
        s = (p.get("correspondence") or {}).get("status")
        by_corr[s] = by_corr.get(s, 0) + 1
    cols = [c for t in tables for c in ((t.quality or {}).get("header_hierarchy") or {}).get("columns") or []]
    rel = {}
    for c in cols:
        rel[c["relationship_status"]] = rel.get(c["relationship_status"], 0) + 1
    sem = {}
    for c in cols:
        s = (c.get("candidate_semantics") or {}).get("status")
        sem[s] = sem.get(s, 0) + 1
    return dict(version=PROVENANCE_VERSION, fact_provenance_form="COMPACT_REFERENCES (native detail by cell id in "
                "full_extraction.native_cells; merge ranges in full_extraction.native_sheets)",
                facts=len(facts), by_locator_kind=by_kind, by_correspondence=by_corr,
                native_cells=len(reg), native_cells_with_several_representations=sum(1 for v in reps.values() if len(v) > 1),
                header_columns=len(cols), header_relationships=rel, candidate_semantics=sem,
                summary_groups={g["status"]: sum(1 for x in card.get("summary_correspondence") or [] if x["status"] == g["status"])
                                for g in card.get("summary_correspondence") or []},
                financial_authority="UNCHANGED: P1 restrictions apply; provenance never authorizes a calculation")
