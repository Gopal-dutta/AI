"""tools/test_affected_items_table.py -- the FULL-WIDTH dynamic AFFECTED ITEMS table, offline.

Zero provider / network calls (tools/_report_quality_fixture poisons every edge).
  T1 the canonical row model + column choice (2 / 3 / 4 / 5 columns, chosen once)
  T2 missing cells print '—'; nothing invented; 'not quantified' kept as written
  T3 legacy bullet text converted conservatively (no fact lost, groups kept)
  T4 the observation inventory moves to the table (drop_inventory)
  T5 the REAL path, Fire ILA + Engineering ILA + FSR: Builder table == report rows ==
     PDF == DOCX, for 1 / 2 / 5 / 10 / 30 rows with mixed data; first and second
     edit; added and removed rows; long cells; acronyms
  T6 layout: the table spans the full content width (PDF + DOCX), DOCX a top-level
     table with autofit off, every cell sized, the header rows marked to repeat and no
     fixed row height; 30 rows continue onto the next page with the header repeated
"""

if __name__ == '__main__':
    if __package__:
        from ._test_workspace import contain_legacy_test
    else:
        from _test_workspace import contain_legacy_test
    contain_legacy_test(__file__, __name__)

import copy
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))
sys.stdout.reconfigure(encoding="utf-8")

import _report_quality_fixture as FX                    # noqa: E402

TMP = FX.tmpdir("aitable_")
FX.offline(TMP)
from backend.rag import affected_items as AI            # noqa: E402

CHECKS, FAILS = 0, []


def ok(cond, msg):
    global CHECKS
    CHECKS += 1
    print(("  ok   " if cond else "  FAIL ") + msg)
    if not cond:
        FAILS.append(msg)


def R(item, spec="", qty="", cond="", loc="", cat=""):
    return {"item": item, "specification": spec, "quantity": qty, "condition": cond,
            "location": loc, "category": cat}


print("T1. Columns, chosen once")
C = AI.columns
ok(C([R("Door"), R("Rack")]) == ["sno", "item"], "T1 2 columns: names only")
ok(C([R("Door", spec="20 x 80 mm"), R("Rack")]) == ["sno", "item", "specification"], "T1 3 columns: + specification")
ok(C([R("Door", qty="1 No."), R("Rack")]) == ["sno", "item", "quantity"], "T1 3 columns: + quantity")
ok(C([R("Door", "20 x 80 mm", "1 No."), R("Rack")]) == ["sno", "item", "specification", "quantity"],
   "T1 4 columns")
ok(C([R("Door", "20 x 80 mm", "1 No.", "Cracked"), R("Rack")])
   == ["sno", "item", "specification", "quantity", "condition"], "T1 5 columns: + sourced condition")
ok(C([R("Door", qty="1", loc="Main entrance"), R("Rack", qty="2", loc="Rear godown")])
   == ["sno", "item", "quantity", "location"], "T1 location-driven fifth column (no condition, no spec)")
ok(C([R("Door", "20 x 80 mm", loc="Main entrance", cond="Cracked")])
   == ["sno", "item", "specification", "condition"], "T1 never a sixth: location folds into particulars")
ok(AI.cell(R("Door", "20 x 80 mm", loc="Main entrance"), "specification",
           ["sno", "item", "specification"]) == "Main entrance, 20 x 80 mm", "T1 'Main entrance, 20 x 80 mm'")
w4, w5 = AI.widths(["sno", "item", "specification", "quantity"]), AI.widths(
    ["sno", "item", "specification", "quantity", "condition"])
# design targets 8/32/42/18 and 7/27/32/14/20; S. No. floored at 9% (its header never
# wraps), the difference taken from Affected Item only
ok([round(x, 2) for x in w4] == [0.09, 0.31, 0.42, 0.18], "T1 four-column targets (S. No. floor 9%)")
ok([round(x, 2) for x in w5] == [0.09, 0.25, 0.32, 0.14, 0.2], "T1 five-column targets (S. No. floor 9%)")
ok(all(abs(sum(AI.widths(c)) - 1) < 1e-9 for c in (["sno", "item"], ["sno", "item", "quantity"])),
   "T1 every variant fills the width")
