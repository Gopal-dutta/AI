"""Offline document loading for DOCINT (no provider, ever).

Produces ONE normalized shape per document, consumed by every DOCINT analyser:

    {name, sha256, ext, modality ('text' | 'image'), capability,
     pages: [{page, sheet, text, method, ocr_required, ocr_available, signals, flags}],
     grids: [{kind ('xlsx' | 'docx'), page, sheet, rows: [[(cell_ref, value)]], row_numbers}],
     abstained: [{locator, reason}]}

Routes reuse the project's own decisions: `document_capabilities.assess` (admission +
content signature), `native_pdf.inspect_pdf_routing` (the ONE native / OCR page
decision). A page needing OCR is read ONLY from the existing OCR cache through
`ocr_reader` (default: `backend.ocr.engine._load_cache`, a read with no transport); with
no cached transcription it stays a page with `ocr_available=False` -- never guessed and
never sent to a provider from here.
"""
from __future__ import annotations

import hashlib
import os
import re
from typing import Any, Callable, Dict, List, Optional

from backend.rag import document_capabilities as caps

OcrReader = Callable[[str], Optional[Dict[str, Any]]]
# 1.6 (DOCINT-P2.1): each worksheet grid also records its native identity (index, visibility), each cell's native data
# type, which cells the file actually STORES (an explicit blank vs a missing cell) and, for formula cells, whether the
# file stores a result element (a formula with no stored result vs one whose stored result is empty)
# 1.7 (DOCINT-P2.1 closure): formula reference classes (a bracket alone is never an external workbook); stored empty
# strings and the XML evidence of each empty cell are recorded (never trimmed out of the native registry)
# 1.9 (DOCINT-P2.2-A): a worksheet is traversed by the cells its part STORES (streaming, no rectangle, no per-coordinate
# merge objects); absent rows are one blank separator; the positional grid is budgeted (overflow stated, kept in the
# registry); merges / native tables / dimension / external-link parts read from the package
# 1.11 (DOCINT-P2.2 final geometry closure): a native table's header / totals row counts and column count are kept AS
# DECLARED (`declared`: the attribute text, None when absent); only an ABSENT attribute takes its ECMA-376 CT_Table
# default (headerRowCount 1, totalsRowCount 0); a present value that is not an unsigned integer is None (never a
# default, never a crash of the whole sheet read) and the table definition cannot establish a target
# 1.12 (universal analyser D-003): a PDF whose header follows leading whitespace (every insurer policy copy in the
# retained corpus) is admitted and read; it was NOT_ADMITTED as "content does not look like a .pdf file".
EXTRACTOR_VERSION = "docint-loader-1.12"


def _table_count(raw: Optional[str], default: int) -> Optional[int]:
    """A CT_Table row-count attribute: absent -> the format default; digits only -> int; anything else -> None."""
    if raw is None:
        return default
    return int(raw) if re.fullmatch(r"[0-9]+", raw) else None


def default_ocr_reader(path: str) -> Optional[Dict[str, Any]]:
    try:
        # The general OCR reader repairs corrupt caches and creates directories.
        # DOCINT inspection must only read existing artifacts.
        from backend.ocr import engine, sarvam_doc_ai
        if sarvam_doc_ai.selected():
            return sarvam_doc_ai.read_cached_document(path)
        import json
        # Resolve the existing engine cache identity without calling _cache_dir.
        directory = os.getenv("OCR_CACHE_DIR", "./storage/ocr_cache")
        ap = os.path.abspath(path)
        st = os.stat(ap)
        key = engine._content_key(ap, st.st_size, st.st_mtime)
        identity = hashlib.md5((key + engine._CACHE_VERSION).encode()).hexdigest()
        with open(os.path.join(directory, identity + ".json"), encoding="utf-8") as stream:
            value = json.load(stream)
        if isinstance(value, dict):
            value["_docint_ocr_cache_version"] = engine._CACHE_VERSION
        return value if isinstance(value, dict) else None
    except FileNotFoundError:
        return None
    except Exception as exc:
        return dict(read_error="OCR_CACHE_READ_ERROR:" + type(exc).__name__)


def _sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _cached_pages(path: str, reader: OcrReader) -> Dict[int, Dict[str, Any]]:
    try:
        c = reader(path) or {}
    except Exception:
        return {}
    out = {}
    for i, p in enumerate(c.get("pages") or [], start=1):
        if isinstance(p, dict) and str(p.get("text") or "").strip():
            out[int(p.get("page") or i)] = p
    if not out and str(c.get("full_text") or "").strip():
        out[1] = dict(page=1, text=c["full_text"], method=c.get("method") or "ocr_cache")
    return out


def _pdf_geometry(path, pages: List[int]) -> Dict[int, Dict[str, Any]]:
    """Native pages only: ruled tables (pdfplumber's line strategy, cell geometry) and the
    layout-preserving text (columns keep their spacing) for unruled tables."""
    out: Dict[int, Dict[str, Any]] = {}
    if not pages:
        return out
    import pdfplumber
    with pdfplumber.open(path) as pdf:
        for n in pages:
            pg = pdf.pages[n - 1]
            grids = []
            for k, t in enumerate(pg.extract_tables() or [], start=1):
                rows = [[("p%dt%dr%dc%d" % (n, k, r, c), v) for c, v in enumerate(row, start=1)]
                        for r, row in enumerate(t, start=1)]
                if len(rows) >= 2:
                    grids.append(dict(kind="pdf_table", method="native_pdf", page=n, sheet="", rows=rows))
            out[n] = dict(grids=grids, layout_text="" if grids else (pg.extract_text(layout=True) or ""))
    return out


def _pdf(path, doc, reader):
    from backend.ocr.native_pdf import inspect_pdf_routing
    routing = inspect_pdf_routing(path)
    geo = _pdf_geometry(path, [p["page"] for p in routing["pages"] if p.get("route") == "NATIVE_ACCEPTED"])
    cached = None
    for p in routing["pages"]:
        sig = p.get("signals") or {}
        page = dict(page=p["page"], sheet="", signals=dict(image_coverage=sig.get("image_coverage"),
                    visible_text_ratio=sig.get("visible_text_ratio"), text_layer_chars=sig.get("text_length"),
                    routing_status=p.get("status")), flags=[])
        if p.get("route") == "NATIVE_ACCEPTED":
            g = geo.get(p["page"]) or {}
            page.update(text=p.get("native_text") or "", method="native_pdf", ocr_required=False,
                        ocr_available=False, layout_text=g.get("layout_text", ""))
            doc["grids"] += g.get("grids", [])
        else:
            if cached is None:
                cached = _cached_pages(path, reader)
            hit = cached.get(p["page"])
            page.update(text=str((hit or {}).get("text") or ""), method="ocr_cache" if hit else "none",
                        ocr_required=True, ocr_available=bool(hit))
            if p.get("route") == "AMBIGUOUS":
                page["flags"].append("TEXT_LAYER_REJECTED")   # invisible / incoherent layer, never a fallback
            if not hit:
                doc["abstained"].append(dict(locator="page %d" % p["page"], reason="OCR_REQUIRED_NOT_CACHED"))
        doc["pages"].append(page)


def _docx(path, doc):
    from docx import Document as DocxDoc
    from docx.table import Table
    from docx.text.paragraph import Paragraph
    d = DocxDoc(path)
    paras, tno = [], 0
    for el in d.element.body.iterchildren():
        if el.tag.endswith("}p"):
            t = Paragraph(el, d).text.strip()
            if t:
                paras.append(t)
        elif el.tag.endswith("}tbl"):
            tno += 1
            rows = []
            physical_cells = {}
            for rno, row in enumerate(Table(el, d).rows, start=1):
                seen, cells = {}, []
                for cno, c in enumerate(row.cells, start=1):
                    identity = c._tc
                    physical = physical_cells.setdefault(identity, "t%dr%dc%d" % (tno, rno, cno))
                    cells.append((physical, "" if identity in seen else c.text.strip()))
                    seen[identity] = physical
                rows.append(cells)
                paras.append(" | ".join(v for _, v in cells))
            doc["grids"].append(dict(kind="docx", page=1, page_kind="LOGICAL", logical_document_position=1, sheet="", rows=rows))
    doc["pages"].append(dict(page=1, page_kind="LOGICAL", logical_document_position=1, sheet="", text="\n".join(paras), method="docx", ocr_required=False,
                             ocr_available=False, signals={}, flags=[]))


