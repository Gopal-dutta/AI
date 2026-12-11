"""DOCINT-P2.2 targeted closure -- structured-reference target attribution and the common xlsx resource gate.
Offline maintained suite (no provider, no network, no production storage).

Every workbook is HAND-WRITTEN OOXML (the P2.2 suite's writer, plus explicit headerRowCount / totalsRowCount
attributes), and every expected source range is written here literally from that fixture's own native table
definition -- never derived from DOCINT output.

  S  structured references  #Headers / #Data / #Totals / #All, each with one column, an ordinary column, implicit and
                            explicit current row, column ranges and separate column areas, a table with no totals row,
                            no header row, an inconsistent definition, a current row outside the data body, an
                            unsupported combination, an undeclared table, an external dependency beside a structured
                            one, the accepted structured.xlsx B3 witness and the exact independent #Headers witness;
                            original formula / cached value unchanged; unresolved targets never become dependencies,
                            relationships, summary references or HTTP / GEF / chat / reader facts
  R  resource gate          primary reader, permitted fallback, the exact independent fallback counterexample, sparse
                            far-apart cells, a large merge, unknown positions, formula-only, blank / empty strings, a
                            missing worksheet part -- the fallback refused BEFORE any workbook object is created
  L  lifecycle              budget in the cache key, a RESOURCE_LIMITED card never reused, a pre-correction card never
                            served, history kept, bytes unchanged on read-only analysis
Usage: venv\\Scripts\\python.exe tools\\test_docint_p2_2_targeted_closure.py
"""
import hashlib
import json
import os
import sys
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_docint_p2_2_workbook as M  # noqa: E402  (stubs env loading, isolates DOCINT_DIR under its temp root)
from test_docint_p2_2_workbook import book, card, edges, f, load, n, s, table, wbk, T  # noqa: E402

import openpyxl  # noqa: E402
from backend.docint import analysis, chat, gef, loader, provenance, schemas, service, workbook  # noqa: E402

INDEPENDENT = Path("D:/ClaimBrain_review/docint_p2_2_independent_acceptance_20261206")
P21_REVIEW = Path("D:/ClaimBrain_review/docint_p2_1_independent_acceptance_20261205/fixtures")
HDR = ["Item", "Qty", "Amount", "Total"]


def set_table(p, number, **attrs):
    """Write native attributes (headerRowCount / totalsRowCount ...) into table part `number` of package p."""
    part = "xl/tables/table%d.xml" % number
    with zipfile.ZipFile(p) as z:
        items = [(i, z.read(i.filename)) for i in z.infolist()]
    with zipfile.ZipFile(p, "w") as z:
        for info, data in items:
            if info.filename == part:
                extra = "".join(' %s="%s"' % kv for kv in attrs.items())
                data = data.decode().replace("<table ", "<table" + extra + " ", 1).encode()
            z.writestr(info, data)
    return p


def main_book(name, summary_formulas, items_extra=(), external=()):
    """Items!A1:D5 = Table1 (header row 1, data rows 2-4, totals row 5); D2:D4 hold [@Qty]*[@Amount] (implicit
    current row inside the table); Other!A1:B3 = Table2 (no totals row); Third!A1:A2 = Table3 (no header row);
    Fourth!A1:B2 = Table4 whose column list does not fit its range. Summary!B<k> holds each formula under test."""
    items = table(HDR[:3], [["Pump", 2, 10], ["Motor", 1, 20], ["Valve", 4, 30]]) + [s("D1", "Total")] + \
        [f("D%d" % r, "[@Qty]*[@Amount]", cached=v) for r, v in ((2, 20), (3, 20), (4, 120))] + \
        [s("A5", "Total"), f("C5", "SUBTOTAL(109,[Amount])", cached=60), f("D5", "SUBTOTAL(109,[Total])", cached=160)] + \
        list(items_extra)
    summary = [s("A%d" % k, "Line %d" % k) for k in range(1, len(summary_formulas) + 1)] + \
        [f("B%d" % k, x, cached=7) for k, x in enumerate(summary_formulas, start=1)]
    p = book(name, [dict(name="Items", tables=[("Table1", "A1:D5", HDR)], cells=items),
                    dict(name="Other", tables=[("Table2", "A1:B3", ["Key", "Val"])],
                         cells=table(["Key", "Val"], [["k1", 1], ["k2", 2]])),
                    dict(name="Third", tables=[("Table3", "A1:A2", ["Val"])], cells=[n("A1", 5), n("A2", 6)]),
                    dict(name="Fourth", tables=[("Table4", "A1:B2", ["Only"])],
                         cells=table(["Only", "X"], [[1, 2]])),
                    dict(name="Summary", cells=summary)], external=external)
    set_table(p, 1, totalsRowCount=1)
    set_table(p, 3, headerRowCount=0)
    return p


