"""tools/test_dynamic_layout.py -- dynamic tables and fields can never damage the
report's formatting. Offline, the REAL Builder -> _generate_report_impl -> DOCX + PDF
path (tools/_report_quality_fixture), zero provider / network calls.

  D1 growth: Sum Insured 1 / 5 / 15 rows, Excess 1 / 3 / 6 rows, affected items
     1 / 5 / 10 / 30 rows -- every value prints in DOCX and PDF
  D2 field operations: custom field, custom section, rename, remove and RESTORE,
     long address / item / specification / narrative / Policy Purview / statement,
     several related policies
  D3 second edit: SI amount, excess wording, affected item, custom field, insurer
     address -- edit B prints, edit A never
  D4 FORMATTING INVARIANTS between the untouched report and the stressed one:
     DOCX page size + margins, default font, header / footer content, the width of
     every two-column section table, paragraph spacing; PDF page size, the section
     band's x-extent (margins + width) on every page, the fonts used, the running
     header / footer positions. Content may add rows and pages, nothing else.
"""

if __name__ == '__main__':
    if __package__:
        from ._test_workspace import contain_legacy_test
    else:
        from _test_workspace import contain_legacy_test
    contain_legacy_test(__file__, __name__)

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "frontend"))
sys.stdout.reconfigure(encoding="utf-8")

import _report_quality_fixture as FX                    # noqa: E402

TMP = FX.tmpdir("dynlayout_")
FX.offline(TMP)
import docx                                              # noqa: E402
import fitz                                              # noqa: E402
from backend.rag import affected_items as AI            # noqa: E402

CHECKS, FAILS = 0, []


def ok(cond, msg):
    global CHECKS
    CHECKS += 1
    print(("  ok   " if cond else "  FAIL ") + msg)
    if not cond:
        FAILS.append(msg)


def texts(H, rep):
    d, p = H.render(rep)
    return d, p, FX.flat(FX.docx_text(d)), FX.flat(FX.pdf_text(p))


# ── formatting fingerprints ─────────────────────────────────────────────────
def docx_shape(path):
    D = docx.Document(path)
    secs = [(round(s.page_width.cm, 2), round(s.page_height.cm, 2), round(s.left_margin.cm, 2),
             round(s.right_margin.cm, 2), round(s.top_margin.cm, 2), round(s.bottom_margin.cm, 2))
            for s in D.sections]
    normal = D.styles["Normal"].font
    hf = [(" ".join(p.text for p in s.header.paragraphs).strip(),
           " ".join(c.text for t in s.header.tables for r in t.rows for c in r.cells).strip(),
           len(s.footer.paragraphs)) for s in D.sections]
    two_col = sorted({tuple(round(c.width.cm, 2) for c in r.cells)
                      for t in D.tables for r in t.rows
                      if len(r.cells) == 2 and all(c.width for c in r.cells)
                      and len({id(c._tc) for c in r.cells}) == 2})
    spacing = {(p.paragraph_format.space_before, p.paragraph_format.space_after,
                p.paragraph_format.line_spacing) for p in D.paragraphs if p.text.strip()}
    return {"sections": secs, "font": (normal.name, normal.size), "header_footer": hf,
            "two_col_widths": two_col, "spacing": spacing}


def pdf_shape(path):
    with fitz.open(path) as d:
        sizes = {(round(p.rect.width), round(p.rect.height)) for p in d}
        bands = set()
        fonts = set()
        foot = set()
        for i, p in enumerate(d):
            for it in p.get_drawings():
                f = it.get("fill")
                if f and it["rect"].height > 6 and f[2] > f[0] + 0.15 and f[0] < 0.3:   # navy bands
                    bands.add((round(it["rect"].x0), round(it["rect"].x1)))
            for b in p.get_text("dict")["blocks"]:
                for ln in b.get("lines", []):
                    for sp in ln["spans"]:
                        fonts.add(sp["font"])
                        if re.match(r"Page \d+ of \d+", sp["text"].strip()):
                            foot.add(round(sp["bbox"][1]))
    return {"sizes": sizes, "bands": bands, "fonts": fonts, "footer_y": foot}


