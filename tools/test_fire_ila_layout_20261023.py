"""tools/test_fire_ila_layout_20261023.py -- the 2026-10-23 Fire ILA presentation standard, offline.

  A  PROVISION AMOUNT: the ONE standard reserve sentence exactly as instructed, for every
     Fire ILA (any loss, estimate, Sum Insured or schedule); its only variable is the
     surveyor's reserve: 'Rs. [To Be Filled By User]' while blank -- ONLY the slot red, in
     DOCX and PDF -- the entered amount once typed; LOSS CLAIMED and PROVISION AMOUNT stay
     the last Claim Details rows; the Builder offers the reserve field; the real path
     (prepare -> GET -> Builder edit -> generate -> DOCX + PDF): a typed reserve prints in
     both places and is never overwritten, edit 2 replaces edit 1, an edited paragraph
     prints verbatim
  B  the page-1 photograph FRAME under POLICY TYPE & NO. on every Fire ILA: DOCX one cell
     of the content width, fixed layout, exact height, never split, bordered on four
     sides, one empty paragraph, no text / icon / drawing; PDF the same bordered frame;
     both inside the margins and above the footer, the page-1 banners and identification
     block intact; the surveyor's chosen photograph contain-fitted in it (an unchosen one
     never: it stays in the grid); a page 1 too full prints no frame and moves a chosen
     photograph to the grid; Word COM (FIRE_FORMAT_WORD=0 skips it): a picture inserted
     into the empty cell lands in it on page 1, resized and replaced, survives save and
     re-open, the page count unchanged
  C  the photograph pages: four equal slots from the page geometry, the sign-off rule, an
     incomplete last grid never padded with a duplicate, the running header and
     "Page X of Y" on every later page; declaration/sign-off before the appendix
The photo-count matrix (0 - 12 photos, Word == ReportLab) is test_fire_ila_final_format J.
Zero network / provider calls.
"""
from __future__ import annotations

if __name__ == '__main__':
    if __package__:
        from ._test_workspace import contain_legacy_test
    else:
        from _test_workspace import contain_legacy_test
    contain_legacy_test(__file__, __name__)


import copy
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.stdout.reconfigure(encoding="utf-8")
from tools import _report_quality_fixture as FX  # noqa: E402

TMP = Path(FX.tmpdir("fire_layout_"))
FX.offline(str(TMP))
from backend.api import report as R  # noqa: E402

CHECKS, FAILS = 0, []
MM = 72 / 25.4
RED = 0xC00000
# the instructed wording, verbatim: a later edit of the constant is caught here
EXACT = ("Based on our physical inspection and preliminary verification, the underwriters are advised to "
         "maintain a precautionary reserve of Rs. [To Be Filled By User] at this stage, subject to the policy "
         "terms and revision on receipt of the required documents.")


def ok(cond, msg):
    global CHECKS
    CHECKS += 1
    print(("  ok   " if cond else "  FAIL ") + msg)
    if not cond:
        FAILS.append(msg)


def section(title, fn):
    print("\n" + title)
    try:
        fn()
    except Exception as e:                          # a crash is a failure, never a pass
        import traceback
        traceback.print_exc()
        ok(False, "%s crashed: %s: %s" % (title, type(e).__name__, e))


def with_amount(amount):
    return EXACT.replace("Rs. [To Be Filled By User]", amount)


def photos(n, tag="P"):
    from PIL import Image, ImageDraw
    sizes = [(1600, 1200), (1200, 1600), (1000, 1000), (2000, 800), (900, 1600)]
    out = []
    for i in range(n):
        w, h = sizes[i % len(sizes)]
        p = TMP / "photos" / ("%s%02d_%dx%d.jpg" % (tag, i + 1, w, h))
        if not p.exists():
            p.parent.mkdir(parents=True, exist_ok=True)
            im = Image.new("RGB", (w, h), (70 + 30 * (i % 5), 140, 200 - 25 * (i % 5)))
            ImageDraw.Draw(im).rectangle([0, 0, w - 1, h - 1], outline=(255, 0, 0), width=12)
            im.save(p, "JPEG", quality=80)
        out.append(str(p))
    return out


