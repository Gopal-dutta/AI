"""Logical document units (DOCINT-P2.3) -- WHICH printed document a source region belongs to.

One uploaded file (a physical document instance / version) may hold one logical document, several, continuations of
one, supporting sections, repeated representations or sections nobody can attribute. This module groups the source
the loader already read (page text lines, worksheet / CSV native cells, DOCX table rows) into LOGICAL UNITS and keeps
the physical identity untouched. It never OCRs, never extracts a value of its own, never stores a second copy of the
evidence and never authorises arithmetic: a unit groups source evidence, nothing more.

Boundary evidence (each signal kept with its locator): a document TITLE printed on its own ('TAX INVOICE',
'DELIVERY CHALLAN' ...), the unit's own IDENTIFIER (an invoice / quotation / order / challan number read by the
accepted header reader -- 'Against Invoice No X' is a REFERENCE, never an identity), copy markers ('ORIGINAL FOR
RECIPIENT'), page numbering ('Page 2 of 3'), continuation and carry-forward markers, closing particulars (grand total,
amount in words, authorised signatory), repeated item headings, sheet transitions and native blank-column separation.

Statuses: ESTABLISHED (a source-supported boundary / membership), CANDIDATE (supported by some evidence, not proved),
UNRESOLVED (competing readings; nothing chosen), UNASSIGNED (read, owned by no unit). A new page, a new table or a new
worksheet is never by itself a new document; equal numbers, suppliers or totals never make two units one; an
unresolved section is never absorbed into the nearest invoice. Where the evidence does not decide, the source region
and every competing membership are kept.

The ONE containment check (`contain`): an ESTABLISHED membership of a fact in a unit requires the fact to come from
this document (name + content hash), its locator to lie inside that unit's ESTABLISHED source span (page / line,
native row / column range) and the unit's own identity boundary (its start) to be ESTABLISHED -- an uncertain end is
carried by the spans themselves (the disputed lines are CANDIDATE / UNRESOLVED, never ESTABLISHED). Every emitter (`bind_card`) and every reader
(`membership`, used by GEF and the consumers) goes through it; a stored index is re-checked, never trusted.
"""
from __future__ import annotations

import contextlib
import contextvars
import re
from typing import Any, Callable, Dict, List, Optional, Tuple

from backend.docint import invoice, provenance, tables as tbl
from backend.docint.schemas import canonical_json, sha

# 1.1: the complete-constituent containment gate (`contain`), the continuation identity-conflict gate (`segment`),
# the validated single-unit shortcut (`membership`) and unit line records carrying their constituent locators
# 1.2: the source-existence gate (`Locator.missing`: sheet / native cell / page / line / DOCX row against the canonical
# registry and the read pages), cell-exact constituent text (never the row's line for a cell) and ONE gate sequence for
# a single-unit document (`_gates`, the same source + value checks as `contain`)
# 1.3 (P2.3 common validation): ONE mandatory source-validation gateway (`validate_source`, `value_support`,
# `record_validation`) every fact membership and every composite RECORD passes -- identity, existence, exact native
# correspondence (a DOCX / PDF table cell is its OWN printed text, never its row), the complete extracted value (a
# supported raw reading never excuses unprinted value content), unit placement; a record is never ESTABLISHED past a
# constituent that fails any gate or a field whose own source is not wholly the unit's
# 1.4 (P2.3 strict equivalence): value support is TYPED (`value_kind`): a numeric reading is compared as one exact
# printed numeric token (sign, decimal magnitude, accounting negative, percentage, currency, leading zeros kept --
# never a substring of a longer number or a word with its punctuation removed); identifiers / dates / text match whole
# printed tokens; a composite record's every FIELD must agree with its canonical fact (`field_agreement`), in binding,
# in `verify_card` and in a reused stored card (`enforce_stored`) -- a valid fact id never carries another value
# 1.5 (P2.3 positive evidence authorization): established authority needs POSITIVE support, never the absence of a
# detected error. A fact's `normalized` attribute is not an independent value: a record field agrees only with the
# source-supported canonical value (a normalized form that is not strictly the same value is named, never accepted).
# A numeric line ROLE (quantity / rate / amount / tax ...) is checked against the source's own role signals
# (`semantic_role`: the table column's own header, the fact's header path, a label printed beside the reading on its
# line, the parser's recorded column) -- a contradicting signal, or none at all, never establishes the role; the
# printed value stays. `source_support` is the publication gate GEF reads: no accountable source location, no
# completed source / value / role validation -> no exact source authority.
UNITS_VERSION = "docint-units-1.5"

ESTABLISHED = "ESTABLISHED"
CANDIDATE = "CANDIDATE"
UNRESOLVED = "UNRESOLVED"
UNASSIGNED = "UNASSIGNED"
_RANK = {ESTABLISHED: 0, CANDIDATE: 1, UNRESOLVED: 2}
# source-text granularity a constituent locator resolved to (units 1.3 gateway, `Locator.source_text`)
CELL_EXACT, MERGE_ANCHOR, LINE, UNAVAILABLE = "CELL_EXACT", "MERGE_ANCHOR", "LINE", "UNAVAILABLE"

# ── titles: a document type printed as its own heading (order matters: specific before general) ──────────────────
_UNIT_TITLES = [
    ("PROFORMA_INVOICE", r"pro[\s-]?forma\s+invoice"),
    ("COMMERCIAL_INVOICE", r"commercial\s+invoice"),
    ("BILL_OF_SUPPLY", r"bill\s+of\s+supply"),
    ("CREDIT_NOTE", r"(?:gst\s+|tax\s+)?credit\s+note"),
    ("DEBIT_NOTE", r"(?:gst\s+|tax\s+)?debit\s+note"),
    ("TAX_INVOICE", r"(?:gst\s+)?(?:tax\s+|retail\s+|sales\s+)?invoice(?:\s+cum\s+[a-z ]{3,20})?"),
    ("REPLACEMENT_QUOTATION", r"replacement\s+(?:quotation|quote|estimate)"),
    ("QUOTATION", r"(?:repair\s+)?(?:quotation|quote|estimate)"),
    ("PURCHASE_ORDER", r"purchase\s+order"),
    ("DELIVERY_CHALLAN", r"(?:delivery\s+)?challan"),
    ("PACKING_LIST", r"packing\s+(?:list|slip)"),
    ("GRN", r"goods\s+received?\s+note|grn|material\s+receipt\s+note"),
    ("EWAY_BILL", r"e[\s-]?way\s+bill"),
    ("TRANSPORT_DOCUMENT", r"lorry\s+receipt|consignment\s+note|goods\s+receipt|bill\s+of\s+lading|air\s*way\s+bill"),
    ("PAYMENT_ADVICE", r"payment\s+advice|remittance\s+advice"),
    ("RECEIPT", r"(?:money\s+|payment\s+|cash\s+)?receipt"),
    ("ASSESSMENT_SCHEDULE", r"assessment\s+(?:schedule|sheet|of\s+loss)|schedule\s+of\s+assessment"),
    ("CLAIM_BILL", r"claim\s+bill|statement\s+of\s+claim|bill\s+of\s+claim"),
    ("SUPPORTING_STATEMENT", r"statement(?:\s+of\s+[a-z ]{2,30})?"),
]
_TITLE_RE = [(t, re.compile(r"(?i)^\s*(?:%s)\s*[:\-.]?\s*$" % p)) for t, p in _UNIT_TITLES]
_COPY = re.compile(r"(?i)\(?\s*\b(original|duplicate|triplicate|quadruplicate|extra|office)\b(?:\s+copy)?"
                   r"(?:\s+for\s+[a-z]+(?:\s+[a-z]+)?)?\s*\)?\s*$")
# the type a unit's invoice-class parse runs under (the accepted parser's classes); other types are never item-parsed
PARSE_CLASS = {"TAX_INVOICE": "TAX_INVOICE", "COMMERCIAL_INVOICE": "TAX_INVOICE", "BILL_OF_SUPPLY": "TAX_INVOICE",
               "PROFORMA_INVOICE": "PROFORMA_INVOICE", "CREDIT_NOTE": "CREDIT_NOTE", "DEBIT_NOTE": "DEBIT_NOTE",
               "QUOTATION": "QUOTATION", "REPLACEMENT_QUOTATION": "REPLACEMENT_QUOTATION"}
_INVOICE_FAMILY = {"TAX_INVOICE", "COMMERCIAL_INVOICE", "BILL_OF_SUPPLY", "PROFORMA_INVOICE", "CREDIT_NOTE",
                   "DEBIT_NOTE"}
# what a unit of each type is NOT (carried on the unit; never a decision about the claim)
EVIDENTIAL_NOTE = {
    "QUOTATION": "a quotation is an offer: never proof of purchase or of invoiced expenditure",
    "REPLACEMENT_QUOTATION": "a replacement quotation is an offer: never proof of purchase or of invoiced expenditure",
    "PROFORMA_INVOICE": "a proforma invoice is not a tax invoice: never proof of supply or of payment",
    "PURCHASE_ORDER": "a purchase order is an order: never proof of supply, invoicing or payment",
    "DELIVERY_CHALLAN": "a delivery challan records movement: never proof of invoicing or payment",
    "PAYMENT_ADVICE": "a payment advice records a payment: never proof of supply or physical reinstatement",
    "RECEIPT": "a receipt records a payment: never proof of supply or physical reinstatement",
    "CREDIT_NOTE": "a credit note adjusts another document: never merged with the document it references",
    "DEBIT_NOTE": "a debit note adjusts another document: never merged with the document it references",
}
# the identity label each type prints (read by the accepted header reader); anything else on the unit is a reference
_ID_KEYS = {"QUOTATION": ("quotation_number",), "REPLACEMENT_QUOTATION": ("quotation_number",),
            "PURCHASE_ORDER": ("po_number",), "DELIVERY_CHALLAN": ("challan_number",), "EWAY_BILL": ("eway_bill",),
            "TRANSPORT_DOCUMENT": ("lr_number",), "GRN": ("grn_number",)}
_DATE_KEYS = {"QUOTATION": "quotation_date", "REPLACEMENT_QUOTATION": "quotation_date", "PURCHASE_ORDER": "po_date"}
_REFERENCE = re.compile(r"(?i)\b(?:against|original\s+invoice|ref(?:erence)?\.?\s*(?:to\s+)?(?:our\s+|your\s+)?invoice|"
                        r"in\s+respect\s+of|towards)\b")
_PAGE_NO = re.compile(r"(?i)\bpage\s*(?:no\.?\s*)?(\d{1,3})\s*(?:of|/)\s*(\d{1,3})\b")
_CONTINUED = re.compile(r"(?i)\b(?:contd\.?|cont'd|continued|continuation(?:\s+sheet)?)\b")
_CARRY = [("CARRIED_FORWARD", re.compile(r"(?i)\b(?:carried\s+(?:forward|over)|c\s*/\s*f|c\.f\.|total\s+c/?f)\b")),
          ("BROUGHT_FORWARD", re.compile(r"(?i)\b(?:brought\s+(?:forward|over)|b\s*/\s*f|b\.f\.|balance\s+b/?f)\b"))]
_CLOSING = re.compile(r"(?i)\b(?:authori[sz]ed\s+signator(?:y|ies)|e\.?\s*&\s*o\.?\s*e\b|amount\s+(?:chargeable\s+)?"
                      r"in\s+words|rupees\s+.{2,80}\bonly\b|grand\s+total|total\s+amount\s+payable|net\s+payable|"
                      r"invoice\s+(?:total|value)|this\s+is\s+a\s+computer[\s-]generated)\b")


def _title_of(cell: str) -> Optional[Tuple[str, str]]:
    """(unit type, copy marker) when the cell prints a document title and nothing else (a short heading)."""
    text = " ".join(str(cell or "").split())
    if not text or len(text) > 70:
        return None
    marker = ""
    m = _COPY.search(text)
    if m and m.start() > 0:
        marker, text = m.group(0).strip(" ()").upper(), text[:m.start()].strip(" -:(")
    for t, rx in _TITLE_RE:
        if rx.match(text):
            return t, marker
    return None


def _stream_of(doc: Dict[str, Any]) -> Dict[Any, str]:
    """{page: stream id}: every worksheet / CSV is its own stream; any other document is ONE stream in page order (a
    page break is never by itself a document boundary)."""
    sheeted = {g.get("page") for g in doc.get("grids") or [] if g.get("kind") in ("xlsx", "csv")}
    return {p.get("page"): ("sheet:%s" % (p.get("sheet") or p.get("page")) if p.get("page") in sheeted else "document")
            for p in doc.get("pages") or []}


def _unreadable_pages(doc: Dict[str, Any]) -> List[Any]:
    return [p.get("page") for p in doc.get("pages") or [] if p.get("ocr_required") and not p.get("ocr_available")]


# ── native maps ─────────────────────────────────────────────────────────────────────────────────────────────────
def _grid_maps(doc: Dict[str, Any]) -> Dict[Any, Dict[str, Any]]:
    """{page: {row_line: {native row: text line}, line_cells: {line: [(ref, col, printed text)]}}} for worksheet / CSV
    pages, from the loader's own record of the cells each page-text line was written from."""
    out = {}
    for g in doc.get("grids") or []:
        if g.get("kind") not in ("xlsx", "csv"):
            continue
        printed = g.get("printed_cells") or {}
        values = {ref: v for r in g.get("rows") or [] for ref, v in r}
        row_line, line_cells = {}, {}
        for line, rec in (g.get("text_line_cells") or {}).items():
            line = int(line)
            row_line[rec["row"]] = line
            cells = []
            for ref in rec["cells"]:
                p = tbl._a1(ref)
                v = values.get(ref)
                cells.append((ref, p[0] if p else None, str(printed.get(ref, "" if v is None else v))))
            line_cells[line] = cells
        out[g.get("page")] = dict(sheet=g.get("sheet", ""), row_line=row_line, line_cells=line_cells)
    return out


def _docx_row_lines(doc: Dict[str, Any]) -> Dict[str, int]:
    """{'t1r2': page-text line} for DOCX table rows: the loader writes each row as one line, in body order."""
    out = {}
    docx = [g for g in doc.get("grids") or [] if g.get("kind") == "docx"]
    page = next((p for p in doc.get("pages") or [] if p.get("method") == "docx"), None)
    if not docx or page is None:
        return out
    lines = str(page.get("text") or "").splitlines()
    pos = 0
    for g in docx:
        for row in g.get("rows") or []:
            joined = " | ".join(v for _, v in row)
            for i in range(pos, len(lines)):
                if lines[i] == joined:
                    m = re.match(r"(t\d+r\d+)c\d+$", row[0][0] if row else "")
                    if m:
                        out[m.group(1)] = i + 1
                    pos = i + 1
                    break
    return out


# ── signals ─────────────────────────────────────────────────────────────────────────────────────────────────────
def _signals(doc, lines, tables, header_values, gmaps) -> Tuple[List[Dict[str, Any]], Dict[Tuple[Any, int], List[int]]]:
    out, at = [], {}

    def add(kind, ln, **kw):
        s = dict(signal_id="", kind=kind, page=ln["page"], sheet=ln.get("sheet", ""), line=ln["line"],
                 excerpt=ln["text"][:80], **kw)
        s["signal_id"] = sha(doc["sha256"], kind, ln["page"], ln["line"], kw.get("column"), kw.get("value"))[:16]
        at.setdefault((ln["page"], ln["line"]), []).append(len(out))
        out.append(s)

    for ln in lines:
        gm = gmaps.get(ln["page"])
        for ci, c in enumerate(ln["cells"]):
            t = _title_of(c)
            if t:
                col = None
                if gm:          # the native column of the title cell (worksheet / CSV): the line's ci-th filled cell
                    filled = [(cc, txt) for _, cc, txt in gm["line_cells"].get(ln["line"], []) if txt.strip()]
                    if len(filled) == len(ln["cells"]) and " ".join(filled[ci][1].split()) == " ".join(c.split()):
                        col = filled[ci][0]
                add("TITLE", ln, doc_type=t[0], copy_marker=t[1], cell_index=ci, column=col, text=c[:70])
        m = _PAGE_NO.search(ln["text"])
        if m and int(m.group(1)) <= int(m.group(2)):
            add("PAGE_NUMBER", ln, value=[int(m.group(1)), int(m.group(2))])
        if _CONTINUED.search(ln["text"]):
            add("CONTINUATION_MARKER", ln)
        for kind, rx in _CARRY:
            if rx.search(ln["text"]):
                add(kind, ln)
        if _CLOSING.search(ln["text"]):
            add("CLOSING", ln)
    for key, facts in header_values.items():
        for f in facts:
            ln = next((x for x in lines if x["page"] == f.ref.page and x["line"] == f.ref.line), None)
            if ln is None:
                continue
            ref = bool(_REFERENCE.search(ln["text"].split(str(f.value))[0] if str(f.value) in ln["text"] else ln["text"]))
            add("REFERENCE" if ref else "IDENTIFIER", ln, key=key, value=str(f.value), fact_id=f.fact_id,
                column=f.ref.column)
    heads: Dict[str, List[Any]] = {}
    for t in tables:
        if t.header_row is None:
            continue
        cells = t.rows[t.header_row]
        h = "|".join(re.sub(r"\W+", "", c.text.lower()) for c in cells)
        line = next((c.ref.line for c in cells if c.ref.line is not None), None)
        if line is None and gmaps.get(t.page):
            line = gmaps[t.page]["row_line"].get(next((tbl._a1(c.ref.cell)[1] for c in cells if tbl._a1(c.ref.cell)), None))
        if line is not None and h.count("|") >= 2:
            heads.setdefault(h, []).append((t.page, line))
    for h, locs in heads.items():
        for i, (page, line) in enumerate(sorted(locs, key=lambda x: (str(x[0]), x[1]))):
            ln = next((x for x in lines if x["page"] == page and x["line"] == line), None)
            if ln is not None:
                add("ITEM_HEADING", ln, value=h[:60], repeated=i > 0)
    return out, at