def edge(c, sheet, cell, text=None):
    es = [e for e in wbk(c)["dependencies"]["edges"] if e["source"]["sheet"] == sheet and e["source"]["cell"] == cell]
    return next(e for e in es if text is None or e["reference"] == text)


class S_Structured(unittest.TestCase):
    FORMULAS = ["SUM(Table1[#Headers])", "SUM(Table1[#Data])", "SUM(Table1[#Totals])", "SUM(Table1[#All])",
                "SUM(Table1[[#Headers],[Amount]])", "SUM(Table1[[#Data],[Amount]])", "SUM(Table1[[#Totals],[Amount]])",
                "SUM(Table1[Amount])", "SUM(Table1[[Qty]:[Amount]])", "SUM(Table1[[Item],[Amount]])",
                "SUM(Table2[#Totals])", "SUM(Table2[[#Totals],[Val]])", "SUM(Table3[#Headers])", "SUM(Table3[Val])",
                "SUM(Table4[Only])", "Table1[@Amount]", "SUM(Table1[[#Headers],[#Totals],[Amount]])",
                "SUM(Table1[[#Headers],[#This Row]])", "SUM(NoTable[Amount])", "SUM(Table1[[#Headers],[#Data],[Qty]])",
                "SUM(Table1[[#Data],[#Totals],[Qty]])", "SUM(Table1[])"]

    @classmethod
    def setUpClass(cls):
        extra = [f("F3", "Table1[[#This Row],[Amount]]", cached=20), f("F9", "Table1[[#This Row],[Amount]]", cached=0),
                 f("G3", "Table1[@[Qty]:[Amount]]", cached=0)]
        cls.p = main_book("s_main.xlsx", cls.FORMULAS, extra)
        cls.bytes = cls.p.read_bytes()
        cls.c = card(cls.p)

    def at(self, k):
        return edge(self.c, "Summary", "B%d" % k)

    def est(self, k, rng, sheet="Items", section=None, cols=None):
        e = self.at(k)
        self.assertEqual((e["status"], e["target"]["status"], e["target"]["target_range"]),
                         ("ESTABLISHED", "ESTABLISHED", "ESTABLISHED"), e)
        self.assertEqual((e["target"]["sheet"], e["target"]["range"]), (sheet, rng), e["reference"])
        if section:
            self.assertEqual(e["target"]["section"], section)
        if cols is not None:
            self.assertEqual(e["target"]["columns"], cols)
        self.assertIs(e["external"], False)
        return e

    def unres(self, e, reason):
        self.assertEqual((e["status"], e["target"]["status"], e["target"]["target_range"], e["reason"]),
                         ("UNRESOLVED", "UNRESOLVED", "NOT_ESTABLISHED", reason), e)
        t = e["target"]
        for k in ("range", "bounds", "regions", "cell_id"):     # no exact source range claimed
            self.assertNotIn(k, t, e["reference"])
        return t

    # 1-4 section items over all columns
    def test_01_headers(self):
        self.est(1, "A1:D1", section="HEADERS", cols=[])

    def test_02_data(self):
        self.est(2, "A2:D4", section="DATA")

    def test_03_totals(self):
        self.est(3, "A5:D5", section="TOTALS")

    def test_04_all(self):
        self.est(4, "A1:D5", section="ALL")

    # 5-8 one column
    def test_05_headers_one_column(self):
        e = self.est(5, "C1", section="HEADERS", cols=["Amount"])
        self.assertEqual(e["target"]["cell_id"], provenance.resolve_cell(self.c, "Items", "C1")["cell_id"])
        self.assertEqual(provenance.resolve_cell(self.c, "Items", "C1")["raw_value"], "Amount")

    def test_06_data_one_column(self):
        self.est(6, "C2:C4", section="DATA", cols=["Amount"])

    def test_07_totals_one_column(self):
        self.est(7, "C5", section="TOTALS", cols=["Amount"])

    def test_08_ordinary_column(self):
        e = self.est(8, "C2:C4", section="DATA", cols=["Amount"])
        self.assertEqual(e["target"]["kind"], "NATIVE_TABLE_COLUMN")

    # 9-10 current row
    def test_09_implicit_current_row_inside_table(self):
        for r in (2, 3, 4):
            q, a = edge(self.c, "Items", "D%d" % r, "[@Qty]"), edge(self.c, "Items", "D%d" % r, "[@Amount]")
            self.assertEqual((q["status"], q["target"]["range"], a["target"]["range"]), ("ESTABLISHED", "B%d" % r, "C%d" % r))
            self.assertEqual(q["target"]["section"], "THIS_ROW")
        tot = edge(self.c, "Items", "C5")                       # totals-row SUBTOTAL([Amount]) -> the data body
        self.assertEqual((tot["status"], tot["target"]["range"]), ("ESTABLISHED", "C2:C4"))

    def test_10_explicit_this_row(self):
        e = edge(self.c, "Items", "F3")
        self.assertEqual((e["status"], e["target"]["range"], e["target"]["section"]), ("ESTABLISHED", "C3", "THIS_ROW"))
        g = edge(self.c, "Items", "G3")                         # current row x a column range
        self.assertEqual((g["status"], g["target"]["range"]), ("ESTABLISHED", "B3:C3"))

    # 11 columns
    def test_11_column_range_and_separate_areas(self):
        self.est(9, "B2:C4", cols=["Qty", "Amount"])
        t = self.unres(self.at(10), "MULTIPLE_COLUMN_AREAS_UNSUPPORTED")
        self.assertEqual([(x["range"], x["status"]) for x in t["candidate_targets"]],
                         [("A2:A4", "CANDIDATE"), ("C2:C4", "CANDIDATE")])
        self.assertNotIn("A2:C4", json.dumps(self.at(10)))     # never a bounding rectangle

    # 12-13 absent sections / metadata
    def test_12_table_without_totals_row(self):
        for k in (11, 12):
            t = self.unres(self.at(k), "TOTALS_ROW_NOT_PRESENT")
            self.assertEqual((t["table"], t["table_range"], t["table_identity"]), ("Table2", "A1:B3", "ESTABLISHED"))
        self.assertNotIn("A4", json.dumps(self.at(11)))         # no invented totals row

    def test_13_missing_or_unsupported_header_metadata(self):
        self.unres(self.at(13), "HEADER_ROW_NOT_PRESENT")
        self.est(14, "A1:A2", sheet="Third", cols=["Val"])     # headerRowCount=0: the data body starts at row 1
        self.unres(self.at(15), "TABLE_DEFINITION_NOT_ESTABLISHED")   # one declared column over a two-column range

    # 14 current row outside context
    def test_14_current_row_outside_context(self):
        t = self.unres(self.at(16), "THIS_ROW_CONTEXT_NOT_ESTABLISHED")
        self.assertEqual([(x["range"], x["status"]) for x in t["candidate_targets"]], [("C2:C4", "CANDIDATE")])
        self.unres(edge(self.c, "Items", "F9"), "THIS_ROW_CONTEXT_NOT_ESTABLISHED")   # row 9 is not a data row

    # 15 unsupported combinations; supported pairs
    def test_15_combined_selectors(self):
        for k in (17, 18):
            t = self.unres(self.at(k), "SELECTOR_COMBINATION_UNSUPPORTED")
            self.assertEqual(t["selector"], self.FORMULAS[k - 1][len("SUM(Table1"):-1])
        self.est(20, "B1:B4", section="HEADERS_AND_DATA", cols=["Qty"])
        self.est(21, "B2:B5", section="DATA_AND_TOTALS", cols=["Qty"])
        self.est(22, "A2:D4", section="DATA")                    # Table1[] -> the data body, never the whole table

    # 16 table identity not established
    def test_16_unresolved_table_identity(self):
        e = self.at(19)
        self.assertEqual((e["status"], e["reference_class"], e["external"]), ("UNRESOLVED", "UNRESOLVED_REFERENCE", None))
        self.assertNotIn("regions", e["target"])

    # original evidence unchanged
    def test_original_formula_and_cached_value(self):
        for k, x in enumerate(self.FORMULAS, start=1):
            e = self.at(k)
            self.assertEqual((e["source"]["formula"], e["source"]["cached_value"], e["evaluated"]), ("=" + x, 7, False))
            rec = provenance.resolve_cell(self.c, "Summary", "B%d" % k)["formula"]
            self.assertEqual((rec["formula"], rec["cached_value"], rec["interpretation"]), ("=" + x, 7, "NOT_EVALUATED"))
        self.assertEqual(self.p.read_bytes(), self.bytes)

    def test_unresolved_targets_never_reach_consumers(self):
        w = wbk(self.c)
        unresolved = {e["edge_id"] for e in w["dependencies"]["edges"] if e["status"] != "ESTABLISHED"}
        self.assertTrue(len(unresolved) >= 10)
        for r in w["relationships"]:
            self.assertFalse(set(r.get("edges") or []) & unresolved, r)
        for ids in w["dependencies"]["dependents"].values():
            self.assertFalse(set(ids) & unresolved)
        for sc in w["summary_correspondence"]:
            self.assertFalse({x["edge"] for x in sc["references"]} & unresolved)
        # the accepted P1 restrictions stay unconditional
        self.assertEqual(w["authority"]["financial"], "NOT_ESTABLISHED")
        self.assertTrue(all(r.get("financial_authority", "NOT_ESTABLISHED") == "NOT_ESTABLISHED" for r in w["relationships"]))