def _sheet_xml_cells(path: str) -> Dict[str, Dict[str, Any]]:
    """{worksheet title: {present: set of A1 refs the sheet XML stores a <c> element for, results: {formula cell ref:
    (result element present, its text, its type attribute)}}} read straight from the package (stdlib only, no formula
    evaluation, nothing written). A cell the XML does not store is MISSING; a stored cell with no value is an EXPLICIT
    blank; a formula with a stored empty <v></v> differs from one with no <v> at all. {} when the package cannot be
    read this way (the distinction is then unknown, never guessed)."""
    import posixpath
    import zipfile
    import xml.etree.ElementTree as ET
    ns = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
    rel = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"
    out: Dict[str, Dict[str, Any]] = {}
    try:
        with zipfile.ZipFile(path) as z:
            rels = {r.get("Id"): r.get("Target") for r in ET.fromstring(z.read("xl/_rels/workbook.xml.rels"))}
            for s in ET.fromstring(z.read("xl/workbook.xml")).iter(ns + "sheet"):
                target = rels.get(s.get(rel)) or ""
                part = target.lstrip("/") if target.startswith("/") else posixpath.normpath(posixpath.join("xl", target))
                present, results, empty = set(), {}, {}
                dimension, merges, table_ids, unlocated = "", [], [], 0
                with z.open(part) as stream:
                    for _, el in ET.iterparse(stream):
                        if el.tag == ns + "c":
                            ref = el.get("r")
                            if not ref:
                                unlocated += 1     # a <c> with no reference: its position is not stated by the file
                            if ref:
                                present.add(ref)
                                f = el.find(ns + "f")
                                v = el.find(ns + "v")
                                if f is not None:
                                    results[ref] = (v is not None, None if v is None else (v.text or ""), el.get("t") or "")
                                else:
                                    # P2.1 closure: the physical evidence of a stored cell holding NO non-empty value --
                                    # its type attribute and whether a value element exists at all (an empty inline
                                    # string <is><t></t></is> IS a value element; <c t="inlineStr"/> is not)
                                    inline = el.find(ns + "is")
                                    text = None if inline is None else "".join(t.text or "" for t in inline.iter(ns + "t"))
                                    if (v is None or not (v.text or "")) and not text:
                                        empty[ref] = (el.get("t") or "", v is not None or inline is not None)
                            el.clear()
                        elif el.tag == ns + "dimension":
                            dimension = el.get("ref") or ""
                        elif el.tag == ns + "mergeCell":
                            merges.append(el.get("ref") or "")
                        elif el.tag == ns + "tablePart":
                            table_ids.append(el.get(rel))
                # P2.2: the sheet's native Excel tables (ListObjects) from its own table parts -- name, range, header /
                # totals row counts and column names as the package declares them (never inferred)
                tables = []
                if table_ids:
                    srels = _rels(z, part)
                    for tid in table_ids:
                        tpart = srels.get(tid)
                        try:
                            t = ET.fromstring(z.read(tpart)) if tpart else None
                        except KeyError:
                            t = None
                        if t is None:
                            tables.append(dict(relationship=tid, status="TABLE_PART_UNREADABLE"))
                            continue
                        tcs = t.find(ns + "tableColumns")
                        tables.append(dict(name=t.get("name") or "", display_name=t.get("displayName") or "",
                                           ref=t.get("ref") or "", part=tpart,
                                           header_row_count=_table_count(t.get("headerRowCount"), 1),
                                           totals_row_count=_table_count(t.get("totalsRowCount"), 0),
                                           columns=[c.get("name") or "" for c in t.iter(ns + "tableColumn")],
                                           column_ids=[c.get("id") for c in t.iter(ns + "tableColumn")],
                                           declared=dict(ref=t.get("ref"), headerRowCount=t.get("headerRowCount"),
                                                         totalsRowCount=t.get("totalsRowCount"),
                                                         tableColumns_count=tcs.get("count") if tcs is not None else None),
                                           status="DECLARED"))
                out[s.get("name")] = dict(present=present, results=results, empty=empty, dimension=dimension,
                                          merges=merges, tables=tables, part=part, unlocated_cells=unlocated)
    except Exception:
        return {}
    return out


def _rels(z, part: str) -> Dict[str, str]:
    """{relationship id: package part} of one part's relationships (stdlib; {} when it has none)."""
    import posixpath
    import xml.etree.ElementTree as ET
    base, name = posixpath.split(part)
    try:
        root = ET.fromstring(z.read(posixpath.join(base, "_rels", name + ".rels")))
    except KeyError:
        return {}
    out = {}
    for r in root:
        target = r.get("Target") or ""
        if r.get("TargetMode") == "External":
            out[r.get("Id")] = "external:" + target
        else:
            out[r.get("Id")] = target.lstrip("/") if target.startswith("/") else posixpath.normpath(
                posixpath.join(base, target))
    return out


def _package_sheets(path: str) -> List[Dict[str, Any]]:
    """[{position, name, state, part, part_kind}] for every <sheet> the workbook part declares, in package order --
    a chartsheet / dialog sheet / unreadable part stays listed (never silently absent). [] when unreadable."""
    import posixpath
    import zipfile
    import xml.etree.ElementTree as ET
    ns = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
    rel = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"
    out = []
    try:
        with zipfile.ZipFile(path) as z:
            wrels = _rels(z, "xl/workbook.xml")
            names = set(z.namelist())
            for i, s in enumerate(ET.fromstring(z.read("xl/workbook.xml")).iter(ns + "sheet"), start=1):
                part = wrels.get(s.get(rel)) or ""
                kind = ("worksheet" if "/worksheets/" in "/" + part else "chartsheet" if "chartsheets" in part
                        else "dialogsheet" if "dialogsheets" in part else "other")
                out.append(dict(position=i, name=s.get("name"), state=s.get("state") or "visible", part=part,
                                part_kind=kind, part_present=posixpath.normpath(part) in names if part else False))
    except Exception:
        return []
    return out


def _external_links(path: str) -> List[Dict[str, Any]]:
    """P2.2: the workbook's externalLink parts in package order, each with the target its own relationship names
    (metadata only: the linked workbook is never opened, refreshed or followed). [] when there are none / unreadable."""
    import zipfile
    import xml.etree.ElementTree as ET
    out = []
    try:
        with zipfile.ZipFile(path) as z:
            ns = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
            rel = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"
            wrels = _rels(z, "xl/workbook.xml")
            refs = ET.fromstring(z.read("xl/workbook.xml")).iter(ns + "externalReference")
            for i, er in enumerate(refs, start=1):
                part = wrels.get(er.get(rel)) or ""
                targets = [t[len("external:"):] if t.startswith("external:") else t
                           for t in (_rels(z, part).values() if part else [])]
                out.append(dict(index=i, part=part, targets=targets, opened=False,
                                status="DECLARED" if part else "PART_NOT_FOUND"))
    except Exception:
        return []
    return out


