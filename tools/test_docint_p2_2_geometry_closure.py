"""DOCINT-P2.2 final geometry closure -- native table geometry validity (gate 1) and final structured-reference target
containment (gate 2). Offline maintained suite (no provider, no network, no production storage).

Every expected range below is written from the fixture's OWN native definition by plain arithmetic in this file --
never by calling the application function under test.

  G  gate 1      table_geometry over declared definitions: valid, header / totals / combined counts past the height,
                 zero header / totals rows, empty data body, column count / names / ids, reversed / row-zero / malformed
                 ranges, malformed counts, duplicate table name, unknown worksheet
  C  gate 2      _containment: row zero, reversed, outside the table, outside the selector section, outside the selected
                 columns, another worksheet; current-row context through _structured_target
  M  matrix      real hand-written workbooks: heights 1-3 x header 0-4 x totals 0-4 x {#Headers, #Data, #Totals, #All};
                 every ESTABLISHED target checked against the containment invariant
  L  loader      absent attributes take the ECMA-376 default; a present malformed value is None (never a default,
                 never a crash), the declaration kept verbatim
  W  witnesses   the reviewer's exact retained A (headerRowCount=4) / B (totalsRowCount=4) / overlapping fixtures and
                 their in-repo regenerations; C: the actual HTTP route, relationships, summary, GEF, chat, reader
  V  controls    valid #Headers / #Data / #Totals / #All and the original P22-B1 witness stay ESTABLISHED
Usage: venv\\Scripts\\python.exe tools\\test_docint_p2_2_geometry_closure.py
"""
import json
import os
import shutil
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_docint_p2_2_workbook as M  # noqa: E402  (stubs env loading, isolates DOCINT_DIR under its temp root)
from test_docint_p2_2_targeted_closure import edge, set_table  # noqa: E402
from test_docint_p2_2_workbook import book, card, f, s, table, wbk  # noqa: E402

from backend.docint import chat, gef, loader, schemas, service, workbook  # noqa: E402

REVIEW = Path("D:/ClaimBrain_review/docint_p2_2_final_targeted_acceptance_20261206")
INDEPENDENT = Path("D:/ClaimBrain_review/docint_p2_2_independent_acceptance_20261206")
COLS = ["Description", "Amount"]


def tdef(ref="A1:B4", hc=1, tc=0, cols=None, **extra):
    t = dict(name="T", display_name="T", ref=ref, sheet="Items", header_row_count=hc, totals_row_count=tc,
             columns=list(COLS if cols is None else cols), status="DECLARED")
    t.update(extra)
    return t


def findings(t, sheets=None):
    return workbook.table_geometry(t, sheets)["findings"]


def items_book(name, height, formulas, **attrs):
    """Items!A1:B<height> = Table1 (Description, Amount), every row filled; Summary!B<k> = formula k."""
    rows = [["r%d" % r, r * 10] for r in range(2, height + 1)]
    p = book(name, [dict(name="Items", tables=[("Table1", "A1:B%d" % height, COLS)], cells=table(COLS, rows)),
                    dict(name="Summary", cells=[s("A1", "Total")] +
                         [f("B%d" % k, x, cached=0) for k, x in enumerate(formulas, start=1)])])
    if attrs:
        set_table(p, 1, **{k: str(v) for k, v in attrs.items()})
    return p


def assert_contained(tc, e, table_rows, section_rows, col):
    """THE common invariant for an ESTABLISHED structured target (independent of the application)."""
    b = e["target"]["bounds"]
    tc.assertTrue(b["r1"] >= 1 and b["c1"] >= 1 and b["r1"] <= b["r2"] and b["c1"] <= b["c2"], e)
    tc.assertTrue(table_rows[0] <= b["r1"] and b["r2"] <= table_rows[1], e)
    tc.assertTrue(section_rows[0] <= b["r1"] and b["r2"] <= section_rows[1], e)
    tc.assertEqual((b["c1"], b["c2"]), (col, col), e)
    tc.assertEqual(e["target"]["sheet"], "Items")