# ── segmentation ────────────────────────────────────────────────────────────────────────────────────────────────
def _new_unit(units, doc, stream, ln, doc_type, signals, column=None, basis=None):
    uid = sha(doc["sha256"], "unit", stream, ln["page"] if ln else "document", ln["line"] if ln else 0, column)[:20]
    u = dict(unit_id=uid, ordinal=len(units) + 1, stream=stream, document_type=doc_type,
             type_basis=[s["signal_id"] for s in signals], start=dict(page=ln["page"], sheet=ln.get("sheet", ""), line=ln["line"],
                                                                         column=column) if ln else None,
             start_status=CANDIDATE, end_status=CANDIDATE, identifiers=[], dates=[], references=[], copy_markers=[],
             page_numbers=[], basis=list(basis or []), limitations=[], continuation=[], columns=None)
    units.append(u)
    return u


def segment(doc: Dict[str, Any], tables: List[Any], classification: str = "") -> Dict[str, Any]:
    """The logical-unit structure of one loaded document. Pure: reads the loader output and the extracted tables."""
    lines = invoice.text_lines(doc)
    gmaps = _grid_maps(doc)
    hv = invoice._header_values(doc, lines)
    signals, at = _signals(doc, lines, tables, hv, gmaps)
    streams = _stream_of(doc)
    unreadable = _unreadable_pages(doc)
    page_order = {p.get("page"): i for i, p in enumerate(doc.get("pages") or [])}
    limitations: List[Dict[str, Any]] = []
    base = dict(version=UNITS_VERSION, document=dict(name=doc.get("name"), sha256=doc.get("sha256")),
                signals=signals, streams=sorted(set(streams.values())), limitations=limitations)
    if doc.get("resource_limited"):
        # never one complete invoice, never zero invoices: the cells were not read, nothing is assigned
        base.update(status="RESOURCE_LIMITED", units=[], spans=[], relationships=[], unassigned=[
            dict(page=p.get("page"), sheet=p.get("sheet", ""), status="UNPROCESSED", reason="RESOURCE_LIMITED")
            for p in doc.get("pages") or []])
        limitations.append(dict(code="RESOURCE_LIMITED", note="worksheet cells not read: logical units not established"))
        return base
    units: List[Dict[str, Any]] = []
    assign: Dict[Tuple[Any, int], List[Tuple[int, str, Optional[Tuple[int, int]]]]] = {}
    relationships: List[Dict[str, Any]] = []
    by_stream: Dict[str, List[Dict[str, Any]]] = {}
    for ln in sorted(lines, key=lambda x: (page_order.get(x["page"], 0), x["line"], x.get("part", 0))):
        by_stream.setdefault(streams.get(ln["page"], "document"), []).append(ln)
    sig = lambda ln, kind: [signals[i] for i in at.get((ln["page"], ln["line"]), []) if signals[i]["kind"] == kind]

    def put(ln, ui, status, cols=None):
        lst = assign.setdefault((ln["page"], ln["line"]), [])
        if not any(x[0] == ui and x[2] == cols for x in lst):
            lst.append((ui, status, cols))

    any_title = any(s["kind"] == "TITLE" for s in signals)
    table_lines: Dict[Tuple[Any, int], set] = {}      # (page, line) -> the extracted tables printed on it
    table_last: Dict[str, int] = {}
    for t in tables:
        for r in t.rows:
            for c in r:
                line = c.ref.line
                if line is None and gmaps.get(t.page) and tbl._a1(c.ref.cell):
                    line = gmaps[t.page]["row_line"].get(tbl._a1(c.ref.cell)[1])
                if line is not None:
                    table_lines.setdefault((t.page, line), set()).add((t.page, t.table_id))
                    table_last[(t.page, t.table_id)] = max(table_last.get((t.page, t.table_id), 0), line)

    def setm(ln, entries):
        assign[(ln["page"], ln["line"])] = list(entries)

    def owners(ln):
        return assign.get((ln["page"], ln["line"]), [])

    for stream, sl in by_stream.items():
        starts = []
        for i, ln in enumerate(sl):
            if sig(ln, "TITLE") and not (starts and sl[starts[-1]]["page"] == ln["page"] and sl[starts[-1]]["line"] == ln["line"]):
                prev = sl[i - 1] if i else None
                # a title printed on two adjacent lines of one page ('GST INVOICE' / 'Tax Invoice' -- a heading and
                # its echo) is ONE title: nothing lies between them, so no document can (the echo stays a signal)
                if (starts and starts[-1] == i - 1 and prev["page"] == ln["page"] and len(sig(ln, "TITLE")) == 1
                        and len(sig(prev, "TITLE")) == 1
                        and sig(prev, "TITLE")[0]["doc_type"] == sig(ln, "TITLE")[0]["doc_type"]):
                    continue
                starts.append(i)
        if not starts:
            continue
        cur: Optional[Dict[str, Any]] = None
        bounds = starts + [len(sl)]
        for k, si in enumerate(starts):
            ln = sl[si]
            titles = sig(ln, "TITLE")
            window = sl[si:bounds[k + 1]]
            last = k + 1 == len(starts)
            if len(titles) >= 2:
                cols = [t.get("column") for t in titles]
                gm = gmaps.get(ln["page"])
                group = []
                if gm and all(c is not None for c in cols) and len(set(cols)) == len(cols):
                    # native side-by-side documents: one lane per title column; ESTABLISHED only when the column just
                    # before each next lane holds no occupied cell over the whole window (a native blank separation)
                    cols = sorted(cols)
                    occupied = {cc for w in window for _, cc, txt in gm["line_cells"].get(w["line"], [])
                                if txt.strip() and cc is not None}
                    sep_ok = all((c - 1) not in occupied for c in cols[1:])
                    lanes = [(1 if j == 0 else c, (cols[j + 1] - 1) if j + 1 < len(cols) else 16384)
                             for j, c in enumerate(cols)]
                    st = ESTABLISHED if sep_ok else CANDIDATE
                    for j, (lo, hi) in enumerate(lanes):
                        t = next(t for t in titles if t.get("column") == cols[j])
                        u = _new_unit(units, doc, stream, ln, t["doc_type"], [t], column=cols[j],
                                      basis=["TITLE", "SIDE_BY_SIDE_NATIVE_COLUMNS"])
                        u["columns"] = [lo, hi]
                        # the lane's own identity: the accepted header reader over the lane's native cells only
                        lane_lines = []
                        for w in window:
                            cs = [txt.strip() for _, cc, txt in gm["line_cells"].get(w["line"], [])
                                  if cc is not None and lo <= cc <= hi and txt.strip()]
                            if cs:
                                lane_lines.append(dict(w, text=" | ".join(cs), cells=cs))
                        lane_hv = invoice._header_values(doc, lane_lines)
                        u["identifiers"] = [dict(signal_id=sha(u["unit_id"], "lane-id", k, f.value)[:16], key=k,
                                                 value=str(f.value), fact_id=None, page=f.ref.page, line=f.ref.line)
                                            for k in _ID_KEYS.get(t["doc_type"], ("invoice_number",))
                                            for f in lane_hv.get(k, [])][:1]
                        u["dates"] = [dict(signal_id=sha(u["unit_id"], "lane-date", f.value)[:16], key="invoice_date",
                                           value=str(f.value), fact_id=None)
                                      for f in lane_hv.get(_DATE_KEYS.get(t["doc_type"], "invoice_date"), [])][:1]
                        u["start_status"] = st
                        u["end_status"] = st if last else CANDIDATE
                        group.append((len(units) - 1, lo, hi))
                    for w in window:
                        setm(w, [(ui, units[ui]["start_status"], (lo, hi)) for ui, lo, hi in group])
                    for w in [x for x in sl[:si] if x["page"] == ln["page"] and (x["page"], x["line"]) not in assign]:
                        setm(w, [(ui, CANDIDATE, (lo, hi)) for ui, lo, hi in group])
                    if not sep_ok:
                        limitations.append(dict(code="SIDE_BY_SIDE_SEPARATION_NOT_ESTABLISHED", page=ln["page"],
                                                line=ln["line"], note="lanes split at the title columns; no blank native "
                                                                      "column separates them over the whole region"))
                else:
                    # a text / OCR side-by-side layout: no native column geometry; reading order would interleave the
                    # documents -- both candidate units keep the region, every line UNRESOLVED, no unit parse
                    for t in titles:
                        u = _new_unit(units, doc, stream, ln, t["doc_type"], [t], column=t["cell_index"],
                                      basis=["TITLE", "SIDE_BY_SIDE_TEXT_LAYOUT"])
                        u["start_status"] = u["end_status"] = UNRESOLVED
                        u["limitations"].append(dict(code="SIDE_BY_SIDE_TEXT_LAYOUT_NOT_SEPARABLE",
                                                     note="the source gives no native column geometry; the printed "
                                                          "documents cannot be separated without guessing"))
                        group.append(len(units) - 1)
                    for w in window:
                        setm(w, [(ui, UNRESOLVED, None) for ui in group])
                if cur is not None:
                    cur["end_status"] = CANDIDATE if cur["end_status"] == ESTABLISHED else cur["end_status"]
                cur = None
                continue
            t = titles[0]
            closing_at = next((j for j, w in enumerate(window) if sig(w, "CLOSING")), len(window) - 1)
            keys = _ID_KEYS.get(t["doc_type"], ("invoice_number",))
            ids = [s for w in window[:closing_at + 1] for s in sig(w, "IDENTIFIER") if s["key"] in keys]
            refs = [s for w in window for s in sig(w, "REFERENCE")]
            dkey = _DATE_KEYS.get(t["doc_type"], "invoice_date")
            dates = [s for w in window[:closing_at + 1] for s in sig(w, "IDENTIFIER") if s["key"] == dkey]
            pnos = [s for w in window for s in sig(w, "PAGE_NUMBER")]
            ident = ids[0]["value"] if ids else None
            fam = lambda x: "INVOICE" if x in _INVOICE_FAMILY - {"CREDIT_NOTE", "DEBIT_NOTE"} else x
            same_family = cur is not None and fam(cur["document_type"]) == fam(t["doc_type"])
            cur_id = cur["identifiers"][0]["value"] if cur and cur["identifiers"] else None
            prev_pn = cur["page_numbers"][-1]["value"] if cur and cur["page_numbers"] else None
            pn = pnos[0]["value"] if pnos else None
            sequential = bool(prev_pn and pn and pn[1] == prev_pn[1] and pn[0] == prev_pn[0] + 1)
            # a continuation / brought-forward marker at the head of the new page, or a continuation / carried-forward
            # marker closing the previous page ('Continued on next page', 'Total c/f') with no closing after it
            prev_tail = [w for w in sl[max(0, si - 8):si] if cur is not None and w["page"] != ln["page"]]
            last_close = max((j for j, w in enumerate(prev_tail) if sig(w, "CLOSING")), default=-1)
            marked = any(sig(w, "CONTINUATION_MARKER") or sig(w, "BROUGHT_FORWARD") for w in window[:8]) or any(
                sig(w, "CONTINUATION_MARKER") or sig(w, "CARRIED_FORWARD") for w in prev_tail[last_close + 1:])
            on_new_page = cur is not None and ln["page"] != cur["start"]["page"]
            # units 1.1 identity-conflict gate (shared with the later-page branch): EVERY primary identity reading in
            # the window must be the unit's own -- a second, different reading is a conflict, never a continuation
            ws_ = lambda v: " ".join(str(v).split())
            id_conflict = cur_id is not None and any(ws_(s["value"]) != ws_(cur_id) for s in ids)
            if (same_family and on_new_page and (ident is None or ident == cur_id) and not id_conflict and
                    (sequential or (marked and ident is not None and ident == cur_id))):
                # an ESTABLISHED continuation of the same document (sequential numbering of one page total, or a
                # continuation / brought-forward marker beside the same identity): the repeated title is not a start
                ui = units.index(cur)
                ev = (["PAGE_NUMBER_SEQUENCE"] if sequential else []) + (["CONTINUATION_MARKER"] if marked else []) + (
                    ["SAME_IDENTIFIER"] if ident is not None else [])
                st = ESTABLISHED if cur["start_status"] == ESTABLISHED else CANDIDATE
                cur["continuation"].append(dict(edge_id=sha(cur["unit_id"], ln["page"], ln["line"])[:16],
                                                at=dict(page=ln["page"], line=ln["line"]), status=st, evidence=ev,
                                                repeated_title=t["signal_id"]))
                cur["page_numbers"] += pnos
                for p_ in dict.fromkeys(w["page"] for w in window):
                    cur["_page_status"][p_] = st
                for w in [x for x in sl[:si] if x["page"] == ln["page"]] + window:
                    if any(o[0] == ui for o in owners(w)) or (w["page"], w["line"]) not in assign:
                        setm(w, [(ui, st, None)])
                continue
            u = _new_unit(units, doc, stream, ln, t["doc_type"], [t], basis=["TITLE"])
            ui = len(units) - 1
            u["identifiers"], u["dates"], u["references"], u["page_numbers"] = ids[:1], dates[:1], refs, pnos
            u["competing_identifiers"] = [dict(signal_id=s["signal_id"], value=s["value"]) for s in ids[1:]
                                          if s["value"] != ident]
            if t["copy_marker"]:
                u["copy_markers"].append(t["copy_marker"])
            status = ESTABLISHED if ident is not None else CANDIDATE
            if same_family and (ident is None or ident == cur_id):
                # the same type again with no new identity: continuation, a repeated copy and an independent document
                # all stay possible -- nothing is merged, the readings are kept
                status = UNRESOLVED
                edge = dict(edge_id=sha(cur["unit_id"], u["unit_id"])[:16], from_unit=cur["unit_id"],
                            to_unit=u["unit_id"], status=CANDIDATE,
                            competing=["CONTINUATION_OF_PREVIOUS", "INDEPENDENT_DOCUMENT"] + (
                                ["REPEATED_REPRESENTATION"] if ident is not None else []),
                            evidence=(["SAME_IDENTIFIER"] if ident is not None else ["SAME_TYPE_NO_IDENTIFIER"]) +
                                     (["COPY_MARKER:" + t["copy_marker"]] if t["copy_marker"] else []) +
                                     (["CONTINUATION_MARKER"] if marked else []),
                            reason="the same document type repeats without a new identity; continuation is not proved")
                u["continuation"].append(edge)
                relationships.append(dict(edge, kind="CONTINUATION_OR_REPEAT_CANDIDATE"))
            u["start_status"] = status
            # head zone: this page's lines before the title that the previous unit holds after its last anchor (its
            # closing particulars or its last table row) -- after a closing they are the new unit's letterhead
            # (CANDIDATE); with no closing they stay UNRESOLVED between the two units
            before = [x for x in sl[:si] if x["page"] == ln["page"]]
            if cur is None:
                for w in before:
                    if (w["page"], w["line"]) not in assign:
                        setm(w, [(ui, status, None)])
            else:
                ci = units.index(cur)
                held = [w for w in before if any(o[0] == ci for o in owners(w))]
                # an anchor: a closing line, or a row of a table that ends before the new title (a table that runs into
                # the new document is not the previous one's)
                anchor = max((j for j, w in enumerate(held) if sig(w, "CLOSING") or any(
                    table_last[k] < ln["line"] for k in table_lines.get((w["page"], w["line"]), ()))), default=None)
                tail = held[anchor + 1:] if anchor is not None else held
                closed = anchor is not None and bool(sig(held[anchor], "CLOSING"))
                page_top = len(tail) == len(before)
                closed_earlier = any(sig(x, "CLOSING") for x in sl[:si] if x["page"] != ln["page"]
                                     and any(o[0] == ci for o in owners(x)))
                for w in tail:
                    if closed or (page_top and closed_earlier):
                        setm(w, [(ui, status if page_top and closed_earlier else CANDIDATE, None)])
                    else:
                        setm(w, [(ci, UNRESOLVED, None), (ui, UNRESOLVED, None)])
            # body: the start page carries the start status; a later page ESTABLISHED only with its own continuation
            # evidence (sequential page number of the same total, a continuation / brought-forward marker, a repeated
            # item heading), else CANDIDATE -- a page break never proves continuation or a new document
            pages_seen = list(dict.fromkeys(w["page"] for w in window))
            page_status = {}
            for pi, p in enumerate(pages_seen):
                if p == ln["page"]:
                    page_status[p] = status
                    continue
                pw = [w for w in window if w["page"] == p]
                ev = [s for w in pw for kind in ("PAGE_NUMBER", "CONTINUATION_MARKER", "BROUGHT_FORWARD", "ITEM_HEADING")
                      for s in sig(w, kind) if kind != "ITEM_HEADING" or s.get("repeated")]
                first_pn = u["page_numbers"][0]["value"] if u["page_numbers"] else None
                pn_ok = [s for s in ev if s["kind"] == "PAGE_NUMBER" and first_pn and s["value"][1] == first_pn[1]
                         and s["value"][0] > first_pn[0]]
                pn_bad = [s for s in ev if s["kind"] == "PAGE_NUMBER" and s not in pn_ok]
                # units 1.1 -- the ONE identity-conflict gate before any continuation is established: the page's own
                # primary identity (the unit type's identity label, never a REFERENCE line) printed with a value other
                # than the unit's is a conflict no structural similarity (heading, title, supplier, total, marker,
                # page number) overrides. The page is withheld (UNRESOLVED, out of the unit's parse); no new boundary
                # is invented for it.
                conflict = [s for w in pw for s in sig(w, "IDENTIFIER") if s["key"] in keys and ident is not None
                            and " ".join(str(s["value"]).split()) != " ".join(str(ident).split())]
                # a repeated item heading is weak evidence: after the unit's previous pages printed closing
                # particulars it proves nothing (the previous document may have ended)
                closed_before = any(sig(w, "CLOSING") for w in window if w["page"] in pages_seen[:pi])
                heading_only = bool(ev) and all(s["kind"] == "ITEM_HEADING" for s in ev)
                if conflict:
                    page_status[p] = UNRESOLVED
                    u.setdefault("identity_conflicts", []).append(dict(
                        page=p, unit_identifier=ident, page_identifiers=sorted({s["value"] for s in conflict}),
                        signals=[s["signal_id"] for s in conflict]))
                    u["continuation"].append(dict(edge_id=sha(u["unit_id"], p)[:16], at=dict(page=p), status=UNRESOLVED,
                                                  evidence=sorted({s["kind"] for s in ev}) + ["IDENTITY_CONFLICT"],
                                                  reason="the page prints its own %s %s, not the unit's %s: continuation "
                                                         "is withheld (no new boundary is decided)" % (
                                                      conflict[0]["key"], conflict[0]["value"], ident)))
                elif pn_bad:
                    page_status[p] = UNRESOLVED
                elif heading_only and closed_before:
                    page_status[p] = UNRESOLVED if status == UNRESOLVED else CANDIDATE
                    u["continuation"].append(dict(edge_id=sha(u["unit_id"], p)[:16], at=dict(page=p), status=CANDIDATE,
                                                  evidence=["ITEM_HEADING", "PREVIOUS_PAGE_CLOSED"],
                                                  reason="only a repeated item heading follows the unit's closing "
                                                         "particulars: continuation not proved"))
                elif ev and status == ESTABLISHED:
                    page_status[p] = ESTABLISHED
                    u["continuation"].append(dict(edge_id=sha(u["unit_id"], p)[:16], at=dict(page=p), status=ESTABLISHED,
                                                  evidence=sorted({s["kind"] for s in ev})))
                else:
                    page_status[p] = UNRESOLVED if status == UNRESOLVED else CANDIDATE
                    u["continuation"].append(dict(edge_id=sha(u["unit_id"], p)[:16], at=dict(page=p), status=CANDIDATE,
                                                  evidence=sorted({s["kind"] for s in ev}) or ["PAGE_FOLLOWS_WITHOUT_NEW_TITLE"],
                                                  reason="a page break with no new title: continuation not proved"))
            for w in window:
                setm(w, [(ui, page_status[w["page"]], None)])
            u["_page_status"] = page_status
            hidden = [p for p in unreadable if page_order.get(ln["page"], 0) < page_order.get(p, 0) and (
                last or page_order.get(p, 0) < page_order.get(sl[bounds[k + 1]]["page"], 0))]
            if hidden and streams.get(hidden[0]) == stream:
                u["_unreadable_after"] = True
                u["limitations"].append(dict(code="UNREADABLE_PAGE_IN_OR_AFTER_SPAN", pages=hidden,
                                             note="an unread page may hold a boundary; the unit's end is not established"))
            cur = u
        # lines of the stream before its first title on EARLIER pages: an unassigned section (a cover letter, a
        # schedule) -- never silently absorbed into the first unit
    # a document (or workbook) with NO title at all: the physical file is the one unit it supports -- its boundary is
    # the file's own; there is no evidence of an internal boundary (never a claim that none exists)
    whole = False
    if not any_title:
        whole = True
        u = _new_unit(units, doc, "document", None, classification or "UNKNOWN", [], basis=["PHYSICAL_FILE_BOUNDARY"])
        u["start_status"] = u["end_status"] = ESTABLISHED
        u["limitations"].append(dict(code="NO_INTERNAL_BOUNDARY_EVIDENCE",
                                     note="no printed document title was found; the file boundary is the only boundary "
                                          "the source supports (it is not proved that the file holds one document)"))
        for ln in lines:
            if ln["page"] not in unreadable:
                put(ln, 0, ESTABLISHED)
    # end of each titled unit, decided once every line has its final owner: the pages the unit actually holds (a next
    # unit's letterhead taken back is not a continuation page), the next unit's start in the same stream and any unread
    # page that may hide a boundary
    held: Dict[int, set] = {}
    for key, mem in assign.items():
        for ui, st, _ in mem:
            held.setdefault(ui, set()).add(key[0])
    order = [i for i, x in enumerate(units) if "_page_status" in x]
    for pos, ui in enumerate(order):
        u = units[ui]
        ps = {p: st for p, st in u.pop("_page_status").items() if p in held.get(ui, set())}
        u["continuation"] = [e for e in u["continuation"] if "to_unit" in e or (e.get("at") or {}).get("page") in ps]
        # a page's continuation PROVED by its repeated title supersedes the same page's unproved page-break edge
        proved = {e["at"]["page"] for e in u["continuation"] if e.get("repeated_title") and e["status"] == ESTABLISHED}
        u["continuation"] = [e for e in u["continuation"] if "to_unit" in e or e.get("repeated_title")
                             or e["at"].get("page") not in proved]
        end = (UNRESOLVED if u["start_status"] == UNRESOLVED else ESTABLISHED if u["start_status"] == ESTABLISHED and
               all(st == ESTABLISHED for st in ps.values()) else CANDIDATE)
        nxt = next((units[j] for j in order[pos + 1:] if units[j]["stream"] == u["stream"]), None)
        if nxt is not None and end != UNRESOLVED:
            shared = any(len({a[0] for a in mem}) > 1 and any(a[0] == ui for a in mem) for mem in assign.values())
            end = (UNRESOLVED if nxt["start_status"] == UNRESOLVED or shared else
                   CANDIDATE if nxt["start_status"] == CANDIDATE else end)
        if u.pop("_unreadable_after", False):
            end = UNRESOLVED
        u["end_status"] = end
    # spans: consecutive lines of one page with the same memberships
    spans: List[Dict[str, Any]] = []
    unassigned: List[Dict[str, Any]] = []
    for ln in sorted(lines, key=lambda x: (page_order.get(x["page"], 0), x["line"], x.get("part", 0))):
        key = (ln["page"], ln["line"])
        mem = sorted(assign.get(key, []), key=lambda a: (a[0], str(a[2])))
        sig_key = tuple((units[a[0]]["unit_id"], a[1], a[2]) for a in mem)
        last = spans[-1] if spans else None
        if last and last["page"] == ln["page"] and last["_key"] == sig_key and last["line_end"] >= ln["line"] - 1:
            last["line_end"] = ln["line"]
            continue
        spans.append(dict(_key=sig_key, page=ln["page"], sheet=ln.get("sheet", ""), line_start=ln["line"],
                          line_end=ln["line"], memberships=[dict(unit_id=u_, status=s_, columns=list(c_) if c_ else None)
                                                            for u_, s_, c_ in sig_key]))
    for s in spans:
        s.pop("_key")
        if gmaps.get(s["page"]):
            rows = [r for r, l in gmaps[s["page"]]["row_line"].items() if s["line_start"] <= l <= s["line_end"]]
            s["native_rows"] = [min(rows), max(rows)] if rows else None
        if not s["memberships"]:
            unassigned.append(dict(page=s["page"], sheet=s["sheet"], line_start=s["line_start"], line_end=s["line_end"],
                                   status=UNASSIGNED, candidates=[], reason="READ_SOURCE_OWNED_BY_NO_UNIT"))
        elif all(m["status"] == UNRESOLVED for m in s["memberships"]):
            unassigned.append(dict(page=s["page"], sheet=s["sheet"], line_start=s["line_start"], line_end=s["line_end"],
                                   status=UNRESOLVED, candidates=[m["unit_id"] for m in s["memberships"]],
                                   reason="COMPETING_UNIT_MEMBERSHIP"))
    for p in unreadable:
        unassigned.append(dict(page=p, sheet="", status="UNPROCESSED", candidates=[], reason="PAGE_NOT_READ (no cached "
                                                                                              "transcription)"))
    # relationships between units: a reference to another unit's identity is a REFERENCE (never a merge); the same
    # identity twice is a repeat / continuation CANDIDATE recorded above; equal values alone are no relationship
    idx = {}
    for u in units:
        for s in u["identifiers"]:
            idx.setdefault(s["value"].upper(), []).append(u["unit_id"])
    for u in units:
        for r in u["references"]:
            for target in idx.get(r["value"].upper(), []):
                if target != u["unit_id"]:
                    relationships.append(dict(edge_id=sha(u["unit_id"], target, "ref")[:16], kind="REFERENCES_DOCUMENT",
                                              from_unit=u["unit_id"], to_unit=target, status=CANDIDATE,
                                              evidence=[r["signal_id"]], reason="the unit prints the other unit's "
                                                                                "identifier as a reference; never merged"))
    seen_pairs = {(r.get("from_unit"), r.get("to_unit")) for r in relationships}
    for value, owners in idx.items():
        for a in owners:
            for b in owners:
                if a < b and (a, b) not in seen_pairs and (b, a) not in seen_pairs:
                    relationships.append(dict(edge_id=sha(a, b, "same-id")[:16], kind="SAME_IDENTIFIER_CANDIDATE",
                                              from_unit=a, to_unit=b, status=CANDIDATE, evidence=["IDENTIFIER:" + value],
                                              competing=["REPEATED_REPRESENTATION", "COPY", "INDEPENDENT_DOCUMENT"],
                                              reason="the same identifier in two units; no duplicate decision is made"))
    for u in units:
        u["boundary_status"] = (UNRESOLVED if UNRESOLVED in (u["start_status"], u["end_status"]) else
                                ESTABLISHED if u["start_status"] == u["end_status"] == ESTABLISHED else CANDIDATE)
        u["pages"] = sorted({s["page"] for s in spans for m in s["memberships"] if m["unit_id"] == u["unit_id"]},
                            key=lambda p: page_order.get(p, 0))
        u["sheets"] = sorted({s["sheet"] for s in spans if s["sheet"] for m in s["memberships"]
                              if m["unit_id"] == u["unit_id"]})
        u["evidential_note"] = EVIDENTIAL_NOTE.get(u["document_type"], "")
        u["parse_class"] = PARSE_CLASS.get(u["document_type"])
        u["identifiers"] = [dict(signal_id=s["signal_id"], key=s["key"], value=s["value"], fact_id=s.get("fact_id"))
                            for s in u["identifiers"]]
        u["dates"] = [dict(signal_id=s["signal_id"], value=s["value"], fact_id=s.get("fact_id")) for s in u["dates"]]
        if u.get("columns") is not None and not u["identifiers"] and u["start_status"] == ESTABLISHED:
            u["start_status"] = CANDIDATE
        u["references"] = [dict(signal_id=s["signal_id"], key=s["key"], value=s["value"], fact_id=s.get("fact_id"))
                           for s in u["references"]]
        u["page_numbers"] = [dict(signal_id=s["signal_id"], value=s["value"]) for s in u["page_numbers"]]
        u["interpretation_revision"] = sha(UNITS_VERSION, u["document_type"], u["boundary_status"], canonical_json(
            [s for s in spans if any(m["unit_id"] == u["unit_id"] for m in s["memberships"])]))[:16]
    if len(units) > 1 or unassigned:
        status = "MULTI_UNIT" if len(units) > 1 else "SINGLE_UNIT_WITH_UNASSIGNED_SOURCE"
    else:
        status = "SINGLE_UNIT" if units else "NO_UNIT"
    if any(u["boundary_status"] != ESTABLISHED for u in units) and len(units) > 1:
        status = "MULTI_UNIT_UNRESOLVED_BOUNDARIES"
    base.update(status=status, whole_document_unit=whole, units=units, spans=spans, unassigned=unassigned,
                relationships=relationships,
                counts=dict(units=len(units), established=sum(1 for u in units if u["boundary_status"] == ESTABLISHED),
                            candidate=sum(1 for u in units if u["boundary_status"] == CANDIDATE),
                            unresolved=sum(1 for u in units if u["boundary_status"] == UNRESOLVED),
                            unassigned_regions=len(unassigned), signals=len(signals), spans=len(spans)),
                note="logical units group source evidence only: no unit is a verified invoice, a financial result or "
                     "a duplicate decision")
    return base


