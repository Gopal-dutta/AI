"""DOCINT-P2.2 universal multi-sheet / multi-table intelligence -- offline maintained suite (no provider, no network).

Every fixture is a HAND-WRITTEN OOXML package (exact <c> elements, merges, table parts, defined names, external-link
parts), so each expectation is independent of the code under test: stored cells, native addresses, merge ranges and
references are written here, never derived from DOCINT output.

  A  resource foundation   sparse traversal, explicit blanks / empty strings / zero far apart, a large merge without
                           expansion, the positional-grid budget, stable source + mapping identity, a formula-only sheet
  B  workbook structure    sheets in order with visibility, hidden / veryHidden, unknown roles, vertical / side-by-side
                           tables, repeated headers, continuations, same headings, repeated periods, hierarchical columns
  C  relationships         summary -> working cell, cross-sheet range, equal values without a reference, structured
                           table, scoped names, external-target name, nested / circular names, unknown targets, whole-
                           column ranges, competing targets
  D  lifecycle + consumers older card refreshed (history materialised), compatible reuse, replacement, removal, approved
                           report stale + manual review kept, HTTP full / bulk / compact, GEF, chat, reader
plus the accepted P2.1 witnesses and the unconditional P1 restrictions.
Usage: venv\\Scripts\\python.exe tools\\test_docint_p2_2_workbook.py
"""
import hashlib
import json
import os
import sys
import tempfile
import time
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "frontend"))
import backend.env_loader as _env  # noqa: E402

_env.load_project_env = lambda *a, **k: None
T = Path(tempfile.mkdtemp(prefix="docint_p22_"))
os.environ["DOCINT_DIR"] = str(T / "store")
from backend.docint import analysis, chat, gef, loader, provenance, schemas, service, state, tables, workbook  # noqa: E402

NS = ('xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
      'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"')
REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PKG = "http://schemas.openxmlformats.org/package/2006/relationships"
CT = "application/vnd.openxmlformats-officedocument.spreadsheetml"


# ── hand-written OOXML ──────────────────────────────────────────────────────────────────────────────────────────────
def s(ref, text):
    return '<c r="%s" t="inlineStr"><is><t>%s</t></is></c>' % (ref, text)


def n(ref, v):
    return '<c r="%s"><v>%s</v></c>' % (ref, v)


def f(ref, formula, cached=None, t=None):
    return '<c r="%s"%s><f>%s</f>%s</c>' % (ref, ' t="%s"' % t if t else "", formula.replace("&", "&amp;").replace(
        "<", "&lt;").replace(">", "&gt;").replace('"', "&quot;"), "" if cached is None else "<v>%s</v>" % cached)


def blank(ref):
    return '<c r="%s"/>' % ref


def empty_string(ref):
    return '<c r="%s" t="inlineStr"><is><t></t></is></c>' % ref


def _row_of(cell_xml):
    import re
    return int(re.search(r'r="[A-Z]+(\d+)"', cell_xml).group(1))


def book(name, sheets, names=(), external=()):
    """sheets: [dict(name, cells=[cell xml], state='visible', merges=[], tables=[(display, ref, [columns])],
    dimension='')]; names: [(name, definition, local sheet position or None)]; external: [target path]."""
    p = T / name
    o = ['<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>',
         '<Default Extension="xml" ContentType="application/xml"/>',
         '<Override PartName="/xl/workbook.xml" ContentType="%s.sheet.main+xml"/>' % CT]
    parts, wrels, sx, tno = {}, [], [], 0
    for i, sh in enumerate(sheets, start=1):
        o.append('<Override PartName="/xl/worksheets/sheet%d.xml" ContentType="%s.worksheet+xml"/>' % (i, CT))
        wrels.append('<Relationship Id="rId%d" Type="%s/worksheet" Target="worksheets/sheet%d.xml"/>' % (i, REL, i))
        st = sh.get("state", "visible")
        sx.append('<sheet name="%s" sheetId="%d"%s r:id="rId%d"/>' % (sh["name"], i, "" if st == "visible" else
                                                                       ' state="%s"' % st, i))
        rows = {}
        for c in sh.get("cells", []):
            rows.setdefault(_row_of(c), []).append(c)
        data = "".join('<row r="%d">%s</row>' % (r, "".join(rows[r])) for r in sorted(rows))
        mc = ('<mergeCells count="%d">%s</mergeCells>' % (len(sh["merges"]), "".join(
            '<mergeCell ref="%s"/>' % m for m in sh["merges"]))) if sh.get("merges") else ""
        tp, srels = "", []
        for disp, ref, cols in sh.get("tables", []):
            tno += 1
            srels.append('<Relationship Id="rT%d" Type="%s/table" Target="../tables/table%d.xml"/>' % (tno, REL, tno))
            o.append('<Override PartName="/xl/tables/table%d.xml" ContentType="%s.table+xml"/>' % (tno, CT))
            parts["xl/tables/table%d.xml" % tno] = (
                '<table xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" id="%d" name="%s" '
                'displayName="%s" ref="%s"><autoFilter ref="%s"/><tableColumns count="%d">%s</tableColumns></table>' % (
                    tno, disp, disp, ref, ref, len(cols), "".join('<tableColumn id="%d" name="%s"/>' % (k, c)
                                                                  for k, c in enumerate(cols, start=1))))
        if srels:
            tp = '<tableParts count="%d">%s</tableParts>' % (len(srels), "".join(
                '<tablePart r:id="rT%d"/>' % k for k in range(tno - len(srels) + 1, tno + 1)))
            parts["xl/worksheets/_rels/sheet%d.xml.rels" % i] = '<Relationships xmlns="%s">%s</Relationships>' % (
                PKG, "".join(srels))
        dim = '<dimension ref="%s"/>' % sh["dimension"] if sh.get("dimension") else ""
        parts["xl/worksheets/sheet%d.xml" % i] = '<worksheet %s>%s<sheetData>%s</sheetData>%s%s</worksheet>' % (
            NS, dim, data, mc, tp)
    k = len(sheets)
    ext = []
    for j, target in enumerate(external, start=1):
        k += 1
        o.append('<Override PartName="/xl/externalLinks/externalLink%d.xml" ContentType="%s.externalLink+xml"/>' % (j, CT))
        wrels.append('<Relationship Id="rId%d" Type="%s/externalLink" Target="externalLinks/externalLink%d.xml"/>' % (
            k, REL, j))
        parts["xl/externalLinks/externalLink%d.xml" % j] = (
            '<externalLink xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="%s">'
            '<externalBook r:id="rId1"><sheetNames><sheetName val="Sheet1"/></sheetNames></externalBook>'
            '</externalLink>' % REL)
        parts["xl/externalLinks/_rels/externalLink%d.xml.rels" % j] = (
            '<Relationships xmlns="%s"><Relationship Id="rId1" Type="%s/externalLinkPath" Target="%s" '
            'TargetMode="External"/></Relationships>' % (PKG, REL, target))
        ext.append('<externalReference r:id="rId%d"/>' % k)
    dn = ('<definedNames>%s</definedNames>' % "".join(
        '<definedName name="%s"%s>%s</definedName>' % (nm, "" if loc is None else ' localSheetId="%d"' % loc,
                                                       d.replace("&", "&amp;")) for nm, d, loc in names)) if names else ""
    parts["[Content_Types].xml"] = '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">%s</Types>' % "".join(o)
    parts["_rels/.rels"] = ('<Relationships xmlns="%s"><Relationship Id="rId1" Type="%s/officeDocument" '
                            'Target="xl/workbook.xml"/></Relationships>' % (PKG, REL))
    parts["xl/workbook.xml"] = '<workbook %s><sheets>%s</sheets>%s%s</workbook>' % (
        NS, "".join(sx), '<externalReferences>%s</externalReferences>' % "".join(ext) if ext else "", dn)
    parts["xl/_rels/workbook.xml.rels"] = '<Relationships xmlns="%s">%s</Relationships>' % (PKG, "".join(wrels))
    with zipfile.ZipFile(p, "w") as z:
        for key, v in parts.items():
            z.writestr(key, v)
    return p