def _workbook_names(wb, xml_tables: Optional[Dict[str, list]] = None, external_links: int = 0) -> tuple:
    """({sheets, tables, names, external_links}, {sheet: [(table name, c1, r1, c2, r2)]}) read from the workbook's own
    metadata (case-insensitive names). Unreadable metadata leaves a set empty: a reference to it is then UNRESOLVED."""
    from openpyxl.utils import range_boundaries
    sheets = {s.lower() for s in wb.sheetnames}
    tables, names, at = set(), set(), {}
    # P2.1 conservative closure: a name's REGISTRATION (its name + scope) and its DEFINITION (the original text) are
    # kept per scope, never collapsed: a worksheet-scoped and a workbook-scoped name of one spelling stay two records
    defs: Dict[str, list] = {}

    def register(k, dn, scope):
        names.add(k.lower())
        try:
            local = getattr(dn, "localSheetId", None)
            scope = wb.sheetnames[int(local)] if scope == WORKBOOK_SCOPE and local is not None else scope
        except Exception:
            pass
        text = getattr(dn, "attr_text", None)
        defs.setdefault(k.lower(), []).append(dict(name=k, scope=scope, definition=text if isinstance(text, str) else None))
    try:
        for k, dn in wb.defined_names.items():
            register(k, dn, WORKBOOK_SCOPE)
    except Exception:
        pass
    for ws in wb.worksheets:
        try:
            for k, dn in ws.defined_names.items():
                register(k, dn, ws.title)
        except Exception:
            pass
        try:
            if xml_tables is not None:       # P2.2-A streaming load: the package's own table parts
                for t in xml_tables.get(ws.title) or []:
                    if t.get("display_name") and t.get("ref"):
                        tables.add(t["display_name"].lower())
                        at.setdefault(ws.title, []).append((t["display_name"],) + tuple(range_boundaries(t["ref"])))
            else:
                for t in ws.tables.values():
                    tables.add(t.displayName.lower())
                    at.setdefault(ws.title, []).append((t.displayName,) + tuple(range_boundaries(t.ref)))
        except Exception:
            pass
    return dict(sheets=sheets, tables=tables, names=names, name_defs=defs,
                external_links=max(len(getattr(wb, "_external_links", None) or []), external_links)), at


def _table_at(tables_at: Dict[str, list], sheet: str, row: int, col: int) -> Optional[str]:
    return next((t[0] for t in tables_at.get(sheet, []) if t[1] <= col <= t[3] and t[2] <= row <= t[4]), None)


# P2.1 closure: formula REFERENCE classes, from the formula's own syntax and the workbook's own names. Not a parser of
# Excel's grammar and not a dependency graph: nothing is evaluated, opened or followed; what syntax + metadata cannot
# establish stays UNRESOLVED (never guessed internal or external).
LOCAL_CELL, LOCAL_RANGE, INTERNAL_WORKSHEET = "LOCAL_CELL", "LOCAL_RANGE", "INTERNAL_WORKSHEET"
LOCAL_STRUCTURED_TABLE, LOCAL_DEFINED_NAME = "LOCAL_STRUCTURED_TABLE", "LOCAL_DEFINED_NAME"
EXTERNAL_WORKBOOK, DYNAMIC_REFERENCE, UNRESOLVED_REFERENCE = "EXTERNAL_WORKBOOK", "DYNAMIC_REFERENCE", "UNRESOLVED_REFERENCE"
_LOCAL_CLASSES = {LOCAL_CELL, LOCAL_RANGE, INTERNAL_WORKSHEET, LOCAL_STRUCTURED_TABLE, LOCAL_DEFINED_NAME}
WORKBOOK_SCOPE = "WORKBOOK"
_DYNAMIC_FUNCTIONS = {"INDIRECT", "OFFSET"}       # their TARGET is computed at evaluation time
_CELL_RE = re.compile(r"\$?([A-Za-z]{1,3})\$?(\d+)(?::\$?([A-Za-z]{1,3})\$?(\d+))?(?![\w(.\[])")
_LINE_RE = re.compile(r"\$?[A-Za-z]{1,3}:\$?[A-Za-z]{1,3}(?![\w(.\[])|\$?\d+:\$?\d+(?![\w(.\[])")
_IDENT_RE = re.compile(r"[A-Za-z_\\][\w.\\?]*")
_NUMBER_RE = re.compile(r"\d+(?:\.\d*)?(?:[eE][+-]?\d+)?|\.\d+(?:[eE][+-]?\d+)?")
_ERROR_RE = re.compile(r"#(?:NULL!|DIV/0!|VALUE!|REF!|NAME\?|NUM!|N/A|GETTING_DATA|SPILL!|CALC!)")


def _col_ok(letters: str) -> bool:
    n = 0
    for ch in letters.upper():
        n = n * 26 + ord(ch) - 64
    return n <= 16384


def _bracket_end(f: str, i: int) -> int:
    """Index just past the ']' matching f[i] == '[' ("'" escapes the next character inside); -1 when unbalanced."""
    depth, j = 0, i
    while j < len(f):
        ch = f[j]
        if ch == "'":
            j += 2
            continue
        depth += ch == "["
        depth -= ch == "]"
        j += 1
        if depth == 0:
            return j
    return -1


def _qualifier_class(q: str, names: Dict[str, Any]) -> tuple:
    """The class of a '<qualifier>!' prefix, from explicit SYNTAX and the workbook's own sheet list, never from what a
    name resembles: '[n]Sheet' / '[Book]Sheet' / a path (characters a sheet name cannot hold: [ ] \\ /) ->
    EXTERNAL_WORKBOOK; a sheet (or 'First:Last' 3-D span) of THIS workbook -> INTERNAL_WORKSHEET, whatever it looks like
    ('Budget.xlsx' can be a sheet's own name); anything else UNRESOLVED (a file-like name that is no sheet included:
    without explicit external syntax it is not established either way). The qualifier text is kept as printed."""
    if q.startswith("["):
        end = _bracket_end(q, 0)
        inner = q[1:end - 1] if end > 0 else ""
        detail = dict(external_link_index=int(inner), external_link_part=(
            "PRESENT" if 1 <= int(inner) <= names["external_links"] else "NOT_IN_PACKAGE")) if inner.isdigit() else {}
        return EXTERNAL_WORKBOOK, dict(detail, qualifier=q, qualifier_basis="EXPLICIT_EXTERNAL_SYNTAX")
    if "[" in q or "]" in q or re.search(r"[\\/]", q):
        return EXTERNAL_WORKBOOK, dict(qualifier=q, qualifier_basis="EXPLICIT_EXTERNAL_SYNTAX")
    parts = q.lower().split(":")
    if names["sheets"] and all(p in names["sheets"] for p in parts):
        return INTERNAL_WORKSHEET, dict(qualifier=q, qualifier_basis="WORKBOOK_SHEET_LIST")
    return UNRESOLVED_REFERENCE, dict(qualifier=q, reason="QUALIFIER_NOT_ESTABLISHED" if re.search(r"\.\w+$", q)
                                      else "SHEET_NOT_IN_WORKBOOK")


def _name_dependency(word: str, names: Dict[str, Any], sheet: Optional[str], qualified: bool = False,
                     nested: bool = False) -> Dict[str, Any]:
    """The DEPENDENCY of a registered defined name, kept apart from its registration. The name resolves to the
    containing sheet's own scope, else the workbook scope (a qualified 'Sheet!Name' to that sheet's scope only); its
    original definition is classified ONE level, by the same syntax rules (no recursion, no evaluation, no linked
    workbook opened). dependency_external: True = the definition directly names an external workbook; False = its
    references are established local (or it holds none); None = not established (definition unavailable, scope
    ambiguous, a nested name, a dynamic / unresolved part)."""
    defs = (names.get("name_defs") or {}).get(word.lower()) or []
    base = dict(name=word, dependency_external=None, dependency_status="UNRESOLVED")
    if nested:
        return dict(base, reason="NESTED_NAME_NOT_TRAVERSED")
    if not defs:
        return dict(base, reason="NAME_DEFINITION_UNAVAILABLE")
    low = (sheet or "").lower()
    own = [d for d in defs if d["scope"] != WORKBOOK_SCOPE and sheet is not None and d["scope"].lower() == low]
    chosen = own if (own or qualified) else [d for d in defs if d["scope"] == WORKBOOK_SCOPE]
    if not qualified and sheet is None and len(defs) > 1:
        chosen = []                                   # the containing sheet is unknown: which scope applies is open
    if len(chosen) != 1:
        return dict(base, reason="NAME_SCOPE_NOT_ESTABLISHED",
                    candidate_definitions=[dict(scope=d["scope"], definition=d["definition"]) for d in defs])
    d = chosen[0]
    out = dict(base, name_scope=d["scope"], definition=d["definition"],
               shadows_workbook_name=d["scope"] != WORKBOOK_SCOPE and any(x["scope"] == WORKBOOK_SCOPE for x in defs))
    if not d["definition"]:
        return dict(out, reason="NAME_DEFINITION_UNAVAILABLE")
    dep = formula_references(d["definition"], names, None, sheet=None, _nested=True)
    out.update(dependency_external=dep["external_reference"], dependency_status=dep["reference_status"],
               dependency_classes=dep["reference_classes"], definition_references=dep["references"])
    if dep["external_reference"] is None:
        out["reason"] = "NAME_TARGET_NOT_ESTABLISHED"
    return out