def single_full_unit(lu: Dict[str, Any]) -> bool:
    """One unit owning every read line ESTABLISHED: the document-level parse IS the unit's parse."""
    units = lu.get("units") or []
    return (len(units) == 1 and not lu.get("unassigned") and units[0]["boundary_status"] == ESTABLISHED and
            all(m["status"] == ESTABLISHED for s in lu.get("spans") or [] for m in s["memberships"]))


# ── the unit-scoped source view (original locators kept) ──────────────────────────────────────────────────────────
def unit_locus(lu: Dict[str, Any], unit_id: str) -> Dict[Tuple[Any, int], Optional[Tuple[int, int]]]:
    """{(page, line): column lane or None} the unit's own source: ESTABLISHED / CANDIDATE lines, and UNRESOLVED lines
    no other unit competes for (an unresolved unit's own body); a line shared UNRESOLVED with another unit is none's."""
    out = {}
    unit = next((u for u in lu.get("units") or [] if u["unit_id"] == unit_id), {})
    withheld = {c["page"] for c in unit.get("identity_conflicts") or []}     # a page printing another identity
    for s in lu.get("spans") or []:
        if s["page"] in withheld:
            continue
        for m in s["memberships"]:
            if m["unit_id"] == unit_id and (m["status"] in (ESTABLISHED, CANDIDATE) or len(s["memberships"]) == 1):
                for line in range(s["line_start"], s["line_end"] + 1):
                    out[(s["page"], line)] = tuple(m["columns"]) if m["columns"] else None
    return out


def scoped_view(doc: Dict[str, Any], locus: Dict[Tuple[Any, int], Optional[Tuple[int, int]]],
                limitations: List[Dict[str, Any]]) -> Dict[str, Any]:
    """A copy of the loaded document holding ONLY the unit's source: every other page-text line blanked (line numbering
    unchanged, so every locator stays the original), worksheet / CSV cells outside the unit set to absent, a DOCX table
    row outside it dropped. A ruled-PDF grid or a layout text of a page the unit shares is dropped (its cells carry no
    line locator to scope by) and named. Nothing is added; the source itself is never modified."""
    gmaps = _grid_maps(doc)
    pages_owned: Dict[Any, set] = {}
    for (p, line) in locus:
        pages_owned.setdefault(p, set()).add(line)
    view = dict(doc)
    view["pages"], view["grids"] = [], []
    for p in doc.get("pages") or []:
        page = p.get("page")
        raw = str(p.get("text") or "").splitlines()
        owned = pages_owned.get(page, set())
        gm = gmaps.get(page)
        text = []
        for i, line in enumerate(raw, start=1):
            if i not in owned:
                text.append("")
                continue
            lane = locus.get((page, i))
            if lane and gm and i in gm["line_cells"]:
                text.append(" | ".join(txt if col is not None and lane[0] <= col <= lane[1] else ""
                                       for _, col, txt in gm["line_cells"][i]))
            else:
                text.append(line)
        q = dict(p, text="\n".join(text))
        whole = bool(owned) and all((i + 1) in owned and not locus.get((page, i + 1)) for i, x in enumerate(raw) if x.strip())
        if q.get("layout_text") and not whole:
            q["layout_text"] = ""
            limitations.append(dict(code="LAYOUT_TEXT_NOT_SCOPED", page=page, note="the page's layout text has no line "
                                    "correspondence; the unit is read from its own page-text lines only"))
        view["pages"].append(q)
    docx_lines = _docx_row_lines(doc)
    for g in doc.get("grids") or []:
        page = g.get("page")
        if g.get("kind") in ("xlsx", "csv"):
            gm = gmaps.get(page) or {}
            keep = set()
            for line, cells in (gm.get("line_cells") or {}).items():
                if (page, line) not in locus:
                    continue
                lane = locus[(page, line)]
                keep |= {ref for ref, col, _ in cells if not lane or (col is not None and lane[0] <= col <= lane[1])}
            ng = dict(g, rows=[[(ref, v if ref in keep else None) for ref, v in row] for row in g.get("rows") or []],
                      printed_cells={k: v for k, v in (g.get("printed_cells") or {}).items() if k in keep},
                      formulas={k: v for k, v in (g.get("formulas") or {}).items() if k in keep},
                      formula_cells={k: v for k, v in (g.get("formula_cells") or {}).items() if k in keep},
                      overflow_cells=[])
            view["grids"].append(ng)
        elif g.get("kind") == "docx":
            rows = []
            for row in g.get("rows") or []:
                m = re.match(r"(t\d+r\d+)c\d+$", row[0][0] if row else "")
                line = docx_lines.get(m.group(1)) if m else None
                if line is not None and (page, line) in locus:
                    rows.append(row)
            if rows:
                view["grids"].append(dict(g, rows=rows))
        else:
            if page in pages_owned and all(not x.strip() or (i + 1) in pages_owned[page] for i, x in enumerate(
                    str(next((p.get("text") for p in doc.get("pages") or [] if p.get("page") == page), "")).splitlines())):
                view["grids"].append(g)
            elif page in pages_owned:
                limitations.append(dict(code="RULED_TABLE_NOT_SCOPED", page=page, note="a ruled PDF table on a page "
                                        "shared with another unit carries no line locator; it is not read for this unit"))
    return view