def compare(dept, base_d, base_p, d, p):
    a, b = docx_shape(base_d), docx_shape(d)
    ok(a["sections"] == b["sections"], "D4 %s DOCX page size + margins unchanged" % dept)
    ok(a["font"] == b["font"], "D4 %s DOCX global font unchanged" % dept)
    ok([x[:2] for x in a["header_footer"]] == [x[:2] for x in b["header_footer"]]
       and [x[2] for x in a["header_footer"]] == [x[2] for x in b["header_footer"]],
       "D4 %s DOCX header / footer unchanged" % dept)
    ok(set(b["two_col_widths"]) <= set(a["two_col_widths"]) | {()},
       "D4 %s DOCX section tables keep their column widths %s" % (dept, sorted(set(b["two_col_widths"])
                                                                            - set(a["two_col_widths"]))))
    ok(b["spacing"] <= a["spacing"], "D4 %s DOCX paragraph spacing unchanged %s"
       % (dept, list(b["spacing"] - a["spacing"])[:3]))
    x, y = pdf_shape(base_p), pdf_shape(p)
    ok(x["sizes"] == y["sizes"], "D4 %s PDF page size unchanged" % dept)
    ok(y["bands"] <= x["bands"], "D4 %s PDF section bands keep margins + width %s" % (dept, y["bands"] - x["bands"]))
    ok(y["fonts"] <= x["fonts"] | {"Helvetica-Bold", "Helvetica-BoldOblique"},
       "D4 %s PDF fonts unchanged %s" % (dept, y["fonts"] - x["fonts"]))
    ok(y["footer_y"] <= x["footer_y"], "D4 %s PDF footer position unchanged" % dept)


LONG = ("The insured's premises, a two-storey pucca building with a rear godown and a front "
        "showroom, were inspected bay by bay and every affected area was photographed. ") * 6
LONG_ADDR = ("Unit No. 14, Third Floor, Qz Industrial Estate Phase II, Opposite Qz Bus Depot, "
             "Near Qz Railway Crossing, Qzpur Road, Qzabad District, Qzstate 400099")


def items(n):
    return [{"item": f"Qz Item {i + 1:02d} {'CCTV Camera' if i % 2 else 'Rack'}",
             "specification": "Dome 2 MP" if i % 3 else "", "quantity": f"{i + 1} Nos." if i % 4 else "",
             "condition": "Cracked" if i % 5 == 0 else "", "location": "", "category": ""}
            for i in range(n)]


# ═══ Fire ═══════════════════════════════════════════════════════════════════
print("Fire ILA")
from views.report import policy as POL                  # noqa: E402
HF = FX.Harness(FX.fire_case(), "zqx_dyn_fire")
HF.prepare_narrative()
H0 = HF.handed()
base = HF.generate(dict(H0))
bd, bp, bdt, bpt = texts(HF, base)
si0, ex0 = POL.json_rows(H0["fire_si_rows"]), POL.json_rows(H0["fire_excess_rows"])

for n in (1, 5, 15):
    rows = [dict(si0[0], description=f"QZSI{i:02d} Building Block", amount=f"{i + 1},00,000")
            for i in range(n)]
    rep = HF.generate(dict(H0, fire_si_rows=json.dumps(rows)))
    d, p, dt, pt = texts(HF, rep)
    ok(all(f"QZSI{i:02d}" in dt and f"QZSI{i:02d}" in pt for i in range(n)), "D1 Fire SI %d rows print" % n)
    if n == 15:
        compare("Fire SI x15", bd, bp, d, p)
for n in (1, 3, 6):
    rows = [dict(ex0[0], claim_type=f"QZEX{i} Section", text=f"QZEXTEXT{i} 5% of claim, minimum Rs. {i + 1},000")
            for i in range(n)]
    rep = HF.generate(dict(H0, fire_excess_rows=json.dumps(rows)))
    d, p, dt, pt = texts(HF, rep)
    ok(all(f"QZEXTEXT{i}" in dt and f"QZEXTEXT{i}" in pt for i in range(n)), "D1 Fire Excess %d rows print" % n)
for n in (1, 5, 10, 30):
    rep = HF.generate(dict(H0, **{AI.ROWS_KEY: AI.dumps(items(n))}))
    d, p, dt, pt = texts(HF, rep)
    ok(all(f"Qz Item {i + 1:02d}" in dt and f"Qz Item {i + 1:02d}" in pt for i in range(n)),
       "D1 Fire affected items %d rows print" % n)