def report(over=None, ph=(), p1=None, drop=()):
    f = copy.deepcopy(FX.FIRE_FIELDS)
    for k, v in FX.FIRE_NARRATIVE.items():
        f[k] = v if isinstance(v, str) else json.dumps(v)
    for k in drop:
        f.pop(k, None)
    f.update(over or {})
    return {"department": "Fire", "report_type": "ILA", "sub_type": "Fire", "case_id": "LAY",
            "raw_fields": R._apply_fmt(f), "field_provenance": copy.deepcopy(FX.FIRE_PROV),
            "photo_paths": list(ph), "header_overrides": {"page1_photo": p1} if p1 else {}, "sections": {}}


def sec(m, key):
    return next((s for s in m["sections"] if s and s.get("key") == key), None)


def claim(m):
    return {r["label"]: r["value"] for r in sec(m, "claim_details")["rows"]}


def render(rep, tag):
    d = Path(R._render_docx(copy.deepcopy(rep), "LAY"))
    p = Path(R._render_pdf(copy.deepcopy(rep), "LAY"))
    dd, pp = TMP / (tag + ".docx"), TMP / (tag + ".pdf")
    d.replace(dd)
    p.replace(pp)
    return dd, pp


def docx_provision_runs(path):
    """(text, red?) of each run of the paragraph holding the reserve sentence."""
    import docx
    for p in docx.Document(str(path)).element.body.iter(
            "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}p"):
        from docx.text.paragraph import Paragraph
        para = Paragraph(p, None)
        if "precautionary reserve" in para.text:
            return [(r.text, r.font.color is not None and r.font.color.rgb is not None
                     and str(r.font.color.rgb) == "C00000") for r in para.runs]
    return []


def pdf_provision_spans(path):
    """(text, red?) of each span of the PDF block holding the reserve sentence."""
    import fitz
    with fitz.open(str(path)) as doc:
        for pg in doc:
            for b in pg.get_text("dict")["blocks"]:
                spans = [s for ln in b.get("lines", []) for s in ln["spans"]]
                if "precautionary reserve" in " ".join(s["text"] for s in spans):
                    return [(s["text"], s["color"] == RED) for s in spans]
    return []


def red_ok(parts, amount_slot=True):
    red = "".join(t for t, r in parts if r).strip()
    black = "".join(t for t, r in parts if not r)
    if amount_slot:
        return red == "[To Be Filled By User]" and "Rs." in black and "To Be Filled" not in black
    return not red


# ═══ A provision ═════════════════════════════════════════════════════════════
def a():
    m = R.compose_fire_ila(report())
    ok(sec(m, "provision")["paras"] == [EXACT] and R.FIRE_PROVISION_TEXT.format(
        amount="Rs. " + R._FIRE_SLOT) == EXACT, "A1 the provision is the instructed sentence, verbatim")
    txt = sec(m, "provision")["paras"][0]
    cd = claim(m)
    ok(cd["LOSS CLAIMED"] == "Rs. 10,40,00,000" and "10,40,00,000" not in txt and "13,60,00,000" not in txt
       and "Sum Insured" not in txt and "estimat" not in txt.lower() and "Insured" not in txt,
       "A2 no claimed amount, no Sum Insured, no item description in the provision paragraph")
    labels = [r["label"] for r in sec(m, "claim_details")["rows"]]
    ok(labels[-2:] == ["LOSS CLAIMED", "PROVISION AMOUNT"] and cd["PROVISION AMOUNT"] == R.FIRE_USER_FILL,
       "A3 LOSS CLAIMED and PROVISION AMOUNT stay the last Claim Details rows (the reserve slot red): %r" % labels[-2:])
    for name, over, drop in (("theft (non-physical)", {"cause_of_loss_brief": "Theft of cash from the safe"}, ()),
                             ("no estimate on record", {}, ("md_intimated_loss",)),
                             ("a schedule summary", {"policy_particulars": json.dumps({"primary": {
                                 "coverage_schedule": [{"coverage": "Fire", "description": "Fire", "amount": 1000000,
                                                        "figure": "10,00,000", "effective_date": "",
                                                        "entry_role": "base_schedule_entry",
                                                        "location_reference": True, "page": 1}],
                                 "total_si": None, "items": [], "excess": []}})}, ())):
        mv = R.compose_fire_ila(report(over, drop=drop))
        ok(sec(mv, "provision")["paras"] == [EXACT], "A4 %s: the same instructed sentence" % name)
    # the reserve the surveyor enters replaces the slot, in both places, never computed
    m2 = R.compose_fire_ila(report({"fire_provision_amount": "150000"}))
    ok(sec(m2, "provision")["paras"] == [with_amount("Rs. 1,50,000")] and claim(m2)["PROVISION AMOUNT"] == "Rs. 1,50,000",
       "A5 an entered reserve prints instead of the slot: %r" % sec(m2, "provision")["paras"])
    m3 = R.compose_fire_ila(report({"fire_provision_amount": "To be decided"}))
    ok(sec(m3, "provision")["paras"] == [EXACT], "A6 a reserve with no figure is no amount: the slot stays")
    # red in the artifacts: only the slot
    d0, p0 = render(report(), "a_blank")
    ok(red_ok(docx_provision_runs(d0)), "A7 DOCX: only '[To Be Filled By User]' is red: %r" % docx_provision_runs(d0))
    ok(red_ok(pdf_provision_spans(p0)), "A7 PDF: only '[To Be Filled By User]' is red: %r" % pdf_provision_spans(p0))
    ok(FX.flat(EXACT) in FX.flat(FX.docx_text(d0)) and FX.flat(EXACT) in FX.flat(FX.pdf_text(p0)),
       "A7 DOCX and PDF print the instructed sentence")
    d1, p1 = render(report({"fire_provision_amount": "2,75,000"}), "a_amount")
    want = FX.flat(with_amount("Rs. 2,75,000"))
    ok(want in FX.flat(FX.docx_text(d1)) and want in FX.flat(FX.pdf_text(p1))
       and red_ok(docx_provision_runs(d1), False) and red_ok(pdf_provision_spans(p1), False),
       "A8 DOCX and PDF print the entered reserve, nothing red in the sentence")
    # the Builder offers the reserve as its own field (the Fire editor's Claim Details)
    sys.path.insert(0, str(ROOT / "frontend"))
    from views.report import schema as SCH
    ok("fire_provision_amount" in [k for k, _ in SCH.fire_field_sections()["1. CLAIM DETAILS"]]
       and "fire_provision_text" in R.FIRE_DERIVED_KEYS,
       "A9 the Report Builder edits the reserve (Claim Details) and the paragraph (a derived field)")