class S_Witnesses(unittest.TestCase):
    def test_17_structured_beside_external(self):
        p = M.book("s_ext.xlsx", [dict(name="Items", tables=[("Table1", "A1:B3", ["Description", "Amount"])],
                                       cells=table(["Description", "Amount"], [["Pump", 111], ["Motor", 222]])),
                                  dict(name="Summary", cells=[f("B1", "SUM(Table1[Amount])+[1]Sheet1!A1", cached=333)])],
                   external=["Other.xlsx"])
        c = card(p)
        es = {e["reference_class"]: e for e in edges(c, "B1")}
        st = es["LOCAL_STRUCTURED_TABLE"]
        self.assertEqual((st["status"], st["target"]["range"], st["external"]), ("ESTABLISHED", "B2:B3", False))
        ex = es["EXTERNAL_WORKBOOK"]
        self.assertEqual((ex["status"], ex["external"], ex["target"]["opened"]), ("ESTABLISHED", True, False))
        self.assertIs(provenance.resolve_cell(c, "Summary", "B1")["formula"]["external_reference"], True)

    def test_18_accepted_structured_xlsx_b3_witness(self):
        p = P21_REVIEW / "structured.xlsx"
        if not p.exists():
            self.skipTest("accepted P2.1 review fixture not present")
        before = p.read_bytes()
        c = card(p)
        e = edge(c, "Items", "B3")
        self.assertEqual((e["status"], e["target"]["range"], e["target"]["section"]), ("ESTABLISHED", "B2", "DATA"))
        rec = provenance.resolve_cell(c, "Items", "B3")["formula"]
        self.assertEqual((rec["formula"], rec["external_reference"], rec["reference_classes"], rec["stored_result"],
                          rec["cached_value"], rec["interpretation"]),
                         ("=SUM(Table1[Amount])", False, ["LOCAL_STRUCTURED_TABLE"], "NOT_STORED", None, "NOT_EVALUATED"))
        self.assertEqual(p.read_bytes(), before)

    def test_exact_independent_headers_witness(self):
        p = INDEPENDENT / "boundary_headers.xlsx"
        if not p.exists():
            self.skipTest("independent P2.2 acceptance fixture not present")
        before = p.read_bytes()
        c = card(p)
        e = edge(c, "Summary", "B1")
        self.assertEqual(e["reference"], "Table1[[#Headers],[Amount]]")
        self.assertEqual((e["status"], e["target"]["sheet"], e["target"]["range"], e["target"]["section"]),
                         ("ESTABLISHED", "Items", "B1", "HEADERS"))
        self.assertEqual(provenance.resolve_cell(c, "Items", "B1")["raw_value"], "Amount")
        self.assertNotIn("B2:B3", json.dumps(e))
        self.assertEqual((e["source"]["formula"], e["source"]["cached_value"]), ("=SUM(Table1[[#Headers],[Amount]])", 111))
        self.assertEqual(p.read_bytes(), before)
        t = edge(card(INDEPENDENT / "boundary_thisrow.xlsx"), "Summary", "B1")    # current row from another sheet
        self.assertEqual((t["status"], t["reason"]), ("UNRESOLVED", "THIS_ROW_CONTEXT_NOT_ESTABLISHED"))
        u = card(INDEPENDENT / "boundary_unknown.xlsx")                            # undeclared column
        self.assertEqual(edge(u, "Summary", "B1")["status"], "UNRESOLVED")
        self.assertFalse([r for r in wbk(u)["relationships"] if r["type"] == "FORMULA_REFERENCE"])

    def test_parser_selector_syntax(self):
        P = workbook.parse_selector
        self.assertEqual(P("[[#This Row],[A]:[C]]"), dict(sections=["THIS_ROW"], columns=[("A", "C")], error=""))
        self.assertEqual(P("[@[Unit Price]]"), dict(sections=["THIS_ROW"], columns=[("Unit Price",) * 2], error=""))
        self.assertEqual(P("[Rate '[%']]")["columns"], [("Rate [%]",) * 2])
        self.assertEqual(P("[#Bogus]")["error"], "SPECIAL_ITEM_UNSUPPORTED")
        self.assertEqual(P("[[A]")["error"], "SELECTOR_SYNTAX_UNRECOGNISED")