# D2 + D4: one heavily stressed report
stress = dict(H0, **{AI.ROWS_KEY: AI.dumps(items(30))})
stress.update({
    "insured": "M/s. Synthetic Motors Pvt. Ltd.\n" + LONG_ADDR,
    "fire_circumstances": LONG + "QZLONGNARR.",
    "fire_pp_cause": LONG + "QZLONGPURVIEW.",
    "fire_eyewitness": LONG + "QZLONGSTATEMENT.",
    "fire_related_policies": "\n\n".join(f"QZRELATED{i} Standard Fire Policy QZ/REL/{i}, a separate cover "
                                         "for the same premises, subject to confirmation." for i in range(4)),
    "fire_si_rows": json.dumps([dict(si0[0], description=f"QZSI{i:02d} Block", amount=f"{i + 1},00,000")
                                for i in range(15)]),
    "fire_excess_rows": json.dumps([dict(ex0[0], claim_type=f"QZEX{i}", text=f"QZEXTEXT{i} Rs. 5,000")
                                    for i in range(6)]),
    "_label_fire_type_of_shop": "QZRENAMED TYPE",
})
extra = dict(custom_fields={"1. CLAIM DETAILS": [{"key": "custom_1_qz", "label": "QZ CUSTOM",
                                                  "value": "QZCUSTOMVALUE"}]},
             custom_sections=[{"id": "qz", "name": "QZ EXTRA SECTION",
                               "rows": [{"label": "QZ Row", "value": "QZSECTIONVALUE " + LONG}]}],
             deleted_fields={"3. REPORT NARRATIVE": ["fire_nature_extent"]})
rep = HF.generate(stress, None, **extra)
d, p, dt, pt = texts(HF, rep)
for mk in ("QZLONGNARR", "QZLONGPURVIEW", "QZCUSTOMVALUE",
           "QZSECTIONVALUE", "QZRENAMED TYPE", "Qzstate 400099", "Qz Item 30"):
    ok(mk in dt and mk in pt, "D2 Fire stressed: %s prints in DOCX and PDF" % mk)
ok("NATURE & EXTENT OF DAMAGE" not in pt and "NATURE & EXTENT OF DAMAGE" not in dt,
   "D2 Fire a removed section does not print")
compare("Fire stressed", bd, bp, d, p)
rep = HF.generate(dict(H0))                               # RESTORE: nothing deleted any more
d, p, dt, pt = texts(HF, rep)
ok("NATURE & EXTENT OF DAMAGE" in pt and "NATURE & EXTENT OF DAMAGE" in dt, "D2 Fire a restored section prints again")

# D3 second edit
for a_, b_ in (("QzFirstA", "QzSecondB"),):   # case-stable markers (SI rows restyle shouting)
    for nm, mk in (("SI amount", lambda v: dict(H0, fire_si_rows=json.dumps(
                        [dict(si0[0], description=v + " Stock", amount="7,77,000")]))),
                   ("excess", lambda v: dict(H0, fire_excess_rows=json.dumps(
                        [dict(ex0[0], text=v + " 5% of claim")]))),
                   ("affected item", lambda v: dict(H0, **{AI.ROWS_KEY: AI.dumps(
                        [dict(items(1)[0], item=v + " Door")])})),
                   ("insurer address", lambda v: dict(H0, insurer="Synthetic General Insurance Co. Ltd.\n"
                                                      + v + " Tower, New Delhi 110001"))):
        rep = HF.generate(mk(a_))
        rep = HF.generate(mk(b_))
        d, p, dt, pt = texts(HF, rep)
        ok(b_ in dt and b_ in pt and a_ not in dt + pt, "D3 Fire %s: edit B prints, edit A never" % nm)
    for v in (a_, b_):
        rep = HF.generate(dict(H0), None, custom_fields={"1. CLAIM DETAILS": [
            {"key": "custom_1_qz", "label": "QZ CUSTOM", "value": v + " value"}]})
    d, p, dt, pt = texts(HF, rep)
    ok(b_ in dt and b_ in pt and a_ not in dt + pt, "D3 Fire custom field: edit B prints, edit A never")

