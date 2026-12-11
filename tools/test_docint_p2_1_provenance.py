"""DOCINT-P2.1 exact native source provenance and hierarchical header structure (rules 1.21), offline, bounded.

Twenty synthetic fixtures, each asserting EXACT source identity and the actual structural relationship -- never an
aggregate count alone:

 F01 single-row ordinary invoice          F11 formula-only worksheet
 F02 two-level merged header              F12 formula with no stored result / with a stored EMPTY result
 F03 three-level nested header            F13 competing summary readings (none selected)
 F04 repeated Qty/Rate/Amount, 2 parents  F14 hidden worksheet identity
 F05 adjacent parent groups               F15 two worksheets repeating identical headers
 F06 vertical merged header               F16 explicit zero / explicit blank / missing cell
 F07 blank row between context and header F17 wrapped description + continuation references
 F08 uncertain (unmerged) parent          F18 plain-text header context (no fabricated coordinates)
 F09 equal values in distinct cells       F19 PDF references without native coordinates
 F10 formula and literal, equal display   F20 unmapped / unfamiliar header labels

Every fixture also checks the unchanged P1 contract: no current PASS / PASS_ROUNDED / MISMATCH / AUTHORIZED invoice
check, every fact carries `source_provenance`, every cited native cell exists, a non-native locator never carries a
native address. Consumers: GEF chain markers, the compact card view, persisted-card round trip, chat summary and the
reader view. No provider, no network.
"""
import json
import os
import re
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "frontend"))
os.environ.setdefault("DOCINT_DIR", tempfile.mkdtemp(prefix="docint_p21_"))
import openpyxl  # noqa: E402
from openpyxl.styles import Font  # noqa: E402
from backend.docint import analysis, chat, gef, invoice, loader, provenance, schemas, service, tables  # noqa: E402

T = Path(tempfile.mkdtemp(prefix="docint_p21_"))


def book(name, sheets, cached=None, empty_results=(), styled_blank=()):
    """sheets: [(title, rows, merges, state)]. cached {(sheet no, formula): value}; empty_results: formulas whose
    stored result is an EMPTY <v></v>; styled_blank: (sheet title, A1) cells stored with a style and no value."""
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for title, rows, merges, state in sheets:
        ws = wb.create_sheet(title)
        for r in rows:
            ws.append(r)
        for m in merges:
            ws.merge_cells(m)
        ws.sheet_state = state
        for st, ref in styled_blank:
            if st == title:
                ws[ref].font = Font(bold=True)
    p = T / name
    wb.save(p)
    if cached or empty_results:
        with zipfile.ZipFile(p) as z:
            parts = {n: z.read(n) for n in z.namelist()}
        for (n, formula), value in (cached or {}).items():
            k = "xl/worksheets/sheet%d.xml" % n
            parts[k] = re.sub(r"<f>%s</f>(<v\s*/>|<v></v>)?" % re.escape(formula), "<f>%s</f><v>%s</v>" % (formula, value),
                              parts[k].decode()).encode()
        for n, formula in empty_results:
            k = "xl/worksheets/sheet%d.xml" % n
            parts[k] = re.sub(r"<c ([^>]*?)><f>%s</f>(<v\s*/>|<v></v>)?" % re.escape(formula),
                              r'<c \1 t="str"><f>%s</f><v></v>' % formula, parts[k].decode()).encode()
        with zipfile.ZipFile(p, "w") as z:
            for n, b in parts.items():
                z.writestr(n, b)
    return p


def card(path):
    return analysis.analyse_document(loader.load_document(str(path), ocr_reader=lambda _: None))


def xlsx(name, rows, merges=(), **kw):
    return card(book(name, [("Sheet1", rows, merges, "visible")], **kw))


def text(name, body):
    p = T / name
    p.write_text(body, encoding="utf-8")
    return card(p)


def hh(c, table=None):
    ts = [t for t in c["full_extraction"]["tables"] if t["quality"].get("header_hierarchy")]
    t = next(t for t in ts if table is None or t["table_id"] == table)
    return t["quality"]["header_hierarchy"]


def col(h, n):
    return next(x for x in h["columns"] if x["column"] == n)


def reg(c):
    return c["full_extraction"]["native_cells"]


def by_addr(c, addr):
    return next(r for r in reg(c).values() if r["address"] == addr)