# ── R: the common resource gate ─────────────────────────────────────────────────────────────────────────────────
def forced(budget=None, sxml=None, refuse=False):
    """Fault injection on the REAL fallback path: the streaming reader raises _SparseUnavailable inside _xlsx (as
    incompatible openpyxl internals would) and load_workbook is wrapped to count dense workbook objects."""
    ps = [patch.object(loader, "_xlsx_sparse", side_effect=loader._SparseUnavailable("injected: streaming internals")),
          patch.object(openpyxl, "load_workbook", wraps=openpyxl.load_workbook) if not refuse else
          patch.object(openpyxl, "load_workbook", side_effect=DenseAllocation("dense workbook object requested"))]
    if budget is not None:
        ps.append(patch.object(loader, "GRID_POSITION_BUDGET", budget))
    if sxml is not None:
        ps.append(patch.object(loader, "_sheet_xml_cells", side_effect=sxml))
    return ps


class DenseAllocation(BaseException):
    """Raised INSTEAD of a dense allocation in the refusal controls: a mechanism that reaches load_workbook fails the
    control without ever materialising the grid / merge (BaseException, so no loader `except Exception` hides it)."""


def run_forced(p, **kw):
    ps = forced(**kw)
    mocks = [x.start() for x in ps]
    try:
        return loader.load_document(str(p), p.name, lambda _: None), mocks[1]
    finally:
        for x in reversed(ps):
            x.stop()