# ── the ONE containment check ────────────────────────────────────────────────────────────────────────────────────
class Locator:
    """Where a fact's own locator puts it, in the unit structure's terms."""

    def __init__(self, doc_or_card: Dict[str, Any], lu: Dict[str, Any]):
        self.lu = lu
        self.spans: Dict[Any, List[Dict[str, Any]]] = {}
        for s in lu.get("spans") or []:
            self.spans.setdefault(s["page"], []).append(s)
        self.units = {u["unit_id"]: u for u in lu.get("units") or []}
        self.sheet_page = {}
        self.row_line: Dict[Any, Dict[int, int]] = {}
        self.line_cells: Dict[Any, Dict[int, List[Tuple[str, Optional[int], str]]]] = {}
        self.docx = {}
        self.text: Dict[Any, List[str]] = {}       # page -> its page-text lines (the source a value is checked in)
        self.native: Optional[Dict[str, Any]] = None  # {"full_extraction": {native_cells, native_sheets}}: the registry
        self.cells: Optional[Dict[Tuple[Any, str], str]] = None   # (page, PDF / text table cell id) -> printed text
        self.docx_cells: Optional[Dict[str, str]] = None          # DOCX physical cell id -> its own printed text (1.3)
        self.heads: Dict[Tuple[Any, Any], str] = {}                # (table id, column) -> its printed header path (1.5)
        self._owned: Dict[Any, Optional[str]] = {}

    def set_native(self, fe: Optional[Dict[str, Any]]) -> "Locator":
        """The canonical native registry (P2.1 / P2.2-A) a cell locator is resolved in: referenced, never copied; and
        the PDF / text tables' own cells (one pass, their printed text only): the source a table-cell locator names."""
        if fe is not None and "native_cells" in fe:
            self.native = {"full_extraction": fe}
        if fe is not None and "tables" in fe:
            self.cells, self.docx_cells = {}, {}
            # units 1.5: each table column's OWN printed header path (the source's role signal for a cell locator,
            # read from the stored table, never from the fact's own provenance payload)
            self.heads = {(t.get("table_id"), c.get("column")): " ".join(str(x) for x in c.get("path_labels") or [])
                          for t in fe.get("tables") or []
                          for c in ((t.get("quality") or {}).get("header_hierarchy") or {}).get("columns") or []}
            for t in fe.get("tables") or []:
                if t.get("kind") in ("xlsx", "csv"):
                    continue
                for row in t.get("rows") or []:
                    for c in row:
                        r = c.get("ref") or {}
                        if not r.get("cell"):
                            continue
                        text = str(c.get("raw_text") or c.get("text") or "")
                        if t.get("kind") == "docx":
                            # the loader names a merged DOCX cell ONCE (its physical id, every repeat ''): the id's own
                            # text is the first non-empty reading of that id; a column a merge covers has no id at all
                            if r["cell"] not in self.docx_cells or (text and not self.docx_cells[r["cell"]]):
                                self.docx_cells[r["cell"]] = text
                        else:
                            self.cells[(r.get("page"), r["cell"])] = text
        return self

    def page_owner(self, page) -> Optional[str]:
        """The unit owning EVERY span of the page ESTABLISHED and whole (one membership, no column lane), else None: a
        page-level locator (a ruled-table cell with no text line) is placed in a unit only through such a page."""
        if page not in self.spans:
            return None     # P2.4: no span, no owner -- never memoized, so a cached locator never grows after admission
        if page not in self._owned:
            ms = [s["memberships"] for s in self.spans.get(page, [])]
            ids = {m[0]["unit_id"] for m in ms if len(m) == 1 and m[0]["status"] == ESTABLISHED and not m[0].get("columns")}
            self._owned[page] = next(iter(ids)) if ms and len(ids) == 1 and all(
                len(m) == 1 and m[0]["status"] == ESTABLISHED and not m[0].get("columns") for m in ms) else None
        return self._owned[page]

    def set_pages(self, pages) -> "Locator":
        self.text = {p.get("page"): str(p.get("text") or "").splitlines() for p in pages or []}
        return self

    @classmethod
    def from_doc(cls, doc, lu):
        self = cls(doc, lu)
        self.set_pages(doc.get("pages"))
        for page, gm in _grid_maps(doc).items():
            self.sheet_page[gm["sheet"]] = page
            self.row_line[page] = gm["row_line"]
            self.line_cells[page] = gm["line_cells"]
        self.docx = _docx_row_lines(doc)
        return self

    def to_dict(self):
        return dict(sheet_page=self.sheet_page, docx=self.docx,
                    row_line={str(p): {str(r): l for r, l in m.items()} for p, m in self.row_line.items()},
                    line_cells={str(p): {str(l): c for l, c in m.items()} for p, m in self.line_cells.items()})

    @classmethod
    def from_card(cls, lu):
        self = cls({}, lu)
        idx = (lu.get("locator_index") or {})
        self.sheet_page = idx.get("sheet_page") or {}
        self.docx = idx.get("docx") or {}
        pages = {str(s["page"]): s["page"] for s in lu.get("spans") or []}
        for p, m in (idx.get("row_line") or {}).items():
            self.row_line[pages.get(p, p)] = {int(r): l for r, l in m.items()}
        for p, m in (idx.get("line_cells") or {}).items():
            self.line_cells[pages.get(p, p)] = {int(l): [tuple(c) for c in cs] for l, cs in m.items()}
        return self

    def locus(self, ref: Dict[str, Any], value: Any = None) -> Tuple[Optional[Any], Optional[int], Optional[set]]:
        """(page, line, native columns or None) of a fact locator; (None, None, None) when it carries no position."""
        page, line, cols = ref.get("page"), ref.get("line"), None
        cell = str(ref.get("cell") or "")
        p = tbl._a1(cell)
        if p and ref.get("sheet") is not None and (ref.get("sheet") in self.sheet_page or page in self.row_line):
            page = self.sheet_page.get(ref.get("sheet"), page)
            line = self.row_line.get(page, {}).get(p[1])
            return page, line, {p[0]}
        m = re.match(r"(t\d+r\d+)c\d+$", cell)
        if m and m.group(1) in self.docx:
            return page, self.docx[m.group(1)], None
        if line is not None and page in self.line_cells and line in self.line_cells[page]:
            # a page-text mirror of a worksheet row: the native cells whose printed text states the value (several,
            # or none: the column is not established -- never chosen)
            v = " ".join(str(value if value is not None else "").split())
            hit = {c for _, c, t in self.line_cells[page][line] if v and c is not None and
                   (" ".join(t.split()) == v or (len(v) > 2 and v in " ".join(t.split())))}
            cols = hit or None
        return page, line, cols

    def _grid_cell(self, ref: Dict[str, Any]) -> bool:
        """The locator names a worksheet / CSV native cell (the same test `locus` places it by)."""
        return bool(tbl._a1(str(ref.get("cell") or ""))) and ref.get("sheet") is not None and (
            ref.get("sheet") in self.sheet_page or ref.get("page") in self.row_line)

    def _native_record(self, sheet: str, cell: str) -> Optional[Dict[str, Any]]:
        """The stored registry record of one coordinate, or its merge-covered resolution (P2.2-A, bounded: one id
        computation + one interval lookup); None when the file stores no such cell."""
        return provenance.resolve_cell(self.native, sheet, cell) if self.native else None

    def missing(self, ref: Dict[str, Any]) -> Optional[str]:
        """Gate A, source existence (units 1.2): the reason a locator names source this document does not hold, None
        when it exists. A syntactically valid name or coordinate is no proof: a sheet must be one the document read
        (on the page the locator names), a native cell one the canonical registry stores or a merge covers, a page one
        the loader read, a line inside that page, a DOCX table row one the document has. Unverifiable -> a reason."""
        page, line, cell = ref.get("page"), ref.get("line"), str(ref.get("cell") or "")
        if self._grid_cell(ref):
            sheet = ref.get("sheet")
            if sheet not in self.sheet_page:
                if sheet:
                    return "SOURCE_SHEET_NOT_FOUND"
                sheet = next((s for s, pg in self.sheet_page.items() if pg == page), None)
                if sheet is None:
                    return "SOURCE_SHEET_NOT_FOUND"
            elif page is not None and page != self.sheet_page[sheet]:
                return "SOURCE_SHEET_PAGE_CONFLICT"
            if self.native is None:
                return "SOURCE_REGISTRY_UNAVAILABLE"
            if self._native_record(sheet, cell) is None:
                return "SOURCE_CELL_NOT_STORED"
            page = self.sheet_page[sheet]
        else:
            m = re.match(r"(t\d+r\d+)c\d+$", cell)
            if m and m.group(1) not in self.docx:
                return "SOURCE_DOCX_ROW_NOT_FOUND"
            if m:
                # units 1.3: a DOCX row is no proof of the cell -- the cell must be one of the document's own physical
                # cells (the canonical tables' cell registry); unverifiable -> a reason, never the row's text
                if self.docx_cells is None:
                    return "SOURCE_REGISTRY_UNAVAILABLE"
                if cell not in self.docx_cells:
                    return "SOURCE_DOCX_CELL_NOT_FOUND"
            if re.match(r"p\d+t\d+r\d+c\d+$", cell):
                if self.cells is None:
                    return "SOURCE_REGISTRY_UNAVAILABLE"
                if (page, cell) not in self.cells:
                    return "SOURCE_TABLE_CELL_NOT_FOUND"
        if page is None:
            return None
        if self.text and page not in self.text:
            return "SOURCE_PAGE_NOT_FOUND"
        if line is not None and page in self.text and not (isinstance(line, int) and 1 <= line <= len(self.text[page])):
            return "SOURCE_LINE_NOT_FOUND"
        return None

    def text_at(self, ref: Dict[str, Any], page, line) -> Optional[str]:
        """The printed source text at one constituent locator (`source_text`'s text)."""
        return self.source_text(ref, page, line)[0]

    def source_text(self, ref: Dict[str, Any], page, line) -> Tuple[Optional[str], str]:
        """(printed source text, its granularity) at one constituent locator: a worksheet cell's own printed text (a
        merge-covered coordinate reads its anchor's: MERGE_ANCHOR), a DOCX / PDF / text table cell's own text (units
        1.3: never its row's line), else the page-text line (LINE). A named native cell is never read as its row's
        whole line or the page; (None, UNAVAILABLE) when the named source text is not available."""
        cell = str(ref.get("cell") or "")
        if self._grid_cell(ref):
            hit = [t for c, _, t in self.line_cells.get(page, {}).get(line, []) if c == cell] if line is not None else []
            if hit and hit[0]:
                return hit[0], CELL_EXACT
            sheet = ref.get("sheet") if ref.get("sheet") in self.sheet_page else next(
                (s for s, pg in self.sheet_page.items() if pg == page), None)
            rec = self._native_record(sheet, cell) if sheet is not None else None
            if rec is None:
                return None, UNAVAILABLE
            merge = rec.get("merge") or {}
            if merge.get("role") == "COVERED":     # the anchor's printed text (P2.2-A resolver), never a copy
                rec = self.native["full_extraction"].get("native_cells", {}).get(merge.get("anchor_cell_id")) or {}
                return str(rec.get("display_text") or ""), MERGE_ANCHOR
            return str(rec.get("display_text") or ""), CELL_EXACT
        if re.match(r"t\d+r\d+c\d+$", cell):
            # units 1.3: a DOCX cell is its own physical cell's text, or unavailable -- never the row line
            if self.docx_cells is not None and cell in self.docx_cells:
                return self.docx_cells[cell], CELL_EXACT
            return None, UNAVAILABLE
        if self.cells is not None and (page, cell) in self.cells:
            return self.cells[(page, cell)], CELL_EXACT   # a table cell: its own printed text (with or without a line)
        if cell and re.match(r"p\d+t\d+r\d+c\d+$", cell):
            return None, UNAVAILABLE             # a named table cell the registry does not hold: never the line
        lines = self.text.get(page)
        if lines is not None and line is not None and 1 <= line <= len(lines):
            return lines[line - 1], LINE
        return None, UNAVAILABLE

    def spans_at(self, page, line) -> List[Dict[str, Any]]:
        if page is None:
            return []
        if line is None:
            return list(self.spans.get(page, []))
        return [s for s in self.spans.get(page, []) if s["line_start"] <= line <= s["line_end"]]


def _same_source(ref: Dict[str, Any], doc_sha: str, doc_name: str) -> bool:
    """A locator naming a document / content hash must name THIS physical instance and version."""
    d, h = ref.get("document"), ref.get("source_hash")
    return (not d or str(d) == doc_name) and (not h or str(h) == doc_sha)


def _unit_statuses(loc: Locator, ref: Dict[str, Any], value: Any) -> Tuple[Dict[str, str], Any, Optional[int]]:
    """{unit_id: status} ONE source locator supports (the accepted single-locator rule), with its page / line."""
    page, line, cols = loc.locus(ref, value)
    found: Dict[str, str] = {}
    for s in loc.spans_at(page, line):
        for m in s["memberships"]:
            st = m["status"]
            lane = m.get("columns")
            if lane:
                if cols is None:
                    st = UNRESOLVED                  # a worksheet lane with no established column: not provable
                elif not all(lane[0] <= c <= lane[1] for c in cols):
                    if any(lane[0] <= c <= lane[1] for c in cols):
                        st = UNRESOLVED
                    else:
                        continue                     # outside this lane: not this unit's
            if line is None and loc.page_owner(page) != m["unit_id"]:
                # page-level position only: ESTABLISHED solely on a page this one unit owns whole (units 1.2)
                st = st if st != ESTABLISHED else CANDIDATE
            u = loc.units.get(m["unit_id"])
            if u is None:
                continue
            if st == ESTABLISHED and u["start_status"] != ESTABLISHED:
                # the unit's identity boundary is not established: nothing is established as its own
                st = CANDIDATE if u["start_status"] == CANDIDATE else UNRESOLVED
            prev = found.get(m["unit_id"])
            if prev is None or _RANK[st] > _RANK[prev]:
                found[m["unit_id"]] = st
    return found, page, line


_NONWORD = re.compile(r"[\W_]+")


def _nw(x: Any) -> str:
    """Emptiness test only (a reading of nothing but punctuation is an empty reading); never a comparison key."""
    return _NONWORD.sub("", str(x if x is not None else "")).casefold()


# units 1.4: a token's outer punctuation is presentation ('No:', '(Rotor)', 'Rotor,'); inner characters -- hyphens,
# slashes, dots, leading zeros -- are content and are never removed
_OUTER = ".,;:!?\"'“”‘’()[]{}|"
_TAG = re.compile(r"</?[A-Za-z][^<>]*>")
_LABEL_COLON = re.compile(r"(?<!\d):|:(?!\d)")


def _plain(x: Any) -> str:
    """Presentation only, never content: OCR table markup ('<td>', '<br/>') is a cell / line boundary, an HTML entity is
    its character, and a label's colon glued to its value ('Date:27/02/2026') separates them; a clock time '02:15' is
    kept. Applied to the reading and to every named source text alike before they are compared."""
    import html
    return _LABEL_COLON.sub(": ", html.unescape(_TAG.sub(" ", str(x if x is not None else ""))))


def _tokens(x: Any) -> List[str]:
    return [t for t in (w.strip(_OUTER).casefold() for w in str(x if x is not None else "").split()) if t]


def _text_covered(value: Any, texts: List[str], compact_ok: bool = True) -> bool:
    """Every word of the value is a WHOLE printed token of the constituents, in order (cells between them -- a row's
    other columns -- may intervene). A part of a token ('39' of '339', 'ABC-1' of 'ABC-11'), a token with its inner
    punctuation removed ('INV001' for 'INV-001') or a word no constituent prints is never coverage. `compact_ok`: text
    whose only difference from ONE constituent's whole text is word spacing ('10kW' / '10 kW') is the same printing."""
    want = _tokens(value)
    if not want:
        return True
    src = [t for x in texts for t in _tokens(x)]
    i = 0
    for t in src:
        if i < len(want) and t == want[i]:
            i += 1
    if i == len(want):
        return True
    return compact_ok and any("".join(want) == "".join(_tokens(x)) for x in texts)


def _brief(ref: Dict[str, Any]) -> Dict[str, Any]:
    return {k: ref.get(k) for k in ("page", "sheet", "line", "cell") if ref.get(k) not in (None, "")}


def constituents(fact: Dict[str, Any], parts: Optional[List[Dict[str, Any]]] = None) -> List[Dict[str, Any]]:
    """Every source locator that built the fact's VALUE, primary first: its own ref, the constituent refs a record
    states for it (`parts`: a wrapped description's continuation rows), explicit `refs` the fact carries, and the native
    cells its P2.1 correspondence names (all candidates when AMBIGUOUS). Exact duplicates collapse; nothing is
    invented -- a value built from source the record does not name is caught by the value check in `contain`."""
    ref = fact.get("ref") or {}
    key = lambda r: canonical_json(dict(_brief(r), d=r.get("document") or "", h=r.get("source_hash") or ""))
    out, seen = [ref], {key(ref)}
    extra = list(parts or []) + list(fact.get("refs") or [])
    prov = fact.get("source_provenance") or {}
    corr = prov.get("correspondence") or {}
    cells = list(corr.get("cells") or []) + (list(corr.get("candidates") or []) if corr.get("status") == "AMBIGUOUS"
                                             else [])
    sheet = ref.get("sheet") or ""
    for n in prov.get("native") or []:
        sh, _, c = str(n.get("address") or "").rpartition("!")
        if tbl._a1(c):
            extra.append(dict(page=ref.get("page"), sheet=sh or sheet, cell=c))
    for c in cells:
        if tbl._a1(str(c)):
            extra.append(dict(page=ref.get("page"), sheet=sheet, cell=str(c)))
    for r in extra:
        if not isinstance(r, dict):
            continue
        k = key(r)
        if k not in seen and _brief(r):
            seen.add(k)
            out.append(r)
    return out