class G_Geometry(unittest.TestCase):
    def test_valid(self):
        g = workbook.table_geometry(tdef(), None)
        self.assertEqual((g["status"], g["findings"], g["height"], g["width"]), ("VALID", [], 4, 2))

    def test_header_count_past_height(self):
        self.assertIn("HEADER_ROWS_EXCEED_TABLE_HEIGHT", findings(tdef("A1:B3", hc=4)))

    def test_totals_count_past_height(self):
        self.assertIn("TOTALS_ROWS_EXCEED_TABLE_HEIGHT", findings(tdef("A1:B3", hc=0, tc=4)))

    def test_combined_past_height(self):
        self.assertEqual(findings(tdef("A1:B3", hc=2, tc=2)), ["HEADER_AND_TOTALS_ROWS_EXCEED_TABLE_HEIGHT"])

    def test_zero_header_and_zero_totals_valid(self):
        self.assertEqual(findings(tdef("A1:B3", hc=0, tc=0)), [])

    def test_empty_data_body_is_valid_geometry(self):
        self.assertEqual(findings(tdef("A1:B2", hc=1, tc=1)), [])   # no data body; #Data stays unresolved (M)

    def test_columns(self):
        self.assertIn("COLUMN_COUNT_NOT_TABLE_WIDTH", findings(tdef(cols=["Only"])))
        self.assertIn("COLUMN_NAME_DUPLICATE", findings(tdef(cols=["Amount", "amount"])))
        self.assertIn("COLUMN_NAME_MISSING", findings(tdef(cols=["", "Amount"])))
        self.assertIn("COLUMN_COUNT_DECLARATION_MISMATCH", findings(tdef(declared=dict(tableColumns_count="3"))))
        self.assertIn("COLUMN_IDS_INVALID", findings(tdef(column_ids=["1", "1"])))
        self.assertIn("COLUMN_IDS_INVALID", findings(tdef(column_ids=["1", None])))
        self.assertEqual(findings(tdef(column_ids=["1", "2"], declared=dict(tableColumns_count="2"))), [])

    def test_ranges(self):
        self.assertIn("TABLE_RANGE_REVERSED", findings(tdef("B4:A1")))
        self.assertIn("TABLE_RANGE_SYNTAX_INVALID", findings(tdef("A0:B3")))
        self.assertIn("TABLE_RANGE_SYNTAX_INVALID", findings(tdef("A:B")))
        self.assertIn("TABLE_RANGE_SYNTAX_INVALID", findings(tdef("")))
        self.assertIn("TABLE_RANGE_OUTSIDE_WORKSHEET", findings(tdef("A1:XFE4")))

    def test_unsupported_metadata(self):
        self.assertIn("HEADER_ROW_COUNT_INVALID", findings(tdef(hc=None)))
        self.assertIn("TOTALS_ROW_COUNT_INVALID", findings(tdef(tc=-1)))
        self.assertIn("HEADER_ROW_COUNT_INVALID", findings(tdef(hc=True)))      # a bool is not a count
        self.assertIn("TABLE_STATUS_NOT_DECLARED", findings(tdef(status="TABLE_PART_UNREADABLE")))
        self.assertIn("TABLE_NAME_NOT_UNIQUE", findings(tdef(duplicate_name=True)))
        self.assertIn("TABLE_WORKSHEET_NOT_ESTABLISHED", findings(tdef(), sheets={"Other": {}}))