class R_Resource(unittest.TestCase):
    def small(self, name):
        return book(name, [dict(name="Items", cells=table(["Description", "Amount"], [["Pump", 111], ["Motor", 222]]))])

    def limited(self, d, lw, p, sha):
        self.assertEqual(lw.call_count, 0)                                   # no dense workbook was ever created
        self.assertEqual((d["grids"], d["pages"]), ([], []))
        self.assertEqual(d["resource_limited"]["status"], "RESOURCE_LIMITED")
        self.assertTrue(any(a["reason"].startswith("RESOURCE_LIMIT: DENSE_FALLBACK_REFUSED") for a in d["abstained"]))
        self.assertEqual((d["sha256"], hashlib.sha256(p.read_bytes()).hexdigest()), (sha, sha))
        c = analysis.analyse_document(d)
        inv = c["source_inventory"]
        self.assertEqual(inv["status"], "RESOURCE_LIMITED")                  # never EMPTY / COMPLETE
        self.assertTrue(any(w.startswith("RESOURCE_LIMITED") for w in inv["warnings"]))
        self.assertTrue(any(r.startswith("RESOURCE_LIMITED") for r in c["review_points"]))
        w = wbk(c)
        names = [ps["name"] for ps in d["package_sheets"] if ps["part_kind"] == "worksheet"]
        self.assertTrue(names)
        self.assertEqual([x["name"] for x in w["sheets"] if x["content"] == "NOT_READ_RESOURCE_LIMITED"], names)
        self.assertTrue(any(x["code"] == "RESOURCE_LIMITED" for x in w["limitations"]))
        self.assertEqual((c["full_extraction"]["native_cells"], w["regions"], w["dependencies"]["edges"]), ({}, [], []))
        self.assertFalse((c.get("invoice") or {}).get("lines"))
        return c

    def test_a_primary_small(self):
        d = load(self.small("r_a.xlsx"))
        self.assertEqual(d["grids"][0]["traversal"], "STORED_CELLS")
        self.assertNotIn("resource_limited", d)

    def test_b_permitted_fallback_same_cells(self):
        p = self.small("r_b.xlsx")
        prim = load(p)
        d, lw = run_forced(p)
        self.assertEqual(lw.call_count, 2)                                   # the dense reader ran, within budget
        g = d["grids"][0]
        self.assertEqual((g["traversal"], g["grid_budget"]["status"], g["grid_budget"]["positions"]),
                         ("DENSE_ROWS", "WITHIN_BUDGET", 6))
        self.assertTrue(any(a["reason"].startswith("SPARSE_READER_UNAVAILABLE") for a in d["abstained"]))
        cells = lambda doc: {(r["cell"], r["raw_value"]) for r in provenance.native_cells(doc)[0].values()}
        self.assertEqual(cells(d), cells(prim))
        self.assertEqual(analysis.analyse_document(d)["source_inventory"]["status"], "PARTIAL")   # method change disclosed

    def test_c_exact_independent_counterexample(self):
        p = INDEPENDENT / "boundary_fallback.xlsx"
        if not p.exists():
            p = self.small("r_c.xlsx")
        sha = hashlib.sha256(p.read_bytes()).hexdigest()
        d, lw = run_forced(p, budget=2, refuse=True)
        self.limited(d, lw, p, sha)
        pre = d["resource_limited"]["preflight"]
        self.assertEqual((pre["status"], pre["positions"], pre["budget"]), ("EXCEEDED", 6, 2))

    def test_d_sparse_far_apart(self):
        p = book("r_d.xlsx", [dict(name="Data", cells=[s("A1", "x"), s("Z200000", "far")])])
        self.assertEqual(load(p)["grids"][0]["traversal"], "STORED_CELLS")    # the primary reader stays bounded
        d, lw = run_forced(p, refuse=True)                                   # 26 x 200,000 > 2,000,000
        self.limited(d, lw, p, hashlib.sha256(p.read_bytes()).hexdigest())
        self.assertEqual(d["resource_limited"]["preflight"]["positions"], 26 * 200000)

    def test_e_large_merge_not_materialised(self):
        p = book("r_e.xlsx", [dict(name="M", merges=["A1:ZZ100000"], cells=[s("A1", "Merged")])])
        d0 = load(p)
        self.assertEqual(d0["grids"][0]["merged_ranges"], ["A1:ZZ100000"])
        d, lw = run_forced(p, refuse=True)                                   # 702 x 100,000 MergedCell objects refused
        self.limited(d, lw, p, hashlib.sha256(p.read_bytes()).hexdigest())

    def test_f_unknown_positions(self):
        p = self.small("r_f.xlsx")
        d, lw = run_forced(p, sxml=lambda path: {}, refuse=True)                          # package inventory unavailable
        self.limited(d, lw, p, hashlib.sha256(p.read_bytes()).hexdigest())
        self.assertEqual(d["resource_limited"]["preflight"]["status"], "UNKNOWN")
        q = book("r_f2.xlsx", [dict(name="Items", cells=[s("A1", "x"), s("B1", "no ref")])])
        with zipfile.ZipFile(q) as z:                        # a stored cell without a reference: position not stated
            items = [(i, z.read(i.filename)) for i in z.infolist()]
        with zipfile.ZipFile(q, "w") as z:
            for i, b in items:
                z.writestr(i, b.replace(b'<c r="B1" ', b'<c ') if i.filename == "xl/worksheets/sheet1.xml" else b)
        raw = zipfile.ZipFile(q).read("xl/worksheets/sheet1.xml").decode()
        self.assertIn('<c t="inlineStr">', raw)
        d2, lw2 = run_forced(q, refuse=True)
        self.limited(d2, lw2, q, hashlib.sha256(q.read_bytes()).hexdigest())
        self.assertIn("without a reference", d2["resource_limited"]["preflight"]["sheets"][0]["reason"])

    def test_g_formula_only_fallback(self):
        p = book("r_g.xlsx", [dict(name="Calc", cells=[f("A1", "B5*2"), f("A2", "A1+1", cached=11)])])
        d, lw = run_forced(p)
        g = d["grids"][0]
        self.assertEqual((lw.call_count, g["grid_budget"]["status"], sorted(g["formula_cells"])), (2, "WITHIN_BUDGET", ["A1", "A2"]))
        self.assertEqual(g["formula_cells"]["A2"]["cached_value"], 11)

    def test_h_blank_and_empty_string_fallback(self):
        p = book("r_h.xlsx", [dict(name="S", cells=[s("A1", "Label"), M.empty_string("B2"), M.blank("B3"), n("B4", 0)])])
        d, lw = run_forced(p)
        g = d["grids"][0]
        self.assertEqual((g["empty_text_cells"], g["explicit_blank_cells"]), (["B2"], ["B3"]))

    def test_i_missing_worksheet_part(self):
        p = book("r_i.xlsx", [dict(name="One", cells=[s("A1", "x")]), dict(name="Two", cells=[s("A1", "y")])])
        with zipfile.ZipFile(p) as z:
            items = [(i, z.read(i.filename)) for i in z.infolist() if i.filename != "xl/worksheets/sheet2.xml"]
        with zipfile.ZipFile(p, "w") as z:
            for i, b in items:
                z.writestr(i, b)
        d, lw = run_forced(p, refuse=True)
        self.limited(d, lw, p, hashlib.sha256(p.read_bytes()).hexdigest())
        self.assertEqual([x["part_present"] for x in d["package_sheets"]], [True, False])

    def test_gate_precedes_every_dense_allocation(self):
        """_xlsx_dense itself is gated: any caller reaches the preflight before load_workbook."""
        p = self.small("r_gate.xlsx")
        doc = dict(name=p.name, sha256="x", pages=[], grids=[], abstained=[])
        with patch.object(loader, "GRID_POSITION_BUDGET", 1), \
                patch.object(openpyxl, "load_workbook", side_effect=AssertionError("dense allocation")):
            loader._xlsx_dense(str(p), doc)
        self.assertEqual(doc["resource_limited"]["preflight"]["status"], "EXCEEDED")