class Base(unittest.TestCase):
    def invariants(self, c):
        inv = c.get("invoice") or {}
        for x in inv.get("checks", []):
            self.assertNotIn(x["status"], ("PASS", "PASS_ROUNDED", "MISMATCH"), x["check_id"])
            self.assertNotEqual((x.get("authorization") or {}).get("status"), "AUTHORIZED", x["check_id"])
        if [x for x in inv.get("checks", []) if x["scope"] != "document"]:
            la = inv["calculation_authorization"]["LINE_ARITHMETIC"]
            self.assertEqual(la["status"], "UNRESOLVED")
            self.assertIn(invoice.LINE_CAPABILITY_RESTRICTION, json.dumps(la))
        r = reg(c)
        for f in c["facts"]:
            p = f["source_provenance"]
            self.assertIn(p["locator_kind"], (schemas.WORKSHEET_CELL, schemas.WORKSHEET_TEXT_MIRROR_LINE, schemas.CSV_FIELD,
                                              schemas.CSV_TEXT_MIRROR_LINE, schemas.DOCX_TABLE_CELL, schemas.DOCX_TEXT_LINE,
                                              schemas.PDF_RULED_TABLE_CELL, schemas.PDF_TEXT_LINE, schemas.OCR_TEXT_LINE,
                                              schemas.TEXT_TABLE_CELL, schemas.TEXT_LINE))
            for i in p["correspondence"].get("source_cell_ids", []) + p["correspondence"].get("candidate_cell_ids", []):
                self.assertIn(i, r)                                  # no invented source identity
            if p["locator_kind"] not in schemas.NATIVE_LOCATOR_KINDS and p["locator_kind"] not in (
                    schemas.WORKSHEET_TEXT_MIRROR_LINE, schemas.CSV_TEXT_MIRROR_LINE):
                self.assertNotIn("native", p)
                self.assertEqual(p["correspondence"]["status"], "NOT_APPLICABLE")
            if p["correspondence"]["status"] != "ESTABLISHED":
                self.assertNotIn("native", p)
        for t in c["full_extraction"]["tables"]:
            for colx in (t["quality"].get("header_hierarchy") or {}).get("columns", []):
                sem = colx["candidate_semantics"]
                self.assertEqual((sem["interpretation"], sem["financial_authority"]), ("UNRESOLVED", "NOT_ESTABLISHED"))
        ev, _ = gef.to_evidence(c, "C")
        for e in ev:
            self.assertTrue(any(x.startswith("locator:") for x in e.provenance_chain))
        return c