def stored(p, sheet_no=1):
    import re
    return set(re.findall(r'<c r="([A-Z]+\d+)"', zipfile.ZipFile(p).read("xl/worksheets/sheet%d.xml" % sheet_no).decode()))


def load(p):
    return loader.load_document(str(p), ocr_reader=lambda _: None)


def card(p):
    return analysis.analyse_document(load(p))


def wbk(c):
    return c["full_extraction"]["workbook"]


def region(c, sheet, rng):
    return next(r for r in wbk(c)["regions"] if r["sheet"] == sheet and r["range"] == rng)


def regions(c, sheet=None):
    return [r for r in wbk(c)["regions"] if sheet is None or r["sheet"] == sheet]


def rels(c, kind=None):
    return [r for r in wbk(c)["relationships"] if kind is None or r["type"] == kind]


def edges(c, cell=None):
    return [e for e in wbk(c)["dependencies"]["edges"] if cell is None or e["source"]["cell"] == cell]


def sheet(c, name):
    return next(x for x in wbk(c)["sheets"] if x["name"] == name)


def table(header, rows, r0=1, c0="A"):
    """Cell XML for a header row + rows starting at row r0, column c0 (text -> inline string, number -> <v>)."""
    out = []
    start = ord(c0) - 64

    def col(i):
        return loader._col_letter(start + i)
    for i, h in enumerate(header):
        out.append(s("%s%d" % (col(i), r0), h))
    for k, row in enumerate(rows, start=1):
        for i, v in enumerate(row):
            ref = "%s%d" % (col(i), r0 + k)
            if v is not None:                       # None: the cell is not written at all (absent, never "None")
                out.append(n(ref, v) if isinstance(v, (int, float)) else s(ref, v))
    return out


class P1(unittest.TestCase):
    def restricted(self, c):
        """The accepted P1 contract: no automatic financial PASS / MISMATCH / AUTHORIZED, both restrictions present."""
        inv = c.get("invoice") or {}
        for x in inv.get("checks") or []:
            self.assertNotIn(x["status"], ("PASS", "PASS_ROUNDED", "MISMATCH"), x["check_id"])
            self.assertNotEqual((x.get("authorization") or {}).get("status"), "AUTHORIZED", x["check_id"])
        auth = (c.get("evidence_authority") or {}).get("invoice") or {}
        if inv.get("lines"):
            self.assertIn("DOCUMENT_WIDE_AUTHORITY_RESTRICTED", auth.get("restriction") or [])
            self.assertTrue(any("LINE_ARITHMETIC_AUTHORITY_RESTRICTED" in json.dumps(x.get("authorization"))
                                for x in inv.get("checks") or [] if x["scope"].startswith("line")))
        self.assertEqual(wbk(c)["authority"]["financial"], "NOT_ESTABLISHED") if c["full_extraction"].get("workbook") \
            else None


# ── A: resource foundation ───────────────────────────────────────────────────────────────────────────────────────────
class A_Resource(P1):
    def test_a01_sparse_stored_cell_traversal(self):
        p = book("a01.xlsx", [dict(name="Data", dimension="A1:J3000",
                                   cells=[s("A1", "Item"), n("B1", 5), n("C3", 0), s("J3000", "far tail")])])
        d = load(p)
        g = d["grids"][0]
        self.assertEqual((g["traversal"], g["stored_cell_count"], g["dimension"]), ("STORED_CELLS", 4, "A1:J3000"))
        self.assertLess(g["grid_positions"], 20)                        # never the 30,000-coordinate rectangle
        reg, _ = provenance.native_cells(d)
        self.assertEqual({r["cell"] for r in reg.values()}, stored(p))   # exactly the stored cells
        self.assertIsNone(provenance.resolve_cell(d, "Data", "E1500"))   # absent: no fabricated record
        self.assertEqual(provenance.cell_state(d, "Data", "E1500"), "MISSING")
        self.assertIn("far tail", d["pages"][0]["text"])
        c = analysis.analyse_document(d)
        self.assertEqual(sorted(r["range"] for r in regions(c)), ["A1:B1", "C3", "J3000"])   # blank row 2 separates
        self.assertEqual(sheet(c, "Data")["used_range"], "A1:J3000")

    def test_a01b_wide_sparse_bounded(self):
        p = book("a01b.xlsx", [dict(name="Data", cells=[s("A1", "x"), s("XFD1", "right edge"), s("A200000", "deep")])])
        t0 = time.perf_counter()
        d = load(p)
        self.assertLess(time.perf_counter() - t0, 30)
        g = d["grids"][0]
        self.assertEqual(g["grid_positions"], 16384 + 1)               # one padded row + one cell: bounded, exact
        self.assertEqual({r["cell"] for r in provenance.native_cells(d)[0].values()}, {"A1", "XFD1", "A200000"})

    def test_a01c_grid_budget_states_and_keeps(self):
        p = book("a01c.xlsx", [dict(name="Data", cells=[s("A1", "head"), s("A2", "mid"), s("C9", "late"), n("D9", 7)])])
        with patch.object(loader, "GRID_POSITION_BUDGET", 3):
            d = load(p)
        g = d["grids"][0]
        self.assertEqual((g["grid_budget"]["status"], g["grid_budget"]["first_row_outside_grid"]), ("EXCEEDED", 9))
        self.assertEqual(sorted(r for r, _ in g["overflow_cells"]), ["C9", "D9"])
        self.assertTrue(any("GRID_POSITION_BUDGET_EXCEEDED" in a["reason"] for a in d["abstained"]))
        self.assertNotIn("late", d["pages"][0]["text"])                  # not in the positional text ...
        reg = provenance.native_cells(d)[0]
        self.assertIn("C9", {r["cell"] for r in reg.values()})           # ... but never lost from the registry
        c = analysis.analyse_document(d)
        self.assertIn("GRID_POSITION_BUDGET_EXCEEDED", c["workbook"]["sheets"][0]["limitations"])
        self.assertTrue(any(r["range"] == "C9:D9" for r in regions(c)))

    def test_a02_blank_empty_zero_far_apart(self):
        p = book("a02.xlsx", [dict(name="S", cells=[s("A1", "Label"), empty_string("B200"), blank("B400"), n("B600", 0),
                                                    '<c r="B800" t="inlineStr"/>', n("B1000", 12)])])
        d = load(p)
        by = {r["cell"]: r for r in provenance.native_cells(d)[0].values()}
        self.assertEqual((by["B200"]["presence"], by["B200"]["value_state"], by["B200"]["raw_value"]), ("STORED", "EMPTY_TEXT", ""))
        self.assertEqual((by["B400"]["presence"], by["B400"]["value_state"]), ("STORED_EMPTY", "EXPLICIT_BLANK"))
        self.assertEqual((by["B600"]["value_state"], by["B600"]["raw_value"]), ("NUMERIC_ZERO", 0))
        self.assertEqual(by["B800"]["value_state"], "BLANK_OR_EMPTY_TEXT_UNRESOLVED")
        self.assertEqual(set(by), stored(p))
        self.assertEqual(provenance.cell_state(d, "S", "B300"), "MISSING")
        c = analysis.analyse_document(d)
        occupied = sum(r["occupied_cells"] for r in regions(c))
        self.assertEqual(occupied, 3)                    # A1, B600 (zero is a value), B1000 -- blanks are not occupancy

    def test_a03_large_merge_anchor_and_range(self):
        p = book("a03.xlsx", [dict(name="M", merges=["A10:Z5000"],
                                   cells=[s("A10", "Merged heading"), blank("B10"), s("AB10", "beside")])])
        t0 = time.perf_counter()
        d = load(p)
        c = analysis.analyse_document(d)
        self.assertLess(time.perf_counter() - t0, 30)
        reg = c["full_extraction"]["native_cells"]
        self.assertEqual({r["cell"] for r in reg.values()}, {"A10", "B10", "AB10"})   # no covered-coordinate records
        a10 = provenance.resolve_cell(c, "M", "A10")
        self.assertEqual((a10["merge"]["role"], a10["raw_value"]), ("ANCHOR", "Merged heading"))
        b10 = provenance.resolve_cell(c, "M", "B10")                                     # physically stored, covered
        self.assertEqual((b10["presence"], b10["merge"]["role"], b10["raw_value"]), ("STORED_EMPTY", "COVERED", None))
        q = provenance.resolve_cell(c, "M", "Q4000")                                     # covered, not stored
        self.assertEqual((q["presence"], q["materialized"], q["raw_value"], q["merge"]["anchor_cell_id"]),
                         ("MERGE_COVERED", False, None, a10["cell_id"]))
        self.assertEqual(provenance.cell_state(d, "M", "Q4000"), "MERGE_COVERED")
        sh = next(iter(c["full_extraction"]["native_sheets"].values()))
        self.assertEqual((sh["merges"][0]["range"], sh["merges"][0]["area"]), ("A10:Z5000", 26 * 4991))
        self.assertEqual(region(c, "M", "A10:AB5000")["merges"], ["A10:Z5000"])   # AB10 (one column) joins its neighbour
        self.assertIsNone(provenance.resolve_cell(c, "M", "AA6000"))

    def test_a04_stable_source_and_mapping_identity(self):
        cells = table(["Description", "Qty", "Amount"], [["Pump", 2, 200]])
        p1 = book("a04_one.xlsx", [dict(name="Items", cells=cells)])
        p2 = book("a04_two.xlsx", [dict(name="Items", cells=cells)])
        c1, c2 = card(p1), card(p2)
        self.assertEqual(c1["identification"]["sha256"], c2["identification"]["sha256"])
        self.assertEqual(set(c1["full_extraction"]["native_cells"]), set(c2["full_extraction"]["native_cells"]))
        col = lambda c: next(x for t in c["full_extraction"]["tables"] for x in t["quality"]["header_hierarchy"]["columns"]
                             if x["path_labels"] == ["Amount"])["candidate_semantics"]
        m1 = col(c1)
        with patch.object(provenance, "PROVENANCE_VERSION", "docint-provenance-9.9"):
            m9 = col(card(p1))
        self.assertEqual(m1["mapping_id"], m9["mapping_id"])                 # structural identity survives an upgrade
        self.assertNotEqual(m1["interpretation_revision"], m9["interpretation_revision"])   # interpretation revised
        legacy = schemas.sha(c1["identification"]["sha256"], "Items", 1, "s1", 2, ["Amount"], ["C1"],
                             "docint-provenance-1.1")[:24]
        self.assertEqual(m1["legacy_mapping_ids"], {"docint-provenance-1.1": legacy})   # the accepted P2.1 id
        self.assertEqual(m1["native_column"], "C")
        # equal values in two cells are two identities
        p3 = book("a04_eq.xlsx", [dict(name="Items", cells=[n("A1", 5), n("B1", 5)])])
        reg = card(p3)["full_extraction"]["native_cells"]
        self.assertEqual(len({r["cell_id"] for r in reg.values()}), 2)

    def test_a05_formula_only_sheet(self):
        p = book("a05.xlsx", [dict(name="Calc", cells=[f("A1", "B5*2"), f("A2", "A1+1", cached=11), f("C4", "SUM(A1:A2)")])])
        d = load(p)
        c = analysis.analyse_document(d)
        self.assertEqual(sheet(c, "Calc")["content"], "FORMULAS_ONLY")
        reg = {r["cell"]: r for r in c["full_extraction"]["native_cells"].values()}
        self.assertEqual(set(reg), {"A1", "A2", "C4"})
        self.assertEqual(reg["A1"]["value_state"], "FORMULA_NO_STORED_RESULT")
        self.assertEqual(reg["A2"]["formula"]["cached_value"], 11)
        self.assertTrue(any(a["reason"] == "FORMULA_NO_CACHED_VALUE" for a in d["abstained"]))
        kinds = {k["kind"] for r in regions(c) for k in r["kind"]["candidates"]}
        self.assertIn("FORMULA_ONLY", kinds)
        self.assertTrue(all(e["evaluated"] is False for e in edges(c)))