def formula_references(formula: str, names: Dict[str, Any], containing_table: Optional[str] = None,
                       sheet: Optional[str] = None, _nested: bool = False) -> Dict[str, Any]:
    """{external_reference (True: a confirmed external workbook reference or a defined name whose definition directly
    names one / False: every reference AND every defined name's dependency is established local / None: not
    established), reference_status, reference_classes, references}. reference_classes are the SYNTAX classes of what
    the formula prints (LOCAL_DEFINED_NAME = a name registered in this workbook -- never by itself a local dependency);
    each defined-name reference carries its own dependency record. String literals are skipped; a bracket is a
    structured reference unless it qualifies a sheet ('[1]Sheet!', '[Book]Sheet!'). `sheet`: the containing sheet."""
    f = formula[1:] if formula.startswith("=") else formula
    refs: List[Dict[str, Any]] = []

    def add(cls, text, **detail):
        refs.append(dict(reference_class=cls, text=text, **detail))

    def qualified(cls, detail, text, qual, ident):
        """'<qualifier>!<cell / range>' keeps the qualifier's class; '<internal sheet>!<name>' is a sheet-scoped DEFINED
        NAME (its dependency read like any name's); an unknown name there stays UNRESOLVED."""
        word = ident.group(0) if ident else ""
        if cls == INTERNAL_WORKSHEET and word and word.upper() not in ("TRUE", "FALSE"):
            if word.lower() in names["names"] and ":" not in qual:
                add(LOCAL_DEFINED_NAME, text, qualifier=qual,
                    **_name_dependency(word, names, qual, qualified=True, nested=_nested))
            else:
                add(UNRESOLVED_REFERENCE, text, qualifier=qual, reason="NAME_NOT_IN_WORKBOOK")
            return
        add(cls, text, **detail)

    i, last_ident = 0, None
    while i < len(f):
        ch = f[i]
        prev_ident, last_ident = last_ident, None
        if ch == '"':                                        # a string literal: never a reference
            m = re.match(r'"(?:[^"]|"")*"', f[i:])
            if not m:
                add(UNRESOLVED_REFERENCE, f[i:], reason="FORMULA_SYNTAX_UNRECOGNISED")
                break
            i += m.end()
            continue
        if ch == "'":                                        # a quoted qualifier: 'Sheet name'! / '[Book]Sheet'!
            m = re.match(r"'((?:[^']|'')*)'!", f[i:])
            if not m:
                add(UNRESOLVED_REFERENCE, f[i:], reason="FORMULA_SYNTAX_UNRECOGNISED")
                break
            q = m.group(1).replace("''", "'")
            i += m.end()
            tail = _CELL_RE.match(f, i) or _LINE_RE.match(f, i)
            ident = None if tail else _IDENT_RE.match(f, i)
            cls, detail = _qualifier_class(q, names)
            if tail or ident:
                i = (tail or ident).end()
            qualified(cls, detail, m.group(0) + ((tail or ident).group(0) if tail or ident else ""), q, ident)
            continue
        if ch == "[":
            end = _bracket_end(f, i)
            if end < 0:
                add(UNRESOLVED_REFERENCE, f[i:], reason="FORMULA_SYNTAX_UNRECOGNISED")
                break
            q = re.match(r"[^!\s(),;+\-*/&^=<>]*!", f[end:])   # '[n]Sheet!' / '[Book.xlsx]Sheet!' / '[n]!Name'
            if q and prev_ident is None:
                qual = f[i:end] + q.group(0)[:-1]
                cls, detail = _qualifier_class(qual, names)
                j = end + q.end()
                tail = _CELL_RE.match(f, j) or _LINE_RE.match(f, j)
                ident = None if tail else _IDENT_RE.match(f, j)
                j = (tail or ident).end() if tail or ident else j
                qualified(cls, detail, f[i:j], qual, ident)
                i = j
                continue
            if prev_ident is not None:                        # Table1[Amount] / Table1[[#This Row],[Qty]]
                table = prev_ident
                if table.lower() in names["tables"]:
                    add(LOCAL_STRUCTURED_TABLE, table + f[i:end], table=table)
                else:
                    add(UNRESOLVED_REFERENCE, table + f[i:end], reason="TABLE_NOT_IN_WORKBOOK")
            elif containing_table:                            # [@Qty]: the containing table's own column
                add(LOCAL_STRUCTURED_TABLE, f[i:end], table=containing_table, implicit_table=True)
            else:
                add(UNRESOLVED_REFERENCE, f[i:end], reason="IMPLICIT_TABLE_NOT_FOUND")
            i = end
            continue
        if ch == "#":
            m = _ERROR_RE.match(f, i)
            if m:
                if m.group(0) == "#REF!":
                    add(UNRESOLVED_REFERENCE, m.group(0), reason="BROKEN_REFERENCE")
                i = m.end()
                continue
        m = re.match(r"((?:[A-Za-z_][\w.]*)(?::[A-Za-z_][\w.]*)?)!", f[i:])   # an unquoted Sheet! / Book.xlsx!
        if m and (i == 0 or not (f[i - 1].isalnum() or f[i - 1] in "_.")):
            j = i + m.end()
            tail = _CELL_RE.match(f, j) or _LINE_RE.match(f, j)
            ident = None if tail else _IDENT_RE.match(f, j)
            cls, detail = _qualifier_class(m.group(1), names)
            j = (tail or ident).end() if tail or ident else j
            qualified(cls, detail, f[i:j], m.group(1), ident)
            i = j
            continue
        m = _LINE_RE.match(f, i) if (i == 0 or not (f[i - 1].isalnum() or f[i - 1] in "_.")) else None
        if m:
            add(LOCAL_RANGE, m.group(0))
            i = m.end()
            continue
        boundary = i == 0 or not (f[i - 1].isalnum() or f[i - 1] in "_.")
        cm = _CELL_RE.match(f, i) if boundary else None
        if cm and _col_ok(cm.group(1)) and (not cm.group(3) or _col_ok(cm.group(3))):
            add(LOCAL_RANGE if cm.group(3) else LOCAL_CELL, cm.group(0))
            i = cm.end()
            continue
        m = _IDENT_RE.match(f, i) if boundary else None
        if m:
            word = m.group(0)
            j = m.end()
            if j < len(f) and f[j] == "(":                    # a function name
                fn = re.sub(r"^_xl(?:fn|ws)\.", "", word, flags=re.I).upper()
                if fn in _DYNAMIC_FUNCTIONS:
                    add(DYNAMIC_REFERENCE, word, reason="TARGET_COMPUTED_AT_EVALUATION")
                i = j
                continue
            if j < len(f) and f[j] == "[":                    # a table name: resolved with its bracket next
                last_ident = word
                i = j
                continue
            if word.upper() in ("TRUE", "FALSE"):
                pass
            elif word.lower() in names["names"]:
                add(LOCAL_DEFINED_NAME, word, **_name_dependency(word, names, sheet, nested=_nested))
            else:
                add(UNRESOLVED_REFERENCE, word, reason="NAME_NOT_IN_WORKBOOK")
            i = j
            continue
        m = _NUMBER_RE.match(f, i)
        i = m.end() if m else i + 1
    classes = sorted({r["reference_class"] for r in refs})
    named = [r for r in refs if r["reference_class"] == LOCAL_DEFINED_NAME]
    # a registered name is local IDENTITY; its dependency decides: an external target is external, an unestablished
    # one keeps the whole formula open -- a local registration alone never makes the formula's dependency local
    external = EXTERNAL_WORKBOOK in classes or any(r.get("dependency_external") is True for r in named)
    local = any(r["reference_class"] in _LOCAL_CLASSES and (r["reference_class"] != LOCAL_DEFINED_NAME
                                                             or r.get("dependency_external") is False) for r in refs)
    open_ = bool({DYNAMIC_REFERENCE, UNRESOLVED_REFERENCE} & set(classes)) or \
        any(r.get("dependency_external") is None for r in named)
    status = ("NO_REFERENCES" if not refs else "UNRESOLVED" if open_ else
              "MIXED_LOCAL_AND_EXTERNAL" if external and local else "EXTERNAL" if external else "LOCAL")
    return dict(external_reference=True if external else (None if open_ else False), reference_status=status,
                reference_classes=classes, references=refs, reference_basis="FORMULA_SYNTAX_AND_WORKBOOK_NAMES")


