"""DOCINT-P2.3 hand-written fixtures: logical document units inside one uploaded file.

Every fixture's SOURCE text and its EXPECTED logical structure are written here by hand (titles, identifiers, parties,
lines, totals and which unit each belongs to), never derived from DOCINT output. Files are written into a caller-given
directory (a temporary test workspace); nothing here reads or writes case storage.

Formats: .txt (one page), native .pdf (PyMuPDF text, one string per printed line, one page per list entry), .docx
(python-docx), .csv and hand-written OOXML .xlsx.
"""
from __future__ import annotations

import zipfile
from pathlib import Path
from typing import Dict, List, Optional, Sequence


def invoice_text(title="TAX INVOICE", number=None, date=None, supplier=None, supplier_gstin=None, buyer=None,
                 buyer_gstin=None, items=(), totals=(), closing=True, extra=(), letterhead=True, page_no=None):
    out: List[str] = []
    if letterhead and supplier:
        out.append(supplier)
        if supplier_gstin:
            out.append("GSTIN: %s" % supplier_gstin)
    out.append(title)
    if number is not None:
        out.append("Invoice No: %s" % number)
    if date is not None:
        out.append("Invoice Date: %s" % date)
    if buyer:
        out.append("Buyer: %s" % buyer)
    if buyer_gstin:
        out.append("Buyer GSTIN: %s" % buyer_gstin)
    out += list(extra)
    if items:
        out.append("Sl | Description | Qty | Rate | Amount")
        out += [" | ".join(str(x) for x in it) for it in items]
        out.append("")
    out += ["%s: %s" % t for t in totals]
    if page_no:
        out.append("Page %d of %d" % page_no)
    if closing:
        out.append("Authorised Signatory")
    return out


# ── writers ─────────────────────────────────────────────────────────────────────────────────────────────────────
def write_txt(path: Path, lines: Sequence[str]) -> Path:
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


# printed at the foot of every text page of a PDF fixture: a native text layer needs enough coherent words to be read
# as one (a near-empty page is routed to OCR by the accepted loader, never treated as text)
FOOTER = ["Terms and conditions: goods once sold will not be taken back or exchanged after delivery.",
          "Subject to local jurisdiction only. Interest will be charged on overdue payments at the agreed rate."]


def write_pdf(path: Path, pages: Sequence[Sequence[str]], blank_pages: Sequence[int] = (), footer=True) -> Path:
    """pages: one list of printed lines per page (FOOTER appended). A page index in `blank_pages` is written as an
    IMAGE-ONLY page (no text layer): the loader must treat it as unread, never as an empty document."""
    import fitz
    doc = fitz.open()
    for i, lines in enumerate(pages):
        page = doc.new_page(width=595, height=842)
        if i in blank_pages:
            pix = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 400, 400), 0)
            pix.set_rect(pix.irect, (200, 200, 200))
            page.insert_image(page.rect, pixmap=pix)
            continue
        y = 50
        for ln in list(lines) + (FOOTER if footer else []):
            if ln:
                page.insert_text((40, y), ln, fontsize=9, fontname="helv")
            y += 13
    doc.save(str(path))
    doc.close()
    return path


def write_docx(path: Path, blocks: Sequence) -> Path:
    """blocks: a str is a paragraph; a list of lists is a table."""
    import docx
    d = docx.Document()
    for b in blocks:
        if isinstance(b, str):
            d.add_paragraph(b)
        else:
            t = d.add_table(rows=len(b), cols=len(b[0]))
            for r, row in enumerate(b):
                for c, v in enumerate(row):
                    t.cell(r, c).text = str(v)
    d.save(str(path))
    return path


def write_csv(path: Path, rows: Sequence[Sequence[str]]) -> Path:
    path.write_text("\n".join(",".join(r) for r in rows) + "\n", encoding="utf-8")
    return path


NS = ('xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
      'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"')
REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PKG = "http://schemas.openxmlformats.org/package/2006/relationships"
CT = "application/vnd.openxmlformats-officedocument.spreadsheetml"


def _col(n: int) -> str:
    s = ""
    while n:
        n, r = divmod(n - 1, 26)
        s = chr(65 + r) + s
    return s


def _esc(v: str) -> str:
    return str(v).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def cells(grid: Dict[str, object]) -> List[str]:
    """{'A1': 'text' | 12.5 | ('=F', cached)} -> <c> elements (inline strings, numbers, formulas with cached value)."""
    out = []
    for ref, v in grid.items():
        if isinstance(v, tuple):
            out.append('<c r="%s"><f>%s</f>%s</c>' % (ref, _esc(v[0].lstrip("=")), "" if v[1] is None else
                                                       "<v>%s</v>" % v[1]))
        elif isinstance(v, (int, float)):
            out.append('<c r="%s"><v>%s</v></c>' % (ref, v))
        else:
            out.append('<c r="%s" t="inlineStr"><is><t>%s</t></is></c>' % (ref, _esc(v)))
    return out