ok(len(AI.columns([R("x", "s", "q", "c", "l")])) <= 5, "T1 at most five columns")

print("\nT2. Missing cells, nothing invented")
tb = AI.table([R("Door", qty="1 No."), R("Rack"), R("Stock", qty="quantity not quantified")])
cells = [b["cells"] for b in tb["body"]]
ok(cells[1][2] == AI.DASH, "T2 a missing quantity prints '—' (never '1 No.' / Nil / N/A)")
ok(cells[2][2] == "quantity not quantified", "T2 'not quantified' kept as written")
ok([c[0] for c in cells] == ["1", "2", "3"], "T2 S. No. runs 1..n")
ok(AI.table([R("Door")])["columns"] == ["sno", "item"], "T2 no quantity anywhere -> no quantity column")
ok(tb["align"][0] == "center" and tb["align"][1] == "left", "T2 S. No. centred, item left")

print("\nT3. Legacy bullet text")
legacy = ("Glass Door, Wooden Rack\n• Glass Door (20 × 80 mm) — 1 No. (cracked)\n• Wooden Rack — 2 Nos.\n"
          "<b>Godown</b>\n• Atta — 125 kg (kept in rear godown)\n• Spices (assorted brands)\n"
          "◦ Make: Everest\n• Cartons — 33 Nos. (stacked), of which 3 Nos. totally damaged")
rows = AI.rows_from_text(legacy)
ok([r["item"] for r in rows] == ["Glass Door", "Wooden Rack", "Atta", "Spices", "Cartons"],
   "T3 items separated; the summary name line is not a row (its names are rows)")
ok(rows[0]["specification"] == "20 × 80 mm" and rows[0]["quantity"] == "1 No."
   and rows[0]["condition"] == "cracked", "T3 item / specification / quantity / condition separated")
ok(rows[2]["category"] == "Godown" and rows[2]["location"] == "kept in rear godown", "T3 group + location kept")
ok(rows[3]["specification"] == "assorted brands; Make: Everest", "T3 a sub-bullet joins its item's particulars")
ok(rows[4]["quantity"].startswith("33 Nos. (stacked), of which 3 Nos.") or "33 Nos." in json.dumps(rows[4]),
   "T3 a population with its subsets stays whole")
odd = AI.rows_from_text("Solar module 540 Wp, Make X; quantity 120 nos. as per the delivery challan")
ok(len(odd) == 1 and "Solar module 540 Wp" in odd[0]["item"] and "challan" in json.dumps(odd),
   "T3 an unstructured line stays whole in one cell (no guess, no loss)")
ok(AI.rows_from_text(AI.rows_to_text(rows)) == [dict(r, location="", specification=(
    "; ".join(x for x in (r["location"], r["specification"]) if x))) for r in rows],
   "T3 text round trip (location folds into particulars)")

print("\nT4. Observations are findings, not inventory")
kept, dropped = AI.drop_inventory([
    "The affected stock comprised pulses and flour in water-damaged condition.",
    "Items recorded include 30 kg arhar dal, 125 kg atta, 260 kg moong, 20 kg sattu and 104 pcs "
    "chilli powder. Watermarks reached about 2 ft on the walls."])
ok(kept == ["The affected stock comprised pulses and flour in water-damaged condition.",
            "Watermarks reached about 2 ft on the walls."] and len(dropped) == 1,
   "T4 the inventory sentence goes, every finding stays")

# ── T5 / T6: the real path ───────────────────────────────────────────────────
import docx                                              # noqa: E402
import fitz                                              # noqa: E402
from docx.oxml.ns import qn                              # noqa: E402