# P2.2-A: a worksheet's positional grid (rows padded from column A to the row's last filled cell, the shape the table
# extractor reads) is bounded. Beyond the budget the remaining rows are NOT padded into the grid / page text: their
# stored cells stay in the native registry (`overflow_cells`) and the limitation is stated, never silently truncated.
GRID_POSITION_BUDGET = int(os.getenv("DOCINT_GRID_POSITION_BUDGET", "2000000") or 2000000)


def _stored_cells(ws, wb, data_only: bool):
    """{(row, column): (value, data_type, style_id)} for every <c> element the worksheet part STORES, read with
    openpyxl's own streaming cell parser (the same typed values, shared strings, dates and shared-formula
    translation a full load produces) -- never a coordinate the file does not store, never a merge-covered copy."""
    from openpyxl.worksheet._reader import WorkSheetParser
    out = {}
    src = ws._get_source()
    try:
        parser = WorkSheetParser(src, ws._shared_strings, data_only=data_only, epoch=wb.epoch,
                                 date_formats=wb._date_formats, timedelta_formats=wb._timedelta_formats)
        for _, row in parser.parse():
            for c in row:
                out[(c["row"], c["column"])] = (c["value"], c["data_type"], c["style_id"])
    finally:
        src.close()
    return out


def _merge_ranges(refs: List[str]) -> List[str]:
    """The merged ranges as a full openpyxl load lists them (same normalisation and order), from the part's own
    <mergeCell> elements -- without creating one object per covered coordinate."""
    from openpyxl.worksheet.cell_range import CellRange, MultiCellRange
    return [str(r) for r in MultiCellRange([CellRange(x) for x in refs if x]).ranges]


def _xlsx(path, doc):
    try:
        _xlsx_sparse(path, doc)
    except _SparseUnavailable as exc:
        # the streaming reader's internals are not what this loader expects: the earlier dense reader runs, and the
        # card says so (no silent change of method). The dense reader carries its OWN resource gate (_dense_preflight):
        # a failure of the preferred reader never authorises unbounded dense processing.
        doc["grids"], doc["pages"] = [], []
        doc["abstained"].append(dict(locator="", reason="SPARSE_READER_UNAVAILABLE: %s" % exc))
        _xlsx_dense(path, doc)


def _dense_preflight(xml_cells: Dict[str, Dict[str, Any]], budget: int) -> Dict[str, Any]:
    """P2.2 targeted closure: the positions a FULL (non-streaming) openpyxl load allocates and its row walk traverses --
    per worksheet the rectangle from A1 to the furthest stored cell or merge corner (a full load creates one object per
    merge-covered coordinate) -- computed from the package's own stored-cell references and <mergeCell> elements
    BEFORE any workbook object is created. Both dense workbooks hold every sheet at once, so the gate is the SUM over
    the sheets against the same GRID_POSITION_BUDGET the streaming reader honours per sheet. Unknown is never safe:
    an unreadable package inventory, a cell without a reference or an unparseable merge is UNKNOWN (refused)."""
    from openpyxl.utils.cell import coordinate_from_string, column_index_from_string, range_boundaries
    if not xml_cells:
        return dict(status="UNKNOWN", reason="PACKAGE_CELL_INVENTORY_UNAVAILABLE", budget=budget, positions=None,
                    sheets=[])
    sheets, total, unknown = [], 0, []
    for name, x in xml_cells.items():
        rmax = cmax = 0
        try:
            if x.get("unlocated_cells"):
                raise ValueError("%d stored cell(s) without a reference" % x["unlocated_cells"])
            for ref in x.get("present") or ():
                col, row = coordinate_from_string(ref)
                rmax, cmax = max(rmax, row), max(cmax, column_index_from_string(col))
            for m in x.get("merges") or []:
                c1, r1, c2, r2 = range_boundaries(m)
                rmax, cmax = max(rmax, r2), max(cmax, c2)
        except Exception as exc:
            unknown.append(name)
            sheets.append(dict(sheet=name, status="UNKNOWN", reason=str(exc)[:120], dimension=x.get("dimension", "")))
            continue
        positions = rmax * cmax
        total += positions
        sheets.append(dict(sheet=name, status="MEASURED", positions=positions, max_row=rmax, max_column=cmax,
                           stored_cells=len(x.get("present") or ()), merges=len(x.get("merges") or []),
                           dimension=x.get("dimension", "")))
    status = ("UNKNOWN" if unknown else "EXCEEDED" if total > budget else "WITHIN_BUDGET")
    return dict(status=status, reason=("POSITIONS_NOT_ESTABLISHED: %s" % ", ".join(unknown)) if unknown else
                ("GRID_POSITION_BUDGET_EXCEEDED" if status == "EXCEEDED" else ""),
                budget=budget, positions=None if unknown else total, sheets=sheets,
                basis="PACKAGE_STORED_CELL_REFERENCES_AND_MERGE_ELEMENTS (read before any workbook is opened)")


def _resource_limited(path, doc, pre: Dict[str, Any]) -> None:
    """The explicit RESOURCE_LIMITED disposition: no workbook object is created, no cell is read or invented. What the
    package states without a cell traversal is kept -- the sheet inventory (names, positions, states), declared
    dimensions, external-link declarations -- with the preflight that refused the dense read. Never an empty workbook,
    never a complete extraction."""
    doc["grids"], doc["pages"] = [], []
    doc["package_sheets"] = _package_sheets(path)
    doc["external_links"] = _external_links(path)
    doc["resource_limited"] = dict(status="RESOURCE_LIMITED", stage="DENSE_FALLBACK", preflight=pre,
                                   review_required=True,
                                   note="the worksheet cells were NOT read: the dense reader was refused before any "
                                        "allocation; nothing here is empty, complete or a financial finding")
    doc["abstained"].append(dict(locator="", reason="RESOURCE_LIMIT: DENSE_FALLBACK_REFUSED (%s; %s positions against "
                                                    "budget %d)" % (pre.get("status"), pre.get("positions"),
                                                                    pre.get("budget"))))


class _SparseUnavailable(Exception):
    pass