class C_Containment(unittest.TestCase):
    T = dict(r1=1, c1=1, r2=4, c2=2)

    def c(self, tgt, rows=(1, 4), cols=(1, 2), sheet="Items"):
        return workbook._containment(dict(zip(("r1", "c1", "r2", "c2"), tgt)), self.T, rows, cols, sheet, "Items")

    def test_inside(self):
        self.assertEqual(self.c((2, 2, 3, 2), rows=(2, 3), cols=(2, 2)), [])

    def test_row_zero(self):
        self.assertIn("TARGET_COORDINATE_INVALID", self.c((0, 2, 3, 2)))

    def test_reversed(self):
        self.assertIn("TARGET_RANGE_REVERSED", self.c((3, 2, 2, 2)))

    def test_outside_table(self):
        self.assertIn("TARGET_OUTSIDE_NATIVE_TABLE", self.c((1, 2, 5, 2), rows=(1, 9)))

    def test_outside_selector(self):
        self.assertEqual(self.c((1, 2, 2, 2), rows=(1, 1), cols=(2, 2)), ["TARGET_OUTSIDE_SELECTOR_SECTION"])

    def test_outside_columns(self):
        self.assertEqual(self.c((2, 1, 2, 2), rows=(2, 3), cols=(2, 2)), ["TARGET_OUTSIDE_SELECTED_COLUMNS"])

    def test_other_sheet(self):
        self.assertIn("TARGET_WORKSHEET_NOT_TABLE_WORKSHEET", self.c((2, 2, 2, 2), sheet="Summary"))

    def test_current_row_context(self):
        t = tdef("A1:B4", hc=1, tc=1)
        t["geometry"] = workbook.table_geometry(t, None)
        ctx = workbook._Ctx({}, {}, {}, {"t": t}, [], [], {})
        ref = dict(table="T", text="T[@Amount]")
        for row, sheet in ((0, "Items"), (1, "Items"), (4, "Items"), (5, "Items"), (None, "Items"), (2, "Summary")):
            r = workbook._structured_target(ctx, ref, sheet, row)
            self.assertEqual((r["status"], r["reason"]), ("UNRESOLVED", "THIS_ROW_CONTEXT_NOT_ESTABLISHED"), (row, sheet))
            self.assertNotIn("range", r)
        r = workbook._structured_target(ctx, ref, "Items", 3)
        self.assertEqual((r["status"], r["range"]), ("ESTABLISHED", "B3"))

    def test_invalid_definition_never_calculates(self):
        t = tdef("A1:B3", hc=4)
        t["geometry"] = workbook.table_geometry(t, None)
        ctx = workbook._Ctx({}, {}, {}, {"t": t}, [], [], {})
        for sel in ("T[[#Headers],[Amount]]", "T[#All]", "T[Amount]", "T[[#Totals],[Amount]]", "T[@Amount]"):
            r = workbook._structured_target(ctx, dict(table="T", text=sel), "Items", 2)
            self.assertEqual((r["status"], r["reason"], r["target_range"]),
                             ("UNRESOLVED", "TABLE_DEFINITION_NOT_ESTABLISHED", "NOT_ESTABLISHED"), sel)
            for k in ("range", "bounds", "regions", "cell_id"):
                self.assertNotIn(k, r, sel)
            self.assertEqual(r["candidate_targets"], [])
            self.assertEqual((r["table_range"], r["table_metadata"]["header_row_count"], r["table_identity"]),
                             ("A1:B3", 4, "ESTABLISHED"))
            self.assertIn("HEADER_ROWS_EXCEED_TABLE_HEIGHT", r["table_geometry"]["findings"])


