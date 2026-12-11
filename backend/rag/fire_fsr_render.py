"""Bajaj General Fire FSR -- the two renderers of ONE model (fire_fsr.compose).

  render_docx   fills the reference template itself (backend/data/templates/bajaj_fire_fsr.docx, the
                user's Cyclone-Arnab.docx): its page setup, letterhead header / footer, fonts, merged
                cells, shading, stamp and the discharge voucher are the template's own. Every value
                cell is overwritten -- the template's sample text (a historical cause, its sample
                category rows and placeholder headings) never reaches a report. The tables grow by cloning a template
                row; rows have no fixed height, so long text flows.
  render_pdf    the same rows, labels, spans, shading and banners drawn with ReportLab; a long value
                is several splittable rows drawn as ONE cell, so it flows across pages.

The template's AKG stamp artwork (STAMP_MEDIA) prints on EVERY report, draft or FINAL (the standard
presentation; the release state is the model's own and never changed by it). The seal stands to the RIGHT of the
'Authorised Signatory' line and the firm's line, at the template's own size and place relative to
them, and always on their page (_place_seal: anchored in the signatory paragraph, the sign-off row
never split; the PDF draws the same offsets in the same unsplittable row). The voucher is never
sealed or signed. A '{User Need to Fill It}' slot prints RED in both. Zero AI; never reads anything
but the model and the template."""
from __future__ import annotations

import copy
import io
import os
import re
import zipfile
from typing import Any, Dict, List, Optional, Sequence, Tuple

from backend.rag import fire_fsr as F

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
TEMPLATE = os.path.join(PROJECT_ROOT, "backend", "data", "templates", "bajaj_fire_fsr.docx")
STAMP_MEDIA = "image2.jpg"          # the template's AKG seal + signature (beside the sign-off)
RED = "FF0000"
_W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
_A = "http://schemas.openxmlformats.org/drawingml/2006/main"
_R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"


def _q(tag: str) -> str:
    return "{%s}%s" % (_W, tag)


# ═════════════════════════════════════════════════════════════════════════════
# DOCX -- the template, filled
# ═════════════════════════════════════════════════════════════════════════════
def _el(tag: str, **attrs):
    from docx.oxml import OxmlElement
    e = OxmlElement("w:" + tag)
    for k, v in attrs.items():
        e.set(_q(k), str(v))
    return e


def _tcs(tr) -> list:
    return tr.findall(_q("tc"))


def _text(node) -> str:
    return "".join(t.text or "" for t in node.iter(_q("t")))


def _run(text: str, red: bool = False, bold: bool = False, rpr=None):
    r = _el("r")
    pr = copy.deepcopy(rpr) if rpr is not None else _el("rPr")
    if bold and pr.find(_q("b")) is None:
        pr.append(_el("b"))
    if red:
        for c in pr.findall(_q("color")):
            pr.remove(c)
        pr.append(_el("color", val=RED))
    if len(pr):
        r.append(pr)
    t = _el("t")
    t.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
    t.text = text
    r.append(t)
    return r


def _runs(p, text: str, bold: bool = False, rpr=None) -> None:
    """`text` into paragraph `p`: every placeholder slot red, the rest as the template's run."""
    for i, part in enumerate(re.split("(%s)" % re.escape(F.USER_FILL), text)):
        if part:
            p.append(_run(part, red=part == F.USER_FILL, bold=bold, rpr=rpr))


def _para(text: str = "", align: Optional[str] = None, bold: bool = False, indent: int = 0, ppr=None, rpr=None):
    p = _el("p")
    pr = copy.deepcopy(ppr) if ppr is not None else _el("pPr")
    if indent:
        pr.append(_el("ind", left=indent))
    if align:
        for j in pr.findall(_q("jc")):
            pr.remove(j)
        pr.append(_el("jc", val=align))
    if len(pr):
        p.append(pr)
    _runs(p, text, bold=bold, rpr=rpr)
    return p


def _set_cell(tc, text: str, align: Optional[str] = None, bold: bool = False, indent: int = 0) -> None:
    """The cell's paragraphs replaced by `text` (one paragraph per line; never a line break
    inside a paragraph; 4 pt between paragraphs -- the table style sets none). The cell's own
    properties (width, span, merge, shading) are kept."""
    for p in tc.findall(_q("p")):
        tc.remove(p)
    lines = [ln.strip() for ln in re.split(r"\n\s*\n|\n", str(text or ""))]
    lines = [ln for ln in lines if ln] or [""]
    for i, ln in enumerate(lines):
        ppr = _el("pPr")
        if i < len(lines) - 1:
            ppr.append(_el("spacing", after=80))
        tc.append(_para(ln, align=align, bold=bold, indent=indent, ppr=ppr))


def _clone_after(tr, ref):
    new = copy.deepcopy(tr)
    ref.addnext(new)
    return new


def _keep_next(tr) -> None:
    """Word keeps this row on the page of the next one (a heading / column header never ends a
    page alone): keep-with-next on every paragraph of the row."""
    for p in tr.iter(_q("p")):
        ppr = p.find(_q("pPr"))
        if ppr is None:
            ppr = _el("pPr")
            p.insert(0, ppr)
        if ppr.find(_q("keepNext")) is None:
            ppr.insert(0, _el("keepNext"))


def _row_label(tr) -> str:
    tcs = _tcs(tr)
    return F.norm_label(_text(tcs[0])) if tcs else ""


def _find(trs, label: str, start: int = 0, col: int = 0) -> int:
    want = F.norm_label(label)
    for i in range(start, len(trs)):
        tcs = _tcs(trs[i])
        if len(tcs) > col and F.norm_label(_text(tcs[col])) == want:
            return i
    return -1