def a_real():
    case = FX.fire_case()
    h = FX.Harness(case, "zqx_layout_reserve")
    h.prepare_narrative()
    calls = len(case["router"].calls)
    handed = h.handed()
    ok(handed.get("fire_provision_text") == EXACT, "A10 SCREEN: the Builder is handed the instructed sentence")
    rep1 = h.generate(dict(handed, fire_provision_amount="2,50,000"))
    prov1 = sec(rep1["fire_ila"], "provision")["paras"]
    ok(prov1 == [with_amount("Rs. 2,50,000")] and claim(rep1["fire_ila"])["PROVISION AMOUNT"] == "Rs. 2,50,000",
       "A11 a reserve typed in the Builder prints in the paragraph and the Claim Details row: %r" % prov1)
    d, p = h.render(rep1)
    ok(FX.flat(with_amount("Rs. 2,50,000")) in FX.flat(FX.docx_text(d))
       and FX.flat(with_amount("Rs. 2,50,000")) in FX.flat(FX.pdf_text(p)), "A11 ... in DOCX and PDF")
    rep1b = h.generate(dict(handed, fire_provision_amount="2,50,000"))
    ok(sec(rep1b["fire_ila"], "provision")["paras"] == prov1, "A12 a second generation never overwrites the reserve")
    rep2 = h.generate(dict(handed, fire_provision_amount="300000"))
    ok(sec(rep2["fire_ila"], "provision")["paras"] == [with_amount("Rs. 3,00,000")],
       "A13 edit 2 replaces edit 1 (the untouched paragraph follows the reserve)")
    own = ("Based on our physical inspection and preliminary verification, the underwriters are advised to maintain "
           "a precautionary reserve of Rs. 4,00,000 at this stage, pending the repairer's estimate.")
    rep3 = h.generate(dict(handed, fire_provision_amount="300000", fire_provision_text=own))
    srcs = {x["field"]: x["source"] for x in rep3["fire_ila"]["provenance"]}
    ok(sec(rep3["fire_ila"], "provision")["paras"] == [own] and srcs.get("Provision Amount paragraph") == "USER",
       "A14 the surveyor's own provision paragraph prints verbatim (USER provenance)")
    # the Builder's page-1 photograph choice (Photos tab -> header_overrides) on the real path
    ph = photos(2, "R")
    rep4 = h.generate(dict(handed), header={"page1_photo": ph[1]}, photo_paths=ph)
    d4, p4 = h.render(rep4)
    fd4 = frame_docx(d4)
    ok(rep4["fire_ila"]["page1"].get("photo") == ph[1] and fd4 and fd4["drawings"] == 1
       and len(frame_pdf(p4)["photos"]) == 1,
       "A16 the Builder's page-1 photo choice reaches the frame in DOCX and PDF (real path)")
    ok(len(case["router"].calls) == calls, "A15 GET + generation + DOCX / PDF made no provider call")