def rows_grid(rows: Sequence[Sequence[object]], first_row: int = 1, first_col: int = 1) -> Dict[str, object]:
    """A list of rows (None / '' = empty cell) -> a cell grid at the given origin."""
    g = {}
    for r, row in enumerate(rows):
        for c, v in enumerate(row):
            if v not in (None, ""):
                g["%s%d" % (_col(first_col + c), first_row + r)] = v
    return g


def write_xlsx(path: Path, sheets: Sequence[Dict]) -> Path:
    """sheets: [dict(name, grid={ref: value}, state='visible', tables=[(display, ref, [columns])])]."""
    import re
    o = ['<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>',
         '<Default Extension="xml" ContentType="application/xml"/>',
         '<Override PartName="/xl/workbook.xml" ContentType="%s.sheet.main+xml"/>' % CT]
    wb_sheets, wb_rels, parts, tno = [], [], {}, 0
    for i, sh in enumerate(sheets, start=1):
        o.append('<Override PartName="/xl/worksheets/sheet%d.xml" ContentType="%s.worksheet+xml"/>' % (i, CT))
        st = sh.get("state", "visible")
        wb_sheets.append('<sheet name="%s" sheetId="%d"%s r:id="rId%d"/>' % (
            _esc(sh["name"]), i, "" if st == "visible" else ' state="%s"' % st, i))
        wb_rels.append('<Relationship Id="rId%d" Type="%s/worksheet" Target="worksheets/sheet%d.xml"/>' % (i, REL, i))
        by_row: Dict[int, List[str]] = {}
        for c in cells(sh["grid"]):
            by_row.setdefault(int(re.search(r'r="[A-Z]+(\d+)"', c).group(1)), []).append(c)
        def _ck(x):
            letters = re.search(r'r="([A-Z]+)', x).group(1)
            return (len(letters), letters)
        rows = "".join('<row r="%d">%s</row>' % (r, "".join(sorted(cs, key=_ck))) for r, cs in sorted(by_row.items()))
        tparts, srels = "", []
        for j, (display, ref, columns) in enumerate(sh.get("tables") or [], start=1):
            tno += 1
            o.append('<Override PartName="/xl/tables/table%d.xml" ContentType="%s.table+xml"/>' % (tno, CT))
            srels.append('<Relationship Id="rT%d" Type="%s/table" Target="../tables/table%d.xml"/>' % (j, REL, tno))
            parts["xl/tables/table%d.xml" % tno] = (
                '<table %s id="%d" name="%s" displayName="%s" ref="%s"><tableColumns count="%d">%s</tableColumns></table>'
                % (NS.split(" ")[0], tno, display, display, ref, len(columns),
                   "".join('<tableColumn id="%d" name="%s"/>' % (k + 1, _esc(c)) for k, c in enumerate(columns))))
            tparts += '<tablePart r:id="rT%d"/>' % j
        if srels:
            parts["xl/worksheets/_rels/sheet%d.xml.rels" % i] = (
                '<Relationships xmlns="%s">%s</Relationships>' % (PKG, "".join(srels)))
        parts["xl/worksheets/sheet%d.xml" % i] = '<worksheet %s><sheetData>%s</sheetData>%s</worksheet>' % (
            NS, rows, '<tableParts count="%d">%s</tableParts>' % (len(sh.get("tables") or []), tparts) if tparts else "")
    parts["[Content_Types].xml"] = ('<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">%s'
                                    '</Types>' % "".join(o))
    parts["_rels/.rels"] = ('<Relationships xmlns="%s"><Relationship Id="rId1" Type="%s/officeDocument" '
                            'Target="xl/workbook.xml"/></Relationships>' % (PKG, REL))
    parts["xl/workbook.xml"] = '<workbook %s><sheets>%s</sheets></workbook>' % (NS, "".join(wb_sheets))
    parts["xl/_rels/workbook.xml.rels"] = '<Relationships xmlns="%s">%s</Relationships>' % (PKG, "".join(wb_rels))
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in parts.items():
            z.writestr(name, data)
    return path


# ── shared hand-written parties ─────────────────────────────────────────────────────────────────────────────────
ALPHA = dict(supplier="Alpha Traders Pvt Ltd", supplier_gstin="27AAACA1111A1Z5")
BETA = dict(supplier="Beta Electricals", supplier_gstin="29BBBCB2222B1Z7")
GAMMA = dict(supplier="Gamma Pumps LLP", supplier_gstin="24CCCCG3333C1Z9")
KAPPA = dict(buyer="Kappa Mills", buyer_gstin="27KKKKK4444K1Z1")
SIGMA = dict(buyer="Sigma Agro", buyer_gstin="33SSSSS5555S1Z2")