class M_Matrix(unittest.TestCase):
    """Heights 1-3 x headerRowCount 0-4 x totalsRowCount 0-4 through the real analysis path."""
    SEL = {"HEADERS": "SUM(Table1[[#Headers],[Amount]])", "DATA": "SUM(Table1[[#Data],[Amount]])",
           "TOTALS": "SUM(Table1[[#Totals],[Amount]])", "ALL": "SUM(Table1[[#All],[Amount]])"}

    def test_matrix(self):
        n = est = 0
        for h in (1, 2, 3):
            for hc in range(5):
                for tc in range(5):
                    p = items_book("m_%d_%d_%d.xlsx" % (h, hc, tc), h, list(self.SEL.values()),
                                   headerRowCount=hc, totalsRowCount=tc)
                    c = card(p)
                    valid = hc + tc <= h                       # independent geometry judgement
                    expect = dict(HEADERS=(1, hc) if hc else None, TOTALS=(h - tc + 1, h) if tc else None,
                                  DATA=(hc + 1, h - tc) if hc + 1 <= h - tc else None, ALL=(1, h))
                    for k, (sec, formula) in enumerate(self.SEL.items(), start=1):
                        e = edge(c, "Summary", "B%d" % k)
                        n += 1
                        if valid and expect[sec]:
                            r1, r2 = expect[sec]
                            rng = "B%d" % r1 if r1 == r2 else "B%d:B%d" % (r1, r2)
                            self.assertEqual((e["status"], e["target"]["range"]), ("ESTABLISHED", rng), (h, hc, tc, sec))
                            assert_contained(self, e, (1, h), expect[sec], 2)
                            est += 1
                        else:
                            self.assertEqual(e["status"], "UNRESOLVED", (h, hc, tc, sec, e))
                            self.assertEqual(e["target"]["target_range"], "NOT_ESTABLISHED")
                            self.assertNotIn("range", e["target"])
                            self.assertEqual(e["reason"], "TABLE_DEFINITION_NOT_ESTABLISHED" if not valid else
                                             dict(HEADERS="HEADER_ROW_NOT_PRESENT", TOTALS="TOTALS_ROW_NOT_PRESENT",
                                                  DATA="DATA_BODY_NOT_PRESENT")[sec], (h, hc, tc, sec))
                    unres = {x["edge_id"] for x in wbk(c)["dependencies"]["edges"] if x["status"] != "ESTABLISHED"}
                    self.assertFalse([r for r in wbk(c)["relationships"] if set(r.get("edges") or []) & unres])
                    self.assertFalse(any(x["edge"] in unres for sc in wbk(c)["summary_correspondence"]
                                         for x in sc["references"]))
        self.assertEqual(n, 300)
        print("matrix: %d references, %d ESTABLISHED (each contained)" % (n, est))


class L_Loader(unittest.TestCase):
    def native(self, p):
        return wbk(card(p))["native_tables"][0]

    def test_absent_defaults(self):
        nt = self.native(items_book("l_absent.xlsx", 3, ["SUM(Table1[[#Headers],[Amount]])"]))
        self.assertEqual((nt["header_row_count"], nt["totals_row_count"], nt["declared"]["headerRowCount"],
                          nt["declared"]["totalsRowCount"], nt["geometry"]["status"]), (1, 0, None, None, "VALID"))

    def test_malformed_kept_never_defaulted(self):
        for raw in ("x", "", "-1", "1.0", " 1"):
            p = items_book("l_bad.xlsx", 3, ["SUM(Table1[[#Headers],[Amount]])"], headerRowCount=raw)
            c = card(p)
            nt = wbk(c)["native_tables"][0]
            self.assertEqual((nt["header_row_count"], nt["declared"]["headerRowCount"]), (None, raw), raw)
            self.assertIn("HEADER_ROW_COUNT_INVALID", nt["geometry"]["findings"])
            e = edge(c, "Summary", "B1")
            self.assertEqual((e["status"], e["reason"]), ("UNRESOLVED", "TABLE_DEFINITION_NOT_ESTABLISHED"), raw)
            self.assertTrue(any(x["sheet"] == "Items" for x in wbk(c)["regions"]), raw)   # the sheet is still read

    def test_duplicate_columns_and_declared_count(self):
        p = book("l_dup.xlsx", [dict(name="Items", tables=[("Table1", "A1:B3", ["Amount", "Amount"])],
                                     cells=table(COLS, [["a", 1], ["b", 2]])),
                                dict(name="Summary", cells=[f("B1", "SUM(Table1[Amount])", cached=3)])])
        c = card(p)
        self.assertIn("COLUMN_NAME_DUPLICATE", wbk(c)["native_tables"][0]["geometry"]["findings"])
        self.assertEqual(edge(c, "Summary", "B1")["status"], "UNRESOLVED")