# ═══ B page-1 frame ══════════════════════════════════════════════════════════
def frame_docx(path):
    """The page-1 frame table (the table after the POLICY TYPE & NO. box) as facts."""
    import docx
    from docx.oxml.ns import qn
    d = docx.Document(str(path))
    tabs = d.tables
    box_i = next(i for i, t in enumerate(tabs) if "POLICY TYPE & NO." in "".join(
        x.text or "" for x in t._tbl.iter(qn("w:t"))))
    if box_i + 1 >= len(tabs):
        return None
    t = tabs[box_i + 1]
    tr = t.rows[0]._tr
    hs = [h for h in tr.trPr.findall(qn("w:trHeight"))] if tr.trPr is not None else []
    tc = tr.find(qn("w:tc"))
    b = tc.tcPr.find(qn("w:tcBorders")) if tc.tcPr is not None else None
    sides = {s: (b.find(qn("w:" + s)).get(qn("w:val")) if b is not None and b.find(qn("w:" + s)) is not None
                 else None) for s in ("top", "left", "bottom", "right")}
    lay = t._tbl.tblPr.find(qn("w:tblLayout"))
    # the frame is still in the page-1 section (before the first section break)
    body = list(d.element.body)
    sect_at = next(i for i, e in enumerate(body) if e.tag == qn("w:p") and e.find(".//" + qn("w:sectPr")) is not None)
    return {"rows": len(t.rows), "cols": len(t.columns),
            "height_mm": round(int(hs[0].get(qn("w:val"))) / 1440 * 25.4, 1) if hs else None,
            "exact": bool(hs) and hs[0].get(qn("w:hRule")) == "exact",
            "cant_split": tr.trPr is not None and tr.trPr.find(qn("w:cantSplit")) is not None,
            "width_mm": round(int(t._tbl.tblGrid.findall(qn("w:gridCol"))[0].get(qn("w:w"))) / 1440 * 25.4, 1),
            "fixed": lay is not None and lay.get(qn("w:type")) == "fixed", "borders": sides,
            "paras": len(list(tc.iter(qn("w:p")))), "text": "".join(x.text or "" for x in tc.iter(qn("w:t"))),
            "drawings": len(list(tc.iter(qn("w:drawing")))),
            "extent": [(int(e.get("cx")), int(e.get("cy"))) for e in tc.iter(
                "{http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing}extent")],
            "page1": body.index(t._tbl) < sect_at,
            # the header banner is anchored in the body's first paragraph, the footer banner
            # in the page-1 footer
            "banners": (sum(len(list(e.iter(qn("w:drawing")))) for e in body[:body.index(tabs[0]._tbl)]),
                        len(list(d.sections[0].first_page_footer._element.iter(qn("w:drawing")))))}


def frame_pdf(path):
    """Page 1 of a PDF: the frame's bbox (vector lines under the identification text),
    the photographs inside it, the banner images and the page-1 text."""
    import fitz
    with fitz.open(str(path)) as doc:
        pg = doc[0]
        low = max(b[3] for b in pg.get_text("blocks") if b[4].strip())
        # the frame's own tall border segments (Word draws each side apart; ReportLab a box)
        rs = [x["rect"] for x in pg.get_drawings() if x["rect"].height / MM >= R.FIRE_P1_PHOTO_MIN_MM - 2]
        imgs = [tuple(v / MM for v in r) for im in pg.get_images(full=True) for r in pg.get_image_rects(im[0])]
        text = pg.get_text()
    fr = (tuple(v / MM for v in (min(r.x0 for r in rs), min(r.y0 for r in rs), max(r.x1 for r in rs),
                                 max(r.y1 for r in rs))) if rs else None)
    banners = [r for r in imgs if r[2] - r[0] > 205]
    return {"frame": fr, "low": low / MM, "banners": banners, "text": text,
            "photos": [r for r in imgs if r[2] - r[0] <= 205]}