def _date_line(p, left: str, left_val: str, right: str, right_val: str, tab_pos: int) -> None:
    """A template line 'Label : ____ ... Label ____' rebuilt as 'Label : value <tab> Label : value'
    with a right-aligned tab stop (the template aligned it with spaces)."""
    for r in p.findall(_q("r")):
        p.remove(r)
    ppr = p.find(_q("pPr"))
    if ppr is None:
        ppr = _el("pPr")
        p.insert(0, ppr)
    for t in ppr.findall(_q("tabs")):
        ppr.remove(t)
    tabs = _el("tabs")
    tabs.append(_el("tab", val="right" if tab_pos > 6000 else "left", pos=tab_pos))
    ppr.insert(0, tabs)
    _runs(p, "%s : " % left)
    _runs(p, left_val)
    tab_r = _el("r")
    tab_r.append(_el("tab"))
    p.append(tab_r)
    _runs(p, "%s : " % right)
    _runs(p, right_val)


def _fill_table(trs, tbl, model: Dict[str, Any]) -> None:
    vals = model["values"]
    # ── the two title blocks ────────────────────────────────────────────────
    title = trs[0]
    ps = _tcs(title)[0].findall(_q("p"))
    line = next((p for p in ps if "Report Received" in _text(p)), ps[-1])
    _date_line(line, "Survey Report Date", model["date"], "Report Received Date", model["received_date"], 10400)
    second = next(i for i, tr in enumerate(trs) if "Survey Particulars" in _text(tr))
    ps = _tcs(trs[second])[0].findall(_q("p"))
    line = next(p for p in ps if "Survey Particulars" in _text(p))
    for r in line.findall(_q("r")):
        line.remove(r)
    ppr = line.find(_q("pPr"))
    if ppr is None:
        ppr = _el("pPr")
        line.insert(0, ppr)
    tabs = _el("tabs")
    tabs.append(_el("tab", val="right", pos=10400))
    ppr.insert(0, tabs)
    _runs(line, "Survey Particulars")
    tr_ = _el("r")
    tr_.append(_el("tab"))
    line.append(tr_)
    _runs(line, "Survey Report Date : ")
    _runs(line, model["date"])

    # ── single-value rows, found by their label in the template ─────────────
    for label, key in F.PART1 + F.BANK + F.POLICY + F.SURVEY + F.TAIL + F.CLOSE:
        if key == "enclosures":
            continue
        i = _find(trs, label)
        if i < 0:
            raise ValueError("template row not found: %s" % label)
        cell = _tcs(trs[i])[-1]
        if key == "insurance_company":
            # the template's own run (bold Arial) keeps its format; only the text is set
            ts = list(cell.iter(_q("t")))
            if ts:
                ts[0].text = vals[key]
                for t in ts[1:]:
                    t.text = ""
                continue
        _set_cell(cell, vals[key])
    i = _find(trs, "Policy Period")
    p = _tcs(trs[i])[-1].findall(_q("p"))[0]
    _date_line(p, "Start Date", model["period"]["start"], "End Date", model["period"]["end"], 3824)

    # ── section-wise sum insured (rows cloned from the template's first data row) ──
    h = _find(trs, "Description", col=1)
    tot = _find(trs, "Total", start=h, col=1)
    proto = trs[h + 1]
    for tr in trs[h + 1:tot]:
        tbl.remove(tr)
    rows = model["si"]["rows"] or [{"description": F.USER_FILL, "amount": "", "remark": "", "kind": "item", "level": 1}]
    ref = trs[h]
    for r in rows:
        new = _clone_after(proto, ref)
        c = _tcs(new)
        lv = int(r.get("level") or 1)
        _set_cell(c[1], r["description"], bold=r.get("kind") == "heading", indent=max(0, lv - 1) * 220)
        _set_cell(c[2], r["amount"])
        _set_cell(c[3], r["remark"])
        ref = new
    trs = tbl.findall(_q("tr"))
    tot = _find(trs, "Total", col=1)
    _set_cell(_tcs(trs[tot])[2], model["si"]["total"], align="center")
    _keep_next(trs[h])                       # the column header travels with its first row
    if rows and rows[0].get("kind") == "heading":
        _keep_next(trs[h + 1])               # ... and a section heading with its first item

    # ── value at risk (manual) ───────────────────────────────────────────────
    hv = _find(trs, "Value at Risk (Calculation)")
    tv = _find(trs, "Value at Risk", start=hv + 1, col=1)
    data = trs[hv + 1:tv]
    need = max(F.VAR_MIN_ROWS, len(model["var"]["rows"]))
    while len(data) < need:
        data.append(_clone_after(data[-1], data[-1]))
    for k, tr in enumerate(data):
        r = model["var"]["rows"][k] if k < len(model["var"]["rows"]) else {}
        c = _tcs(tr)
        for j, col in enumerate(F.VAR_COLS):
            _set_cell(c[1 + j], r.get(col, ""))
    trs = tbl.findall(_q("tr"))
    tv = _find(trs, "Value at Risk", start=_find(trs, "Value at Risk (Calculation)") + 1, col=1)
    c = _tcs(trs[tv])
    _set_cell(c[2], model["var"]["total"])
    _set_cell(c[3], model["var"]["total_remark"])

    # ── adequacy of sum insured (manual): the row under 'RS RS RS %' ────────
    ha = _find(trs, "Adequacy of Sum Insured")
    c = _tcs(trs[ha + 2])
    for j, v in enumerate(model["adequacy"]):
        _set_cell(c[1 + j], v)

    # ── adjustment of loss (manual) ─────────────────────────────────────────
    hh = _find(trs, "Adjustment of loss")
    head = trs[hh + 1]
    for tc, v in zip(_tcs(head), model["adjustment"]["headers"]):
        _set_cell(tc, v, align="center")
    net = _find(trs, "Net Adjusted Loss", start=hh)
    data = trs[hh + 2:net]
    need = max(F.ADJ_MIN_ROWS, len(model["adjustment"]["rows"]))
    while len(data) < need:
        data.append(_clone_after(data[-1], data[-1]))
    for k, tr in enumerate(data):
        r = model["adjustment"]["rows"][k] if k < len(model["adjustment"]["rows"]) else {}
        for tc, col in zip(_tcs(tr), F.ADJ_COLS):
            _set_cell(tc, r.get(col, ""))
    trs = tbl.findall(_q("tr"))
    net = _find(trs, "Net Adjusted Loss")
    hh = _find(trs, "Adjustment of loss")
    _keep_next(trs[hh])                      # the heading, its column header and the first row
    _keep_next(trs[hh + 1])                  # start the same page
    c = _tcs(trs[net])
    _set_cell(c[1], model["adjustment"]["net"][0])
    _set_cell(c[2], model["adjustment"]["net"][1])

    # ── enclosures: the template's own numbered list ────────────────────────
    ie = _find(trs, "Enclosures Documents")
    cell = _tcs(trs[ie])[-1]
    proto_p = cell.findall(_q("p"))[0]
    for p in cell.findall(_q("p")):
        cell.remove(p)
    for x in (model["enclosures"] or [""] * F.ENCLOSURE_MIN):
        p = copy.deepcopy(proto_p)
        for r in p.findall(_q("r")):
            p.remove(r)
        _runs(p, x)
        cell.append(p)

    # ── sign-off: the surveyor's name ───────────────────────────────────────
    for p in tbl.iter(_q("p")):
        if F.norm_label(_text(p)).startswith("for surveyor name"):
            for r in p.findall(_q("r")):
                p.remove(r)
            _runs(p, "For : ")
            _runs(p, model["surveyor_name"])
            break