# ── units 1.3: the ONE common source-validation gateway ─────────────────────────────────────────────────────────
# Every definitive logical source attribution -- a fact's unit membership (`contain`) and a composite record's
# ownership (`record_validation`) -- is decided ONLY from these results; no caller re-derives a status of its own.
# Seven properties, never inferred from one another: A identity (this physical document + version), B existence (the
# named source record is held), C native correspondence (the text of exactly the named source record, with its
# granularity), D value support (the complete extracted value is accounted for by that text), E constituent
# completeness, F unit membership, G the final disposition. Matching text never establishes identity; identity never
# establishes value support; one valid constituent never establishes a whole record.

# ── units 1.4: typed value support ──────────────────────────────────────────────────────────────────────────────
# ONE printed numeric token: a currency marker, an accounting '(...)' or a sign, digits with a VALID grouping (Western
# 1,234,567 or Indian 12,34,567), a decimal part, a percent sign. It never starts inside a word / identifier / longer
# number ('WA-313', '1339', '1.339') and never ends before more of one ('339' of '3390', '33' of '33.9', a date's
# '1-2-2026', a fraction '1/2', a trailing minus '339-' whose sign is not decided). '/-' after an amount is presentation.
_NUM_TOKEN = re.compile(
    r"(?<![\w.,/\-−])(?P<cur>rs\.?|inr|₹|\$|€|£)?\s*(?P<open>\()?(?P<sign>[-+−])?(?P<num>\d[\d,]*(?:\.\d+)?)"
    r"(?P<close>\))?(?P<pct>\s?%)?(?![\w]|[.,]\d|[-−](?!\s*/)|/\d)", re.I)
_GROUPED = re.compile(r"^(?:\d{1,3}(?:,\d{3})+|\d{1,2}(?:,\d{2})*,\d{3})(?:\.\d+)?$")
_CURRENCY = {"rs": "INR", "rs.": "INR", "inr": "INR", "₹": "INR", "$": "USD", "€": "EUR", "£": "GBP"}
_IDENT_WORDS = {"no", "number", "num", "gstin", "gst", "pan", "serial", "sl", "model", "id", "ref", "reference",
                "account", "acct", "ifsc", "hsn", "sac", "code", "po", "challan", "cin", "tin", "vat", "iec", "irn"}
NUMERIC, IDENTIFIER, DATE, TEXT = "NUMERIC", "IDENTIFIER", "DATE", "TEXT"


def _numbers(text: Any) -> List[Dict[str, Any]]:
    """Every printed numeric token of `text`, with its exact sign / magnitude / percent / currency; a token whose
    grouping is not a valid one ('1,23', '12,3456') or whose parentheses do not pair is `ambiguous` (never a value)."""
    from decimal import Decimal, InvalidOperation
    out = []
    for m in _NUM_TOKEN.finditer(str(text if text is not None else "")):
        num = m.group("num").rstrip(",")
        ambiguous = ("," in num and not _GROUPED.match(num)) or bool(m.group("open")) != bool(m.group("close"))
        neg = (m.group("sign") or "") in ("-", "−") or (bool(m.group("open")) and bool(m.group("close")))
        try:
            d = Decimal(num.replace(",", ""))
        except InvalidOperation:
            ambiguous, d = True, None
        whole = num.split(".")[0].replace(",", "")
        out.append(dict(span=m.span(), text=m.group(0).strip(), num=num, d=(-d if neg and d is not None else d),
                        pct=bool(m.group("pct")), cur=_CURRENCY.get((m.group("cur") or "").lower()), cur_text=m.group("cur"),
                        lead0=len(whole) > 1 and whole.startswith("0"), ambiguous=ambiguous,
                        form=("-" if neg else "") + num.replace(",", "") + ("%" if m.group("pct") else "")))
    return out


def _number(x: Any) -> Optional[Dict[str, Any]]:
    """The ONE numeric token a whole reading is ('339', 'Rs. 1,23,456.50', '(339)', '18%', '500/-'), else None."""
    s = str(x if x is not None else "").strip()
    toks = _numbers(s)
    if len(toks) != 1 or toks[0]["ambiguous"]:
        return None
    a, b = toks[0]["span"]
    rest = (s[:a] + s[b:]).strip()
    return toks[0] if rest in ("", "/-") else None


def value_kind(fact: Dict[str, Any]) -> str:
    """The semantic type the value is compared as, from the fact's own key first (an identifier / a date is never
    compared as a number: '00123' is not '123'), then the value's own shape (one whole numeric token)."""
    words = set(re.split(r"[._\s]+", str(fact.get("key") or "").lower()))
    if words & {"date", "dated"}:
        return DATE
    if words & _IDENT_WORDS:
        return IDENTIFIER
    return NUMERIC if _number(fact.get("value")) is not None else TEXT


def _pct_unit(fact: Dict[str, Any]) -> bool:
    """The fact itself records its reading as a PERCENTAGE (unit '%'): '18' with unit '%' is the printed '18%' -- an
    explicit, recorded unit, never a guess. A fact without that unit never matches a printed percentage."""
    return str(fact.get("unit") or "").strip() == "%"


def _numeric_support(raw: Any, value: Any, texts: List[str], pct_unit: bool = False) -> Tuple[List[str], str]:
    """(issue codes, basis) of a numeric value against its printed reading. The reading (the raw text, else the value
    itself) is ONE numeric token printed by the named constituents -- the identical token, or (with a raw reading) a
    token of exactly equal value -- and the value equals it EXACTLY: sign, decimal magnitude, percentage and currency
    kept, leading zeros never dropped. Never a nearby / similar / partial number."""
    has_raw = bool(_nw(raw))
    v = _number(value)
    if has_raw:
        found = _numbers(raw)                     # the reading names ONE printed number, or which one is not decided
        if len(found) != 1 or found[0]["ambiguous"]:
            return ["RAW_READING_NOT_PRINTED_BY_NAMED_SOURCES", "NUMERIC_TOKEN_CORRESPONDENCE_UNRESOLVED"
                    if len(found) > 1 else "NUMERIC_FORMAT_UNSUPPORTED"], "UNACCOUNTED"
        t = found[0]
    elif v is None:
        return ["VALUE_NOT_ACCOUNTED_BY_NAMED_SOURCES", "NUMERIC_FORMAT_UNSUPPORTED"], "UNACCOUNTED"
    else:
        t = v
    if pct_unit:                                  # the fact's own recorded unit is '%' (`_pct_unit`)
        as_pct = lambda n: n if n is None or n["pct"] else dict(n, pct=True, form=n["form"] + "%")
        t, v = as_pct(t), as_pct(v)
    codes: List[str] = []
    if has_raw:
        a, b = t["span"]
        tail = str(raw)[b:].lstrip()
        tail = tail[2:] if tail.startswith("/-") else tail          # 'Rs. 500/-': presentation, not a word
        if not _text_covered((str(raw)[:a] + " " + tail).strip(), texts, compact_ok=False):
            codes.append("RAW_READING_NOT_PRINTED_BY_NAMED_SOURCES")
    src = [s for x in texts for s in _numbers(x) if not s["ambiguous"]]
    exact = [s for s in src if s["form"] == t["form"] and s["lead0"] == t["lead0"]]
    equal = [s for s in src if s["d"] == t["d"] and s["pct"] == t["pct"] and not (s["lead0"] or t["lead0"])]
    hits = exact or (equal if has_raw else [])
    if not hits:
        codes.append("RAW_READING_NOT_PRINTED_BY_NAMED_SOURCES" if has_raw else "VALUE_NOT_ACCOUNTED_BY_NAMED_SOURCES")
    elif t["cur"] and not any(s["cur"] == t["cur"] for s in hits):
        # the reading's currency marker: printed with that number, or (a marker in its own cell) as a whole token --
        # another currency printed with the number is a conflict, never the same reading
        if any(s["cur"] for s in hits) or not _text_covered(t["cur_text"], texts, compact_ok=False):
            codes += ["RAW_READING_NOT_PRINTED_BY_NAMED_SOURCES"] + (
                ["CURRENCY_CONFLICT"] if any(s["cur"] for s in hits) else [])
    basis = "PRINTED"
    if v is None:
        codes += ["VALUE_NOT_ACCOUNTED_BY_NAMED_SOURCES", "NUMERIC_FORMAT_UNSUPPORTED"]
    else:
        detail = None
        if v["pct"] != t["pct"]:
            detail = "PERCENT_SEMANTICS_DIFFER"
        elif v["d"] != t["d"]:
            detail = "NUMERIC_VALUE_DIFFERS_FROM_READING"
        elif (v["lead0"] or t["lead0"]) and v["form"] != t["form"]:
            detail = "LEADING_ZERO_REPRESENTATION_UNSUPPORTED"
        elif v["cur"] and t["cur"] and v["cur"] != t["cur"]:
            detail = "CURRENCY_CONFLICT"
        elif v["cur"] and not t["cur"]:
            detail = "CURRENCY_NOT_PRINTED"
        if detail:
            codes += ["VALUE_NOT_ACCOUNTED_BY_NAMED_SOURCES", detail]
        elif v["form"] != t["form"] or not exact:
            basis = "NUMERIC_REPRESENTATION"      # the exact same number, another printed representation
    return list(dict.fromkeys(codes)), ("UNACCOUNTED" if codes else basis)


def reading_printed(fact: Dict[str, Any], texts: List[Optional[str]]) -> bool:
    """The fact's printed reading (raw text, else value) is printed by `texts` as whole tokens (a numeric reading as
    one exact numeric token) -- the native-correspondence test of a named cell (provenance 1.5)."""
    raw = fact.get("raw_text") if fact.get("raw_text") not in (None, "") else fact.get("value")
    if any(t is None for t in texts):
        return False
    if not _nw(raw):
        return True
    raw, texts = _plain(raw), [_plain(t) for t in texts]
    if value_kind(dict(fact, value=raw)) == NUMERIC:
        return not _numeric_support(raw, raw, texts, _pct_unit(fact))[0]
    return _text_covered(raw, texts, compact_ok=value_kind(fact) == TEXT)


def validate_source(loc: Locator, ref: Dict[str, Any], doc_sha: str, doc_name: str,
                    reading: Any = None) -> Dict[str, Any]:
    """Gates A, B, C and F for ONE source locator. `failure` names the first failing gate's reason (None = the
    locator names this document's own, existing source record, whose own printed text is `text`); `units` is the
    accepted single-locator placement ({unit_id: status}) of a locator that passed A and B."""
    res = dict(locator=_brief(ref), identity=ESTABLISHED, existence=None, correspondence=UNAVAILABLE, text=None,
               units={}, page=None, line=None, failure=None)
    if not _same_source(ref, doc_sha, doc_name):
        res.update(identity=UNRESOLVED, failure="CONSTITUENT_OTHER_DOCUMENT_OR_VERSION")
        return res
    gone = loc.missing(ref)
    if gone:
        res.update(existence=gone, failure="CONSTITUENT_SOURCE_NOT_FOUND")
        return res
    found, page, line = _unit_statuses(loc, ref, reading)
    text, gran = loc.source_text(ref, page, line)
    res.update(units=found, page=page, line=line, text=text, correspondence=gran)
    if text is None:
        res["failure"] = "CONSTITUENT_SOURCE_TEXT_UNAVAILABLE"
    return res


def value_support(fact: Dict[str, Any], texts: List[Optional[str]]) -> Tuple[str, List[str], str]:
    """Gate D: (ESTABLISHED | UNRESOLVED, every failing issue code, basis). The raw reading must be printed by the named
    constituents AND the complete extracted value must be accounted for by them -- a supported raw reading never
    excuses value content no named source prints. Units 1.4: compared by its type (`value_kind`). NUMERIC: one exact
    printed numeric token, the value exactly equal to it (`_numeric_support`; 339 / 339.00 / 'Rs. 339' are one number,
    -339 / 33.9 / 39 / 3390 / 5% vs 5 are not). IDENTIFIER / DATE: every value word a whole printed token, inner
    punctuation and leading zeros kept. TEXT: whole printed tokens in order (case and outer punctuation are
    presentation), or the same characters as ONE constituent with other word spacing. Anything else -- a changed number,
    an added word, part of a printed word, a missing value turned into zero -- is unaccounted."""
    if any(t is None for t in texts):
        return UNRESOLVED, ["CONSTITUENT_SOURCE_TEXT_UNAVAILABLE"], "named source text unavailable"
    texts = [_plain(t) for t in texts]
    raw, value = fact.get("raw_text"), fact.get("value")
    if not _nw(raw) and not _nw(value):
        return ESTABLISHED, [], "EMPTY_READING"
    kind = value_kind(fact)
    raw, value = (_plain(raw) if raw is not None else None), _plain(value)
    if kind == NUMERIC:
        codes, basis = _numeric_support(raw, value, texts, _pct_unit(fact))
        return (UNRESOLVED if codes else ESTABLISHED), codes, basis
    codes = []
    if _nw(raw) and not _text_covered(raw, texts, compact_ok=kind == TEXT):
        codes.append("RAW_READING_NOT_PRINTED_BY_NAMED_SOURCES")
    if _nw(value) and not _text_covered(value, texts, compact_ok=kind == TEXT):
        codes.append("VALUE_NOT_ACCOUNTED_BY_NAMED_SOURCES")
    return (UNRESOLVED if codes else ESTABLISHED), codes, ("UNACCOUNTED" if codes else "PRINTED")


def contain(loc: Locator, fact: Dict[str, Any], doc_sha: str, doc_name: str,
            parts: Optional[List[Dict[str, Any]]] = None) -> List[Dict[str, Any]]:
    """Every unit membership the fact's COMPLETE source supports, each with its status (units 1.1, gates 1.2, the
    common gateway 1.3).

    The fact must be this document's (name + content hash). Every constituent (`constituents`: the primary locator, a
    record's continuation rows, native correspondence cells) passes `validate_source` (identity, existence, its own
    printed text); the value passes `value_support` over exactly those texts; each constituent is placed by the
    accepted single-locator rule. ESTABLISHED only when EVERY constituent passes every gate, is ESTABLISHED in the SAME
    one unit and the complete value is accounted for. A constituent in another unit -> every membership UNRESOLVED
    (competing); a constituent no unit owns, naming another document / version or source the document does not hold,
    or whose own text is unavailable, or a value the named constituents do not print -> UNRESOLVED. A primary locator
    naming absent / foreign source has no membership. The primary locator's own status is kept as `source_status`, and
    every failing constituent is named, so the original extracted value / raw text / refs stay visible."""
    if str(fact.get("source_hash") or "") != doc_sha or str(fact.get("document") or "") != doc_name:
        return []
    refs = constituents(fact, parts)
    first = validate_source(loc, refs[0], doc_sha, doc_name, fact.get("raw_text") or fact.get("value"))
    if first["identity"] != ESTABLISHED or first["existence"]:
        return []                          # units 1.2: a primary locator naming source the document does not hold
    primary, page, line = first["units"], first["page"], first["line"]
    if not primary:
        return []
    issues: List[Dict[str, Any]] = []
    found = dict(primary)
    elsewhere = False                      # a constituent printed at another source position (a composite record)
    texts = [first["text"]]
    for r in refs[1:]:
        v = validate_source(loc, r, doc_sha, doc_name, r.get("excerpt"))
        if v["identity"] != ESTABLISHED or v["existence"]:
            issues.append(dict(locator=_brief(r), issue=v["failure"], **({"reason": v["existence"]}
                                                                          if v["existence"] else {})))
            texts.append(None)
            continue
        texts.append(v["text"])
        elsewhere = elsewhere or (v["page"], v["line"]) != (page, line)
        if not v["units"]:
            issues.append(dict(locator=_brief(r), issue="CONSTITUENT_NOT_OWNED_BY_A_UNIT"))
            continue
        for u, st in v["units"].items():
            if u not in primary:
                issues.append(dict(locator=_brief(r), issue="CONSTITUENT_IN_ANOTHER_UNIT", unit_id=u, status=st))
            if found.get(u) is None or _RANK[st] > _RANK[found[u]]:
                found[u] = st
    composite = elsewhere
    vs, codes, _ = value_support(fact, texts)
    for code in codes:
        issues.append(dict(issue=code) if code == "CONSTITUENT_SOURCE_TEXT_UNAVAILABLE" else dict(
            issue=code, note="the extracted reading carries text its recorded source locators do not print"))
    role = semantic_role(fact, loc, first["text"] if first["correspondence"] == LINE else None)
    if role["status"] in (ROLE_CONTRADICTED, ROLE_NOT_ESTABLISHED):
        issues.append(dict(issue=role["issue"], claimed=role["claimed"], signals=role["signals"]))
    if len(found) > 1:
        out = [dict(unit_id=u, status=UNRESOLVED, competing=sorted(set(found) - {u})) for u in sorted(found)]
    else:
        (u, st), = found.items()
        if issues and st == ESTABLISHED:
            st = UNRESOLVED                # incomplete source / value accountability is never ownership
        out = [dict(unit_id=u, status=st)]
    if composite or issues:
        for m in out:
            m["source_status"] = primary.get(m["unit_id"], UNASSIGNED)
            m["constituents"] = len(refs)
            if issues:
                m["constituent_issues"] = issues
    return out