def b():
    ph = photos(3, "B")
    # B1 no photo chosen (photographs in the report): an EMPTY frame; every photo stays in the grid
    d, p = render(report(ph=ph), "b_empty")
    fd, fp = frame_docx(d), frame_pdf(p)
    ok(fd and fd["rows"] == fd["cols"] == 1 and fd["exact"] and fd["cant_split"] and fd["fixed"]
       and fd["page1"] and fd["height_mm"] >= R.FIRE_P1_PHOTO_MIN_MM and abs(fd["width_mm"] - 186) < 0.5,
       "B1 DOCX: one fixed-width (186 mm) cell of exact height on page 1, never split: %s" % fd)
    ok(fd and set(fd["borders"].values()) == {"single"} and fd["paras"] == 1 and not fd["text"].strip()
       and fd["drawings"] == 0,
       "B2 DOCX: bordered on four sides, ONE empty paragraph, no text / icon / picture")
    ok(fd and fd["banners"][0] >= 1 and fd["banners"][1] >= 1, "B3 DOCX: the page-1 header and footer banners kept")
    fr = fp["frame"]
    top_banner = min(fp["banners"], key=lambda r: r[1])
    foot_banner = max(fp["banners"], key=lambda r: r[3])
    ok(fr and fr[2] - fr[0] >= 185 and fr[3] - fr[1] >= R.FIRE_P1_PHOTO_MIN_MM and fr[0] >= 11.5 and fr[2] <= 198.5
       and fr[1] >= fp["low"] - 0.5 and fr[3] < foot_banner[1] - 5 and not fp["photos"],
       "B4 PDF: the empty bordered frame under the identification block, inside the margins, clear of the "
       "footer banner: %s (footer top %.1f)" % (fr, foot_banner[1]))
    for t in ("IMMEDIATE LOSS ADVICE REPORT", "(ISSUED WITHOUT PREJUDICE)", "INSURERS’ CLAIM NO.",
              "NAME OF THE INSURED", "POLICY TYPE & NO."):
        ok(t in fp["text"], "B5 PDF page 1 keeps %r" % t)
    ok(top_banner[1] < 1 and foot_banner[3] > 296, "B5 PDF page 1 keeps the full-bleed header and footer banners")
    import fitz
    with fitz.open(str(p)) as doc:
        n_grid = sum(len([r for im in pg.get_images(full=True) for r in pg.get_image_rects(im[0])
                          if 35 < r.width / MM < 205]) for pg in list(doc)[1:])
    ok(n_grid == 3, "B6 photographs nobody chose for page 1 stay in the grid (never auto-selected): %d" % n_grid)
    # B7 the surveyor's chosen photograph: in the frame, contain-fitted, not repeated in the grid
    d2, p2 = render(report(ph=ph, p1=ph[1]), "b_chosen")
    fd2, fp2 = frame_docx(d2), frame_pdf(p2)
    (cx, cy), = fd2["extent"]
    ok(fd2["drawings"] == 1 and abs((cx / cy) / (1200 / 1600) - 1) < 0.02
       and cy / 36000 <= fd2["height_mm"] - 2 * R.FIRE_PHOTO_PAD_MM + 0.2 and cx / 36000 <= 186,
       "B7 DOCX: the chosen photo in the frame, aspect kept, inside the cell")
    fr2, inside = fp2["frame"], fp2["photos"]
    ok(fr2 and len(inside) == 1 and fr2[0] <= inside[0][0] and inside[0][2] <= fr2[2] and fr2[1] <= inside[0][1]
       and inside[0][3] <= fr2[3] and abs((inside[0][2] - inside[0][0]) / (inside[0][3] - inside[0][1]) - 0.75) < 0.02,
       "B7 PDF: the chosen photo inside the frame, aspect kept: %s in %s" % (inside, fr2))
    with fitz.open(str(p2)) as doc:
        n2 = sum(len([1 for im in pg.get_images(full=True) for r in pg.get_image_rects(im[0])
                      if 35 < r.width / MM < 205]) for pg in list(doc)[1:])
    ok(n2 == 2, "B7 the page-1 photo is never repeated in the grid: %d grid photos" % n2)
    # B8 page 1 too full: no frame; a chosen photo moves to the grid, never lost
    rep = report(ph=ph, p1=ph[0])
    model = R.compose_fire_ila(copy.deepcopy(rep))
    model["page1"]["insurer_lines"] = ["Synthetic General Insurance Co. Ltd."] + [
        "Address line %d of a very long insurer address block" % i for i in range(1, 26)]
    rep.update(canonical_snapshot="layout-test", fire_ila=model)
    d3, p3 = render(rep, "b_full")
    ok(frame_docx(d3) is None or frame_docx(d3)["rows"] != 1 or not frame_docx(d3)["exact"],
       "B8 DOCX: page 1 too full -> no frame")
    with fitz.open(str(p3)) as doc:
        grid3 = sum(len([1 for im in pg.get_images(full=True) for r in pg.get_image_rects(im[0])
                         if 35 < r.width / MM < 205]) for pg in list(doc)[1:])
        p1_imgs = [1 for im in doc[0].get_images(full=True) for r in doc[0].get_image_rects(im[0])
                   if 35 < r.width / MM < 205]
    ok(grid3 == 3 and not p1_imgs, "B8 PDF: ... and the chosen photo prints first in the grid, never lost")
    import docx as _dx
    ok(len(_dx.Document(str(d3)).inline_shapes) >= 3, "B8 DOCX: every photo still printed")
    b_word(d)