class F01_F08_Headers(Base):
    def test_f01_single_row(self):
        c = self.invariants(xlsx("f01.xlsx", [["TAX INVOICE"], ["Invoice No:", "F-1"], [], ["S.No", "Description", "Qty", "Rate", "Amount"], [1, "Bearing", 2, 30, 60],
                                              [2, "Washer", 4, 5, 20]]))
        h = hh(c)
        self.assertEqual((h["levels"], h["leaf_row"], h["p1_header_row"]), (1, 0, 0))
        self.assertEqual(col(h, 4)["leaf"]["cell"], "E4")
        self.assertEqual([x["path_labels"] for x in h["columns"]], [["S.No"], ["Description"], ["Qty"], ["Rate"], ["Amount"]])
        self.assertTrue(all(x["relationship_status"] == "ESTABLISHED" and x["leaf"]["basis"] == "LEAF_CELL" for x in h["columns"]))
        self.assertEqual(col(h, 2)["candidate_semantics"]["measure_candidates"], ["quantity"])
        line = c["invoice"]["lines"][0]["fields"]["amount"]
        self.assertEqual(line["source_provenance"]["header_path"]["labels"], ["Amount"])
        self.assertEqual([n["address"] for n in line["source_provenance"]["native"]], ["Sheet1!E5"])

    def test_f02_two_level_merged(self):
        c = self.invariants(xlsx("f02.xlsx", [["Item", "Original Cost", None, None, "Replacement Cost", None, None],
                                              [None, "Qty", "Rate", "Amount", "Qty", "Rate", "Amount"],
                                              ["Pump", 2, 100, 200, 2, 120, 240]], ["A1:A2", "B1:D1", "E1:G1"]))
        h = hh(c)
        self.assertEqual(h["band_rows"], [0, 1])
        for n, parent, cell in ((1, "Original Cost", "B1"), (3, "Original Cost", "B1"), (4, "Replacement Cost", "E1")):
            p = col(h, n)["path"]
            self.assertEqual([(x["text"], x["cell"], x["status"], x["basis"]) for x in p],
                             [(parent, cell, "ESTABLISHED", "NATIVE_MERGED_RANGE")])
        self.assertEqual(col(h, 0)["leaf"]["basis"], "VERTICAL_MERGED_LABEL")

    def test_f03_three_level(self):
        c = self.invariants(xlsx("f03.xlsx", [["Item", "Claim Assessment", None, None, None, None, None],
                                              [None, "Original Cost", None, None, "Replacement Cost", None, None],
                                              [None, "Qty", "Rate", "Amount", "Qty", "Rate", "Amount"],
                                              ["Pump", 2, 100, 200, 2, 120, 240]],
                                 ["A1:A3", "B1:G1", "B2:D2", "E2:G2"]))
        h = hh(c)
        self.assertEqual(h["levels"], 3)
        self.assertEqual(col(h, 6)["path_labels"], ["Claim Assessment", "Replacement Cost", "Amount"])
        self.assertEqual([x["cell"] for x in col(h, 6)["path"]], ["B1", "E2"])
        self.assertEqual(col(h, 6)["relationship_status"], "ESTABLISHED")
        self.assertEqual(col(h, 0)["path_labels"], ["Item"])

    def test_f04_repeated_children_distinct(self):
        c = self.invariants(xlsx("f04.xlsx", [[None, "Original Cost", None, None, "Replacement Cost", None, None],
                                              ["Description", "Qty", "Rate", "Amount", "Qty", "Rate", "Amount"],
                                              ["Pump", 2, 100, 200, 2, 120, 240]], ["B1:D1", "E1:G1"]))
        h = hh(c)
        rep = {r["label"]: r for r in h["repeated_labels"]}
        self.assertEqual(sorted(rep), ["Amount", "Qty", "Rate"])
        self.assertTrue(all(r["distinguished_by_path"] for r in rep.values()))
        a, b = col(h, 1), col(h, 4)
        self.assertNotEqual(a["candidate_semantics"]["mapping_id"], b["candidate_semantics"]["mapping_id"])
        self.assertEqual([q["qualifier"] for q in a["candidate_semantics"]["qualifier_candidates"]], ["ORIGINAL_PURCHASE"])
        self.assertEqual([q["qualifier"] for q in b["candidate_semantics"]["qualifier_candidates"]], ["REPLACEMENT"])
        cells = {f["ref"]["cell"]: f for f in c["facts"] if f["key"].startswith("table.")}
        self.assertEqual(cells["B3"]["source_provenance"]["header_path"]["labels"], ["Original Cost", "Qty"])
        self.assertEqual(cells["E3"]["source_provenance"]["header_path"]["labels"], ["Replacement Cost", "Qty"])

    def test_f05_adjacent_parents(self):
        c = self.invariants(xlsx("f05.xlsx", [[None, "Insured's Assessment", None, "Surveyor's Assessment", None],
                                              ["Description", "Qty", "Amount", "Qty", "Amount"], ["Pump", 2, 200, 2, 180]],
                                 ["B1:C1", "D1:E1"]))
        h = hh(c)
        q = lambda n: [x["qualifier"] for x in col(h, n)["candidate_semantics"]["qualifier_candidates"]]
        self.assertEqual((q(1), q(2), q(3), q(4)), (["INSURED_ASSESSMENT"],) * 2 + (["SURVEYOR_ASSESSMENT"],) * 2)
        self.assertEqual([x["cell"] for x in col(h, 2)["path"]], ["B1"])
        self.assertEqual([x["cell"] for x in col(h, 3)["path"]], ["D1"])

    def test_f06_vertical_merge_accountability(self):
        c = self.invariants(xlsx("f06.xlsx", [["Description", "Qty", "Amount"], [None, "Nos", "Rs"], ["Pump", 2, 200]],
                                 ["A1:A2"]))
        h = hh(c)
        self.assertEqual((col(h, 0)["leaf"]["cell"], col(h, 0)["leaf"]["basis"]), ("A1", "VERTICAL_MERGED_LABEL"))
        a1, a2 = by_addr(c, "Sheet1!A1"), provenance.resolve_cell(c, "Sheet1", "A2")  # P2.2-A: a covered coordinate the file does not store resolves through the merge index, no registry record; ORIGINAL: by_addr(c, "Sheet1!A2")
        self.assertEqual((a2["presence"], a2["raw_value"], a2["merge"]["role"], a2["merge"]["anchor_cell_id"]),
                         ("MERGE_COVERED", None, "COVERED", a1["cell_id"]))
        self.assertEqual(a1["merge"]["role"], "ANCHOR")
        self.assertFalse([f for f in c["facts"] if f["ref"].get("cell") == "A2"])   # the anchor value is never copied

    def test_f07_blank_row_context(self):
        c = self.invariants(xlsx("f07.xlsx", [["Original Cost"], [], ["Description", "Qty", "Rate", "Amount"],
                                              ["Pump", 2, 100, 200], ["Motor", 1, 50, 50]]))
        h = hh(c)
        ctx = h["context"]
        self.assertEqual(len(ctx), 1)
        self.assertEqual((ctx[0]["association"], ctx[0]["separated_by_blank_rows"], ctx[0]["locator_kind"]),
                         ("UNRESOLVED", 1, schemas.WORKSHEET_CELL))
        self.assertEqual([x["cell"] for x in ctx[0]["cells"]], ["A1"])
        self.assertTrue(all("Original Cost" not in x["path_labels"] for x in h["columns"]))

    def test_f08_unmerged_parent_is_candidate(self):
        c = self.invariants(xlsx("f08.xlsx", [[None, "Original Cost", None, None], ["Description", "Qty", "Rate", "Amount"],
                                              ["Pump", 2, 100, 200]]))
        h = hh(c)
        self.assertEqual([(x["basis"], x["status"]) for x in col(h, 1)["path"]], [("VERTICAL_ALIGNMENT", "CANDIDATE")])
        self.assertEqual([(x["basis"], x["status"]) for x in col(h, 3)["path"]], [("CARRY_INFERRED", "CANDIDATE")])
        self.assertTrue(all(col(h, n)["relationship_status"] == "CANDIDATE" for n in (1, 2, 3)))
        self.assertEqual(col(h, 0)["path"], [])