# ── B: workbook structure ────────────────────────────────────────────────────────────────────────────────────────────
class B_Structure(P1):
    def test_b06_sheets_roles_from_content_not_names(self):
        p = book("b06.xlsx", [
            dict(name="Invoice", cells=table(["Item", "Opening Stock", "Closing Stock"], [["Cement", 10, 4]])),
            dict(name="Claim", cells=table(["Item", "Amount Claimed"], [["Cement", 600]])),
            dict(name="Gen", cells=table(["Date", "Daily Generation kWh"], [["01-04", 520]])),
            dict(name="Empty", cells=[])])
        c = card(p)
        self.assertEqual([x["name"] for x in wbk(c)["sheets"]], ["Invoice", "Claim", "Gen", "Empty"])
        inv = sheet(c, "Invoice")["role"]
        self.assertEqual([x["role"] for x in inv["candidates"]][:1], ["STOCK_REGISTER"])
        self.assertIn("INVOICE_DETAILS", inv["name_hint"])                           # the name is a hint only
        self.assertNotIn("INVOICE_DETAILS", [x["role"] for x in inv["candidates"]])
        self.assertEqual(sheet(c, "Claim")["role"]["candidates"][0]["role"], "CLAIM_BILL")
        self.assertEqual(sheet(c, "Gen")["role"]["candidates"][0]["role"], "GENERATION_REPORT")
        self.assertEqual((sheet(c, "Empty")["content"], sheet(c, "Empty")["role"]["status"]), ("EMPTY", "UNKNOWN"))
        self.assertTrue(all(x["role"]["selected"] is None for x in wbk(c)["sheets"]))

    def test_b07_hidden_and_very_hidden(self):
        p = book("b07.xlsx", [
            dict(name="Summary", cells=[s("A1", "Total Claim"), f("B1", "Workings!B3", cached=900)]),
            dict(name="Workings", state="hidden", cells=table(["Item", "Assessed"], [["Pump", 400], ["Motor", 500]])),
            dict(name="Lookup", state="veryHidden", cells=table(["Code", "Rate"], [["P", 1], ["M", 2]]))])
        c = card(p)
        vis = {x["name"]: x["visibility"] for x in wbk(c)["sheets"]}
        self.assertEqual(vis, {"Summary": "visible", "Workings": "hidden", "Lookup": "veryHidden"})
        self.assertEqual(c["workbook"]["counts"]["hidden_sheets"], 2)
        self.assertTrue(regions(c, "Lookup"))                            # kept, never discarded
        sup = rels(c, "SUPPORTING_CALCULATION")
        self.assertEqual((len(sup), sup[0]["status"], sup[0]["visibility"]), (1, "CANDIDATE", "hidden"))
        self.assertTrue(all("NONE" in x["visibility_authority"] for x in wbk(c)["sheets"] if x.get("kind") == "xlsx"))
        self.assertFalse(any(r["source_region"] in [x["region_id"] for x in regions(c, "Lookup")] or
                             r["target_region"] in [x["region_id"] for x in regions(c, "Lookup")] for r in rels(c)
                             if r["type"] != "ADJACENT_REGIONS"))      # an unreferenced hidden sheet: no invented link

    def test_b08_unknown_role(self):
        c = card(book("b08.xlsx", [dict(name="Sheet3", cells=table(["X1", "Y2"], [["k9", "z7"], ["k8", "z6"]]))]))
        self.assertEqual((sheet(c, "Sheet3")["role"]["status"], sheet(c, "Sheet3")["role"]["candidates"]), ("UNKNOWN", []))

    def test_b09_two_tables_vertical(self):
        cells = table(["Description", "Qty", "Amount"], [["Pump", 2, 200], ["Motor", 1, 50]]) + \
            table(["Item", "Weight", "Rate"], [["Steel", 10, 5], ["Copper", 2, 9]], r0=8)
        c = card(book("b09.xlsx", [dict(name="S", cells=cells)]))
        self.assertEqual(sorted(r["range"] for r in regions(c)), ["A1:C3", "A8:C10"])
        self.assertEqual([x["relation"] for r in regions(c) for x in r["extracted_tables"]], ["EQUAL", "EQUAL"])
        ids = {x["mapping_id"] for r in regions(c) for x in r["header"]["columns"]}
        self.assertEqual(len(ids), 6)

    def test_b10_two_tables_side_by_side(self):
        cells = table(["Description", "Qty", "Amount"], [["Pump", 2, 200], ["Motor", 1, 50]]) + \
            table(["Item", "Weight", "Rate"], [["Steel", 10, 5], ["Copper", 2, 9]], c0="F")
        c = card(book("b10.xlsx", [dict(name="S", cells=cells)]))
        self.assertEqual(sorted(r["range"] for r in regions(c)), ["A1:C3", "F1:H3"])
        adj = rels(c, "ADJACENT_REGIONS")
        self.assertEqual((len(adj), adj[0]["separation_columns"]), (1, 2))
        self.assertIn("NOT_ESTABLISHED", adj[0]["dependency"])
        lim = [x for x in wbk(c)["limitations"] if x["code"] == "EXTRACTED_TABLE_SPANS_SEPARATED_REGIONS"]
        self.assertEqual(len(lim), 1)                                      # the P1 table spans both: named
        self.assertEqual([x["path_labels"] for x in region(c, "S", "F1:H3")["header"]["columns"]],
                         [["Item"], ["Weight"], ["Rate"]])

    def test_b11_repeated_header_not_items(self):
        cells = table(["Description", "Qty", "Amount"], [["Pump", 2, 200], ["Motor", 1, 50], ["Description", "Qty", "Amount"],
                                                         ["Valve", 3, 30], ["Seal", 4, 8]])
        c = card(book("b11.xlsx", [dict(name="S", cells=cells)]))
        roles = region(c, "S", "A1:C6")["row_roles"]
        self.assertEqual(roles["rows"]["4"], "REPEATED_HEADER")
        self.assertEqual(roles["item_record_rows"], 4)

    def test_b12_continuation_candidates(self):
        hdr = ["Description", "Qty", "Amount"]
        p = book("b12.xlsx", [dict(name="Part1", cells=table(hdr, [["Pump", 2, 200]])),
                              dict(name="Part2", cells=table(hdr, [["Motor", 1, 50]])),
                              dict(name="Same", cells=table(hdr, [["Valve", 1, 9]]) + table(hdr, [["Seal", 2, 4]], r0=5))])
        c = card(p)
        tpl = rels(c, "SHARED_STRUCTURAL_TEMPLATE")
        self.assertTrue(tpl and all(r["status"] == "CANDIDATE" and "POSSIBLE_CONTINUATION" in r["competing_hypotheses"]
                                    and r["concatenated"] is False for r in tpl))
        cont = rels(c, "POSSIBLE_CONTINUATION")
        self.assertEqual(len(cont), 1)
        self.assertEqual(cont[0]["evidence_for_continuation"], ["CONSECUTIVE_REGIONS_SAME_SHEET"])
        self.assertEqual(len(regions(c, "Same")), 2)                              # identities kept, never joined

    def test_b13_same_headings_separate_tables(self):
        hdr = ["Item", "Qty", "Value"]
        cells = [s("A1", "Warehouse A")] + table(hdr, [["Rice", 10, 500]], r0=2) + \
            [s("A6", "Warehouse B")] + table(hdr, [["Rice", 4, 200]], r0=7)
        c = card(book("b13.xlsx", [dict(name="Stock", cells=cells)]))
        r = [x for x in rels(c) if x["type"] in ("SEPARATE_TABLE_SIMILAR_STRUCTURE", "POSSIBLE_CONTINUATION")]
        self.assertEqual(len(r), 1)
        self.assertEqual(r[0]["type"], "SEPARATE_TABLE_SIMILAR_STRUCTURE")
        self.assertIn("DISTINCT_CONTEXT_LABELS", r[0]["evidence_against_continuation"])

    def test_b14_repeated_periods(self):
        hdr = ["Item", "Opening Stock", "Closing Stock"]
        cells = [s("A1", "April 2024")] + table(hdr, [["Rice", 10, 5]], r0=2) + \
            [s("A6", "May 2024")] + table(hdr, [["Rice", 5, 3]], r0=7)
        c = card(book("b14.xlsx", [dict(name="Stock", cells=cells)]))
        r = rels(c, "REPEATED_REPORTING_PERIOD")
        self.assertEqual(len(r), 1)
        self.assertEqual(r[0]["periods"], dict(source=["2024", "april"], target=["2024", "may"]))
        # each period title is a CANDIDATE parent of its own columns: the columns align leaf-only, parents differ
        self.assertTrue(all(x["status"] == "LEAF_ONLY_MATCH" and x["uncertainty"] == ["DIFFERENT_PARENT_PATH"]
                            for x in r[0]["column_alignment"]))
        self.assertEqual(r[0]["column_alignment"][1]["source_path"], ["April 2024", "Opening Stock"])

    def test_b15_hierarchical_columns_identical_leaves(self):
        def sheet_cells(order):
            cells, merges = [s("A1", "Item"), s("A2", "")], ["A1:A2"]
            for k, parent in enumerate(order):
                c1, c2 = loader._col_letter(2 + 2 * k), loader._col_letter(3 + 2 * k)
                cells += [s(c1 + "1", parent), s(c1 + "2", "Qty"), s(c2 + "2", "Rate"), s("A3", "Pump"),
                          n(c1 + "3", 2), n(c2 + "3", 10 + k)]
                merges.append("%s1:%s1" % (c1, c2))
            return cells, merges
        a, ma = sheet_cells(["Original Purchase Cost", "Replacement Cost", "Claimed Cost"])
        b, mb = sheet_cells(["Replacement Cost", "Original Purchase Cost", "Claimed Cost"])
        c = card(book("b15.xlsx", [dict(name="One", cells=a, merges=ma), dict(name="Two", cells=b, merges=mb)]))
        cols = region(c, "One", "A1:G3")["header"]["columns"]
        qty = [x for x in cols if x["path_labels"][-1:] == ["Qty"]]
        self.assertEqual([x["path_labels"] for x in qty], [["Original Purchase Cost", "Qty"], ["Replacement Cost", "Qty"],
                                                           ["Claimed Cost", "Qty"]])
        self.assertEqual(len({x["mapping_id"] for x in qty}), 3)
        self.assertEqual([x["qualifier_candidates"] for x in qty][:2], [["ORIGINAL_PURCHASE"], ["REPLACEMENT"]])
        tpl = rels(c, "SHARED_STRUCTURAL_TEMPLATE")[0]
        al = {x["source_column"]: x for x in tpl["column_alignment"]}
        self.assertEqual((al["B"]["status"], al["B"]["targets"][0]["column"]), ("STRUCTURAL_PATH_MATCH", "D"))
        self.assertTrue(all(x["financial_equivalence"] == "NOT_ESTABLISHED" for x in tpl["column_alignment"]))
        self.assertTrue(all(x["path_labels"][0] != "" for x in cols))