def _ckey(r: Dict[str, Any]) -> Tuple[Any, ...]:
    """A source record's identity for record accountability: its native cell, else its page line."""
    cell = str(r.get("cell") or "")
    return ("cell", str(r.get("sheet") or ""), cell) if cell else ("line", r.get("page"), r.get("line"))


def _same_value(a: Any, b: Any, kind: str) -> bool:
    """Two representations of ONE value: identical, the same after word-spacing / case (text, identifiers, dates: the
    canonical record's own matching rule, `_norm`), or -- numeric -- exactly the same number (sign, magnitude, percent;
    leading zeros and a different currency never)."""
    sa, sb = str(a if a is not None else ""), str(b if b is not None else "")
    if sa == sb or " ".join(sa.split()).casefold() == " ".join(sb.split()).casefold():
        return True
    if kind != NUMERIC:
        return False
    x, y = _number(sa), _number(sb)
    return bool(x and y and x["d"] == y["d"] and x["pct"] == y["pct"] and not (x["lead0"] or y["lead0"])
                and not (x["cur"] and y["cur"] and x["cur"] != y["cur"]) and not (x["cur"] and not y["cur"]))


# ── units 1.5: positive semantic-role and publication authority ─────────────────────────────────────────────────────
ROLE_SUPPORTED, ROLE_CONTRADICTED, ROLE_NOT_ESTABLISHED, ROLE_NOT_APPLICABLE = (
    "SUPPORTED", "CONTRADICTED", "NOT_ESTABLISHED", "NOT_APPLICABLE")
# the numeric line roles whose interpretation is checked (a quantity / rate / amount / tax figure is one printed number
# that several roles could claim); other line fields keep their own checks
_NUMERIC_ROLES = {"quantity", "rate", "amount", "line_total", "taxable", "discount", "freight", "tax_amount", "cgst",
                  "sgst", "igst", "cgst_rate", "sgst_rate", "igst_rate", "gst_rate"}
_SAME_ROLE = ({"amount", "line_total"},)              # a second amount column is the line total (`map_columns`)
_UNIT_WORD = re.compile(r"(?i)^(?:nos?|pcs|pieces|units?|kgs?|mtrs?|ltrs?|sets?|each|ea|rs|inr)\.?$")


def _role_of(label: Any) -> Optional[str]:
    """The line role ONE printed label names (the parser's own column vocabulary, `invoice.map_columns`); a unit word
    ('Nos', 'Pcs') is the previous number's unit, never a label."""
    text = " ".join(str(label or "").split()).strip(_OUTER + " ")
    if not text or _UNIT_WORD.match(text):
        return None
    return invoice.map_columns([text]).get(0)


def _inline_label(text: Optional[str], raw: Any) -> Optional[str]:
    """The label printed immediately before the reading on its own source LINE ('Qty 2 Rate 339' -> 'Rate' for 339):
    the run of up to three non-numeric words after the previous number. Every occurrence of the reading must carry the
    same label, else none is decided."""
    want = _number(_plain(raw))
    if not text or want is None:
        return None
    text = _plain(text)
    labels = set()
    toks = _numbers(text)
    for i, t in enumerate(toks):
        if t["ambiguous"] or t["form"] != want["form"]:
            continue
        start = toks[i - 1]["span"][1] if i else 0
        words = text[start:t["span"][0]].split()[-3:]
        labels.add(" ".join(words) if words else "")
    return labels.pop() if len(labels) == 1 else None


def _same_role(a: str, b: str) -> bool:
    return a == b or any({a, b} <= s for s in _SAME_ROLE)


def semantic_role(fact: Dict[str, Any], loc: Optional["Locator"] = None, line_text: Optional[str] = None
                  ) -> Dict[str, Any]:
    """Units 1.5: does the SOURCE support the numeric line role the fact claims (`line.<role>`)? Signals: the stored
    table column's own printed header (`loc.heads`), the header path the fact's provenance records, a label printed
    beside the reading on its own source line (`line_text`) and the parser's recorded column (`basis` 'column: x').
    A signal naming ANOTHER role -> CONTRADICTED; no signal at all -> NOT_ESTABLISHED (the value may be printed, its
    role is not); every signal agreeing -> SUPPORTED. The fact's own key is the claim, never a signal."""
    key = str(fact.get("key") or "")
    claimed = key[5:] if key.startswith("line.") else None
    if claimed not in _NUMERIC_ROLES:
        return dict(status=ROLE_NOT_APPLICABLE, claimed=claimed, signals=[])
    ref = fact.get("ref") or {}
    signals: List[Dict[str, Any]] = []
    col = ref.get("column")
    if loc is not None and ref.get("table_id") and isinstance(col, int):
        head = loc.heads.get((ref.get("table_id"), col - 1))
        if head:
            signals.append(dict(signal="TABLE_COLUMN_HEADER", label=head, role=_role_of(head)))
    labels = ((fact.get("source_provenance") or {}).get("header_path") or {}).get("labels") or []
    if labels:
        head = " ".join(str(x) for x in labels)
        signals.append(dict(signal="PROVENANCE_HEADER_PATH", label=head, role=_role_of(head)))
    if line_text is not None:
        lab = _inline_label(line_text, fact.get("raw_text") or fact.get("value"))
        if lab:
            signals.append(dict(signal="PRINTED_LINE_LABEL", label=lab, role=_role_of(lab)))
    m = re.search(r"\bcolumn: ([a-z_]+)", str(fact.get("basis") or ""))
    if m:
        signals.append(dict(signal="PARSER_COLUMN_BASIS", label=m.group(1), role=m.group(1)))
    other = [s for s in signals if s["role"] and not _same_role(s["role"], claimed)]
    if other:
        return dict(status=ROLE_CONTRADICTED, claimed=claimed, signals=signals, source_role=other[0]["role"],
                    issue="SEMANTIC_ROLE_CONTRADICTS_SOURCE")
    if not any(s["role"] for s in signals):
        return dict(status=ROLE_NOT_ESTABLISHED, claimed=claimed, signals=signals,
                    issue="SEMANTIC_ROLE_NOT_ESTABLISHED_BY_SOURCE")
    return dict(status=ROLE_SUPPORTED, claimed=claimed, signals=signals)


def normalized_status(fact: Dict[str, Any]) -> str:
    """A fact's `normalized` attribute: ABSENT, EQUIVALENT (strictly the same value as the source-validated canonical
    value, `_same_value` over its kind) or UNSUPPORTED (another value: never an authority of its own)."""
    n = fact.get("normalized")
    if n in (None, ""):
        return "ABSENT"
    return "EQUIVALENT" if _same_value(n, fact.get("value"), value_kind(fact)) else "UNSUPPORTED"


# issue codes that withhold exact source authority (identity, existence, source text, value, role)
SUPPORT_ISSUES = ("VALUE_NOT_ACCOUNTED_BY_NAMED_SOURCES", "RAW_READING_NOT_PRINTED_BY_NAMED_SOURCES",
                  "CONSTITUENT_SOURCE_TEXT_UNAVAILABLE", "CONSTITUENT_SOURCE_NOT_FOUND",
                  "CONSTITUENT_OTHER_DOCUMENT_OR_VERSION", "SEMANTIC_ROLE_CONTRADICTS_SOURCE",
                  "SEMANTIC_ROLE_NOT_ESTABLISHED_BY_SOURCE")