class F09_F16_Cells(Base):
    def test_f09_equal_values_distinct_cells(self):
        c = self.invariants(xlsx("f09.xlsx", [["TAX INVOICE"], ["Invoice No:", "F-1"], [], ["S.No", "Description", "Qty", "Rate", "Amount"], [1, "Bearing", 2, 500, 1000],
                                              [2, "Washer", 4, 250, 1000], [], ["Total", 1000, 1000]]))
        e2 = next(f for f in c["facts"] if f["ref"].get("cell") == "E5" and f["key"].startswith("table."))
        e3 = next(f for f in c["facts"] if f["ref"].get("cell") == "E6" and f["key"].startswith("table."))
        self.assertEqual(e2["value"], e3["value"])
        self.assertNotEqual(e2["fact_id"], e3["fact_id"])
        self.assertNotEqual(e2["source_provenance"]["native"][0]["cell_id"], e3["source_provenance"]["native"][0]["cell_id"])
        mirror = [f for f in c["facts"] if f["key"].startswith("total.") and
                  f["source_provenance"]["locator_kind"] == schemas.WORKSHEET_TEXT_MIRROR_LINE]
        for f in mirror:
            corr = f["source_provenance"]["correspondence"]
            self.assertEqual(corr["status"], "AMBIGUOUS")
            self.assertEqual(sorted(x["address"] for x in f["source_provenance"]["candidate_native"]),
                             ["Sheet1!B8", "Sheet1!C8"])
        ev, links = gef.to_evidence(c, "C")
        self.assertNotEqual(links[e2["fact_id"]], links[e3["fact_id"]])

    def test_f10_formula_and_literal_equal(self):
        c = self.invariants(xlsx("f10.xlsx", [["TAX INVOICE"], ["Invoice No:", "F-1"], [], ["S.No", "Description", "Qty", "Rate", "Amount"], [1, "Bearing", 2, 500, 1000],
                                              [2, "Washer", 4, 250, 1000], [], ["Subtotal", None, None, None, "=E5+E6"],
                                              ["Grand Total", None, None, None, 2000]], cached={(1, "E5+E6"): 2000}))
        e5, e6 = by_addr(c, "Sheet1!E8"), by_addr(c, "Sheet1!E9")
        self.assertEqual((e5["value_state"], e5["formula"]["formula"], e5["formula"]["interpretation"]),
                         ("FORMULA_WITH_STORED_RESULT", "=E5+E6", "NOT_EVALUATED"))
        self.assertEqual((e6["value_state"], e6["display_text"]), ("NUMBER", "2000"))
        self.assertNotEqual(e5["cell_id"], e6["cell_id"])
        groups = {g["key"]: g for g in c["summary_correspondence"]}
        self.assertEqual({r["origin"] for r in groups["total.subtotal"]["readings"]}, {"FORMULA"})
        self.assertEqual({r["origin"] for r in groups["total.grand_total"]["readings"]}, {"LITERAL"})
        sub = groups["total.subtotal"]
        self.assertEqual(sub["status"], "SAME_SOURCE_CELL_REPRESENTATIONS")    # cell + its text mirror: one origin
        self.assertTrue(all(r["value_cells"] == ["Sheet1!E8"] for r in sub["readings"]))
        self.assertTrue(all(r["label_cells"]["cells"] == ["A8"] for r in sub["readings"]))
        for f in c["facts"]:
            if f["source_provenance"].get("native") and f["source_provenance"]["native"][0]["address"] == "Sheet1!E8":
                self.assertEqual(f["status"], "REQUIRES_REVIEW")                  # P1 formula withholding kept
        rep = c["full_extraction"]["representations"][e5["cell_id"]]
        self.assertGreaterEqual(len(rep), 2)

    def test_f11_formula_only_sheet(self):
        c = self.invariants(xlsx("f11.xlsx", [["=1+1", "=2*3"], ["=A1+B1", None]]))
        states = {r["address"]: r["value_state"] for r in reg(c).values()}
        self.assertEqual(states, {"Sheet1!A1": "FORMULA_NO_STORED_RESULT", "Sheet1!B1": "FORMULA_NO_STORED_RESULT",
                                  "Sheet1!A2": "FORMULA_NO_STORED_RESULT"})
        self.assertTrue(all(r["raw_value"] is None and r["formula"]["stored_result"] == "NOT_STORED" for r in reg(c).values()))
        self.assertEqual(c["source_inventory"]["units"][0]["content"], "FORMULAS_ONLY")
        self.assertFalse([f for f in c["facts"] if f["key"].startswith("table.")])     # nothing invented

    def test_f12_absent_vs_empty_result(self):
        c = self.invariants(xlsx("f12.xlsx", [["S.No", "Description", "Amount"], [1, "Pump", 100], [2, "Motor", "=C2*0"],
                                              [3, "Seal", '=""']], empty_results=[(1, '""')]))
        self.assertEqual(by_addr(c, "Sheet1!C3")["value_state"], "FORMULA_NO_STORED_RESULT")
        self.assertEqual(by_addr(c, "Sheet1!C3")["formula"]["stored_result"], "NOT_STORED")
        self.assertEqual(by_addr(c, "Sheet1!C4")["formula"]["stored_result"], "STORED_EMPTY")
        self.assertEqual(by_addr(c, "Sheet1!C4")["value_state"], "FORMULA_EMPTY_RESULT")
        self.assertFalse([f for f in c["facts"] if f["ref"].get("cell") in ("C3", "C4")])

    def test_f13_competing_summaries(self):
        c = self.invariants(xlsx("f13.xlsx", [["TAX INVOICE"], ["Invoice No:", "F-1"], [], ["S.No", "Description", "Qty", "Rate", "Amount"], [1, "Bearing", 2, 500, 1000],
                                              [2, "Washer", 4, 250, 1000], [], ["Grand Total", None, None, None, 2000],
                                              ["Grand Total", None, None, None, 2100]]))
        g = next(x for x in c["summary_correspondence"] if x["key"] == "total.grand_total")
        self.assertEqual((g["status"], g["selected"]), ("COMPETING_UNRESOLVED", None))
        cells = {tuple(r["value_cells"]) for r in g["readings"]}
        self.assertTrue({("Sheet1!E8",), ("Sheet1!E9",)} <= cells)
        self.assertIn("Competing printed summary readings", chat.render_summary(dict(cards=[c], classification_counts={})))

    def test_f14_hidden_sheet(self):
        c = card(book("f14.xlsx", [("Visible", [["Item", "Amount"], ["Pump", 10]], [], "visible"),
                                   ("Workings", [["Item", "Amount"], ["Pump", 10]], [], "hidden")]))
        self.invariants(c)
        hidden = [r for r in reg(c).values() if r["sheet"] == "Workings"]
        self.assertTrue(hidden and all((r["sheet_state"], r["sheet_index"]) == ("hidden", 2) for r in hidden))
        units = {u["sheet"]: u for u in c["source_inventory"]["units"]}
        self.assertEqual((units["Workings"]["sheet_index"], units["Workings"]["sheet_state"]), (2, "hidden"))

    def test_f15_repeated_sheets(self):
        rows = [["Description", "Qty", "Amount"], ["Pump", 2, 200]]
        c = card(book("f15.xlsx", [("A", rows, [], "visible"), ("B", rows, [], "visible")]))
        self.invariants(c)
        a, b = by_addr(c, "A!C2"), by_addr(c, "B!C2")
        self.assertEqual(a["raw_value"], b["raw_value"])
        self.assertNotEqual(a["cell_id"], b["cell_id"])
        maps = [x["candidate_semantics"]["mapping_id"] for t in c["full_extraction"]["tables"]
                for x in (t["quality"].get("header_hierarchy") or {}).get("columns", []) if x["path_labels"] == ["Amount"]]
        self.assertEqual(len(set(maps)), 2)

    def test_f16_zero_blank_missing(self):
        p = book("f16.xlsx", [("Sheet1", [["Description", "Qty", "Amount"], ["Pump", 0, 200], ["Motor", None, 50]], [],
                                "visible")], styled_blank=[("Sheet1", "B3")])
        c = self.invariants(card(p))
        self.assertEqual((by_addr(c, "Sheet1!B2")["value_state"], by_addr(c, "Sheet1!B2")["raw_value"]), ("NUMERIC_ZERO", 0))
        self.assertEqual((by_addr(c, "Sheet1!B3")["presence"], by_addr(c, "Sheet1!B3")["value_state"]),
                         ("STORED_EMPTY", "EXPLICIT_BLANK"))
        doc = loader.load_document(str(p), ocr_reader=lambda _: None)
        self.assertEqual(provenance.cell_state(doc, "Sheet1", "D9"), "MISSING")
        self.assertEqual(provenance.cell_state(doc, "Sheet1", "B3"), "STORED_EMPTY")
        zero = [f for f in c["facts"] if f["ref"].get("cell") == "B2"]
        self.assertTrue(zero and str(zero[0]["value"]) == "0")
        self.assertFalse([f for f in c["facts"] if f["ref"].get("cell") == "B3"])