def b_word(docx_path):
    """Word COM: the empty frame is a real picture cell."""
    if os.getenv("FIRE_FORMAT_WORD", "1") == "0":
        print("  skip Word COM (FIRE_FORMAT_WORD=0)")
        return
    try:
        import pythoncom
        import win32com.client
    except ImportError:
        print("  skip Word COM (pywin32 not installed)")
        return
    ph = photos(2, "W")
    pt = 25.4 / 72
    pythoncom.CoInitialize()
    try:
        w = win32com.client.DispatchEx("Word.Application")
    except Exception:
        print("  skip Word COM (Word not available)")
        return
    out = TMP / "word_edit"
    out.mkdir(exist_ok=True)
    try:
        w.Visible = False
        w.DisplayAlerts = 0
        doc = w.Documents.Open(str(Path(docx_path).resolve()), ReadOnly=False, AddToRecentFiles=False)
        pages0 = doc.ComputeStatistics(2)
        frame = next(doc.Tables(i) for i in range(1, doc.Tables.Count + 1)
                     if doc.Tables(i).Rows.Count == 1 and doc.Tables(i).Columns.Count == 1
                     and doc.Tables(i).Range.Information(3) == 1
                     and not doc.Tables(i).Range.Text.strip("\r\x07 "))
        cell = frame.Cell(1, 1)
        rng = cell.Range
        rng.Collapse(1)                                     # the cursor in the empty cell
        shp = rng.InlineShapes.AddPicture(FileName=ph[0], LinkToFile=False, SaveWithDocument=True)
        ok(bool(shp.Range.Information(12)) and shp.Range.Information(3) == 1
           and shp.Height <= frame.Rows(1).Height + 0.5 and shp.Width <= cell.Width + 0.5,
           "B9 Word: a picture inserted at the cursor lands IN the frame on page 1, fitted to the cell "
           "(%.0f x %.0f mm in %.0f x %.0f mm)" % (shp.Width * pt, shp.Height * pt, cell.Width * pt,
                                                   frame.Rows(1).Height * pt))
        shp.LockAspectRatio = -1
        shp.Width = shp.Width * 0.8                         # resized by the surveyor
        ok(doc.ComputeStatistics(2) == pages0 and shp.Range.Information(3) == 1,
           "B10 Word: resized, the report keeps its page count and the picture page 1")
        shp.Delete()
        rng = frame.Cell(1, 1).Range
        rng.Collapse(1)
        shp2 = rng.InlineShapes.AddPicture(FileName=ph[1], LinkToFile=False, SaveWithDocument=True)
        saved = out / "edited.docx"
        doc.SaveAs2(str(saved.resolve()), FileFormat=16)
        ok(shp2.Range.Information(3) == 1 and doc.ComputeStatistics(2) == pages0,
           "B11 Word: the picture replaced by another, saved")
        doc.Close(False)
        d2 = w.Documents.Open(str(saved.resolve()), ReadOnly=True, AddToRecentFiles=False)
        n = sum(1 for s in d2.InlineShapes if s.Range.Information(3) == 1 and s.Range.Information(12))
        pages1 = d2.ComputeStatistics(2)
        d2.Close(False)
        ok(n == 1 and pages1 == pages0, "B12 Word: re-opened, the inserted picture is in the frame on page 1")
    finally:
        w.Quit()