def source_support(card: Dict[str, Any], fact: Dict[str, Any],
                   mem: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    """Units 1.5 publication gate: POSITIVE source support of one fact as read (ESTABLISHED | UNRESOLVED, every reason).
    It needs an accountable source location, this document / version, every constituent's own printed text, the
    complete value (`value_support`) and a supported numeric role (`semantic_role`). A membership already derived
    (`mem`, from `contain`) is that validation; with none (a fact outside every unit) the same gates run directly.
    Missing information is never support."""
    ref = fact.get("ref") or {}
    if not _brief(ref):
        return dict(status=UNRESOLVED, issues=["SOURCE_LOCATION_UNAVAILABLE"])
    if mem:
        bad = sorted({i.get("issue") for m in mem for i in m.get("constituent_issues") or []} & set(SUPPORT_ISSUES))
        return dict(status=UNRESOLVED if bad else ESTABLISHED, issues=bad)
    lu = (card.get("full_extraction") or {}).get("logical_units") or card.get("logical_units") or {}
    ident = card.get("identification") or {}
    if not lu.get("units"):
        return dict(status=UNRESOLVED, issues=["SOURCE_VALIDATION_UNAVAILABLE"])
    if str(fact.get("source_hash") or "") != str(ident.get("sha256")) or str(fact.get("document") or "") != str(
            ident.get("name")):
        return dict(status=UNRESOLVED, issues=["CONSTITUENT_OTHER_DOCUMENT_OR_VERSION"])
    loc, parts = _locator_of(lu, card)
    issues, texts, line_text = [], [], None
    for i, r in enumerate(constituents(fact, parts.get(fact.get("fact_id")))):
        v = validate_source(loc, r, ident.get("sha256"), ident.get("name"),
                            (fact.get("raw_text") or fact.get("value")) if i == 0 else r.get("excerpt"))
        if v["failure"]:
            issues.append(v["failure"])
        texts.append(v["text"])
        if i == 0 and v["correspondence"] == LINE:
            line_text = v["text"]
    issues += value_support(fact, texts)[1]
    role = semantic_role(fact, loc, line_text)
    if role["status"] in (ROLE_CONTRADICTED, ROLE_NOT_ESTABLISHED):
        issues.append(role["issue"])
    issues = list(dict.fromkeys(issues))
    return dict(status=UNRESOLVED if issues else ESTABLISHED, issues=issues)


def field_agreement(name: Optional[str], fld: Dict[str, Any], fact: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Units 1.4: a stored record FIELD (a line's description / quantity / rate / amount, a unit's particular, party
    or summary reading) against the canonical fact its fact id names. The fact id is an identity claim, never a licence:
    the field's own value must be the fact's source-validated canonical value (`_same_value` over the fact's kind; units
    1.5: never the fact's `normalized` attribute as an alternative), a line field must name the fact's own semantic
    role (`line.<field>` / the key itself, or a generic table-column reading the line placed) and no role signal the
    fact carries may name another role (`semantic_role`),
    and every raw reading / unit / currency / locator / document / version the field states must be the fact's.
    [] = the field agrees; otherwise every disagreement, named."""
    out: List[Dict[str, Any]] = []
    kind = value_kind(fact)
    if "value" in fld and not _same_value(fld.get("value"), fact.get("value"), kind):
        # units 1.5: the canonical VALUE is the one the gateway source-validates; a `normalized` attribute is never an
        # independent alternative (a field equal only to an unvalidated normalized form is named as such)
        bad = dict(issue="FIELD_VALUE_DISAGREES_WITH_CANONICAL_FACT", stored=fld.get("value"),
                   canonical=fact.get("value"))
        if fact.get("normalized") not in (None, "") and _same_value(fld.get("value"), fact["normalized"], kind):
            bad.update(representation="NORMALIZED", normalized=fact["normalized"],
                       normalized_status=normalized_status(fact))
        out.append(bad)
    key = str(fact.get("key") or "")
    if name and not (key in (name, "line." + name) or key.endswith("." + name) or key.startswith("table.")):
        out.append(dict(issue="FIELD_SEMANTIC_IDENTITY_MISMATCH", field=name, canonical_key=key))
    elif name:
        # units 1.5: the field's role (never the fact's own key alone) against the source's role signals the fact
        # carries; the source table / line signals are checked again in the field's membership (`contain`)
        role = semantic_role(dict(fact, key="line." + name))
        if role["status"] == ROLE_CONTRADICTED:
            out.append(dict(issue="FIELD_SEMANTIC_IDENTITY_MISMATCH", field=name, canonical_key=key,
                            header_role=role["source_role"], signals=role["signals"]))
    if fld.get("key") not in (None, "") and name is None and str(fld["key"]) != key and not key.startswith(
            ("table.", "label.")) and not str(fld["key"]).startswith("label."):
        out.append(dict(issue="FIELD_SEMANTIC_IDENTITY_MISMATCH", stored_key=fld["key"], canonical_key=key))
    for k in ("raw_text", "unit", "currency"):
        if fld.get(k) not in (None, "") and not _same_value(fld[k], fact.get(k), kind if k == "raw_text" else TEXT):
            out.append(dict(issue="FIELD_%s_DISAGREES_WITH_CANONICAL_FACT" % k.upper(), stored=fld[k],
                            canonical=fact.get(k)))
    for k in ("document", "source_hash"):
        if fld.get(k) not in (None, "") and str(fld[k]) != str(fact.get(k) or ""):
            out.append(dict(issue="FIELD_SOURCE_IDENTITY_DISAGREES_WITH_CANONICAL_FACT", attribute=k))
    loc = fld.get("ref") if isinstance(fld.get("ref"), dict) else fld.get("locator") if isinstance(
        fld.get("locator"), dict) else None
    if loc is not None and _brief(loc) and _ckey(loc) != _ckey(fact.get("ref") or {}):
        out.append(dict(issue="FIELD_LOCATOR_DISAGREES_WITH_CANONICAL_FACT", stored=_brief(loc),
                        canonical=_brief(fact.get("ref") or {})))
    return out


def record_validation(loc: Locator, refs: List[Dict[str, Any]], unit_id: str, doc_sha: str, doc_name: str,
                      fields: Optional[Dict[str, Dict[str, Any]]] = None,
                      field_units: Optional[Callable[[str], Optional[Dict[str, str]]]] = None,
                      facts: Optional[Dict[str, Dict[str, Any]]] = None) -> Dict[str, Any]:
    """Gate E + G for a composite RECORD (an item line) in ONE unit, through the same gateway as every fact (units
    1.3). Every constituent locator passes `validate_source` (identity, existence, its own printed text) and is
    ESTABLISHED in this unit only; when the record's FIELDS are given, every field's own fact exists, the field's
    stored value / role / reading agrees with that canonical fact (units 1.4, `field_agreement`), its own source
    record is one of the record's constituents, and its value-checked membership (`field_units`, i.e. `contain`) is in
    this unit. Status = the weakest of them; any failure, or a record naming no constituent -> UNRESOLVED with every
    issue named. Independently valid field memberships are untouched (they are the fields' own)."""
    issues: List[Dict[str, Any]] = []
    if not refs:
        return dict(status=UNRESOLVED, issues=[dict(issue="RECORD_HAS_NO_CONSTITUENTS")])
    worst, keys = ESTABLISHED, set()
    for r in refs:
        v = validate_source(loc, r, doc_sha, doc_name, r.get("excerpt"))
        keys.add(_ckey(r))
        if v["failure"]:
            issues.append(dict(locator=_brief(r), issue=v["failure"], **({"reason": v["existence"]}
                                                                          if v["existence"] else {})))
            continue
        f = v["units"]
        if set(f) - {unit_id}:
            issues.append(dict(locator=_brief(r), issue="CONSTITUENT_IN_ANOTHER_UNIT", units=sorted(set(f) - {unit_id})))
        elif unit_id not in f:
            issues.append(dict(locator=_brief(r), issue="CONSTITUENT_NOT_OWNED_BY_THE_UNIT"))
        elif _RANK[f[unit_id]] > _RANK[worst]:
            worst = f[unit_id]
    seen: Dict[str, str] = {}
    for name, fld in (fields or {}).items():
        fid = (fld or {}).get("fact_id")
        fact = (facts or {}).get(fid) if fid else None
        if fact is None:
            issues.append(dict(field=name, issue="FIELD_FACT_NOT_FOUND"))
            continue
        if fid in seen:              # one printed reading is never two fields of one record
            issues.append(dict(field=name, issue="FIELD_SEMANTIC_IDENTITY_MISMATCH", same_fact_as=seen[fid]))
        seen.setdefault(fid, name)
        # units 1.4: the field's own stored value / role / reading must BE its canonical fact's
        fa = field_agreement(name, fld or {}, fact)
        issues += [dict(i, field=name) for i in fa]
        # units 1.5: a numeric line field's role needs the SOURCE's positive support (the table column's own header,
        # the parser's recorded column ...): contradicted or unsupported -> the record is not established
        role = semantic_role(dict(fact, key="line." + name), loc) if name else dict(status=ROLE_NOT_APPLICABLE)
        if role["status"] in (ROLE_CONTRADICTED, ROLE_NOT_ESTABLISHED) and not any(
                i["issue"] == "FIELD_SEMANTIC_IDENTITY_MISMATCH" for i in fa):
            issues.append(dict(field=name, issue=role["issue"], claimed=role["claimed"], signals=role["signals"]))
        if _ckey(fact.get("ref") or {}) not in keys:
            issues.append(dict(field=name, issue="FIELD_SOURCE_NOT_A_RECORD_CONSTITUENT"))
        st = ((field_units(fid) if field_units else None) or {}).get(unit_id)
        if st is None:
            issues.append(dict(field=name, issue="FIELD_NOT_IN_UNIT"))
        elif _RANK.get(st, 2) > _RANK[worst]:
            worst = st if st in _RANK else UNRESOLVED
    if issues:
        return dict(status=UNRESOLVED, issues=issues)
    if not fields and worst == ESTABLISHED:
        # constituents alone: the record's values were not checked against them -- held, never owned
        return dict(status=CANDIDATE, issues=[], basis="RECORD_FIELDS_NOT_ASSESSED")
    return dict(status=worst, issues=issues)


def unit_readings(inv: Dict[str, Any]) -> List[Tuple[Optional[str], Dict[str, Any]]]:
    """Every stored reading of one unit's parse that names a canonical fact: (line field name or None, the reading)."""
    return [(None, r) for g in list((inv.get("particulars") or {}).values()) + list((inv.get("parties") or {}).values())
            for r in g] + [(None, r) for r in list(inv.get("summary_readings") or []) + list(
                inv.get("carry_forward") or []) + list(inv.get("charges") or [])] + [
        (k, f) for ln in inv.get("lines") or [] for k, f in (ln.get("fields") or {}).items()]


def bind_card(card: Dict[str, Any], doc: Dict[str, Any], lu: Dict[str, Any]) -> None:
    """The membership of every card fact, through `contain` (stored in the full extraction; the compact unit view keeps
    the counts). Single full-coverage documents need no per-fact index: every fact is the one unit's."""
    loc = Locator.from_doc(doc, lu).set_native(card.get("full_extraction"))
    if loc.native is None:
        loc.native = {"full_extraction": dict(native_cells=provenance.native_cells(doc)[0],
                                              native_sheets=provenance.native_sheets(doc))}
    lu["locator_index"] = loc.to_dict()
    if single_full_unit(lu):
        lu["memberships"] = None
        lu["membership_rule"] = ("SINGLE_UNIT_FULL_COVERAGE: every fact of the document whose every source locator "
                                 "names this document / version and lies in the read source is the one unit's "
                                 "(ESTABLISHED)")
        return
    parts = parts_index(card, lu)
    index, counts = {}, {ESTABLISHED: 0, CANDIDATE: 0, UNRESOLVED: 0, UNASSIGNED: 0}
    for f in card.get("facts") or []:
        mem = contain(loc, f, doc["sha256"], doc["name"], parts.get(f["fact_id"]))
        index[f["fact_id"]] = mem
        if not mem:
            counts[UNASSIGNED] += 1
        else:
            counts[min((m["status"] for m in mem), key=lambda s: _RANK[s])] += 1
    lu["memberships"] = index
    lu["membership_counts"] = counts
    facts = {f["fact_id"]: f for f in card.get("facts") or []}
    field_units = lambda fid: {x["unit_id"]: x["status"] for x in index.get(fid, [])}
    # every unit-scoped reading states its own membership in THAT unit, through the same check
    for u in lu.get("units") or []:
        inv = u.get("invoice") or {}
        readings = unit_readings(inv)
        if inv.get("status") == "PARSED":
            _tax_identifiers(u, inv, card, index)
        for name, r in readings:
            m = {x["unit_id"]: x["status"] for x in index.get(r["fact_id"], [])}
            r["membership"] = m.get(u["unit_id"], UNASSIGNED)
            if r["membership"] == UNASSIGNED:
                lu.setdefault("containment_violations", []).append(dict(fact_id=r["fact_id"], unit_id=u["unit_id"]))
            # units 1.4: a reading whose own stored value / role is not its canonical fact's is never that fact's
            # ownership -- the stored reading stays (with its disagreement named), its membership is not promoted
            bad = field_agreement(name, r, facts[r["fact_id"]]) if r["fact_id"] in facts else []
            if bad:
                r["field_issues"] = bad
                if r["membership"] in (ESTABLISHED, CANDIDATE):
                    r["membership"] = UNRESOLVED
            else:
                r.pop("field_issues", None)
        # a line RECORD is a composite of its cells: owned by the unit only when every constituent cell and every field
        # passes the common gateway (units 1.3: `record_validation`, never a weaker record-only check)
        for ln in inv.get("lines") or []:
            rv = record_validation(loc, ln.get("refs") or [], u["unit_id"], doc["sha256"], doc["name"],
                                   ln.get("fields") or {}, field_units, facts)
            ln["record_membership"] = rv["status"]
            if rv["issues"]:
                ln["record_issues"] = rv["issues"]
            else:
                ln.pop("record_issues", None)
    # the document-level (legacy) parse's line records that are NOT wholly one unit's: named, never repaired
    for ln in (card.get("invoice") or {}).get("lines") or []:
        st = {x: record_status(loc, ln.get("refs") or [], x, doc["sha256"], doc["name"], ln.get("fields") or {},
                               field_units, facts) for x in
              {m["unit_id"] for f in (ln.get("fields") or {}).values() for m in index.get(f.get("fact_id"), [])}}
        if not any(v == ESTABLISHED for v in st.values()):
            lu.setdefault("composite_records", []).append(dict(
                scope="document_level_invoice", line_no=ln.get("line_no"), unit_status=st,
                constituents=[_brief(r) for r in ln.get("refs") or []],
                note="the document-level line record is not wholly one unit's source: no unit owns it"))


_ROLE_LABEL = re.compile(r"(?i)^\s*(supplier|seller|vendor|buyer|customer|recipient|billed\s+to|bill\s+to|"
                         r"shipped\s+to|ship\s+to|consignee)(?:'s)?\s*(?:gstin|gst\s*(?:no|number|in)\.?)\s*[:\-]?")
_ROLE_WORD = {"supplier": "SUPPLIER", "seller": "SUPPLIER", "vendor": "SUPPLIER", "buyer": "BUYER", "customer": "BUYER",
              "recipient": "BUYER", "bill to": "BILL_TO", "ship to": "SHIP_TO", "consignee": "CONSIGNEE"}
_GSTIN = re.compile(r"^\d{2}[A-Z]{5}\d{4}[A-Z][A-Z\d]Z[A-Z\d]$")


def _tax_identifiers(u, inv, card, index) -> None:
    """Every GSTIN-shaped reading inside the unit's own source (observed value, its source label line, its membership)
    beside the roles the parser proposed. Several distinct identifiers with no labelled role leave the supplier's
    identifier a competing candidate: the first one printed is never the supplier's by position."""
    out = []
    for f in card.get("facts") or []:
        v = str(f.get("value") or "").replace(" ", "").upper()
        if not _GSTIN.match(v):
            continue
        mem = {m["unit_id"]: m["status"] for m in index.get(f["fact_id"], [])}
        if u["unit_id"] not in mem:
            continue
        roles = [role for role, recs in (inv.get("parties") or {}).items() for r in recs if
                 str(r["value"]).replace(" ", "").upper() == v]
        out.append(dict(fact_id=f["fact_id"], value=v, source_label=str((f.get("ref") or {}).get("excerpt") or "")[:80],
                        membership=mem[u["unit_id"]], proposed_roles=sorted(set(roles)),
                        role_status=ESTABLISHED if any(r["role_status"] == ESTABLISHED for recs in
                                                       (inv.get("parties") or {}).values() for r in recs if
                                                       str(r["value"]).replace(" ", "").upper() == v) else
                        CANDIDATE if roles else UNASSIGNED))
    # the identifier's own printed role label ('Supplier GSTIN: X', 'Buyer GSTIN: Y'): a labelled source role on the
    # identifier's own line is ESTABLISHED for that role; an unlabelled 'GSTIN:' stays as observed, role unassigned
    for x in out:
        m = _ROLE_LABEL.match(x["source_label"])
        if not m or str(x["value"]) not in x["source_label"].replace(" ", "").upper():
            continue
        role = _ROLE_WORD[re.sub(r"\s+", " ", m.group(1).lower()).replace("billed", "bill").replace("shipped", "ship")]
        x.update(source_role_label=m.group(0).strip(" :"), proposed_roles=sorted(set(x["proposed_roles"]) | {role}),
                 role_status=ESTABLISHED)
        recs = inv.setdefault("parties", {}).setdefault(role, [])
        if not any(r.get("observed_attribute") == "gstin" and str(r["value"]).replace(" ", "").upper() == x["value"]
                   for r in recs):
            f = next(f for f in card["facts"] if f["fact_id"] == x["fact_id"])
            recs.append(_ref_of(f, x["fact_id"], observed_attribute="gstin", candidate_role=role, role_status=ESTABLISHED,
                                role_basis="LABELLED_SOURCE_ROLE: " + x["source_role_label"], membership=x["membership"]))
    seen, uniq = set(), []
    for x in out:
        if x["value"] not in seen:
            seen.add(x["value"])
            uniq.append(x)
    inv["tax_identifier_readings"] = out
    if len(uniq) > 1 and not any(x["role_status"] == ESTABLISHED for x in uniq):
        inv.setdefault("review", []).append("COMPETING_TAX_IDENTIFIERS: %d distinct GSTIN readings, no labelled role; "
                                            "none is the supplier's by position" % len(uniq))
        for r in (inv.get("parties") or {}).get("SUPPLIER", []):
            if r.get("observed_attribute") == "gstin":
                r["competing"] = True


def record_status(loc: Locator, refs: List[Dict[str, Any]], unit_id: str, doc_sha: str, doc_name: str,
                  fields: Optional[Dict[str, Dict[str, Any]]] = None,
                  field_units: Optional[Callable[[str], Optional[Dict[str, str]]]] = None,
                  facts: Optional[Dict[str, Dict[str, Any]]] = None) -> str:
    """A composite record's (an item line's) status in ONE unit: `record_validation`'s disposition (units 1.3: the
    common gateway -- a constituent of another unit, of no unit, of another document / version, naming source the
    document does not hold or whose own text is unavailable, a field not wholly the unit's, or a record naming no
    constituent -> never ESTABLISHED)."""
    return record_validation(loc, refs, unit_id, doc_sha, doc_name, fields, field_units, facts)["status"]


def parts_index(card: Dict[str, Any], lu: Dict[str, Any]) -> Dict[str, List[Dict[str, Any]]]:
    """{fact_id: the constituent locators its VALUE was built from beyond its own}: a line's description field is
    built from its own cell plus every continuation row the parser appended (the line's refs on another row); every
    other field is its own cell. Read from the document-level parse and every unit parse (their own line refs)."""
    out: Dict[str, List[Dict[str, Any]]] = {}
    lines = list((card.get("invoice") or {}).get("lines") or []) + [
        ln for u in lu.get("units") or [] for ln in (u.get("invoice") or {}).get("lines") or []]
    for ln in lines:
        d = (ln.get("fields") or {}).get("description")
        if not d or not d.get("fact_id"):
            continue
        own = d.get("ref") or next((r for r in ln.get("refs") or [] if r.get("cell") and r.get("cell") == d.get("cell")),
                                   None)
        row = lambda r: (r.get("page"), r.get("sheet") or "", r.get("line"), (tbl._a1(str(r.get("cell") or "")) or
                                                                              (None, r.get("row")))[1])
        base = row(own) if own else row((ln.get("refs") or [{}])[0])
        cont = [r for r in ln.get("refs") or [] if row(r) != base]
        if cont:
            out.setdefault(d["fact_id"], []).extend(cont)
    return out


def membership(card: Dict[str, Any], fact: Dict[str, Any]) -> List[Dict[str, Any]]:
    """A consumer's read of one fact's unit membership: re-derived through `contain` (never a stored claim alone)."""
    lu = (card.get("full_extraction") or {}).get("logical_units") or card.get("logical_units") or {}
    if not lu.get("units"):
        return []
    ident = card.get("identification") or {}
    loc, parts = _locator_of(lu, card)
    # units 1.2: a single-unit document has NO shortcut -- its facts pass the same source-existence, value-support and
    # containment gates as any other (`contain`); only the per-fact index is not stored for it
    return contain(loc, fact, ident.get("sha256"), ident.get("name"), parts.get(fact.get("fact_id")))


# P2.4 (final mutable ownership closure): NO locator index outlives the operation that built it. There is no global
# locator cache: a card is the caller's mutable object, and an index retained across operations kept that whole card
# (and every later in-place change to it, source or not) alive and served an index of content the card no longer
# held. The 8-entry / 32 MiB ceiling of the earlier cache is met by retaining NOTHING (`loc_cache_bytes()` is 0).
# `locator_scope()` is the ONE reuse mechanism, operation memory only: inside one validation operation
# (`verify_card`, GEF's `to_evidence`, or a caller's explicit scope) each card's index is built once -- at its first
# lookup, from the card as it is then (every page-owner memo filled at build) -- and reused for every fact of that
# operation, so a card of any size is never rebuilt per fact. Identity inside a scope is the SAME lu and card objects
# (id() plus an identity check; the scope holds both alive, so an id is never recycled within it). The scope dict
# belongs to the context that opened it: nested scopes reuse the outermost one; on exit (normal or exception) it is
# emptied and CLOSED, so a context copied from it (a spawned task or a copy_context() worker) can never reach an index
# after the operation ends -- it builds fresh. Outside any scope every call builds a fresh index (never a weaker
# check). The operation's own writes (`verify_card(enforce=True)` statuses) touch no input the index reads.
_LOC_SCOPE: contextvars.ContextVar = contextvars.ContextVar("docint_locator_scope", default=None)
_SCOPE_CLOSED = object()        # key present in a scope dict whose operation has ended


def _open_scope() -> Optional[Dict[Any, Any]]:
    scope = _LOC_SCOPE.get()
    return None if scope is None or _SCOPE_CLOSED in scope else scope


@contextlib.contextmanager
def locator_scope():
    """Reuse each card's index for the duration of ONE validation operation (nested scopes share the outer one)."""
    if _open_scope() is not None:
        yield
        return
    scope: Dict[Any, Any] = {}
    token = _LOC_SCOPE.set(scope)
    try:
        yield
    finally:
        _LOC_SCOPE.reset(token)
        scope.clear()
        scope[_SCOPE_CLOSED] = True


def clear_loc_cache() -> None:
    """Kept for callers of the earlier global cache: nothing is retained across operations, so nothing to clear."""


def _locator_of(lu: Dict[str, Any], card: Optional[Dict[str, Any]] = None):
    key = (id(lu), id(card))
    scope = _open_scope()
    if scope is not None:
        s = scope.get(key)
        if s is not None and s[0].lu is lu and s[2] is card:
            return s[0], s[1]
    c = card or {}
    loc = Locator.from_card(lu).set_pages((c.get("full_extraction") or {}).get("pages")).set_native(
        c.get("full_extraction"))
    for page in loc.spans:
        loc.page_owner(page)        # every memo filled at build, from the card as it is then
    parts = parts_index(c, lu)
    if scope is not None:
        scope[key] = (loc, parts, card)
    return loc, parts


def loc_cache_bytes() -> int:
    """Bytes of locator index retained across operations: none (operation scopes are released when they end)."""
    return 0


def verify_card(card: Dict[str, Any], enforce: bool = False) -> List[Dict[str, Any]]:
    """`_verify_card` with the card's locator built once for the whole check (`locator_scope`)."""
    with locator_scope():
        return _verify_card(card, enforce)


def _verify_card(card: Dict[str, Any], enforce: bool = False) -> List[Dict[str, Any]]:
    """Every stored ESTABLISHED claim the containment check does not support (an empty list = none). Units 1.4: every
    stored unit reading / line field (both the full and the compact unit views) is also checked against its canonical
    fact (`field_agreement`) and every stored line RECORD re-derived through `record_validation` -- a valid fact id
    with another stored value, a missing fact, a wrong role, a wrong constituent or a stored record_membership the
    record does not have is a violation. `enforce`: each violating stored claim is set to the status the check gives
    (never promoted), with the violation recorded beside it (`stored_claim_violation`); the stored value, its fact id
    and the canonical facts are untouched."""
    lu = (card.get("full_extraction") or {}).get("logical_units") or {}
    out = []
    facts = {f["fact_id"]: f for f in card.get("facts") or []}
    memo: Dict[str, Dict[str, str]] = {}

    def actual_of(fid):
        if fid not in memo:
            memo[fid] = {m["unit_id"]: m["status"] for m in membership(card, facts.get(fid) or {})}
        return memo[fid]

    def flag(obj, attr, v):
        out.append(v)
        if enforce:
            obj[attr] = v.get("actual") or UNRESOLVED
            obj["stored_claim_violation"] = dict(stored=v["stored"], **{k: x for k, x in v.items()
                                                                       if k in ("issue", "issues")})

    for fid, mem in (lu.get("memberships") or {}).items():
        actual = actual_of(fid)
        for m in mem:
            if m["status"] == ESTABLISHED and actual.get(m["unit_id"]) != ESTABLISHED:
                flag(m, "status", dict(fact_id=fid, unit_id=m["unit_id"], stored=m["status"],
                                       actual=actual.get(m["unit_id"])))
    # both stored unit views (full and compact; usually the same objects) re-check, each unit view once
    seen_units, views = set(), []
    for u in list(lu.get("units") or []) + list((card.get("logical_units") or {}).get("units") or []):
        if id(u) not in seen_units:
            seen_units.add(id(u))
            views.append(u)
    ident = card.get("identification") or {}
    fu = lambda fid: actual_of(fid)
    for u in views:
        inv = u.get("invoice") or {}
        for name, r in unit_readings(inv):
            if r.get("membership") not in (ESTABLISHED, CANDIDATE):
                continue
            fact = facts.get(r.get("fact_id"))
            bad = [dict(issue="FIELD_FACT_NOT_FOUND")] if fact is None else field_agreement(name, r, fact)
            actual = actual_of(r.get("fact_id")).get(u["unit_id"]) if fact is not None else None
            if bad:
                flag(r, "membership", dict(fact_id=r.get("fact_id"), unit_id=u["unit_id"], field=name,
                                           stored=r["membership"], actual=UNRESOLVED, issues=bad))
            elif r["membership"] == ESTABLISHED and actual != ESTABLISHED:
                flag(r, "membership", dict(fact_id=r.get("fact_id"), unit_id=u["unit_id"], field=name,
                                           stored=ESTABLISHED, actual=actual))
        # units 1.1 / 1.3 / 1.4: every line RECORD stated ESTABLISHED re-checks through the SAME gateway as its
        # binding -- every constituent and every field's own value and freshly re-derived (`membership`) source
        for ln in inv.get("lines") or []:
            if ln.get("record_membership") == ESTABLISHED and lu.get("units"):
                rv = record_validation(_locator_of(lu, card)[0], ln.get("refs") or [], u["unit_id"],
                                       ident.get("sha256"), ident.get("name"), ln.get("fields") or {}, fu, facts)
                if rv["status"] != ESTABLISHED:
                    flag(ln, "record_membership", dict(record="line:%s" % ln.get("line_no"), unit_id=u["unit_id"],
                                                       stored=ESTABLISHED, actual=rv["status"], issues=rv["issues"]))
    return out


def enforce_stored(card: Dict[str, Any]) -> List[Dict[str, Any]]:
    """A stored card served again as current (cache reuse): no stored ownership the common gateway does not give is
    published -- each violating claim is set to its actual status in this served copy (`verify_card(enforce=True)`) and
    the violations are named in the unit views (`stored_claim_violations`). The persisted bytes are not rewritten."""
    found = verify_card(card, enforce=True)
    if found:
        for lu in ((card.get("full_extraction") or {}).get("logical_units"), card.get("logical_units")):
            if lu is not None:
                lu["stored_claim_violations"] = found
    return found


def compact(lu: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """The card-level unit view: every unit, span, relationship and unassigned region (they are small); the per-fact
    membership index and the locator index stay in full_extraction.logical_units."""
    if not lu:
        return None
    return {k: v for k, v in lu.items() if k not in ("memberships", "locator_index", "signals")} | dict(
        signal_count=len(lu.get("signals") or []), detail="full_extraction.logical_units")


# ── P2.3-B: the unit's own invoice particulars, parties, lines and summary readings ───────────────────────────────
MAX_UNIT_PARSES = 64        # bounded work: units beyond it keep their structure, their parse is RESOURCE_LIMITED
_PARTY_ROLE = (("supplier_", "SUPPLIER"), ("buyer_", "BUYER"), ("consignee_", "CONSIGNEE"), ("ship_to_", "SHIP_TO"),
               ("bill_to_", "BILL_TO"), ("customer_", "CUSTOMER"))
_ROLE_STATUS = {"LAYOUT_INFERRED": CANDIDATE, "REQUIRES_REVIEW": UNRESOLVED, "CONFLICT": UNRESOLVED,
                "UNRESOLVED": UNRESOLVED}


def _loc(ref: Dict[str, Any]) -> Tuple[Any, ...]:
    cell = str(ref.get("cell") or "")
    if tbl._a1(cell) or (ref.get("line") is None and cell):
        # a native cell id (worksheet A1, DOCX t{n}r{r}c{c}) is the source record itself
        return (ref.get("page"), ref.get("sheet") or "", None, cell)
    return (ref.get("page"), ref.get("sheet") or "", ref.get("line"), ref.get("column"))


def _norm(f: Dict[str, Any]) -> str:
    return " ".join(str(f.get("normalized") if f.get("normalized") not in (None, "") else f.get("value")).split()).lower()


class _Canon:
    """The card's canonical facts by exact source locus + value: a unit reading of a source record the card already
    holds IS that fact (one canonical record, several interpretations); only a reading the card lacks is added."""

    def __init__(self, card):
        self.card = card
        self.idx: Dict[Tuple[Any, ...], List[Dict[str, Any]]] = {}
        for f in card.get("facts") or []:
            self.idx.setdefault(_loc(f.get("ref") or {}) + (_norm(f),), []).append(f)
        self.added = 0
        self.reused = 0

    def resolve(self, f: Dict[str, Any]) -> str:
        hits = self.idx.get(_loc(f.get("ref") or {}) + (_norm(f),), [])
        same = [h for h in hits if h["key"] == f["key"]]
        pick = (same or [h for h in hits if not str(h["key"]).startswith("table.")] or hits)
        if pick:
            self.reused += 1
            return pick[0]["fact_id"]
        if not any(x["fact_id"] == f["fact_id"] for x in self.card["facts"]):
            self.card["facts"].append(dict(f, basis=("logical-unit reading: " + str(f.get("basis") or ""))[:240]))
            self.idx.setdefault(_loc(f.get("ref") or {}) + (_norm(f),), []).append(self.card["facts"][-1])
            self.added += 1
        return f["fact_id"]


def _ref_of(f: Dict[str, Any], fid: str, **kw) -> Dict[str, Any]:
    r = f.get("ref") or {}
    return dict(fact_id=fid, key=f["key"], value=f["value"], source_status=f.get("status"),
                locator=dict(page=r.get("page"), sheet=r.get("sheet") or "", line=r.get("line"), cell=r.get("cell") or ""),
                **kw)


def analyse_units(card: Dict[str, Any], doc: Dict[str, Any], lu: Dict[str, Any]) -> None:
    """Each logical invoice-class unit parsed by the ACCEPTED parser over its own source only (`scoped_view`): its
    particulars, parties, lines, charges and summary readings belong to it and to nothing else. Every reading is the
    card's canonical fact (or added once when the card lacks it). Arithmetic stays the parser's restricted
    diagnostics: nothing here authorises, sums or selects a total."""
    canon = _Canon(card)
    full = single_full_unit(lu)
    parsed = 0
    for u in lu.get("units") or []:
        if full or (lu.get("whole_document_unit") and len(lu["units"]) == 1):
            u["invoice"] = dict(status="DOCUMENT_PARSE_EQUIVALENT", parse_class=u.get("parse_class"),
                                note="the one unit owns the whole document: its parse IS the card's invoice")
            continue
        if not u.get("parse_class"):
            u["invoice"] = dict(status="NOT_PARSED", reason="NOT_AN_INVOICE_CLASS_UNIT",
                                particulars=_particulars_from_signals(u, card, canon))
            continue
        if any(lm.get("code") == "SIDE_BY_SIDE_TEXT_LAYOUT_NOT_SEPARABLE" for lm in u["limitations"]):
            u["invoice"] = dict(status="NOT_PARSED", reason="UNIT_SOURCE_NOT_SEPARABLE",
                                note="the unit's lines are shared UNRESOLVED with another unit; parsing would mix them")
            continue
        if parsed >= MAX_UNIT_PARSES:
            u["invoice"] = dict(status="RESOURCE_LIMITED", reason="MAX_UNIT_PARSES=%d reached" % MAX_UNIT_PARSES)
            lu["limitations"].append(dict(code="UNIT_PARSE_RESOURCE_LIMITED", unit_id=u["unit_id"]))
            continue
        locus = unit_locus(lu, u["unit_id"])
        if not locus:
            u["invoice"] = dict(status="NOT_PARSED", reason="UNIT_OWNS_NO_SOURCE_LINE")
            continue
        parsed += 1
        lims: List[Dict[str, Any]] = []
        view = scoped_view(doc, locus, lims)
        try:
            vt = tbl.extract_tables(view)
            inv = invoice.parse_invoice(view, vt, document_type=u["parse_class"])
        except Exception as exc:          # a unit parse failure never loses the document's own analysis
            u["invoice"] = dict(status="PARSE_FAILED", reason="%s: %s" % (type(exc).__name__, str(exc)[:160]))
            continue
        u["invoice"] = _unit_invoice(u, inv, canon, lu, lims)
    lu["canonical_reuse"] = dict(reused=canon.reused, added=canon.added,
                                 rule="a unit reading of an existing source record references that record's fact")


def _particulars_from_signals(u, card, canon) -> Dict[str, List[Dict[str, Any]]]:
    facts = {f["fact_id"]: f for f in card.get("facts") or []}
    out = {}
    for s in u.get("identifiers", []) + u.get("dates", []):
        f = facts.get(s.get("fact_id"))
        if f:
            out.setdefault(f["key"], []).append(_ref_of(f, f["fact_id"]))
    return out


def _unit_invoice(u, inv, canon, lu, lims) -> Dict[str, Any]:
    idmap: Dict[str, str] = {}

    def take(f):
        fid = canon.resolve(f)
        idmap[f["fact_id"]] = fid
        return fid

    carry_lines = {(s["page"], s["line"]) for s in lu["signals"] if s["kind"] in ("CARRIED_FORWARD", "BROUGHT_FORWARD")}
    for f in inv.get("source_readings") or []:
        take(f)
    particulars: Dict[str, List[Dict[str, Any]]] = {}
    parties: Dict[str, List[Dict[str, Any]]] = {}
    for k, f in inv["header"].items():
        rec = _ref_of(f, take(f))
        role = next((r for p, r in _PARTY_ROLE if k.startswith(p)), None)
        if role:
            rec.update(observed_attribute=k.split("_", 1)[1] if "_" in k else k, candidate_role=role,
                       role_status=_ROLE_STATUS.get(f.get("status"), ESTABLISHED),
                       role_basis=f.get("basis", "")[:160])
            parties.setdefault(role, []).append(rec)
        else:
            particulars.setdefault(k, []).append(rec)
    for k, readings in (inv.get("conflicts") or {}).items():
        for f in readings:
            fid = take(f)
            tgt = parties.setdefault(next((r for p, r in _PARTY_ROLE if k.startswith(p)), ""), []) if any(
                k.startswith(p) for p, _ in _PARTY_ROLE) else particulars.setdefault(k, [])
            if not any(x["fact_id"] == fid for x in tgt):
                tgt.append(_ref_of(f, fid, competing=True))
    # a reading printed on a line that REFERENCES another document ('Against Invoice No X dated Y') is that other
    # document's particular quoted here: kept, labelled, never this unit's identity and never a competing reading of it
    ref_lines = {(s["page"], s["line"]) for s in lu["signals"] if s["kind"] == "REFERENCE"}
    groups = list(particulars.values())
    for recs in parties.values():
        by_attr: Dict[str, List[Dict[str, Any]]] = {}
        for x in recs:
            by_attr.setdefault(x.get("observed_attribute", ""), []).append(x)
        groups += list(by_attr.values())
    for group in groups:
        for x in group:
            if (x["locator"]["page"], x["locator"]["line"]) in ref_lines:
                x.update(reading_role="REFERENCE_TO_OTHER_DOCUMENT", competing=False)
        own = [x for x in group if x.get("reading_role") != "REFERENCE_TO_OTHER_DOCUMENT"]
        if len({x["value"] for x in own}) > 1:
            for x in own:
                x["competing"] = True
    lines = []
    for ln in inv.get("lines") or []:
        lines.append(dict(line_no=ln["line_no"], fields={k: dict(fact_id=take(f), value=f["value"])
                                                          for k, f in ln["fields"].items()},
                          refs=[_brief(r) for r in ln.get("refs") or []]))     # units 1.1: every constituent cell
    summary, carry = [], []
    for k, f in (inv.get("totals") or {}).items():
        fid = take(f)
        r = f.get("ref") or {}
        rec = _ref_of(f, fid, summary_role=k.upper())
        if (r.get("page"), r.get("line")) in carry_lines:
            rec.update(summary_role="CARRY_FORWARD", note="a carried / brought-forward figure: never an independent "
                                                         "invoice total and never added to one")
            carry.append(rec)
        else:
            summary.append(rec)
    sem = {}
    for k, readings in (inv.get("semantic_totals") or {}).items():
        for f in readings or []:
            if isinstance(f, dict) and f.get("fact_id"):
                sem.setdefault(k, []).append(take(f) if f.get("ref") else idmap.get(f["fact_id"], f["fact_id"]))
    charges = []
    for c in inv.get("charges") or []:
        f = c.get("fact") if isinstance(c, dict) and isinstance(c.get("fact"), dict) else c
        if isinstance(f, dict) and f.get("ref") and f.get("fact_id"):
            charges.append(_ref_of(f, take(f), charge_kind=c.get("kind") or c.get("key") or f.get("key")))
    checks = []
    for c in inv.get("checks") or []:
        d = c.get("diagnostic") or {}
        checks.append(dict(check_id=c.get("check_id"), check=c.get("check"), scope=c.get("scope"),
                           status=c.get("status"), authorization=(c.get("authorization") or {}).get("status"),
                           restriction=(c.get("authorization") or {}).get("restriction") or d.get("restriction"),
                           kind=d.get("kind", "UNVERIFIED_DIAGNOSTIC"), computed_relation=d.get("computed_relation"),
                           inputs=[idmap.get(x, x) for x in c.get("inputs") or []]))
    auth = {k: dict(status=v.get("status"), restriction=v.get("restriction"))
            for k, v in (inv.get("calculation_authorization") or {}).items() if isinstance(v, dict)}
    return dict(status="PARSED", parse_class=u["parse_class"], parser_version=inv.get("parser_version"),
                particulars=particulars, parties=parties, lines=lines, summary_readings=summary,
                carry_forward=carry, semantic_totals=sem, charges=charges, diagnostics=checks,
                calculation_authorization=auth, unresolved=list(inv.get("unresolved") or []),
                evidential_note=u.get("evidential_note", ""), limitations=lims,
                note="every reading is this unit's own source; nothing is borrowed from another unit; figures are "
                     "printed evidence, comparisons UNVERIFIED_DIAGNOSTIC, no total is selected or authorised")


def legacy_projection(card: Dict[str, Any], lu: Dict[str, Any]) -> None:
    """The document-level invoice parse is kept as it always was (accepted P1 behaviour). Where the file holds more
    than one logical unit it reads ACROSS them: that is stated beside it and named for review, never repaired."""
    n = len(lu.get("units") or [])
    if card.get("invoice") is not None and (n > 1 or lu.get("unassigned")):
        lu["legacy_projection"] = dict(state="COMBINED_ACROSS_LOGICAL_UNITS" if n > 1 else "INCLUDES_UNASSIGNED_SOURCE",
                                       units=n, note="the card-level invoice reads the whole file; each unit's own "
                                                     "readings are under logical_units.units[].invoice")
        if n > 1:
            msg = ("The file holds %d logical document units; the document-level invoice reading spans them -- use each "
                   "unit's own particulars, lines and summary readings%s." % (
                       n, " (some source is owned by no unit)" if lu.get("unassigned") else ""))
        else:
            msg = ("The document-level invoice reading also covers source no logical document unit owns (a boundary "
                   "was not established there) -- check which printed document each reading belongs to.")
        card["review_points"] = list(card.get("review_points") or []) + [msg]
    else:
        lu["legacy_projection"] = dict(state="SINGLE_UNIT" if n == 1 else "NO_INVOICE_PARSE")


# ── P2.3-C: workbook regions and cross-sheet references (P2.2 structures reused, never duplicated) ──────────────
def workbook_links(lu: Dict[str, Any], wb: Optional[Dict[str, Any]]) -> None:
    """Each unit names the P2.2 regions its source spans overlap; a P2.2 ESTABLISHED formula reference between regions
    of two units, or from / to a region no unit owns (a working sheet, a summary sheet), is a CANDIDATE relationship:
    a reference is syntax -- it never merges two documents, never makes a working sheet a document's own content."""
    if not wb or not lu.get("units"):
        return
    by_sheet: Dict[str, List[Dict[str, Any]]] = {}
    for s in lu.get("spans") or []:
        if s.get("native_rows"):
            by_sheet.setdefault(s["sheet"], []).append(s)

    def owners(reg) -> Dict[str, str]:
        out: Dict[str, str] = {}
        for s in by_sheet.get(reg["sheet"], []):
            r1, r2 = s["native_rows"]
            if r2 < reg["r1"] or r1 > reg["r2"]:
                continue
            for m in s["memberships"]:
                lane = m.get("columns")
                if lane and (lane[1] < reg["c1"] or lane[0] > reg["c2"]):
                    continue
                prev = out.get(m["unit_id"])
                if prev is None or _RANK[m["status"]] < _RANK[prev]:
                    out[m["unit_id"]] = m["status"]
        return out

    regions = {r["region_id"]: r for r in wb.get("regions") or []}
    own = {rid: owners(r) for rid, r in regions.items()}
    for u in lu["units"]:
        u["regions"] = sorted(rid for rid, o in own.items() if u["unit_id"] in o)
    for rel in wb.get("relationships") or []:
        if rel.get("type") != "FORMULA_REFERENCE" or rel.get("status") != ESTABLISHED:
            continue
        a, b = own.get(rel["source_region"], {}), own.get(rel["target_region"], {})
        for x in set(a) | {None} if not a else set(a):
            for y in set(b) | {None} if not b else set(b):
                if x == y:
                    continue
                kind = ("CROSS_UNIT_FORMULA_REFERENCE" if x and y else "UNASSIGNED_REGION_REFERENCES_UNIT" if y else
                        "UNIT_REFERENCES_UNASSIGNED_REGION" if x else None)
                if kind is None:
                    continue
                lu["relationships"].append(dict(
                    edge_id=sha("wbref", rel["relationship_id"], x, y)[:16], kind=kind, from_unit=x, to_unit=y,
                    from_region=rel["source_region"], to_region=rel["target_region"], status=CANDIDATE,
                    evidence=["P2.2:" + rel["relationship_id"]], cross_sheet=rel.get("cross_sheet"),
                    reason="a native formula reference between the regions; never a merge of documents and never "
                           "membership of the referenced region"))
                if kind == "UNASSIGNED_REGION_REFERENCES_UNIT" or kind == "UNIT_REFERENCES_UNASSIGNED_REGION":
                    free = regions[rel["source_region"] if not x else rel["target_region"]]
                    unit_id = y or x
                    for ua in lu.get("unassigned") or []:
                        if ua.get("sheet") == free["sheet"] and ua.get("status") == UNASSIGNED:
                            ua.setdefault("related_units", [])
                            if unit_id not in ua["related_units"]:
                                ua["related_units"].append(unit_id)
                                ua["relationship_basis"] = "NATIVE_FORMULA_REFERENCE (CANDIDATE relationship only)"