class F17_F20_Text(Base):
    def test_f17_wrapped_description(self):
        c = self.invariants(xlsx("f17.xlsx", [["TAX INVOICE"], ["Invoice No:", "F-1"], [], ["S.No", "Description", "Qty", "Rate", "Amount"],
                                              [1, "Bearing\nassembly with seal", 2, 50, 100]]))
        b2 = by_addr(c, "Sheet1!B5")
        self.assertEqual(b2["raw_value"], "Bearing\nassembly with seal")
        line = c["invoice"]["lines"][0]["fields"]["description"]
        self.assertEqual([n["address"] for n in line["source_provenance"]["native"]], ["Sheet1!B5"])
        t = text("f17.txt", "S.No   Description          Qty    Rate     Amount\n"
                            "1      Bearing assembly     2      50.00    100.00\n"
                            "       with seal\n"
                            "2      Washer               4      5.00     20.00\n")
        self.invariants(t)
        kinds = {f["source_provenance"]["locator_kind"] for f in t["facts"]}
        self.assertTrue(kinds <= {schemas.TEXT_TABLE_CELL, schemas.TEXT_LINE})
        self.assertFalse(reg(t))
        self.assertTrue(all("address" not in json.dumps(f["source_provenance"]) for f in t["facts"]))

    def test_f18_plain_text_context(self):
        c = self.invariants(text("f18.txt", "Original Cost\n\nS.No | Description | Qty | Rate | Amount\n"
                                            "1 | Impeller | 2 | 50.00 | 100.00\n"))
        ctx = hh(c)["context"]
        self.assertEqual((ctx[0]["locator_kind"], ctx[0]["native_coordinates"], ctx[0]["bounding_box"], ctx[0]["association"]),
                         (schemas.TEXT_LINE, False, "NOT_AVAILABLE", "UNRESOLVED"))
        self.assertEqual((ctx[0]["cells"][0]["text"], ctx[0]["cells"][0]["line"]), ("Original Cost", 1))
        self.assertIsNone(ctx[0]["separated_by_blank_rows"])

    def test_f19_pdf_references(self):
        from tools.docint_fixtures import _pdf
        p = T / "f19.pdf"
        _pdf(str(p), [[("p", "TAX INVOICE"), ("p", "Orion Pumps Private Limited, Plot 12, MIDC Industrial Area, Pune 411019"),
                       ("p", "Invoice No: PD-19 dated 02/03/2026; Buyer: Sunrise Textiles Limited, Surat, Gujarat"),
                       ("t", [["S.No", "Description", "Qty", "Rate", "Amount"], ["1", "Centrifugal pump impeller", "2", "50.00", "100.00"],
                              ["2", "Mechanical seal kit", "1", "40.00", "40.00"]]),
                       ("p", "Sub Total: 140.00"), ("p", "Grand Total: 140.00"),
                       ("p", "Terms: goods once sold will not be taken back. Subject to Pune jurisdiction.")]])
        c = self.invariants(card(p))
        kinds = {f["source_provenance"]["locator_kind"] for f in c["facts"]}
        self.assertTrue(kinds and kinds <= {schemas.PDF_TEXT_LINE, schemas.PDF_RULED_TABLE_CELL, schemas.TEXT_TABLE_CELL})
        self.assertIn(schemas.PDF_RULED_TABLE_CELL, kinds)
        self.assertFalse(reg(c))
        for f in c["facts"]:
            p_ = f["source_provenance"]
            self.assertEqual(p_["position"]["bounding_box"], "NOT_AVAILABLE")
            self.assertFalse(f["ref"].get("sheet"))

    def test_f20_unmapped_labels(self):
        c = self.invariants(xlsx("f20.xlsx", [["Zorvex", "Quibble", "Amount"], ["Alpha", "Beta", 10], ["Gamma", "Delta", 20]]))
        h = hh(c)
        self.assertEqual(col(h, 0)["candidate_semantics"]["status"], "UNMAPPED")
        self.assertEqual(col(h, 1)["path_labels"], ["Quibble"])
        self.assertEqual(col(h, 2)["candidate_semantics"]["measure_candidates"], ["amount"])