def _covered_stored(merged: List[str], stored) -> set:
    """The STORED coordinates a merge covers other than its anchor (a full load replaces them by empty merged cells).
    Bounded by the stored cells inside each range: rows are bisected, never every coordinate of the range."""
    import bisect
    from openpyxl.utils import range_boundaries
    by_row: Dict[int, List[int]] = {}
    for r, c in stored:
        by_row.setdefault(r, []).append(c)
    rows = sorted(by_row)
    out = set()
    for rg in merged:
        c1, r1, c2, r2 = range_boundaries(rg)
        for r in rows[bisect.bisect_left(rows, r1):bisect.bisect_right(rows, r2)]:
            out.update((r, c) for c in by_row[r] if c1 <= c <= c2 and (r, c) != (r1, c1))
    return out


def _xlsx_sparse(path, doc):
    import openpyxl
    from decimal import Decimal, ROUND_HALF_UP
    from openpyxl.cell.read_only import ReadOnlyCell
    from openpyxl.utils import get_column_letter
    wb = openpyxl.load_workbook(path, read_only=True, data_only=False)
    try:
        for attr in ("_shared_strings", "_get_source"):
            if not all(hasattr(ws, attr) for ws in wb.worksheets):
                raise _SparseUnavailable("worksheet attribute %s" % attr)
        for attr in ("epoch", "_date_formats", "_timedelta_formats", "_cell_styles"):
            if not hasattr(wb, attr):
                raise _SparseUnavailable("workbook attribute %s" % attr)
        xml_cells = _sheet_xml_cells(path)
        doc["external_links"] = _external_links(path)
        names, tables_at = _workbook_names(wb, {k: v.get("tables") or [] for k, v in xml_cells.items()},
                                           len(doc["external_links"]))
        # P2.2: the package's own sheet list (every <sheet>, worksheet or not, with its declared state) and the full
        # defined-name inventory (registration scope + original definition), kept for the workbook representation
        doc["package_sheets"] = _package_sheets(path)
        doc["defined_names"] = [dict(d) for v in (names.get("name_defs") or {}).values() for d in v]
        budget = GRID_POSITION_BUDGET
        for n, ws in enumerate(wb.worksheets, start=1):
            native = xml_cells.get(ws.title)
            values = _stored_cells(ws, wb, True)
            fcells_raw = _stored_cells(ws, wb, False)
            merged = _merge_ranges((native or {}).get("merges") or []) if native is not None else []
            covered = _covered_stored(merged, values.keys() | fcells_raw.keys())
            cell_types, explicit_blank = {}, []
            empty_text, empty_evidence = [], {}
            rows, rnos, lines, flags = [], [], ["[Sheet: %s]" % ws.title], []
            text_line_cells = {}
            printed, formats, review_cells, formulas, formula_cells = {}, {}, [], {}, {}
            overflow, positions, cut_row = [], 0, None
            by_row: Dict[int, List[int]] = {}
            for (r, c) in values.keys() | fcells_raw.keys():
                by_row.setdefault(r, []).append(c)
            prev_row = 0
            for r in sorted(by_row):
                cols = sorted(set(by_row[r]))
                row_vals = {}
                for col in cols:
                    coord = "%s%d" % (get_column_letter(col), r)
                    if (r, col) in covered:
                        v, dtype, is_formula, fmt = None, "n", False, "General"
                    else:
                        v, dtype, style = values.get((r, col), (None, "n", 0))
                        fraw = fcells_raw.get((r, col))
                        is_formula = bool(fraw) and fraw[1] == "f"
                        fmt = ReadOnlyCell(ws, r, col, v, dtype, style).number_format
                    formats[coord] = fmt
                    if isinstance(v, (int, float)) and not isinstance(v, bool):
                        if re.fullmatch(r"(?:#,##)?0(?:\.0+)?%?", fmt):
                            places = len(fmt.split('.', 1)[1].rstrip('%')) if '.' in fmt else 0
                            number = Decimal(str(v)) * (100 if fmt.endswith('%') else 1)
                            number = number.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)
                            printed[coord] = format(number, (',' if ',' in fmt else '') + '.%df' % places) + ('%' if fmt.endswith('%') else '')
                        elif fmt != 'General':
                            review_cells.append(coord)
                            doc["abstained"].append(dict(locator="%s!%s" % (ws.title, coord), reason="NUMERIC_FORMAT_REQUIRES_REVIEW"))
                    if is_formula:
                        formulas[coord] = str(fcells_raw[(r, col)][0])
                        formula_cells[coord] = dict(
                            formula=formulas[coord], cached_value_available=v is not None,
                            cached_value=v if v is None or isinstance(v, (str, int, float, bool)) else str(v),
                            cached_value_type=type(v).__name__ if v is not None else "", cached_data_type=dtype,
                            number_format=fmt, row=r, column=col)
                        res = (native or {}).get("results", {}).get(coord) if native else None
                        formula_cells[coord]["stored_result"] = (
                            "UNKNOWN" if res is None else "NOT_STORED" if not res[0]
                            else ("STORED_EMPTY" if res[2] == "str" else "NOT_STORED") if res[1] == ""
                            else "ERROR" if res[2] == "e" else "STORED")
                        formula_cells[coord].update(formula_references(
                            formulas[coord], names, _table_at(tables_at, ws.title, r, col), sheet=ws.title))
                    elif v == "":
                        empty_text.append(coord)
                    if v is not None or is_formula:
                        cell_types[coord] = "f" if is_formula else dtype
                    elif native is not None and coord in native["present"]:
                        explicit_blank.append(coord)
                    if native is not None and coord in native.get("empty", {}) and not is_formula:
                        xml_type, has_value_element = native["empty"][coord]
                        empty_evidence[coord] = dict(xml_type=xml_type, value_element=has_value_element)
                    if v is None and is_formula:
                        doc["abstained"].append(dict(locator="%s!%s" % (ws.title, coord), reason="FORMULA_NO_CACHED_VALUE"))
                        flags.append("FORMULA_REQUIRES_CONFIRMATION")
                    row_vals[col] = (coord, v)
                last = max((col for col, (_, v) in row_vals.items() if v not in (None, "")), default=0)
                if cut_row is None and positions + last > budget:
                    cut_row = r
                if cut_row is not None:
                    overflow += [cv for col, cv in sorted(row_vals.items())]
                    continue
                if r > prev_row + 1:               # absent native rows: ONE blank separator (the table extractor
                    rows.append([])                # ends a block at a blank row exactly as before)
                    rnos.append(prev_row + 1)
                cells = [row_vals.get(col) or ("%s%d" % (get_column_letter(col), r), None) for col in range(1, last + 1)]
                positions += len(cells)
                rows.append(cells)
                rnos.append(r)
                prev_row = r
                if cells:
                    lines.append(" | ".join(_one_line(printed.get(ref, "" if v is None else str(v))) for ref, v in cells))
                    text_line_cells[len(lines)] = dict(row=r, cells=[ref for ref, _ in cells])
            grid = dict(kind="xlsx", page=n, sheet=ws.title, rows=rows, row_numbers=rnos,
                        printed_cells=printed, number_formats=formats, review_cells=review_cells,
                        formulas=formulas, formula_cells=formula_cells, merged_ranges=merged,
                        text_line_cells=text_line_cells, sheet_state=ws.sheet_state,
                        sheet_index=n, cell_types=cell_types, explicit_blank_cells=explicit_blank,
                        empty_text_cells=empty_text, empty_cell_evidence=empty_evidence,
                        cell_presence_known=native is not None, default_number_format="General",
                        # P2.2-A native sheet facts: the package's declared dimension, its native tables, how the
                        # worksheet was traversed (stored cells only) and the positional-grid budget state
                        dimension=(native or {}).get("dimension", ""), native_tables=(native or {}).get("tables") or [],
                        stored_cell_count=len(values.keys() | fcells_raw.keys()), traversal="STORED_CELLS",
                        grid_positions=positions, overflow_cells=overflow,
                        grid_budget=dict(budget=budget, positions=positions,
                                         status="EXCEEDED" if cut_row is not None else "WITHIN_BUDGET",
                                         first_row_outside_grid=cut_row, overflow_stored_cells=len(overflow)))
            if cut_row is not None:
                doc["abstained"].append(dict(
                    locator="%s!row %d" % (ws.title, cut_row),
                    reason="RESOURCE_LIMIT: GRID_POSITION_BUDGET_EXCEEDED (rows from native row %d are not padded into the "
                           "positional grid / page text; their %d stored cell(s) remain in the native registry)" % (
                               cut_row, len(overflow))))
                flags.append("GRID_POSITION_BUDGET_EXCEEDED")
            doc["grids"].append(grid)
            doc["pages"].append(dict(page=n, sheet=ws.title, text="\n".join(lines), method="xlsx",
                                     ocr_required=False, ocr_available=False, signals=dict(state=ws.sheet_state),
                                     flags=sorted(set(flags))))
            del values, fcells_raw
    finally:
        wb.close()