LONG_ITEM = "Variable Frequency Drive Panel with IGBT Power Stack, SCADA Interface and CCTV Feed " * 2
LONG_SPEC = "415 V AC, 3-phase, 50 Hz, 250 kW, IP54 enclosure, OEM part no. VFD-250-IGBT-7781, " * 3


def mixed(n):
    out = []
    for i in range(n):
        out.append(R(f"Item {i + 1:02d} CCTV Camera" if i % 3 == 0 else f"Item {i + 1:02d} Rack",
                     spec=("Dome 2 MP" if i % 2 == 0 else ""),
                     qty=(f"{i + 1} Nos." if i % 4 != 1 else ""),
                     cond=("Cracked" if i % 5 == 0 else "")))
    return out


def run(harness, handed, rows, tag):
    sent = dict(handed, **{AI.ROWS_KEY: AI.dumps(rows)})
    rep = harness.generate(sent)
    dx, pf = harness.render(rep)
    dtx, ptx = FX.flat(FX.docx_text(dx)), FX.flat(FX.pdf_text(pf))
    return rep, dx, pf, dtx, ptx


def cells_print(rows, dtx, ptx, fire=False):
    vals = [v for r in rows for v in (r["item"], r["specification"],
            "1 No." if fire and r["quantity"] == "1 Nos." else r["quantity"], r["condition"]) if v]
    return all(FX.flat(v)[:50] in ptx and FX.flat(v)[:50] in dtx for v in vals)