class W_Witnesses(unittest.TestCase):
    CASES = {"oversized_headers": (dict(headerRowCount=4), "SUM(Table1[[#Headers],[Amount]])",
                                   ["HEADER_ROWS_EXCEED_TABLE_HEIGHT", "HEADER_AND_TOTALS_ROWS_EXCEED_TABLE_HEIGHT"]),
             "oversized_totals": (dict(totalsRowCount=4), "SUM(Table1[[#Totals],[Amount]])",
                                  ["TOTALS_ROWS_EXCEED_TABLE_HEIGHT", "HEADER_AND_TOTALS_ROWS_EXCEED_TABLE_HEIGHT"]),
             "overlapping_sections": (dict(headerRowCount=2, totalsRowCount=2), "SUM(Table1[[#Headers],[Amount]])",
                                      ["HEADER_AND_TOTALS_ROWS_EXCEED_TABLE_HEIGHT"])}

    def regenerated(self, label):
        attrs, formula, _ = self.CASES[label]
        p = book("w_" + label + ".xlsx", [dict(name="Items", tables=[("Table1", "A1:B3", COLS)],
                                               cells=table(COLS, [["Pump", 111], ["Motor", 222]])),
                                          dict(name="Summary", cells=[s("A1", "Total"), f("B1", formula, cached=111)])])
        return set_table(p, 1, **{k: str(v) for k, v in attrs.items()})

    def check(self, c, label):
        attrs, formula, fnd = self.CASES[label]
        e = edge(c, "Summary", "B1")
        self.assertEqual((e["status"], e["reason"], e["target"]["status"], e["target"]["target_range"]),
                         ("UNRESOLVED", "TABLE_DEFINITION_NOT_ESTABLISHED", "UNRESOLVED", "NOT_ESTABLISHED"), label)
        for k in ("range", "bounds", "regions", "cell_id"):
            self.assertNotIn(k, e["target"], label)
        self.assertEqual(e["formula"] if "formula" in e else formula, formula)
        self.assertEqual((e["target"]["table"], e["target"]["table_range"]), ("Table1", "A1:B3"))
        meta = e["target"]["table_metadata"]
        self.assertEqual((meta["header_row_count"], meta["totals_row_count"], meta["columns"]),
                         (attrs.get("headerRowCount", 1), attrs.get("totalsRowCount", 0), COLS))
        self.assertEqual({k: meta["declared"][k] for k in attrs}, {k: str(v) for k, v in attrs.items()})
        self.assertEqual(e["target"]["table_geometry"]["findings"], fnd)
        nt = wbk(c)["native_tables"][0]
        self.assertEqual((nt["ref"], nt["geometry"]["status"]), ("A1:B3", "INVALID"))
        self.assertFalse([r for r in wbk(c)["relationships"] if e["edge_id"] in (r.get("edges") or [])], label)
        self.assertFalse(any(x["edge"] == e["edge_id"] for sc in wbk(c)["summary_correspondence"] for x in sc["references"]))
        self.assertFalse(any(e["edge_id"] in v for v in wbk(c)["dependencies"]["dependents"].values()))
        for x in wbk(c)["dependencies"]["edges"]:        # no established target names row zero or leaves A1:B3
            if x["status"] == "ESTABLISHED" and (x.get("target") or {}).get("sheet") == "Items":
                self.assertTrue(x["target"]["bounds"]["r1"] >= 1 and x["target"]["bounds"]["r2"] <= 3, x)
        return e

    def test_regenerated(self):
        for label in self.CASES:
            self.check(card(self.regenerated(label)), label)

    def test_exact_retained_review_fixtures(self):
        if not REVIEW.exists():
            self.skipTest("reviewer package not present")
        for label in self.CASES:
            self.check(card(REVIEW / (label + ".xlsx")), label)

    def test_witness_c_http_and_consumers(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        import backend.api.query as api
        src = REVIEW / "oversized_headers.xlsx" if REVIEW.exists() else self.regenerated("oversized_headers")
        up = M.T / "geom_uploads"; (up / "geom").mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, up / "geom" / "oversized_headers.xlsx")
        app = FastAPI(); app.include_router(api.router)
        with patch.dict(os.environ, UPLOAD_DIR=str(up), DOCINT_DIR=str(M.T / "geom_store")), \
                patch.object(api, "nyaai_query", side_effect=AssertionError("provider forbidden")), TestClient(app) as cl:
            r = cl.get("/docint/geom/document", params={"name": "oversized_headers.xlsx"})
            bulk = cl.get("/docint/geom").json()
            stored = json.loads(Path(service.store_path("geom")).read_text(encoding="utf-8"))
        self.assertEqual(r.status_code, 200)
        c = r.json()
        e = self.check(c, "oversized_headers")
        self.assertFalse([x for x in wbk(c)["relationships"] if x["type"] == "FORMULA_REFERENCE"])
        st = stored["documents"]["oversized_headers.xlsx"]["card"]
        self.assertEqual(edge(st, "Summary", "B1")["status"], "UNRESOLVED")
        counts = next(x for x in bulk["cards"] if x["identification"]["name"] == "oversized_headers.xlsx")["workbook"]["counts"]
        self.assertGreaterEqual(counts.get("unresolved_edges", 0), 1)
        ev, _ = gef.to_evidence(c, "geom")
        evj = json.dumps([x.__dict__ if hasattr(x, "__dict__") else x for x in ev], default=str)
        self.assertNotIn(e["edge_id"], evj)
        self.assertNotIn("B1:B4", evj)
        md = chat.render_summary(dict(cards=[c], classification_counts={}))
        self.assertNotIn("B1:B4", md)
        sys.path.insert(0, str(M.ROOT / "frontend"))
        from components.document_analysis import build_view
        self.assertNotIn("B1:B4", json.dumps(build_view(c), default=str))