def _xlsx_dense(path, doc):
    import openpyxl
    from decimal import Decimal, ROUND_HALF_UP
    # P2.2 targeted closure: the resource gate runs BEFORE either dense workbook is opened (a full load materialises
    # every merge-covered coordinate while loading, so a check after load_workbook would come too late)
    pre = _dense_preflight(_sheet_xml_cells(path), GRID_POSITION_BUDGET)
    if pre["status"] != "WITHIN_BUDGET":
        _resource_limited(path, doc, pre)
        return
    wb = openpyxl.load_workbook(path, data_only=True)
    fwb = openpyxl.load_workbook(path, data_only=False)
    xml_cells = _sheet_xml_cells(path)
    names, tables_at = _workbook_names(fwb)
    try:
        for n, ws in enumerate(wb.worksheets, start=1):
            fws = fwb[ws.title]
            native = xml_cells.get(ws.title)
            cell_types, explicit_blank = {}, []      # P2.1: native data type per stored cell / stored cells with no value
            empty_text, empty_evidence = [], {}      # P2.1 closure: stored empty strings / XML evidence of empty cells
            rows, rnos, lines, flags = [], [], ["[Sheet: %s]" % ws.title], []
            # P1 structural closure: which native cells each page-text line was WRITTEN from (by construction, never by
            # matching values): {text line number: {"row": native row, "cells": [cell refs in segment order]}}
            text_line_cells = {}
            printed, formats, review_cells, formulas, formula_cells = {}, {}, [], {}, {}
            for row in ws.iter_rows():
                cells = []
                for c in row:
                    v = c.value
                    formats[c.coordinate] = c.number_format
                    # Honour explicit spreadsheet precision without replacing
                    # the typed source value. Complex custom formats stay raw.
                    if isinstance(v, (int, float)) and not isinstance(v, bool):
                        import re
                        fmt = c.number_format
                        if re.fullmatch(r"(?:#,##)?0(?:\.0+)?%?", fmt):
                            places = len(fmt.split('.', 1)[1].rstrip('%')) if '.' in fmt else 0
                            number = Decimal(str(v)) * (100 if fmt.endswith('%') else 1)
                            number = number.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)
                            printed[c.coordinate] = format(number, (',' if ',' in fmt else '') + '.%df' % places) + ('%' if fmt.endswith('%') else '')
                        elif fmt != 'General':
                            review_cells.append(c.coordinate)
                            doc["abstained"].append(dict(locator="%s!%s" % (ws.title, c.coordinate), reason="NUMERIC_FORMAT_REQUIRES_REVIEW"))
                    if fws[c.coordinate].data_type == "f":
                        formulas[c.coordinate] = str(fws[c.coordinate].value)   # the formula text, never evaluated
                        # P1 closure: the formula and the result the FILE stored are separate evidence; an absent
                        # stored result is absent (never 0), a stored one is not a recalculation or verification
                        formula_cells[c.coordinate] = dict(
                            formula=formulas[c.coordinate], cached_value_available=v is not None,
                            cached_value=v if v is None or isinstance(v, (str, int, float, bool)) else str(v),
                            cached_value_type=type(v).__name__ if v is not None else "", cached_data_type=c.data_type,
                            number_format=c.number_format, row=c.row, column=c.column)
                        # P2.1: what the PACKAGE stores for the result -- a <v> element (possibly empty) or none
                        res = (native or {}).get("results", {}).get(c.coordinate) if native else None
                        # an empty <v/> is a writer's placeholder unless the result is typed a string (t="str"): only
                        # then is it a stored EMPTY result; a numeric / untyped empty <v/> stores no result at all
                        formula_cells[c.coordinate]["stored_result"] = (
                            "UNKNOWN" if res is None else "NOT_STORED" if not res[0]
                            else ("STORED_EMPTY" if res[2] == "str" else "NOT_STORED") if res[1] == ""
                            else "ERROR" if res[2] == "e" else "STORED")
                        # P2.1 closure: the reference CLASSES the formula's own syntax and the workbook's own names
                        # establish (a bracket alone is never an external workbook); nothing opened or evaluated
                        formula_cells[c.coordinate].update(formula_references(
                            formulas[c.coordinate], names, _table_at(tables_at, ws.title, c.row, c.column),
                            sheet=ws.title))
                    elif v == "":
                        empty_text.append(c.coordinate)   # a stored empty STRING: a source cell, never trimmed away
                    if v is not None or fws[c.coordinate].data_type == "f":
                        cell_types[c.coordinate] = fws[c.coordinate].data_type if fws[c.coordinate].data_type == "f" \
                            else c.data_type
                    elif native is not None and c.coordinate in native["present"]:
                        explicit_blank.append(c.coordinate)
                    if native is not None and c.coordinate in native.get("empty", {}) and \
                            fws[c.coordinate].data_type != "f":
                        xml_type, has_value_element = native["empty"][c.coordinate]
                        empty_evidence[c.coordinate] = dict(xml_type=xml_type, value_element=has_value_element)
                    if v is None and fws[c.coordinate].data_type == "f":
                        doc["abstained"].append(dict(locator="%s!%s" % (ws.title, c.coordinate),
                                                     reason="FORMULA_NO_CACHED_VALUE"))
                        flags.append("FORMULA_REQUIRES_CONFIRMATION")
                    cells.append((c.coordinate, v))
                while cells and cells[-1][1] in (None, ""):
                    cells.pop()
                rows.append(cells)
                rnos.append(row[0].row if row else None)
                if cells:
                    lines.append(" | ".join(_one_line(printed.get(ref, "" if v is None else str(v))) for ref, v in cells))
                    text_line_cells[len(lines)] = dict(row=row[0].row, cells=[ref for ref, _ in cells])
            doc["grids"].append(dict(kind="xlsx", page=n, sheet=ws.title, rows=rows, row_numbers=rnos,
                                     printed_cells=printed, number_formats=formats, review_cells=review_cells,
                                     formulas=formulas, formula_cells=formula_cells,
                                     merged_ranges=[str(r) for r in fws.merged_cells.ranges],
                                     text_line_cells=text_line_cells, sheet_state=ws.sheet_state,
                                     # P2.1 native identity: worksheet position in the workbook, each stored cell's
                                     # native type, stored-but-empty cells; presence unknown when the XML was unread
                                     sheet_index=n, cell_types=cell_types, explicit_blank_cells=explicit_blank,
                                     empty_text_cells=empty_text, empty_cell_evidence=empty_evidence,
                                     cell_presence_known=native is not None, traversal="DENSE_ROWS",
                                     dimension=(native or {}).get("dimension", ""),
                                     grid_budget=dict(budget=pre["budget"], positions=next(
                                         (x.get("positions") for x in pre["sheets"] if x["sheet"] == ws.title), None),
                                         workbook_positions=pre["positions"], status="WITHIN_BUDGET",
                                         basis="DENSE_PREFLIGHT")))
            doc["pages"].append(dict(page=n, sheet=ws.title, text="\n".join(lines), method="xlsx",
                                     ocr_required=False, ocr_available=False, signals=dict(state=ws.sheet_state),
                                     flags=sorted(set(flags))))
    finally:
        wb.close()
        fwb.close()