for dept, case, sid in (("Fire ILA", FX.fire_case(), "zqx_ait_fire"),
                        ("Engineering ILA", FX.eng_case("ILA"), "zqx_ait_eng"),
                        ("Engineering FSR", FX.eng_case("FSR"), "zqx_ait_fsr")):
    print("\nT5. %s" % dept)
    H = FX.Harness(case, sid)
    H.prepare_narrative()
    handed = H.handed()
    base = AI.rows_from_json(handed.get(AI.ROWS_KEY))
    ok(bool(base), "T5 %s the Builder is handed the table (%d rows)" % (dept, len(base)))
    rep = H.generate(dict(handed))
    raw = rep["raw_fields"]
    ok(AI.rows_from_json(raw.get(AI.ROWS_KEY) or handed.get(AI.ROWS_KEY)) == base,
       "T5 %s untouched: report rows == Builder rows" % dept)
    for n in (1, 2, 5, 10, 30):
        rows = mixed(n)
        rep, dx, pf, dtx, ptx = run(H, handed, rows, n)
        ok(cells_print(rows, dtx, ptx, fire=dept == "Fire ILA"),
           "T5 %s %d rows: every Builder cell prints (Fire singular count normalized)" % (dept, n))
        with fitz.open(pf) as d:
            pages = [p.get_text() for p in d]
        heads = sum(1 for t in pages if "Affected Item" in t and "S. No." in t)
        if n == 30:
            ok(heads >= 2, "T6 %s 30 rows continue on the next page, header repeated (%d pages)" % (dept, heads))
            D = docx.Document(dx)
            items_tbls = [t for t in D.tables if t.rows and "S. No." in "".join(
                c.text for r in t.rows[:2] for c in r.cells)]
            ok(len(items_tbls) == 1, "T6 %s DOCX: the items table is TOP-LEVEL" % dept)
            t = items_tbls[0]
            ok(t._tbl.tblPr.find(qn("w:tblLayout")) is not None or t.autofit is False,
               "T6 %s DOCX: autofit off" % dept)
            hdr_rows = [r for r in t.rows if r._tr.trPr is not None
                        and r._tr.trPr.find(qn("w:tblHeader")) is not None]
            ok(len(hdr_rows) == 2, "T6 %s DOCX: label + column header repeat on every page" % dept)
            # Fire ILA's short rows now stay whole; the other profiles retain
            # their previous flow. Oversized Fire rows are tested separately.
            no_height = all(r._tr.trPr is None or r._tr.trPr.find(qn("w:trHeight")) is None for r in t.rows)
            split_rule = (all(r._tr.trPr.find(qn("w:cantSplit")) is not None for r in t.rows[2:])
                          if dept == "Fire ILA" else
                          all(r._tr.trPr is None or r._tr.trPr.find(qn("w:cantSplit")) is None for r in t.rows))
            ok(no_height and split_rule, "T6 %s DOCX: no fixed heights; profile-specific short-row flow" % dept)
            prev_el, next_el = t._tbl.getprevious(), t._tbl.getnext()
            ok(prev_el is not None and prev_el.tag == qn("w:p") and next_el is not None
               and next_el.tag == qn("w:p"),
               "T6 %s DOCX: a paragraph on each side (Word merges touching tables, and a "
               "merged header never repeats)" % dept)
            wsum = sum(c.width.cm for c in t.rows[1].cells)
            ok(abs(wsum - 18.6) < 0.1, "T6 %s DOCX: full content width (%.2f cm)" % (dept, wsum))
            with fitz.open(pf) as d:
                # the column header's fill (#e8eef5) against the widest section band
                fills = [(pi, it) for pi, p in enumerate(d) for it in p.get_drawings()
                         if it.get("fill") and it["rect"].height > 4]
                band = max(it["rect"].width for _, it in fills)
                hdr = [it["rect"] for _, it in fills
                       if all(abs(a - b) < 0.02 for a, b in zip(it["fill"], (0.91, 0.933, 0.961)))]
                span = (max(r.x1 for r in hdr) - min(r.x0 for r in hdr)) if hdr else 0
                ok(span >= 0.97 * band, "T6 %s PDF: the table spans the content width (%.0f of %.0f pt)"
                   % (dept, span, band))
    # first and second edit, add / remove, long cells, acronyms
    a = [R("Glass Door Alpha", "20 x 80 mm", "1 No.")] + base[1:]
    rep, dx, pf, dtx, ptx = run(H, handed, a, "A")
    ok("Glass Door Alpha" in ptx and "Glass Door Alpha" in dtx, "T5 %s first edit prints" % dept)
    b = [R("Glass Door Beta", "20 x 80 mm", "1 No.")] + base[1:]
    rep, dx, pf, dtx, ptx = run(H, handed, b, "B")
    ok("Glass Door Beta" in ptx and "Glass Door Beta" in dtx and "Alpha" not in ptx + dtx,
       "T5 %s second edit replaces the first" % dept)
    added = base + [R("Manually Added Compressor", "5 HP", "1 No.", "Not working")]
    rep, dx, pf, dtx, ptx = run(H, handed, added, "add")
    ok("Manually Added Compressor" in ptx and "Manually Added Compressor" in dtx, "T5 %s added row prints" % dept)
    removed = base[1:] if len(base) > 1 else []
    rep, dx, pf, dtx, ptx = run(H, handed, removed or [R("Only Row")], "rm")
    gone = FX.flat(base[0]["item"])
    ok(len(base) < 2 or (ptx.count(gone) < FX.flat(FX.pdf_text(H.render(H.generate(dict(handed)))[1])).count(gone)),
       "T5 %s removed row no longer prints as a row" % dept)
    longr = [R(LONG_ITEM.strip(), LONG_SPEC.strip(), "2 Nos.", "IGBT stack charred")]
    rep, dx, pf, dtx, ptx = run(H, handed, longr, "long")
    ok(FX.flat(LONG_SPEC)[:200] in ptx.replace("- ", "-") or FX.flat(LONG_SPEC)[:60] in ptx,
       "T5 %s a long specification wraps, never clipped" % dept)
    ok("IGBT" in ptx and "SCADA" in ptx and "CCTV" in ptx and "OEM" in ptx and "IGBT" in dtx,
       "T5 %s acronyms kept" % dept)

print("\nT6. zero network")
ok(FX.NET["calls"] == 0, "T6 zero provider / network calls")
print("\naffected items table: %d checks, %d failed" % (CHECKS, len(FAILS)))
sys.exit(1 if FAILS else 0)