class Consumers(Base):
    def test_gef_compact_persisted_chat_reader(self):
        p = book("cons.xlsx", [("Invoice", [["TAX INVOICE"], ["Invoice No:", "CN-1"], [], ["S.No", "Description", "Qty", "Rate", "Amount"],
                                            [1, "Bearing", 2, 500, 1000], [], ["Grand Total", None, None, None, 1000]],
                                [], "visible")])
        c = self.invariants(card(p))
        ev, links = gef.to_evidence(c, "C")
        g = next(e for e in ev if e.fact_key == "docint.total.grand_total" and "locator:WORKSHEET_TEXT_MIRROR_LINE" in e.provenance_chain)
        self.assertIn("correspondence:ESTABLISHED", g.provenance_chain)
        self.assertTrue(any(x.startswith("native_cell:") for x in g.provenance_chain))
        view = service.card_view(c)
        self.assertIn("provenance_summary", view)
        self.assertIn("summary_correspondence", view)
        self.assertTrue(any(k.get("source_provenance") for k in view["key_facts"]))
        self.assertNotIn("full_extraction", view)
        os.environ["DOCINT_DIR"] = tempfile.mkdtemp(prefix="docint_p21_store_")
        r1 = service.analyse_documents("P21CASE", [dict(name="cons.xlsx", path=str(p), sha256="")])
        r2 = service.analyse_documents("P21CASE", [dict(name="cons.xlsx", path=str(p), sha256="")])
        self.assertEqual((r1["stats"]["analysed"], r2["stats"]["reused"]), (["cons.xlsx"], ["cons.xlsx"]))
        self.assertEqual(r2["cards"][0]["provenance_summary"], r1["cards"][0]["provenance_summary"])
        md = chat.render_summary(dict(cards=[c], classification_counts={}))
        self.assertIn("native cell Invoice!E7", md)
        from components.document_analysis import build_view
        v = build_view(c)
        self.assertTrue(any(t["native"] == "Invoice!E7" for t in v["totals"]))
        self.assertTrue(v["header_paths"] and all(h["note"] == "candidate only - not verified" for h in v["header_paths"]))
        self.assertTrue(v["summary_readings"])

    def test_lifecycle_old_card_stale_readonly_refresh_reuse_report_stale(self):
        import hashlib
        import shutil
        from unittest.mock import patch
        case = T / "life_case"
        case.mkdir(exist_ok=True)
        src = book("life.xlsx", [("Invoice", [["TAX INVOICE"], ["Invoice No:", "LC-1"], [], ["S.No", "Description", "Qty", "Rate", "Amount"],
                                              [1, "Bearing", 2, 500, 1000], [], ["Grand Total", None, None, None, 1000]],
                                  [], "visible")])
        other = book("life_other.xlsx", [("S", [["Description", "Amount"], ["Pump", 10]], [], "visible")])
        for x in (src, other):
            shutil.copy2(x, case / x.name)
        docs = [dict(name=x.name, path=str(case / x.name), sha256=loader._sha256(str(case / x.name))) for x in (src, other)]
        with patch.dict(os.environ, DOCINT_DIR=str(T / "life_store")):
            # the accepted P1 identity, P2.1 annotation absent (an old persisted card)
            with patch.object(service, "DOCINT_RULES_VERSION", "docint-rules-1.20"), \
                    patch.object(service, "DOCINT_SCHEMA_VERSION", "docint-1.2"), \
                    patch.object(tables, "EXTRACTOR_VERSION", "docint-tables-1.16"), \
                    patch.object(loader, "EXTRACTOR_VERSION", "docint-loader-1.5"), \
                    patch.object(gef, "GEF_ADAPTER_VERSION", "docint-gef-1.2"), \
                    patch.object(provenance, "annotate_card", lambda *a, **k: None):
                old = service.analyse_documents("p21-life", docs, ocr_reader=lambda _: None)
            ev = old["reconciliation"]["active_evidence_ids"]
            service.register_derived_dependency("p21-life", "approved-report", "REPORT", ev[:3], report=True,
                                                metadata={"approved": True})
            path = Path(service.store_path("p21-life"))
            before = hashlib.sha256(path.read_bytes()).hexdigest()
            self.assertFalse(any("provenance_summary" in r["card"] for r in json.loads(path.read_text(encoding="utf-8"))["documents"].values()))
            ro = service.analyse_documents("p21-life", docs, persist=False, ocr_reader=lambda _: None)
            self.assertEqual(before, hashlib.sha256(path.read_bytes()).hexdigest())     # read-only: bytes preserved
            self.assertEqual(sorted(ro["stats"]["analysed"]), sorted(x.name for x in (src, other)))   # stale never served
            self.assertTrue(all("provenance_summary" in c for c in ro["cards"]))
            rw = service.analyse_documents("p21-life", docs, ocr_reader=lambda _: None)
            stored = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(stored["rules_version"], "docint-rules-1.27")  # P2.1 closure version pin, was "docint-rules-1.21"; P2.1 conservative closure version pin, was "docint-rules-1.22"; P2.2 version pin, was "docint-rules-1.23"; P2.2 targeted closure version pin, was "docint-rules-1.24"; P2.2 final geometry closure version pin, was "docint-rules-1.25"; P2.3 version pin, was "docint-rules-1.26"
            self.assertTrue(all("provenance_summary" in r["card"] for r in stored["documents"].values()))
            hist = [v for v in stored["document_versions"].values() if v["filename"] == src.name][0]["analysis_history"]
            self.assertEqual([h["rules_version"] for h in hist], ["docint-rules-1.20", "docint-rules-1.27"])  # history kept; P2.1 closure version pin, was ["docint-rules-1.20", "docint-rules-1.21"]; P2.1 conservative closure version pin, was "docint-rules-1.22"; P2.2 version pin, was "docint-rules-1.23"; P2.2 targeted closure version pin, was ["docint-rules-1.20", "docint-rules-1.24"]; P2.2 final geometry closure version pin, was "docint-rules-1.25"; P2.3 version pin, was "docint-rules-1.26"
            dep = stored["reconciliation"]["derived_dependencies"]["approved-report"]
            self.assertEqual(dep["status"], "STALE_DUE_TO_NEW_EVIDENCE")       # approved report stale, never rewritten
            self.assertEqual(dep["metadata"], {"approved": True, "entity_ids": dep["metadata"]["entity_ids"]})
            again = service.analyse_documents("p21-life", docs, ocr_reader=lambda _: None)
            self.assertEqual(sorted(again["stats"]["reused"]), sorted(x.name for x in (src, other)))
            gone = service.analyse_documents("p21-life", docs[:1], ocr_reader=lambda _: None)
            self.assertEqual(gone["stats"]["dropped"], [other.name])
            self.assertFalse([f for f in gone["evidence_facts"] if f["source_document"] == other.name])
            self.assertEqual(rw["claim_revision"] + 1, gone["claim_revision"])
        self.assertEqual(loader._sha256(str(case / src.name)), docs[0]["sha256"])        # source immutable

    def test_versions(self):
        self.assertEqual(schemas.DOCINT_RULES_VERSION, "docint-rules-1.27")  # P2.1 closure version pin, was "docint-rules-1.21"; P2.1 conservative closure version pin, was "docint-rules-1.22"; P2.2 version pin, was "docint-rules-1.23"; P2.2 targeted closure version pin, was "docint-rules-1.24"; P2.2 final geometry closure version pin, was "docint-rules-1.25"; P2.3 version pin, was "docint-rules-1.26"
        self.assertEqual(schemas.DOCINT_SCHEMA_VERSION, "docint-1.5")  # P2.2 version pin, was "docint-1.3"; P2.3 version pin, was "docint-1.4"
        self.assertEqual(invoice.PARSER_VERSION, "docint-invoice-1.21")
        self.assertEqual(tables.EXTRACTOR_VERSION, "docint-tables-1.20")  # P2.1 conservative closure version pin, was "docint-tables-1.17"; universal analyser D-001 version pin, was "docint-tables-1.18"; universal analyser final closure D-002 version pin, was "docint-tables-1.19"
        self.assertEqual(loader.EXTRACTOR_VERSION, "docint-loader-1.12")  # P2.1 closure version pin, was "docint-loader-1.6"; P2.1 conservative closure version pin, was "docint-loader-1.7"; P2.2 version pin, was "docint-loader-1.8"; P2.2 targeted closure version pin, was "docint-loader-1.9"; P2.2 final geometry closure version pin, was "docint-loader-1.10"; universal analyser D-003 version pin, was "docint-loader-1.11"
        self.assertEqual(gef.GEF_ADAPTER_VERSION, "docint-gef-1.7")  # P2.2 version pin, was "docint-gef-1.3"; P2.3 version pin, was "docint-gef-1.4"; P2.3 strict-equivalence version pin, was "docint-gef-1.5"; P2.3 positive-evidence version pin, was "docint-gef-1.6"
        self.assertEqual(invoice.LINE_CAPABILITY_RESTRICTION, "LINE_ARITHMETIC_AUTHORITY_RESTRICTED")
        self.assertEqual(invoice.DOCUMENT_WIDE_RESTRICTION, "DOCUMENT_WIDE_AUTHORITY_RESTRICTED")


if __name__ == "__main__":
    unittest.main(verbosity=1)