def _one_line(text: str) -> str:
    """A grid cell's line breaks in the PAGE-TEXT copy of its row (the grid keeps the exact value): a
    wrapped description must stay ONE text line, or its row no longer mirrors the grid row and the two
    halves read as unaccounted item rows."""
    import re
    return re.sub(r"\s*[\r\n]+\s*", " ", str(text))


def _col_letter(n: int) -> str:
    out = ""
    while n:
        n, r = divmod(n - 1, 26)
        out = chr(65 + r) + out
    return out


def read_csv(path: str) -> Dict[str, Any]:
    """ONE CSV reader (DOCINT and upload ingestion): RFC 4180 records via the stdlib `csv` module opened with
    newline='' (a quoted field keeps its commas, escaped quotes and line breaks), the dialect sniffed from the
    file's own bytes among , ; TAB | (else ',' and CSV_DIALECT_ASSUMED). Decoding: a UTF-32 / UTF-16 / UTF-8 BOM
    decides; else UTF-8; else cp1252 / latin-1 with SOURCE_ENCODING_UNCERTAIN (the bytes decoded, but which 8-bit
    encoding the file uses is not proved). Content the registry's ONE text check refuses (a binary signature, NUL /
    control bytes: `document_capabilities.text_content_problem`) raises SOURCE_UNREADABLE -- a renamed binary file
    is never parsed as CSV. Every cell is the exact source string: a blank stays '' and is never 0, a number is
    never re-typed, and every field a record states is kept -- an explicit trailing empty field ('a,b,') stays a
    cell, a record with fewer fields keeps fewer (nothing invented, rows never padded). `row_widths` is the field
    count each logical record states; `physical_lines` the first source text line of each record (a quoted line
    break makes them differ). {rows: [[(A1 ref, text)]], row_numbers, row_widths, physical_lines, text, encoding,
    delimiter, flags}."""
    import csv
    import io
    from backend.rag.document_capabilities import text_content_problem
    with open(path, "rb") as fh:
        raw = fh.read()
    flags: List[str] = []
    data, encoding = None, ""
    for bom, enc in ((b"\x00\x00\xfe\xff", "utf-32"), (b"\xff\xfe\x00\x00", "utf-32"), (b"\xff\xfe", "utf-16"),
                     (b"\xfe\xff", "utf-16"), (b"\xef\xbb\xbf", "utf-8-sig")):
        if raw.startswith(bom):
            data, encoding = raw.decode(enc), enc      # a BOM decides; a decoding error is SOURCE_UNREADABLE
            break
    if data is None:
        for enc in ("utf-8", "cp1252", "latin-1"):
            try:
                data, encoding = raw.decode(enc), enc
                break
            except UnicodeDecodeError:
                continue
        if encoding != "utf-8":
            flags.append("SOURCE_ENCODING_UNCERTAIN")
    problem = text_content_problem(raw, data)
    if problem:
        raise ValueError("SOURCE_UNREADABLE: CSV content is not text (%s)" % problem)
    data = data.lstrip("\ufeff")
    try:
        dialect = csv.Sniffer().sniff(data[:65536], delimiters=",;\t|")
        delimiter = dialect.delimiter
    except csv.Error:
        delimiter = ","
        flags.append("CSV_DIALECT_ASSUMED")
    reader = csv.reader(io.StringIO(data, newline=""), delimiter=delimiter, quotechar='"', doublequote=True,
                        strict=True)
    rows, rnos, widths, phys, lines = [], [], [], [], []
    text_line_cells = {}        # rules 1.17: {text line number: {row, cells}} by construction, as for a worksheet
    start = 1
    for rno, record in enumerate(reader, start=1):
        cells = [("%s%d" % (_col_letter(c), rno), v) for c, v in enumerate(record, start=1)]
        rows.append(cells)
        rnos.append(rno)
        widths.append(len(record))
        phys.append(start)
        start = reader.line_num + 1
        shown = list(cells)
        while shown and shown[-1][1] == "":
            shown.pop()            # the flattened page-text copy only; the grid keeps every stated field
        if shown:
            lines.append(" | ".join(_one_line(v) for _, v in shown))
            text_line_cells[len(lines)] = dict(row=rno, cells=[ref for ref, _ in shown])
    return dict(rows=rows, row_numbers=rnos, row_widths=widths, physical_lines=phys, text="\n".join(lines),
                text_line_cells=text_line_cells, encoding=encoding.replace("-sig", ""), delimiter=delimiter, flags=flags)


def _csv(path, doc):
    r = read_csv(path)
    doc["grids"].append(dict(kind="csv", page=1, sheet="", rows=r["rows"], row_numbers=r["row_numbers"],
                             row_widths=r["row_widths"], physical_lines=r["physical_lines"],
                             text_line_cells=r["text_line_cells"]))
    doc["pages"].append(dict(page=1, sheet="", text=r["text"], method="csv", ocr_required=False,
                             ocr_available=False, signals=dict(encoding=r["encoding"], delimiter=r["delimiter"],
                                                               records=len(r["rows"])), flags=r["flags"]))



def _image(path, doc, reader):
    doc["modality"] = "image"
    sig = {}
    try:
        from PIL import Image
        with Image.open(path) as im:
            sig = dict(width=im.width, height=im.height, mode=im.mode)
    except Exception as e:
        sig = dict(error=str(e)[:80])
    hit = _cached_pages(path, reader).get(1)
    doc["pages"].append(dict(page=1, sheet="", text=str((hit or {}).get("text") or ""),
                             method="ocr_cache" if hit else "none", ocr_required=True, ocr_available=bool(hit),
                             signals=sig, flags=[]))
    if not hit:
        doc["abstained"].append(dict(locator="page 1", reason="OCR_REQUIRED_NOT_CACHED"))


def load_document(path: str, name: str = "", ocr_reader: Optional[OcrReader] = None) -> Dict[str, Any]:
    name = name or os.path.basename(path)
    with open(path, "rb") as f:
        head = f.read(1024)
    cap = caps.assess(name, head)
    doc: Dict[str, Any] = dict(name=name, sha256=_sha256(path), ext=cap["extension"], modality="text",
                               capability=dict(status=cap["status"], reason=cap.get("reason", "")),
                               pages=[], grids=[], abstained=[])
    if cap["status"] not in caps.ADMITTED:
        doc["abstained"].append(dict(locator="", reason="%s: %s" % (cap["status"], cap.get("reason", ""))))
        return doc
    supplied_reader = ocr_reader or default_ocr_reader
    def reader(source):
        try:
            value = supplied_reader(source)
            if isinstance(value, dict) and value.get("read_error"):
                doc["abstained"].append(dict(locator="OCR artifact", reason=str(value["read_error"])))
            return value
        except Exception as exc:
            doc["abstained"].append(dict(locator="OCR artifact", reason="OCR_CACHE_READ_ERROR:"+type(exc).__name__))
            return None
    ext = cap["extension"]
    try:
        if ext == ".pdf":
            _pdf(path, doc, reader)
        elif ext == ".docx":
            _docx(path, doc)
        elif ext == ".xlsx":
            _xlsx(path, doc)
        elif ext == ".csv":
            _csv(path, doc)
        elif ext == ".txt":
            with open(path, encoding="utf-8", errors="replace") as f:
                t = f.read()
            doc["pages"].append(dict(page=1, sheet="", text=t, method="txt", ocr_required=False,
                                     ocr_available=False, signals={},
                                     flags=["SOURCE_ENCODING_UNCERTAIN"] if "�" in t else []))
        else:
            _image(path, doc, reader)
    except Exception as e:     # an unreadable file is a reported state, never a crash of the case run
        doc["abstained"].append(dict(locator="", reason="SOURCE_UNREADABLE: %s" % str(e)[:160]))
    return doc