# ── C: relationships and dependencies ────────────────────────────────────────────────────────────────────────────────
class C_Relationships(P1):
    def test_c16_summary_to_working_cell(self):
        p = book("c16.xlsx", [
            dict(name="Summary", cells=[s("A1", "Particulars"), s("B1", "Amount"), s("A2", "Total Claim"),
                                        f("B2", "Working!D4", cached=750)]),
            dict(name="Working", cells=table(["Item", "Qty", "Rate", "Assessed"], [["Pump", 2, 100, 200], ["Motor", 1, 250, 250],
                                                                                 ["Total", None, None, 750]]))])
        # None cells above are not written (absent); D4 holds 750
        c = card(p)
        e = edges(c, "B2")[0]
        self.assertEqual((e["reference_class"], e["status"], e["external"], e["target"]["range"], e["target"]["sheet"]),
                         ("INTERNAL_WORKSHEET", "ESTABLISHED", False, "D4", "Working"))
        self.assertEqual(e["target"]["cell_id"], provenance.resolve_cell(c, "Working", "D4")["cell_id"])
        sc = next(x for x in wbk(c)["summary_correspondence"] if x["cell"] == "B2")
        self.assertEqual((sc["status"], sc["selected"], sc["formula_correctness"]), ("DIRECT_FORMULA_REFERENCE", None, "NOT_VERIFIED"))
        rc = next(x for x in wbk(c)["reconciliation_candidates"] if x["kind"] == "SUMMARY_TO_REFERENCED_CELL")
        self.assertEqual((rc["observation"], rc["status"], rc["resolution"]), ("EQUAL_AS_STORED", "UNVERIFIED_DIAGNOSTIC", None))
        kinds = {r["type"] for r in rels(c)}
        self.assertTrue({"FORMULA_REFERENCE"} <= kinds and kinds & {"SUMMARY_TO_DETAIL", "SUMMARY_TO_WORKING_SHEET"})
        self.restricted(c)

    def test_c17_cross_sheet_range_bounds(self):
        p = book("c17.xlsx", [dict(name="Summary", cells=[s("A1", "Total"), f("B1", "SUM(Detail!C2:C50)", cached=30)]),
                              dict(name="Detail", cells=table(["Item", "Qty", "Amount"], [["A", 1, 10], ["B", 2, 20]]))])
        c = card(p)
        e = edges(c, "B1")[0]
        self.assertEqual((e["target"]["kind"], e["target"]["range"], e["target"]["cell_count"], e["target"]["expanded"]),
                         ("RANGE", "C2:C50", 49, False))
        self.assertEqual(e["target"]["regions"], [r["region_id"] for r in regions(c, "Detail")])
        rc = [x for x in wbk(c)["reconciliation_candidates"] if x["kind"] == "SUMMARY_TO_REFERENCED_RANGE"]
        self.assertTrue(rc and rc[0]["observation"].startswith("NOT_COMPUTED"))

    def test_c18_equal_values_without_reference(self):
        p = book("c18.xlsx", [dict(name="Summary", cells=[s("A1", "Grand Total"), n("B1", 5000)]),
                              dict(name="Detail", cells=table(["Item", "Amount"], [["Pump", 3000], ["Motor", 2000]]) +
                                   [s("A4", "Total"), n("B4", 5000)])])
        c = card(p)
        self.assertFalse(rels(c, "FORMULA_REFERENCE"))
        sc = next(x for x in wbk(c)["summary_correspondence"] if x["sheet"] == "Summary")
        self.assertEqual(sc["status"], "COINCIDENT_VALUE_ONLY")
        self.assertTrue(sc["note"].startswith("equal values"))
        self.assertTrue(any(x["kind"] == "EQUAL_VALUE_NO_REFERENCE" and x["status"] == "UNVERIFIED_DIAGNOSTIC"
                            for x in wbk(c)["reconciliation_candidates"]))

    def test_c19_local_structured_table(self):
        p = book("c19.xlsx", [dict(name="Items", tables=[("Table1", "A1:C4", ["Item", "Qty", "Amount"])],
                                   cells=table(["Item", "Qty", "Amount"], [["P", 1, 10], ["Q", 2, 20], ["R", 3, 30]]) +
                                   [s("E1", "Total"), f("E2", "SUM(Table1[Amount])", cached=60)])])
        c = card(p)
        e = edges(c, "E2")[0]
        self.assertEqual((e["reference_class"], e["status"], e["external"]), ("LOCAL_STRUCTURED_TABLE", "ESTABLISHED", False))
        self.assertEqual((e["target"]["kind"], e["target"]["range"], e["target"]["table"]), ("NATIVE_TABLE_COLUMN", "C2:C4", "Table1"))
        self.assertEqual(wbk(c)["native_tables"][0]["name"], "Table1")
        rec = provenance.resolve_cell(c, "Items", "E2")
        self.assertEqual(rec["formula"]["external_reference"], False)          # the accepted P2.1 reading, unchanged

    def test_c20_scoped_defined_names(self):
        p = book("c20.xlsx", [dict(name="Items", cells=[n("B2", 5), f("C1", "Rate*2", cached=10)]),
                              dict(name="Other", cells=[n("B2", 7), f("C1", "Rate*2", cached=14)])],
                 names=[("Rate", "Items!$B$2", None), ("Rate", "Other!$B$2", 1)])
        c = card(p)
        items = edges(c, "C1")
        tgt = {e["source"]["sheet"]: e["target"]["chain"] for e in items}
        self.assertEqual((tgt["Items"]["scope"], tgt["Items"]["targets"][0]["target"]["sheet"]), ("WORKBOOK", "Items"))
        self.assertEqual((tgt["Other"]["scope"], tgt["Other"]["targets"][0]["target"]["sheet"]), ("Other", "Other"))
        self.assertTrue(all(e["status"] == "ESTABLISHED" and e["external"] is False for e in items))
        self.assertEqual(len(wbk(c)["defined_names"]), 2)

    def test_c21_external_target_defined_name(self):
        p = book("c21.xlsx", [dict(name="Items", cells=[f("A2", "ExternalAmount", cached=5)])],
                 names=[("ExternalAmount", "[1]Sheet1!$A$1", None)], external=["Book.xlsx"])
        c = card(p)
        e = edges(c, "A2")[0]
        self.assertEqual((e["status"], e["external"]), ("ESTABLISHED", True))
        tgt = e["target"]["chain"]["targets"][0]["target"]
        self.assertEqual((tgt["kind"], tgt["declared_targets"], tgt["opened"]), ("EXTERNAL_WORKBOOK", ["Book.xlsx"], False))
        self.assertEqual(wbk(c)["external_links"][0]["targets"], ["Book.xlsx"])
        rec = provenance.resolve_cell(c, "Items", "A2")
        self.assertIs(rec["formula"]["external_reference"], True)               # P2.1 B2 witness shape, unchanged

    def test_c22_nested_and_circular_names(self):
        p = book("c22.xlsx", [dict(name="Items", cells=[n("B2", 5), f("C1", "Chained", cached=5), f("C2", "LoopA", cached=0)])],
                 names=[("InternalAmount", "Items!$B$2", None), ("Chained", "InternalAmount", None),
                        ("LoopA", "LoopB", None), ("LoopB", "LoopA", None)])
        c = card(p)
        ch = edges(c, "C1")[0]
        self.assertEqual((ch["status"], ch["traversal"], ch["external"]), ("CANDIDATE", "NESTED_NAME_TRAVERSAL", False))
        self.assertEqual(ch["target"]["chain"]["targets"][0]["target"]["chain"]["targets"][0]["target"]["range"], "B2")
        lp = edges(c, "C2")[0]
        self.assertEqual(lp["status"], "UNRESOLVED")
        self.assertIn("CIRCULAR_NAME_REFERENCE", json.dumps(lp))
        rec = provenance.resolve_cell(c, "Items", "C1")                          # the accepted one-level reading kept
        top = rec["formula"]["references"][0]
        self.assertEqual((rec["formula"]["external_reference"], top["reason"],
                          top["definition_references"][0]["reason"]),
                         (None, "NAME_TARGET_NOT_ESTABLISHED", "NESTED_NAME_NOT_TRAVERSED"))

    def test_c23_unknown_targets(self):
        p = book("c23.xlsx", [dict(name="Items", cells=[f("A1", 'INDIRECT("B1")'), f("A2", "Missing!A1"), f("A3", "#REF!+1")])])
        c = card(p)
        by = {e["source"]["cell"]: e for e in edges(c)}
        self.assertEqual((by["A1"]["status"], by["A1"]["reason"]), ("UNRESOLVED", "TARGET_COMPUTED_AT_EVALUATION"))
        self.assertEqual(by["A2"]["status"], "UNRESOLVED")
        self.assertEqual(by["A3"]["status"], "UNRESOLVED")
        self.assertTrue(all(e["external"] is None for e in by.values()))

    def test_c24_large_range_not_expanded(self):
        p = book("c24.xlsx", [dict(name="Data", cells=[n("A1", 1), n("A2", 2)]),
                              dict(name="Sum", cells=[f("A1", "SUM(Data!A:A)", cached=3), f("A2", "SUM(Data!A1:XFD1048576)", cached=3)])])
        t0 = time.perf_counter()
        c = card(p)
        self.assertLess(time.perf_counter() - t0, 30)
        by = {e["source"]["cell"]: e for e in edges(c)}
        self.assertEqual((by["A1"]["target"]["cell_count"], by["A1"]["target"]["whole_line"]), (1048576, "COLUMNS"))
        self.assertEqual(by["A2"]["target"]["cell_count"], 1048576 * 16384)
        self.assertTrue(all(e["target"]["expanded"] is False for e in by.values()))
        self.assertEqual(len(edges(c)), 2)

    def test_c25_competing_targets_and_readings(self):
        p = book("c25.xlsx", [
            dict(name="Summary", cells=[s("A1", "Total Claim"), f("B1", "WorkA!B3+WorkB!B3", cached=900)]),
            dict(name="WorkA", cells=table(["Item", "Amount"], [["P", 300], ["Q", 100]]) + [s("A5", "Total Claim"), n("B5", 400)]),
            dict(name="WorkB", cells=table(["Item", "Amount"], [["R", 500], ["S", 200]]))])
        c = card(p)
        sm = [r for r in rels(c) if r["type"].startswith("SUMMARY_TO")]
        self.assertEqual(len(sm), 2)
        self.assertTrue(all(len(r["competing_targets"]) == 1 for r in sm))
        rd = next(x for x in wbk(c)["summary_correspondence"] if x["sheet"] == "Summary")["competing_readings"]
        self.assertEqual((rd["status"], rd["selected"]), ("COMPETING_UNRESOLVED", None))