class V_ValidControls(unittest.TestCase):
    def test_sections(self):
        p = items_book("v_sections.xlsx", 5, ["SUM(Table1[[#Headers],[Amount]])", "SUM(Table1[[#Data],[Amount]])",
                                              "SUM(Table1[[#Totals],[Amount]])", "SUM(Table1[#All])", "SUM(Table1[Amount])"],
                       totalsRowCount=1)
        c = card(p)
        want = [("B1", "HEADERS", (1, 1), True), ("B2:B4", "DATA", (2, 4), True), ("B5", "TOTALS", (5, 5), True),
                ("A1:B5", "ALL", (1, 5), False), ("B2:B4", "DATA", (2, 4), True)]
        for k, (rng, sec, rows, onecol) in enumerate(want, start=1):
            e = edge(c, "Summary", "B%d" % k)
            self.assertEqual((e["status"], e["target"]["range"], e["target"]["section"]), ("ESTABLISHED", rng, sec))
            if onecol:
                assert_contained(self, e, (1, 5), rows, 2)
            self.assertEqual(e["target"]["table_geometry"], dict(status="VALID", findings=[]))

    def test_original_p22_b1_witness(self):
        if not INDEPENDENT.exists():
            self.skipTest("independent package not present")
        e = edge(card(INDEPENDENT / "boundary_headers.xlsx"), "Summary", "B1")
        self.assertEqual((e["status"], e["target"]["range"]), ("ESTABLISHED", "B1"))

    def test_versions_and_p1(self):
        self.assertEqual((schemas.DOCINT_RULES_VERSION, loader.EXTRACTOR_VERSION, workbook.WORKBOOK_VERSION),
                         ("docint-rules-1.27", "docint-loader-1.12", "docint-workbook-1.2"))  # P2.3 version pin, was "docint-rules-1.26"; universal analyser D-003 version pin, was "docint-loader-1.11"
        src = (M.ROOT / "backend/docint/invoice.py").read_text(encoding="utf-8")
        self.assertIn("LINE_ARITHMETIC_AUTHORITY_RESTRICTED", src)
        self.assertIn("DOCUMENT_WIDE_AUTHORITY_RESTRICTED", src)


if __name__ == "__main__":
    r = unittest.main(exit=False, verbosity=2).result
    print("RESULT: %d tests, %d failures, %d errors, %d skipped" % (r.testsRun, len(r.failures), len(r.errors), len(r.skipped)))
    sys.exit(0 if r.wasSuccessful() else 1)