def _fill_voucher(body, tbl, model: Dict[str, Any]) -> None:
    after = []
    seen = False
    for ch in list(body):
        if ch is tbl:
            seen = True
            continue
        if seen and ch.tag != _q("sectPr"):
            after.append(ch)
    v = model["voucher"]
    if not v["include"]:
        for ch in after:
            body.remove(ch)
        tbl.addnext(_el("p"))
        return

    def fill(p, anchor: str, value: str) -> None:
        """The first blank line ('____') after `anchor` in paragraph `p` takes `value`."""
        if not value:
            return
        runs = p.findall(_q("r"))
        txt, seen_a = "", False
        for r in runs:
            t = r.find(_q("t"))
            if t is None:
                continue
            txt += t.text or ""
            if not seen_a and anchor in txt:
                seen_a = True
                # the first blank AFTER the anchor in this run (a run may carry the end of the previous
                # blank before it: '_____ on ______')
                tt = t.text or ""
                k = tt.rfind(anchor.split()[-1])
                b = re.compile(r"_{2,}").search(tt, k + 1) if k >= 0 else None
                if b:
                    t.text = tt[:b.start()] + " " + value + " " + tt[b.end():]
                    return
                continue
            if seen_a and "_" in (t.text or ""):
                t.text = re.sub(r"_+", value, t.text, count=1) if re.search(r"_{2,}", t.text or "") else value
                # the rest of the same blank line, split over runs
                nxt = r.getnext()
                while nxt is not None and nxt.tag == _q("r") and re.fullmatch(
                        r"_+", (nxt.find(_q("t")).text if nxt.find(_q("t")) is not None else "") or "x"):
                    gone, nxt = nxt, nxt.getnext()
                    p.remove(gone)
                return

    for p in after:
        if p.tag != _q("p"):
            continue
        t = _text(p)
        if t.startswith("Claim No"):
            fill(p, "Claim No", v["claim_no"])
        if "Policy Number" in t:
            fill(p, "Rs.", v["amount"])
            fill(p, "Policy Number", v["policy_no"])
            fill(p, "loss of", v["loss"])
            fill(p, " on", v["date"])
    # the voucher is one tear-off slip: from its dashed tear line to the signatures it is kept together on
    # one page (keep with next + keep lines), never split by Word
    paras = [p for p in after if p.tag == _q("p")]
    first = next((i for i, p in enumerate(paras) if any(e.tag in (_q("drawing"), _q("pict")) for e in p.iter())), None)
    last = next((i for i, p in enumerate(paras) if "Signature of Insured" in _text(p)), None)
    if first is not None and last is not None:
        for p in paras[first:last + 1]:
            ppr = p.find(_q("pPr"))
            if ppr is None:
                ppr = _el("pPr")
                p.insert(0, ppr)
            at = 1 if ppr.find(_q("pStyle")) is not None else 0     # schema order: pStyle, keepNext, keepLines
            if p is not paras[last] and ppr.find(_q("keepNext")) is None:
                ppr.insert(at, _el("keepNext"))
            if ppr.find(_q("keepLines")) is None:
                kn = ppr.find(_q("keepNext"))
                if kn is not None:
                    kn.addnext(_el("keepLines"))
                else:
                    ppr.insert(at, _el("keepLines"))
        # the voucher is the report's own LAST PAGE: the spacing paragraphs that led into the template's
        # tear line go, and the slip starts a new page (pageBreakBefore follows keepNext / keepLines)
        for p in paras[:first]:
            if not _text(p).strip():
                body.remove(p)
        ppr = paras[first].find(_q("pPr"))
        if ppr.find(_q("pageBreakBefore")) is None:
            kl = ppr.find(_q("keepLines"))
            kl.addnext(_el("pageBreakBefore"))