# ── L: lifecycle, cache and consumers ─────────────────────────────────────────────────────────────────────────────
class L_Lifecycle(unittest.TestCase):
    def setUp(self):
        import tempfile
        self.store = Path(tempfile.mkdtemp(prefix="p22t_store_", dir=T))
        os.environ["DOCINT_DIR"] = str(self.store)

    def docs(self, *ps):
        return [dict(name=p.name, path=str(p), sha256=hashlib.sha256(p.read_bytes()).hexdigest()) for p in ps]

    def test_budget_is_a_cache_dependency(self):
        p = M.book("l_b.xlsx", [dict(name="Items", cells=table(["Description", "Amount"], [["Pump", 1]]))])
        service.analyse_documents("p22tb", self.docs(p), ocr_reader=lambda _: None)
        self.assertEqual(service.analyse_documents("p22tb", self.docs(p), ocr_reader=lambda _: None)["stats"]["reused"], [p.name])
        with patch.object(loader, "GRID_POSITION_BUDGET", 5):
            r = service.analyse_documents("p22tb", self.docs(p), persist=False, ocr_reader=lambda _: None)
        self.assertEqual((r["stats"]["analysed"], r["stats"]["reused"]), ([p.name], []))

    def test_resource_limited_card_identifiable_never_reused_history_kept(self):
        p = M.book("l_r.xlsx", [dict(name="Items", cells=table(["Description", "Amount"], [["Pump", 111]]))])
        first = service.analyse_documents("p22tr", self.docs(p), ocr_reader=lambda _: None)
        good = first["cards"][0]
        ps = forced(budget=2)
        [x.start() for x in ps]
        try:
            lim = service.analyse_documents("p22tr", self.docs(p), ocr_reader=lambda _: None)
            again = service.analyse_documents("p22tr", self.docs(p), ocr_reader=lambda _: None)
        finally:
            for x in reversed(ps):
                x.stop()
        self.assertEqual(lim["cards"][0]["source_inventory"]["status"], "RESOURCE_LIMITED")
        self.assertEqual((again["stats"]["analysed"], again["stats"]["reused"]), ([p.name], []))   # never reused
        st = json.loads(Path(service.store_path("p22tr")).read_text(encoding="utf-8"))
        v = st["document_versions"][good["document_version_id"]]
        self.assertEqual(v["analysis_history"][-1]["state"], "RESOURCE_LIMITED")
        H = lambda x: hashlib.sha256(schemas.canonical_json(x).encode()).hexdigest()
        self.assertEqual(H(service.history_card(st, v["version_id"], 0)), H(good))   # the earlier card, exact
        back = service.analyse_documents("p22tr", self.docs(p), ocr_reader=lambda _: None)
        self.assertEqual(back["cards"][0]["source_inventory"]["status"], "COMPLETE")

    def test_pre_correction_card_not_served_read_only_preserves_bytes(self):
        p = main_book("l_pre.xlsx", ["SUM(Table1[[#Headers],[Amount]])"])
        with patch.object(service, "DOCINT_RULES_VERSION", "docint-rules-1.24"), \
                patch.object(loader, "EXTRACTOR_VERSION", "docint-loader-1.9"), \
                patch.object(workbook, "WORKBOOK_VERSION", "docint-workbook-1.0"), \
                patch.object(workbook, "_structured_target", PRE_CORRECTION):
            old = service.analyse_documents("p22tp", self.docs(p), ocr_reader=lambda _: None)
        bad = edge(old["cards"][0], "Summary", "B1")
        self.assertEqual((bad["status"], bad["target"]["range"]), ("ESTABLISHED", "C2:C4"))   # the defect, stored
        path = Path(service.store_path("p22tp"))
        before = path.read_bytes()
        ro = service.analyse_documents("p22tp", self.docs(p), persist=False, ocr_reader=lambda _: None)
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(ro["stats"]["analysed"], [p.name])                                    # never served stale
        self.assertEqual(edge(ro["cards"][0], "Summary", "B1")["target"]["range"], "C1")
        rw = service.analyse_documents("p22tp", self.docs(p), ocr_reader=lambda _: None)
        self.assertEqual(edge(rw["cards"][0], "Summary", "B1")["target"]["range"], "C1")
        reuse = service.analyse_documents("p22tp", self.docs(p), ocr_reader=lambda _: None)
        self.assertEqual(reuse["stats"]["reused"], [p.name])                                   # compatible reuse
        st = json.loads(path.read_text(encoding="utf-8"))
        v = st["document_versions"][rw["cards"][0]["document_version_id"]]
        self.assertEqual([h["rules_version"] for h in v["analysis_history"]], ["docint-rules-1.24", schemas.DOCINT_RULES_VERSION])
        old_card = service.history_card(st, v["version_id"], 0)
        self.assertEqual(edge(old_card, "Summary", "B1")["target"]["range"], "C2:C4")        # history kept as it was

    def test_http_gef_chat_reader(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        import backend.api.query as api
        from components.document_analysis import build_view
        p = main_book("l_http.xlsx", ["SUM(Table1[[#Headers],[Amount]])", "Table1[@Amount]", "SUM(Table1[[Item],[Amount]])"])
        up = T / "uploads_t"
        case = "p22t-consumers"
        (up / case).mkdir(parents=True, exist_ok=True)
        (up / case / p.name).write_bytes(p.read_bytes())
        app = FastAPI()
        app.include_router(api.router)
        with patch.dict(os.environ, DOCINT_DIR=str(T / "consumer_store_t"), UPLOAD_DIR=str(up)), \
                patch.object(api, "nyaai_query", side_effect=AssertionError("provider forbidden")) as provider, \
                TestClient(app) as client:
            full = client.get("/docint/%s/document" % case, params={"name": p.name})
            bulk = client.get("/docint/" + case)
            compact = client.get("/docint/" + case, params={"persist": False})
        self.assertEqual([r.status_code for r in (full, bulk, compact)], [200] * 3)
        self.assertEqual(provider.call_count, 0)
        c = full.json()
        self.assertEqual(edge(c, "Summary", "B1")["target"]["range"], "C1")
        for k, reason in ((2, "THIS_ROW_CONTEXT_NOT_ESTABLISHED"), (3, "MULTIPLE_COLUMN_AREAS_UNSUPPORTED")):
            e = edge(c, "Summary", "B%d" % k)
            self.assertEqual((e["status"], e["reason"]), ("UNRESOLVED", reason))
            self.assertNotIn("regions", e["target"])
        bad = {edge(c, "Summary", "B%d" % k)["edge_id"] for k in (2, 3)}
        self.assertFalse([r for r in c["full_extraction"]["workbook"]["relationships"] if set(r.get("edges") or []) & bad])
        for body in (bulk.json(), compact.json()):
            card_ = next(x for x in body["cards"] if x["identification"]["name"] == p.name)
            self.assertEqual(card_["workbook"]["counts"]["unresolved_edges"], 2)   # compact keeps them unresolved
            self.assertNotIn("full_extraction", card_)
        ev, _ = gef.to_evidence(c, case)
        self.assertFalse([e for e in ev if any(b in json.dumps(e.provenance_chain) for b in bad)])
        md = chat.render_summary(dict(cards=[c], classification_counts={}))
        self.assertIn("Workbook structure", md)
        build_view(c)
        with patch.dict(os.environ, DOCINT_DIR=str(T / "consumer_store_t")):
            stored = json.loads(Path(service.store_path(case)).read_text(encoding="utf-8"))   # persisted analysis
        rec = stored["documents"][p.name]["card"]
        self.assertEqual(edge(rec, "Summary", "B1")["target"]["range"], "C1")
        self.assertEqual(edge(rec, "Summary", "B2")["status"], "UNRESOLVED")


def PRE_CORRECTION(ctx, ref, sheet, row=None):
    """The reviewed (pre-correction) mechanism, verbatim in effect: the special item is dropped and the column's body
    rows are ESTABLISHED -- used only to write a genuine pre-correction card into an isolated store."""
    import re
    t = ctx.tables.get((ref.get("table") or "").lower())
    b = workbook.parse_bounds(t["ref"])
    tokens = re.findall(r"\[([^\[\]]+)\]", ref.get("text", ""))
    cols = [x.lstrip("@").strip() for x in tokens if not x.lstrip("@").startswith("#") and x.lstrip("@").strip()]
    idx = sorted(t["columns"].index(c) for c in cols)
    body = dict(b, c1=b["c1"] + idx[0], c2=b["c1"] + idx[-1], r1=b["r1"] + (t.get("header_row_count") or 0),
                r2=b["r2"] - (t.get("totals_row_count") or 0))
    out = workbook._target(ctx, t["sheet"], body, "NATIVE_TABLE_COLUMN")
    out.update(table=t["display_name"], columns=cols, status="ESTABLISHED")
    return out


if __name__ == "__main__":
    unittest.main(verbosity=2)