# ── D: lifecycle and consumers ───────────────────────────────────────────────────────────────────────────────────────
class D_Lifecycle(P1):
    def setUp(self):
        self.store = Path(tempfile.mkdtemp(prefix="p22_store_", dir=T))
        os.environ["DOCINT_DIR"] = str(self.store)
        hdr = ["Description", "Qty", "Amount"]
        self.a = book("d_a.xlsx", [dict(name="Summary", cells=[s("A1", "Total"), f("B1", "Items!C3", cached=200)]),
                                   dict(name="Items", cells=table(hdr, [["Pump", 2, 100], ["Motor", 1, 100]]))])
        self.b = book("d_b.xlsx", [dict(name="Stock", state="hidden", cells=table(["Item", "Closing Stock"], [["Rice", 4]]))])

    def docs(self, *ps):
        return [dict(name=p.name, path=str(p), sha256=hashlib.sha256(p.read_bytes()).hexdigest()) for p in ps]

    def test_d26_older_cards_refreshed_history_materialised(self):
        with patch.object(service, "DOCINT_RULES_VERSION", "docint-rules-1.23"), \
                patch.object(provenance, "PROVENANCE_VERSION", "docint-provenance-1.1"), \
                patch.object(workbook, "analyse", lambda *a, **k: None):
            old = service.analyse_documents("p22", self.docs(self.a, self.b), ocr_reader=lambda _: None)
        path = Path(service.store_path("p22"))
        before = path.read_bytes()
        ro = service.analyse_documents("p22", self.docs(self.a, self.b), persist=False, ocr_reader=lambda _: None)
        self.assertEqual(path.read_bytes(), before)                                   # a read never writes
        self.assertEqual(sorted(ro["stats"]["analysed"]), ["d_a.xlsx", "d_b.xlsx"])  # the older card is not served
        rw = service.analyse_documents("p22", self.docs(self.a, self.b), ocr_reader=lambda _: None)
        st = json.loads(path.read_text(encoding="utf-8"))
        v = st["document_versions"][rw["cards"][0]["document_version_id"]]
        self.assertEqual([h["rules_version"] for h in v["analysis_history"]], ["docint-rules-1.23", schemas.DOCINT_RULES_VERSION])
        self.assertNotIn("workbook", v["analysis_history"][0]["card"])                 # the older card, materialised
        self.assertEqual(v["analysis_history"][-1]["card_ref"], service.CURRENT_CARD)   # current: one copy only
        self.assertEqual(service.history_card(st, v["version_id"]), st["documents"]["d_a.xlsx"]["card"])
        self.assertIn("workbook", st["documents"]["d_a.xlsx"]["card"])
        self.assertTrue(old["cards"])
        lin = v["mapping_lineage"][-1]["mappings"]                                    # old -> new mapping identities
        self.assertTrue(lin and all(x["status"] in ("UNCHANGED", "REVISED") and x["previous_id"] == x["mapping_id"]
                                    for x in lin))
        self.assertTrue(any(x["status"] == "REVISED" for x in lin))                   # interpretation revised, id kept

    def test_d26b_equal_bytes_two_documents_two_bindings(self):
        twin = T / "d_twin.xlsx"
        twin.write_bytes(self.a.read_bytes())
        r = service.analyse_documents("p22twin", self.docs(self.a, twin), ocr_reader=lambda _: None)
        a, b = sorted(r["cards"], key=lambda c: c["identification"]["name"])
        self.assertEqual(a["workbook"]["workbook_id"], b["workbook"]["workbook_id"])      # one immutable content
        self.assertNotEqual(a["workbook"]["binding"]["document_version_id"], b["workbook"]["binding"]["document_version_id"])
        self.assertEqual((a["workbook"]["binding"]["filename"], b["workbook"]["binding"]["filename"]),
                         ("d_a.xlsx", "d_twin.xlsx"))
        self.assertEqual(len(r["document_versions"]), 2)

    def test_d27_d28_d29_reuse_replace_remove_and_report_stale(self):
        copy_b = T / "d_b_copy.xlsx"
        copy_b.write_bytes(self.b.read_bytes())          # a byte-identical copy: the duplicate finding to review
        first = service.analyse_documents("p22b", self.docs(self.a, self.b, copy_b), ocr_reader=lambda _: None)
        ev = first["reconciliation"]["active_evidence_ids"]
        service.register_derived_dependency("p22b", "approved-report", "REPORT", ev[:3], report=True,
                                            metadata={"approved": True})
        fid = next(iter(first["reconciliation"]["findings"]))
        service.update_finding_state("p22b", fid, "RESOLVED", "surveyor reviewed", "surveyor:test")
        path = Path(service.store_path("p22b"))
        before = path.read_bytes()
        again = service.analyse_documents("p22b", self.docs(self.a, self.b, copy_b), ocr_reader=lambda _: None)
        self.assertEqual(sorted(again["stats"]["reused"]), ["d_a.xlsx", "d_b.xlsx", "d_b_copy.xlsx"])   # compatible reuse
        self.assertEqual(path.read_bytes(), before)                                      # nothing rewritten
        old_vid = again["cards"][0]["document_version_id"]
        hdr = ["Description", "Qty", "Amount"]
        repl = book("d_a.xlsx", [dict(name="Summary", cells=[s("A1", "Total"), f("B1", "Items!C3", cached=250)]),
                                 dict(name="Items", cells=table(hdr, [["Pump", 2, 100], ["Motor", 1, 150]]))])
        third = service.analyse_documents("p22b", self.docs(repl), ocr_reader=lambda _: None)
        st = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(st["document_versions"][old_vid]["status"], "SUPERSEDED")
        old_card = st["document_versions"][old_vid]["analysis_history"][-1]["card"]       # materialised history card
        self.assertEqual(old_card["full_extraction"]["workbook"]["summary_correspondence"][0]["value"], 200)
        self.assertEqual(third["cards"][0]["full_extraction"]["workbook"]["summary_correspondence"][0]["value"], 250)
        self.assertEqual(third["stats"]["dropped"], ["d_b.xlsx", "d_b_copy.xlsx"])
        removed = [v for v in st["document_versions"].values() if v["filename"] == "d_b.xlsx"][0]
        self.assertEqual(removed["status"], "REMOVED")
        self.assertIn("card", removed["analysis_history"][-1])
        self.assertFalse([e for e in third["evidence_facts"] if e["source_document"] == "d_b.xlsx"])
        dep = st["reconciliation"]["derived_dependencies"]["approved-report"]
        self.assertEqual(dep["status"], "STALE_DUE_TO_NEW_EVIDENCE")
        self.assertEqual(dep["metadata"]["approved"], True)
        hist = st["reconciliation"]["findings"][fid]["history"]                          # the manual review kept
        self.assertTrue(any(h["actor"] == "surveyor:test" and h["status"] == "RESOLVED" for h in hist))
        snaps = [x for v in st["reconciliation"]["evidence_history"].values() for x in v]
        self.assertTrue(all("fact" in x or x.get("fact_ref") == state.CURRENT_EVIDENCE_FACT for x in snaps))
        changed = [i for i, v in st["reconciliation"]["evidence_history"].items() if len(v) > 1]
        for i in changed:
            self.assertTrue(all("fact" in x for x in st["reconciliation"]["evidence_history"][i][:-1]))

    def test_d31_history_immutability_across_successive_revisions(self):
        """A-H of the history-integrity contract over FIVE successive revisions (create, parser upgrade, two content
        replacements, removal) with read-only reads between them: every card / evidence value recorded at the time it
        was current is retrieved later byte-for-byte (canonical JSON sha256), never a newer one."""
        H = lambda x: hashlib.sha256(schemas.canonical_json(x).encode()).hexdigest()
        path = Path(service.store_path("p22hist"))
        load_store = lambda: json.loads(path.read_text(encoding="utf-8"))
        twin = T / "h_twin.xlsx"
        twin.write_bytes(self.b.read_bytes())
        hdr = ["Description", "Qty", "Amount"]
        x_versions = [self.a] + [book("x_v%d.xlsx" % k, [dict(name="Summary", cells=[s("A1", "Total"), f("B1", "Items!C3", cached=100 * k)]),
                                                         dict(name="Items", cells=table(hdr, [["Pump", 2, 100], ["Motor", 1, 100 * k]]))])
                                 for k in (2, 3)]
        recorded_cards, recorded_facts = {}, {}             # (version id, history index) -> card hash; fact id -> hash

        def run(x, *, rules=None, persist=True, others=True):
            docs = ([dict(name="d_a.xlsx", path=str(x), sha256=hashlib.sha256(x.read_bytes()).hexdigest())] if x else []) + \
                (self.docs(self.b, twin) if others else [])
            if rules:
                with patch.object(service, "DOCINT_RULES_VERSION", rules):
                    r = service.analyse_documents("p22hist", docs, persist=persist, ocr_reader=lambda _: None)
            else:
                r = service.analyse_documents("p22hist", docs, persist=persist, ocr_reader=lambda _: None)
            if persist:
                st = load_store()
                for rec in st["documents"].values():          # the card CURRENT at this revision, as stored
                    v = st["document_versions"][rec["version_id"]]
                    recorded_cards[(rec["version_id"], len(v["analysis_history"]) - 1)] = H(rec["card"])
                for i, fact in st["reconciliation"]["evidence_facts"].items():
                    recorded_facts.setdefault(i, set()).add(H(fact))
            return r

        first = run(x_versions[0])
        ev_x = sorted(i for i, fct in load_store()["reconciliation"]["evidence_facts"].items() if fct["source_document"] == "d_a.xlsx")
        approved = {i: H(load_store()["reconciliation"]["evidence_facts"][i]) for i in ev_x[:4]}
        service.register_derived_dependency("p22hist", "approved-report", "REPORT", list(approved), report=True,
                                            metadata={"approved": True})
        steps = [dict(x=x_versions[0], rules="docint-rules-9.9"),    # parser / interpretation upgrade, same bytes
                 dict(x=x_versions[1]), dict(x=x_versions[2]),      # two successive content replacements
                 dict(x=None)]                                      # removal
        for step in steps:
            before = path.read_bytes()
            run(step["x"], rules=step.get("rules"), persist=False)   # F: a read-only run never mutates history
            self.assertEqual(path.read_bytes(), before)
            run(step["x"], rules=step.get("rules"))
        st = load_store()
        # A / B / C / E: every card recorded when current resolves later to exactly that content, never a newer card
        self.assertGreaterEqual(len(recorded_cards), 8)
        for (vid, idx), h in recorded_cards.items():
            self.assertEqual(H(service.history_card(st, vid, idx)), h, (vid, idx))
        xv = [v for v in st["document_versions"].values() if v["filename"] == "d_a.xlsx"]
        self.assertEqual(sorted(v["status"] for v in xv), ["REMOVED", "SUPERSEDED", "SUPERSEDED"])
        self.assertTrue(all("card" in h for v in xv for h in v["analysis_history"]))        # nothing live: all materialised
        hist_values = sorted(service.history_card(st, v["version_id"], i)["full_extraction"]["workbook"]
                             ["summary_correspondence"][0]["value"] for v in xv for i in range(len(v["analysis_history"])))
        self.assertEqual(hist_values, [200, 200, 200, 300])                                 # each revision its own value
        # D: the approved report keeps its original evidence ids and those ids keep their original values
        dep = st["reconciliation"]["derived_dependencies"]["approved-report"]
        self.assertEqual((dep["input_evidence_ids"], dep["status"]), (sorted(approved), "STALE_DUE_TO_NEW_EVIDENCE"))
        for i, h in approved.items():
            snaps = st["reconciliation"]["evidence_history"][i]
            self.assertEqual(H(state.snapshot_fact(st["reconciliation"], i, snaps[0])), h)
        # H / evidence: every snapshot resolves to a value that WAS the canonical value at some revision
        for i, snaps in st["reconciliation"]["evidence_history"].items():
            for sn in snaps:
                self.assertIn(H(state.snapshot_fact(st["reconciliation"], i, sn)), recorded_facts[i])
            self.assertTrue(all("fact" in sn for sn in snaps[:-1]))                          # only the newest is a reference
        # G: equal bytes stay two attributable document instances through every revision
        tw = sorted((c["workbook"]["binding"]["filename"], c["workbook"]["binding"]["document_version_id"])
                    for c in (r["card"] for r in st["documents"].values()))
        self.assertEqual([t[0] for t in tw], ["d_b.xlsx", "h_twin.xlsx"])
        self.assertNotEqual(tw[0][1], tw[1][1])
        # H: mapping identities of the upgraded revision are carried, never silently replaced
        up = next(v for v in xv if v.get("mapping_lineage"))
        self.assertTrue(all(m["status"] in ("UNCHANGED", "REVISED") and m["previous_id"] == m["mapping_id"]
                            for m in up["mapping_lineage"][0]["mappings"]))
        self.assertTrue(first["cards"])

    def test_d32_cache_dependencies_include_provenance_and_workbook(self):
        docs = self.docs(self.a)
        service.analyse_documents("p22dep", docs, ocr_reader=lambda _: None)
        self.assertEqual(service.analyse_documents("p22dep", docs, ocr_reader=lambda _: None)["stats"]["reused"], ["d_a.xlsx"])
        for module, attr in ((workbook, "WORKBOOK_VERSION"), (provenance, "PROVENANCE_VERSION"), (gef, "GEF_ADAPTER_VERSION")):
            with patch.object(module, attr, "changed-" + attr):
                r = service.analyse_documents("p22dep", docs, persist=False, ocr_reader=lambda _: None)
            self.assertEqual((r["stats"]["analysed"], r["stats"]["reused"]), (["d_a.xlsx"], []), attr)   # never served stale

    def test_d30_consumers_http_gef_chat_reader(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        import backend.api.query as api
        from components.document_analysis import build_view
        up = T / "uploads"
        case = "p22-consumers"
        (up / case).mkdir(parents=True, exist_ok=True)
        for p in (self.a, self.b):
            (up / case / p.name).write_bytes(p.read_bytes())
        app = FastAPI()
        app.include_router(api.router)
        with patch.dict(os.environ, DOCINT_DIR=str(T / "consumer_store"), UPLOAD_DIR=str(up)), \
                patch.object(api, "nyaai_query", side_effect=AssertionError("provider forbidden")) as provider, \
                TestClient(app) as client:
            full = client.get("/docint/%s/document" % case, params={"name": self.a.name})
            bulk = client.get("/docint/" + case)
            compact = client.get("/docint/" + case, params={"persist": False})
        self.assertEqual([r.status_code for r in (full, bulk, compact)], [200] * 3)
        self.assertEqual(provider.call_count, 0)
        c = full.json()
        self.assertEqual(c["full_extraction"]["workbook"]["summary_correspondence"][0]["status"], "DIRECT_FORMULA_REFERENCE")
        cards = {x["identification"]["name"]: x for x in bulk.json()["cards"]}
        self.assertNotIn("full_extraction", cards[self.a.name])
        self.assertEqual(cards[self.b.name]["workbook"]["sheets"][0]["visibility"], "hidden")
        self.assertLess(len(json.dumps(cards[self.a.name]["workbook"])), len(json.dumps(c["full_extraction"]["workbook"])))
        ev, _ = gef.to_evidence(c, case)
        self.assertTrue(any(x.startswith("workbook_region:") for e in ev for x in e.provenance_chain))
        md = chat.render_summary(dict(cards=[c], classification_counts={}))
        self.assertIn("Workbook structure", md)
        self.assertIn("formula reference", md)
        v = build_view(c)
        self.assertTrue(v["worksheets"] and v["workbook_relationships"])
        self.assertTrue(all(w["visibility"] for w in v["worksheets"]))


# ── accepted P2.1 witnesses and P1 restrictions carried into P2.2 ────────────────────────────────────────────────────
class Witnesses(P1):
    def test_budget_internal_worksheet_and_external_name(self):
        p = book("w_qual.xlsx", [dict(name="Items", cells=[f("A1", "'Budget.xlsx'!A1", cached=1), f("A2", "ExternalAmount", cached=2)]),
                                 dict(name="Budget.xlsx", cells=[n("A1", 1)])],
                 names=[("ExternalAmount", "'[Other.xlsx]Sheet1'!$A$1", None)])
        c = card(p)
        a1 = provenance.resolve_cell(c, "Items", "A1")["formula"]
        a2 = provenance.resolve_cell(c, "Items", "A2")["formula"]
        self.assertEqual((a1["reference_classes"], a1["external_reference"]), (["INTERNAL_WORKSHEET"], False))
        self.assertEqual((a2["reference_status"], a2["external_reference"]), ("EXTERNAL", True))
        e1 = edges(c, "A1")[0]
        self.assertEqual((e1["target"]["sheet"], e1["external"]), ("Budget.xlsx", False))
        self.assertIs(edges(c, "A2")[0]["external"], True)

    def test_false_vertical_merge_not_established_across_blank_row(self):
        p = book("w_vgap.xlsx", [dict(name="Items", merges=["A1:A2"], cells=[
            s("A1", "Description"), s("B1", "Qty"), s("C1", "Amount"), s("B3", "Nos"), s("C3", "Rs"),
            s("A4", "Pump"), n("B4", 2), n("C4", 100)])])
        c = card(p)
        r = region(c, "Items", "A1:C4")                                     # the merge joins rows 1-3 into one region
        col = r["header"]["columns"][0]
        self.assertNotEqual(col["relationship_status"], "ESTABLISHED")
        self.assertIn("NATIVE_MERGE_DOES_NOT_REACH_LEAF_ROW", col["unresolved"])

    def test_empty_string_and_structured_witness(self):
        p = book("w_es.xlsx", [dict(name="Items", tables=[("Table1", "A1:B3", ["Qty", "Amount"])],
                                    cells=[s("A1", "Qty"), s("B1", "Amount"), n("A2", 1), f("B3", "SUM(Table1[Qty])", cached=1),
                                           empty_string("B7")])])
        c = card(p)
        self.assertEqual(provenance.resolve_cell(c, "Items", "B7")["value_state"], "EMPTY_TEXT")
        b3 = provenance.resolve_cell(c, "Items", "B3")["formula"]
        self.assertEqual((b3["reference_classes"], b3["external_reference"]), (["LOCAL_STRUCTURED_TABLE"], False))

    def test_invoice_workbook_keeps_p1_restrictions(self):
        cells = [s("A1", "TAX INVOICE"), s("A2", "Invoice No:"), s("B2", "W-1")] + \
            table(["S.No", "Description", "Qty", "Rate", "Amount"], [[1, "Bearing", 2, 30, 60], [2, "Washer", 4, 5, 20]], r0=4) + \
            [s("D7", "Total"), f("E7", "SUM(E5:E6)", cached=80)]
        c = card(book("w_inv.xlsx", [dict(name="Invoice", cells=cells),
                                     dict(name="Work", state="hidden", cells=[s("A1", "Net"), f("B1", "Invoice!E7", cached=80)])]))
        self.assertTrue(c["invoice"] and c["invoice"]["lines"])
        self.restricted(c)
        self.assertTrue(all(x.get("financial_authority", "NOT_ESTABLISHED") == "NOT_ESTABLISHED"
                            for x in wbk(c)["relationships"]))

    def test_versions(self):
        self.assertEqual((schemas.DOCINT_SCHEMA_VERSION, schemas.DOCINT_RULES_VERSION, loader.EXTRACTOR_VERSION,
                          provenance.PROVENANCE_VERSION, workbook.WORKBOOK_VERSION, gef.GEF_ADAPTER_VERSION),
                         ("docint-1.5", "docint-rules-1.27", "docint-loader-1.12", "docint-provenance-1.5",  # P2.3 strict-equivalence version pin, was "docint-provenance-1.4"; P2.3 common-validation version pin, was "docint-provenance-1.3"; P2.2 targeted closure version pin, was "docint-rules-1.24", "docint-loader-1.9"; P2.2 final geometry closure version pin, was "docint-rules-1.25", "docint-loader-1.10"; P2.3 version pin, was "docint-rules-1.26"; P2.3 version pin, was "docint-1.4"; P2.3 source-validity version pin, was "docint-provenance-1.2"; universal analyser D-003 version pin, was "docint-loader-1.11"
                          "docint-workbook-1.2", "docint-gef-1.7"))  # P2.2 targeted closure version pin, was "docint-workbook-1.0"; P2.2 final geometry closure version pin, was "docint-workbook-1.1"; P2.3 version pin, was "docint-gef-1.4"; P2.3 strict-equivalence version pin, was "docint-gef-1.5"; P2.3 positive-evidence version pin, was "docint-gef-1.6"
        from backend.docint import invoice
        self.assertEqual(invoice.PARSER_VERSION, "docint-invoice-1.21")          # P1 parser untouched


if __name__ == "__main__":
    unittest.main(verbosity=2)