_WP = "http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing"
# One single-spaced Calibri 11 pt line as Word lays out the template's sign-off (13.44 pt, measured on
# the template's own Word rendering). The template anchors its seal three such empty lines ABOVE the
# 'Authorised Signatory' line.
SEAL_LINE_EMU = 170688
SIGNOFF_LINE_PT = SEAL_LINE_EMU / 12700.0
# The template's own seal geometry (word/document.xml, the STAMP_MEDIA picture): its size, its place
# from the sign-off cell's left edge and below its anchor paragraph -- the PDF draws it the same way.
SEAL_EXTENT_EMU = (1412875, 1059815)
SEAL_OFFSET_H_EMU, SEAL_OFFSET_V_EMU = 5280025, 167005


def _place_seal(tbl) -> bool:
    """The seal beside the two signatory lines ('Authorised Signatory' and the firm), ALWAYS on their
    page. The template anchors the picture in an empty paragraph three lines above the signatory
    line, inside a row Word may split across pages: a page break between them strands the seal at
    the foot of one page, over the footer, and starts the signatory lines on the next (the template
    itself renders so). The picture -- the template's own, its size, crop and horizontal place kept --
    is re-anchored IN the 'Authorised Signatory' paragraph with the template's offset re-expressed
    against it (the same place beside the two lines), and the sign-off row never splits."""
    for tr in tbl.findall(_q("tr")):
        ps = [p for tc in _tcs(tr) for p in tc.findall(_q("p"))]
        auth = next((p for p in ps if F.norm_label(_text(p)).startswith("authorised signatory")), None)
        if auth is None:
            continue
        trpr = tr.find(_q("trPr"))
        if trpr is None:
            trpr = _el("trPr")
            tr.insert(1 if tr.find(_q("tblPrEx")) is not None else 0, trpr)
        if trpr.find(_q("cantSplit")) is None:
            trpr.insert(0, _el("cantSplit"))
        for p in ps:
            anchor = next(p.iter("{%s}anchor" % _WP), None)
            if anchor is None or p is auth:
                continue
            off = anchor.find("{%s}positionV/{%s}posOffset" % (_WP, _WP))
            if off is not None:
                off.text = str(int(off.text or 0) - (ps.index(auth) - ps.index(p)) * SEAL_LINE_EMU)
            run = next(anchor.iterancestors(_q("r")))
            ppr = auth.find(_q("pPr"))
            if ppr is not None:
                ppr.addnext(run)
            else:
                auth.insert(0, run)
        return True
    return False


def _apply_grid(tbl) -> None:
    """The template table's column grid set to `_GRID` (the PDF's), and the preferred width of every
    cell whose edge sits on a changed column boundary set to its span's new width -- Word lays the
    table out by them."""
    cols = tbl.findall("%s/%s" % (_q("tblGrid"), _q("gridCol")))
    if len(cols) != len(_GRID):
        return
    orig = [int(c.get(_q("w"))) for c in cols]
    moved = {i for i in range(1, len(_GRID)) if sum(_GRID[:i]) != sum(orig[:i])}
    for c, w in zip(cols, _GRID):
        c.set(_q("w"), str(w))
    for tr in tbl.findall(_q("tr")):
        col = 0
        for tc in tr.findall(_q("tc")):
            sp = tc.find("%s/%s" % (_q("tcPr"), _q("gridSpan")))
            n = int(sp.get(_q("val"))) if sp is not None else 1
            tcw = tc.find("%s/%s" % (_q("tcPr"), _q("tcW")))
            if tcw is not None and (col in moved or col + n in moved):
                tcw.set(_q("w"), str(sum(_GRID[col:col + n])))
                tcw.set(_q("type"), "dxa")
                # never wrap a figure inside it: Word's autofit widens the column instead
                pr = tcw.getparent()
                if pr.find(_q("noWrap")) is None:
                    after = [pr.find(_q(t)) for t in ("tcMar", "textDirection", "tcFitText", "vAlign", "hideMark")]
                    nxt = next((e for e in after if e is not None), None)
                    if nxt is not None:
                        nxt.addprevious(_el("noWrap"))
                    else:
                        pr.append(_el("noWrap"))
            col += n


def render_docx(model: Dict[str, Any], out_path: str) -> str:
    import docx
    d = docx.Document(TEMPLATE)
    tbl = d.tables[0]._tbl
    _apply_grid(tbl)
    _fill_table(tbl.findall(_q("tr")), tbl, model)
    _place_seal(tbl)
    _fill_voucher(d.element.body, tbl, model)
    d.core_properties.title = "Survey Report"
    d.core_properties.author = "AKG Insurance Surveyor and Loss Assessors Pvt. Ltd."
    d.save(out_path)
    return out_path


# ═════════════════════════════════════════════════════════════════════════════
# PDF -- the same model, drawn as the template draws it
# ═════════════════════════════════════════════════════════════════════════════
_FONTS: Optional[Dict[str, str]] = None