# ═══ C photograph pages ══════════════════════════════════════════════════════
def c():
    ok(R.FIRE_PHOTO_BODY_MM == 297 - R.FIRE_LATER_TOP_MM - 10 * R.REPORT_MARGIN_CM
       and R.FIRE_PHOTO_ROW_MM == (R.FIRE_PHOTO_BODY_MM - R.FIRE_PHOTO_HEAD_MM - 5) // 2
       and 2 * R.FIRE_PHOTO_ROW_MM + R.FIRE_PHOTO_HEAD_MM < R.FIRE_PHOTO_BODY_MM and R.FIRE_PHOTO_ROW_MM > 88,
       "C1 the slot height comes from the page geometry (%s mm body -> %s mm rows, was 88)" % (
           R.FIRE_PHOTO_BODY_MM, R.FIRE_PHOTO_ROW_MM))
    ok([R.fire_signoff_with_grid(n) for n in (1, 2, 3, 4)] == [True, True, False, False],
       "C2 the sign-off fits below a one-row last grid, never below a full one")
    import docx as _dx
    import fitz
    ph = photos(3, "C")
    d, p = render(report(ph=ph), "c_three")
    s1 = _dx.Document(str(d)).sections[1]
    ok(abs(s1.top_margin.mm - R.FIRE_LATER_TOP_MM) < 0.1 and abs(s1.bottom_margin.mm - 10 * R.REPORT_MARGIN_CM) < 0.1
       and abs(s1.page_height.mm - 297) < 0.1, "C3 DOCX pages 2+ use the geometry the slots are computed from")
    with fitz.open(str(p)) as doc:
        pages = [(pg.get_text(), [r for im in pg.get_images(full=True) for r in pg.get_image_rects(im[0])
                                  if 35 < r.width / MM < 205]) for pg in doc]
    grid_pages = [i for i, (_, rs) in enumerate(pages) if rs and i]
    ok(len(grid_pages) == 1 and len(pages[grid_pages[0]][1]) == 3,
       "C4 three photographs: one grid page, three images -- the empty fourth slot is never padded")
    last_text = pages[-1][0]
    all_text = "\n".join(t for t, _ in pages)
    ok("Issued Without Prejudice" not in last_text and grid_pages[0] == len(pages) - 1
       and all_text.index("Issued Without Prejudice") < all_text.index("PHOTOGRAPHS"),
       "C5 declaration/sign-off precede the appendix; no signature-only final page")
    ref = R.compose_fire_ila(report())["page1"]["ref_no"]
    n = len(pages)
    ok(all(ref in t and ("Page %d of %d" % (i + 1, n)) in t for i, (t, _) in enumerate(pages) if i),
       "C6 the running header and 'Page X of Y' on every later page, the sign-off page included")
    dx = _dx.Document(str(d))
    sign = next(pp for pp in dx.paragraphs if pp.text.strip() == "Issued Without Prejudice")
    ok(not sign.paragraph_format.page_break_before, "C7 DOCX: the sign-off flows with the declaration")
    ph2 = photos(2, "C2")
    d2, p2 = render(report(ph=ph2), "c_two")
    dx2 = _dx.Document(str(d2))
    sign2 = next(pp for pp in dx2.paragraphs if pp.text.strip() == "Issued Without Prejudice")
    with fitz.open(str(p2)) as doc:
        last2 = doc[-1]
        imgs2 = [r for im in last2.get_images(full=True) for r in last2.get_image_rects(im[0]) if 35 < r.width / MM < 205]
        txt2 = last2.get_text()
    ok(not sign2.paragraph_format.page_break_before and len(imgs2) == 2 and "Issued Without Prejudice" not in txt2,
       "C8 a one-row appendix follows the signed report without repeating its signature")


section("A provision amount", a)
section("A real path", a_real)
section("B page-1 photograph frame", b)
section("C photograph pages", c)
print("\nnetwork / provider calls: %d" % FX.NET["calls"])
ok(FX.NET["calls"] == 0, "zero network / provider calls")
print("\n%d checks, %d failed" % (CHECKS, len(FAILS)))
for f in FAILS:
    print("  FAILED: " + f)
sys.exit(1 if FAILS else 0)