# ═══ Engineering ════════════════════════════════════════════════════════════
for rtype in ("ILA", "FSR"):
    print("\nEngineering %s" % rtype)
    HE = FX.Harness(FX.eng_case(rtype), "zqx_dyn_eng_" + rtype.lower())
    HE.prepare_narrative()
    E0 = HE.handed()
    base = HE.generate(dict(E0))
    bd, bp, bdt, bpt = texts(HE, base)
    sir = json.loads(E0["si_ai_rows"])
    tmpl = next((r for r in sir if str(r.get("amount") or "").strip()), sir[-1])
    for n in (1, 5, 15):
        rows = [dict(tmpl, description=f"QZESI{i:02d} Turbine", amount=f"{i + 1},00,00,000", selected=True,
                     sl_no=str(i + 1)) for i in range(n)]
        rep = HE.generate(dict(E0, si_ai_rows=json.dumps(rows)))
        d, p, dt, pt = texts(HE, rep)
        ok(all(f"QZESI{i:02d}" in dt and f"QZESI{i:02d}" in pt for i in range(n)),
           "D1 Eng %s SI %d rows print" % (rtype, n))
        if n == 15:
            compare("Eng %s SI x15" % rtype, bd, bp, d, p)
    for n in (1, 3, 6):
        txt = "\n".join(f"• QZEEX{i} 5% of claim subject to minimum Rs. {i + 1},00,000" for i in range(n))
        rep = HE.generate(dict(E0, policy_excess=txt, deductible_excess=txt))
        d, p, dt, pt = texts(HE, rep)
        ok(all(f"QZEEX{i}" in dt and f"QZEEX{i}" in pt for i in range(n)), "D1 Eng %s Excess %d rows" % (rtype, n))
    for n in (1, 5, 10, 30):
        rep = HE.generate(dict(E0, **{AI.ROWS_KEY: AI.dumps(items(n))}))
        d, p, dt, pt = texts(HE, rep)
        ok(all(f"Qz Item {i + 1:02d}" in dt and f"Qz Item {i + 1:02d}" in pt for i in range(n)),
           "D1 Eng %s affected items %d rows print" % (rtype, n))
    stress = dict(E0, **{AI.ROWS_KEY: AI.dumps(items(30))})
    stress.update({"insured": "M/s. Synthetic Windpower Ltd.\n" + LONG_ADDR,
                   "si_ai_rows": json.dumps([dict(tmpl, description=f"QZESI{i:02d} Turbine",
                                                  amount=f"{i + 1},00,00,000", selected=True)
                                             for i in range(15)]),
                   "_label_policy_period": "QZERENAMED Period"})
    if rtype == "ILA":
        stress["ila_occurrence"] = E0["ila_occurrence"] + "\n• " + LONG + "QZELONGOBS."
    else:
        stress["observation_and_findings"] = "• " + LONG + "QZELONGOBS."
    rep = HE.generate(stress, None, custom_fields={"6. LOSS DETAILS": [
        {"key": "custom_6_qz", "label": "QZ E CUSTOM", "value": "QZECUSTOMVALUE"}]},
        deleted_fields={"9. SURVEY PARTICULARS": ["held_in_presence_of"]})
    d, p, dt, pt = texts(HE, rep)
    for mk in ("QZELONGOBS", "QZECUSTOMVALUE", "QZERENAMED Period", "Qzstate 400099", "QZESI14", "Qz Item 30"):
        ok(mk in dt and mk in pt, "D2 Eng %s stressed: %s prints" % (rtype, mk))
    compare("Eng %s stressed" % rtype, bd, bp, d, p)
    for nm, mk in (("affected item", lambda v: dict(E0, **{AI.ROWS_KEY: AI.dumps(
                        [dict(items(1)[0], item=v + " Converter")])})),
                   ("SI amount", lambda v: dict(E0, si_ai_rows=json.dumps(
                        [dict(tmpl, description=v + " Turbine", amount="9,99,000", selected=True)])))):
        HE.generate(mk("QZEFIRSTA"))
        rep = HE.generate(mk("QZESECONDB"))
        d, p, dt, pt = texts(HE, rep)
        ok("QZESECONDB" in dt and "QZESECONDB" in pt and "QZEFIRSTA" not in dt + pt,
           "D3 Eng %s %s: edit B prints, edit A never" % (rtype, nm))

ok(FX.NET["calls"] == 0, "zero provider / network calls")
print("\ndynamic layout: %d checks, %d failed" % (CHECKS, len(FAILS)))
sys.exit(1 if FAILS else 0)