def _fonts() -> Dict[str, str]:
    """The template's faces: Calibri (body), Arial Bold (titles), Tahoma (voucher); the
    built-in Helvetica where a face is not on this host."""
    global _FONTS
    if _FONTS is not None:
        return _FONTS
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    want = {"body": ("BFSR-Calibri", "calibri.ttf", "Helvetica"),
            "bold": ("BFSR-Calibri-Bold", "calibrib.ttf", "Helvetica-Bold"),
            "title": ("BFSR-Arial-Bold", "arialbd.ttf", "Helvetica-Bold"),
            "v": ("BFSR-Tahoma", "tahoma.ttf", "Helvetica"),
            "vb": ("BFSR-Tahoma-Bold", "tahomabd.ttf", "Helvetica-Bold")}
    out = {}
    for k, (name, fn, fallback) in want.items():
        out[k] = fallback
        for root in (r"C:\Windows\Fonts", os.path.join(PROJECT_ROOT, "storage", "fonts")):
            path = os.path.join(root, fn)
            if os.path.exists(path):
                try:
                    pdfmetrics.registerFont(TTFont(name, path))
                    out[k] = name
                    break
                except Exception:
                    pass
    if out["body"] != "Helvetica":
        pdfmetrics.registerFontFamily(out["body"], normal=out["body"], bold=out["bold"],
                                      italic=out["body"], boldItalic=out["bold"])
    if out["v"] != "Helvetica":
        pdfmetrics.registerFontFamily(out["v"], normal=out["v"], bold=out["vb"], italic=out["v"], boldItalic=out["vb"])
    _FONTS = out
    return out


def _media(name: str) -> Optional[io.BytesIO]:
    """An image of the template itself (its letterhead, footer banner, stamp)."""
    try:
        with zipfile.ZipFile(TEMPLATE) as z:
            return io.BytesIO(z.read("word/media/" + name))
    except (OSError, KeyError, zipfile.BadZipFile):
        return None


# the template's grid (twips) -> points. The two cells under 'Underinsurance' (RS | %) are the only
# cells on the boundary between its last two columns: the RS cell takes width from the % cell, so an
# amount in lakhs / crores ('1,40,00,000') stays on one line (the template's 1032 twips split
# '14,40,000'). Both renderers use this grid (render_docx writes it into the template's own).
_UNDER_RS_SHIFT = 300
_GRID = [1910, 1910, 2065, 419, 1185, 1040, 525, 507 + _UNDER_RS_SHIFT, 1206 - _UNDER_RS_SHIFT]
_CM = 72 / 2.54


def _esc(s: str) -> str:
    return str(s or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _markup(s: str) -> str:
    """Escaped text with every placeholder slot red."""
    return re.sub(re.escape(_esc(F.USER_FILL)), '<font color="#FF0000">%s</font>' % _esc(F.USER_FILL), _esc(s))


def _chunks(text: str, limit: int = 1500) -> List[str]:
    """A value's paragraphs; a paragraph too long to sit in one table row is cut at sentence ends
    (a row taller than a page cannot be drawn)."""
    out = []
    for p in [x.strip() for x in re.split(r"\n\s*\n|\n", str(text or "")) if x.strip()] or [""]:
        while len(p) > limit:
            cut = max(p.rfind(". ", 0, limit), p.rfind("; ", 0, limit))
            cut = cut + 1 if cut > limit // 3 else limit
            out.append(p[:cut].strip())
            p = p[cut:].strip()
        out.append(p)
    return out


def render_pdf(model: Dict[str, Any], out_path: str) -> str:
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_CENTER, TA_LEFT, TA_RIGHT
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.utils import ImageReader
    from reportlab.platypus import (BaseDocTemplate, Frame, Image, PageTemplate, Paragraph, Spacer, Table,
                                    TableStyle, NextPageTemplate, KeepTogether, PageBreak)
    fn = _fonts()
    W, H = A4
    lm, rm, tm, bm = 0.75 * _CM, 1.0 * _CM, 0.75 * _CM, 2.25 * _CM
    head_img, foot_img = _media("image1.jpeg"), _media("image3.png")
    stamp_img = _media(STAMP_MEDIA)                                     # every issue, draft or FINAL
    head_h = W * 2599178 / 7553960
    foot_h = W * 815340 / 7554007
    cols = [w / 20.0 for w in _GRID]
    grey = colors.HexColor("#F2F2F2")

    def ps(name, size=11, font=None, align=TA_LEFT, lead=None, color=colors.black, space=3):
        return ParagraphStyle(name, fontName=font or fn["body"], fontSize=size, leading=lead or size * 1.25,
                              alignment=align, textColor=color, spaceAfter=space)
    st = {"label": ParagraphStyle("label", parent=ps("label0", space=0), leftIndent=171 / 20.0),
          "val": ps("val", space=0), "head": ps("head", 14, fn["bold"], TA_CENTER, space=0),
          "sub": ps("sub", 11, fn["bold"], TA_CENTER, space=0), "subs": ps("subs", 10, fn["bold"], TA_CENTER, space=0),
          "title": ps("title", 13.5, fn["title"], TA_CENTER, space=6), "ins": ps("ins", 9, fn["title"], space=0),
          "lbl8": ParagraphStyle("lbl8", parent=ps("lbl80", 8, fn["title"], space=0), leftIndent=171 / 20.0),
          "c": ps("c", align=TA_CENTER, space=0), "c14": ps("c14", 14, align=TA_CENTER, space=0),
          "net": ps("net", 14, fn["bold"], TA_RIGHT, space=0),
          "v": ps("v", 10, fn["v"], lead=20, space=0), "vb": ps("vb", 10, fn["vb"], lead=20, space=0),
          "vblue": ps("vblue", 10, fn["vb"], lead=20, color=colors.HexColor("#0094DF"), space=0)}
    data: List[List[Any]] = []
    cmds: List[Tuple] = [("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                         ("LEFTPADDING", (0, 0), (-1, -1), 5.4), ("RIGHTPADDING", (0, 0), (-1, -1), 5.4),
                         ("TOPPADDING", (0, 0), (-1, -1), 2.5), ("BOTTOMPADDING", (0, 0), (-1, -1), 3.5)]

    def P(text, style="val"):
        return Paragraph(_markup(text), st[style])

    def box(c0, r0, c1, r1, fill=None):
        cmds.append(("BOX", (c0, r0), (c1, r1), 0.5, colors.black))
        if fill:
            cmds.append(("BACKGROUND", (c0, r0), (c1, r1), fill))

    def span_row(cells_spans: Sequence[Tuple[int, int, Any]]) -> int:
        """One physical row: [(c0, c1, flowable)] covering the 9 grid columns. A one-line row is
        the template's row height (11 pt text + the cell padding = its 397-twip minimum)."""
        row = [""] * 9
        r = len(data)
        for c0, c1, f in cells_spans:
            row[c0] = f
            if c1 > c0:
                cmds.append(("SPAN", (c0, r), (c1, r)))
        data.append(row)
        return r

    def full(flowables, border=True):
        r = span_row([(0, 8, flowables)])
        if border:
            box(0, r, 8, r)
        return r

    def lv(label, value, label_style="label", min_extra: float = 0):
        """A label / value row; a long value is several splittable rows drawn as ONE cell.
        `min_extra`: the template's taller box (a remark row) for a short value."""
        parts = _chunks(value)
        r0 = len(data)
        for k, part in enumerate(parts):
            cell = [P(part), Spacer(1, min_extra)] if (min_extra and len(parts) == 1) else P(part)
            span_row([(0, 1, P(label, label_style) if k == 0 else ""), (2, 8, cell)])
            if k:
                cmds.append(("TOPPADDING", (0, r0 + k), (8, r0 + k), 0))
        r1 = len(data) - 1
        box(0, r0, 1, r1)
        box(2, r0, 8, r1)

    def merged_label(r0: int, r1: int, span: bool = True) -> None:
        """The template's vertically merged label cell: one cell over a small fixed block (centred,
        as Word draws it); a block that grows with the policy keeps its label in its first row, so
        the table still splits between any two rows -- as Word splits it."""
        if span and r1 - r0 <= 12:
            cmds.append(("SPAN", (0, r0), (1, r1)))
        box(0, r0, 1, r1)

    def three(label, header, rows, total_label=None, total=("", ""), span=True, total_style="c"):
        """The template's label + three-column sub-table (Description | Amount | Remark). A row:
        (description, amount, remark, kind, level); a heading prints bold, a deeper level indented."""
        r0 = span_row([(0, 1, P(label, "label")), (2, 3, P(header[0], "sub")), (4, 5, P(header[1], "sub")),
                       (6, 8, P(header[2], "sub"))])
        for c0, c1 in ((2, 3), (4, 5), (6, 8)):
            box(c0, r0, c1, r0, grey)
        for r in rows:
            kind = r[3] if len(r) > 3 else "item"
            level = r[4] if len(r) > 4 and isinstance(r[4], int) else 1      # 0 = a section heading
            dstyle = ParagraphStyle("d%d%s" % (level, kind), parent=st["val"], leftIndent=11 * max(0, level - 1),
                                    fontName=fn["bold"] if kind == "heading" else fn["body"])
            lines = lambda t: [P(x) for x in str(t or "").split("\n") if x.strip()] or [P("")]
            k = span_row([(2, 3, Paragraph(_markup(r[0]), dstyle)), (4, 5, lines(r[1])), (6, 8, lines(r[2]))])
            for c0, c1 in ((2, 3), (4, 5), (6, 8)):
                box(c0, k, c1, k)
        if len(data) - 1 > r0:
            cmds.append(("NOSPLIT", (0, r0), (-1, r0 + 1)))       # the header never ends a page alone
        if total_label is not None:
            k = span_row([(2, 3, P(total_label, total_style)), (4, 5, P(total[0], "c")), (6, 8, P(total[1], "c"))])
            for c0, c1 in ((2, 3), (4, 5), (6, 8)):
                box(c0, k, c1, k)
        merged_label(r0, len(data) - 1, span)

    vals = model["values"]
    # ── SURVEY REPORT -- first part ─────────────────────────────────────────
    date_tbl = Table([[P("Survey Report Date : %s" % model["date"]),
                       Paragraph("Report Received Date : " + _markup(model["received_date"]),
                                 ParagraphStyle("rr", parent=st["val"], alignment=TA_RIGHT))]],
                     colWidths=[sum(cols) / 2 - 6, sum(cols) / 2 - 6])
    date_tbl.setStyle(TableStyle([("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0)]))
    full([Paragraph("Survey Report", st["title"]), Spacer(1, 8), date_tbl, Spacer(1, 8)])
    for label, key in F.PART1:
        lv(label, vals[key], "label")
        if key == "insurance_company":
            data[-1][2] = Paragraph(_markup(vals[key]), st["ins"])
    full(P("Hypothecations / Loan Particulars", "head"))
    for label, key in F.BANK:
        lv(label, vals[key])
    full(P("Insurance Policy Particulars", "head"))
    for label, key in F.POLICY:
        lv(label, vals[key], "lbl8" if key == "insured_name" else "label")
    per = model["period"]
    per_tbl = Table([[P("Start Date : " + per["start"]), P("End Date : " + per["end"])]],
                    colWidths=[sum(cols[2:]) / 2 - 6, sum(cols[2:]) / 2 - 6])
    per_tbl.setStyle(TableStyle([("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0)]))
    r = span_row([(0, 1, P("Policy Period", "label")), (2, 8, per_tbl)])
    box(0, r, 1, r)
    box(2, r, 8, r)
    si_rows = [[x["description"], x["amount"], x["remark"], x.get("kind") or "item",
                x["level"] if isinstance(x.get("level"), int) else 1]
               for x in model["si"]["rows"]] or [[F.USER_FILL, "", "", "item", 1]]
    three("Section Wise Detailed Description & Sum Insured", ("Description", "Sum Insured (RS)", "If any Remark"),
          si_rows, "Total", (model["si"]["total"], ""), span=False, total_style="c14")
    # ── SURVEY REPORT -- second part (the letterhead banner, as in the template) ──
    if head_img:
        bw = min(6827520 / 360000 * _CM, sum(cols) - 2 * 5.4)
        full(Image(io.BytesIO(head_img.getvalue()), width=bw, height=bw * 2314626 / 6827520), border=True)
    p2 = Table([[P("Survey Particulars"), Paragraph("Survey Report Date : " + _markup(model["date"]),
                                                    ParagraphStyle("rd", parent=st["val"], alignment=TA_RIGHT))]],
               colWidths=[sum(cols) / 2 - 6, sum(cols) / 2 - 6])
    p2.setStyle(TableStyle([("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0)]))
    full([Spacer(1, 14), Paragraph("Survey Report", st["title"]), Spacer(1, 8), p2, Spacer(1, 6)])
    for label, key in F.SURVEY:
        lv(label, vals[key])
    var = model["var"]
    three("Value at Risk (Calculation)", ("Description", "Amount in RS", "Remark"),
          [[r.get("description", ""), r.get("amount", ""), r.get("remark", "")] for r in var["rows"]]
          + [["", "", ""]] * max(0, F.VAR_MIN_ROWS - len(var["rows"])),
          "Value at Risk", (var["total"], var["total_remark"]))
    data[-1][2] = P("Value at Risk")
    full(P(""))
    # adequacy: Value at risk | Sum Insured | Underinsurance (RS | %)
    a0 = span_row([(0, 1, P("Adequacy of Sum Insured")), (2, 3, P("Value at risk", "subs")),
                   (4, 5, P("Sum Insured", "subs")), (6, 8, P("Underinsurance", "subs"))])
    a1 = span_row([(2, 3, P("RS", "subs")), (4, 5, P("RS", "subs")), (6, 7, P("RS", "subs")), (8, 8, P("%", "subs"))])
    a2 = span_row([(2, 3, P(model["adequacy"][0])), (4, 5, P(model["adequacy"][1])),
                   (6, 7, P(model["adequacy"][2])), (8, 8, P(model["adequacy"][3]))])
    for rr in (a0, a1):
        for c0, c1 in ((2, 3), (4, 5)):
            box(c0, rr, c1, rr, grey)
    box(6, a0, 8, a0, grey)
    box(6, a1, 7, a1, grey)
    box(8, a1, 8, a1, grey)
    for c0, c1 in ((2, 3), (4, 5), (6, 7), (8, 8)):
        box(c0, a2, c1, a2)
    data[a0][0] = P("Adequacy of Sum Insured", "label")
    merged_label(a0, a2)
    for label, key in F.TAIL:
        lv(label, vals[key])
    for _ in range(2):
        lv("", "")
    full(P("Adjustment of loss", "head"))
    heads = model["adjustment"]["headers"]
    spans6 = ((0, 0), (1, 1), (2, 2), (3, 4), (5, 6), (7, 8))
    r = span_row([(c0, c1, P(h, "c")) for (c0, c1), h in zip(spans6, heads)])
    for c0, c1 in spans6:
        box(c0, r, c1, r)
    adj = model["adjustment"]["rows"]
    for k in range(max(F.ADJ_MIN_ROWS, len(adj))):
        row = adj[k] if k < len(adj) else {}
        r = span_row([(c0, c1, P(row.get(col, ""))) for (c0, c1), col in zip(spans6, F.ADJ_COLS)])
        for c0, c1 in spans6:
            box(c0, r, c1, r)
    net = model["adjustment"]["net"]
    r = span_row([(0, 2, P("Net Adjusted Loss", "net")), (3, 4, P(net[0])), (5, 8, P(net[1]))])
    for c0, c1 in ((0, 2), (3, 4), (5, 8)):
        box(c0, r, c1, r)
    full([P(""), Spacer(1, 10)])
    encl = model["enclosures"]
    lines = ["%d. %s" % (i + 1, x) for i, x in enumerate(encl)] if encl else ["%d." % (i + 1) for i in range(F.ENCLOSURE_MIN)]
    r = span_row([(0, 1, P("Enclosures Documents", "label")), (2, 8, [P(x) for x in lines])])
    box(0, r, 1, r)
    box(2, r, 8, r)
    lv("Remark on Overall Survey", vals["overall_remark"], min_extra=66)
    # sign-off: the template's own lines (one single-spaced line each, its empty lines kept), the seal
    # beside the signatory line and the firm where the Word file places it (the template's offsets);
    # one row, so the seal and the lines it signs are never on different pages
    L = SIGNOFF_LINE_PT
    sig = ParagraphStyle("sig", parent=st["val"], leading=L, leftIndent=171 / 20.0)
    blank = lambda n: [Spacer(1, L) for _ in range(n)]
    left = (blank(1) + [Paragraph(_markup(F.CLOSING), sig)] + blank(4)
            + [Paragraph(_markup("Authorised Signatory  : " + "_" * 40), sig)] + blank(1)
            + [Paragraph(_markup(F.SIGNATORY_FIRM), sig)] + blank(2)
            + [Paragraph(_markup("For : " + model["surveyor_name"]), sig)] + blank(4))
    seal_w, seal_h = SEAL_EXTENT_EMU[0] / 12700.0, SEAL_EXTENT_EMU[1] / 12700.0
    seal_top = 6 * L + (SEAL_OFFSET_V_EMU - 3 * SEAL_LINE_EMU) / 12700.0     # the signatory line's top + the offset
    right = [Spacer(1, seal_top), Image(io.BytesIO(stamp_img.getvalue()), width=seal_w, height=seal_h)]
    sx = SEAL_OFFSET_H_EMU / 12700.0
    sign = Table([[left, right]], colWidths=[sx, sum(cols) - 2 * 5.4 - sx])
    sign.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("ALIGN", (0, 0), (-1, -1), "LEFT")]
                             + [(p, (0, 0), (-1, -1), 0) for p in ("LEFTPADDING", "RIGHTPADDING", "TOPPADDING",
                                                                   "BOTTOMPADDING")]))
    full([sign])

    table = Table(data, colWidths=cols, splitByRow=1)
    table.setStyle(TableStyle(cmds))
    story: List[Any] = [table]
    v = model["voucher"]
    if v["include"]:
        blank = lambda val, n: _esc(val) if val else "_" * n
        from reportlab.platypus import HRFlowable
        story += [PageBreak()]             # the voucher is the report's own last page
        slip = [HRFlowable(width="100%", thickness=0.8, color=colors.black, dash=(3, 2)),
                Spacer(1, 22), Paragraph("Bajaj General Insurance Limited", st["vblue"]), Spacer(1, 4),
                  Paragraph("CLAIM DISCHARGE CUM SATISFACTION VOUCHER", st["vb"]), Spacer(1, 6),
                  Paragraph("Claim No. : %s" % blank(v["claim_no"], 35), st["v"]),
                  Paragraph("Received from <b>Bajaj General Insurance Limited</b> the sum of Rs.%s towards FULL &amp; "
                            "<b>Final Settlement of Claim</b> under Policy Number %s in respect of damage to / loss "
                            "of %s on %s" % (blank(v["amount"], 17), blank(v["policy_no"], 32),
                                             blank(v["loss"], 37), blank(v["date"], 22)), st["v"]),
                Paragraph("I am fully satisfied with the Full &amp; Final settlement with respect to my claim.", st["v"]),
                Spacer(1, 60)]
        sig = Table([[Paragraph("-" * 46, st["v"]), Paragraph("-" * 46, st["v"])],
                     [Paragraph("Signature of Insured", st["vb"]), Paragraph("Attending Assessor / Surveyor", st["vb"])]],
                    colWidths=[sum(cols) / 2, sum(cols) / 2])
        sig.setStyle(TableStyle([("LEFTPADDING", (0, 0), (-1, -1), 0), ("TOPPADDING", (0, 0), (-1, -1), 0),
                                 ("BOTTOMPADDING", (0, 0), (-1, -1), 0)]))
        # the voucher is one tear-off slip: never split over two pages (whole on the next page when the
        # report's last page has no room for it)
        story += [KeepTogether(slip + [sig])]

    def first(c, doc):
        c.saveState()
        if head_img:
            c.drawImage(ImageReader(io.BytesIO(head_img.getvalue())), 0, H - head_h, width=W, height=head_h)
        if foot_img:
            c.drawImage(ImageReader(io.BytesIO(foot_img.getvalue())), 0, 0, width=W, height=foot_h, mask="auto")
        c.restoreState()

    def later(c, doc):
        c.saveState()
        c.setStrokeColor(colors.HexColor("#D9D9D9"))
        c.setLineWidth(0.5)
        y = bm - 0.95 * _CM
        c.line(lm, y + 12, W - rm, y + 12)
        c.setFont(fn["bold"], 11)
        n = "%d" % doc.page
        c.drawString(lm, y, n + " | ")
        c.setFont(fn["body"], 11)
        c.setFillColor(colors.HexColor("#7F7F7F"))
        c.drawString(lm + c.stringWidth(n + " | ", fn["bold"], 11), y, " ".join("Page"))
        c.restoreState()

    doc = BaseDocTemplate(out_path, pagesize=A4, leftMargin=lm, rightMargin=rm, topMargin=tm, bottomMargin=bm,
                          title="Survey Report", author="AKG Insurance Surveyor and Loss Assessors Pvt. Ltd.")
    x0 = lm + 137 / 20.0 - 5.4
    f1 = Frame(x0, foot_h + 4, W - x0 - rm, H - head_h - foot_h - 6, id="f1", leftPadding=0, rightPadding=0,
               topPadding=2, bottomPadding=0)
    f2 = Frame(x0, bm, W - x0 - rm, H - tm - bm, id="f2", leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0)
    doc.addPageTemplates([PageTemplate(id="first", frames=[f1], onPage=first, autoNextPageTemplate="later"),
                          PageTemplate(id="later", frames=[f2], onPage=later)])
    doc.build(story)
    return out_path


def render(model: Dict[str, Any], out_dir: str, base_name: str) -> Tuple[str, str]:
    """(docx, pdf) of one model, written side by side."""
    os.makedirs(out_dir, exist_ok=True)
    return (render_docx(model, os.path.join(out_dir, base_name + ".docx")),
            render_pdf(model, os.path.join(out_dir, base_name + ".pdf")))
