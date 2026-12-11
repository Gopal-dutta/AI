"""DOCINT-P1 structural semantic authority closure (rules 1.15), offline, bounded.

A  parent-header context: a merged column-zero parent, two adjacent parents, a long parent and a figure-bearing parent
   above the column labels withhold the columns' roles and their line arithmetic (no MISMATCH / AUTHORIZED, no total
   read from the parent row, no label / value pairing of it); the genuine 'Currency | INR' metadata control keeps its
   serial / quantity / rate / amount roles and 2 PASS / AUTHORIZED; a merged prose row gets no fabricated label.
B  canonical formula origin: a cached formula total read through the sheet's page text inherits its cell's formula and
   stays REQUIRES_REVIEW (GEF UNVERIFIED, formula_origin in the chain); the identical PRINTED total stays SOURCE_EXACT.
C  encoding dependency: a cp1252-decoded CSV keeps every source cell, but no interpreted reading of it is authoritative
   and no line check is authorized; the same file in UTF-8 / UTF-8 BOM keeps its supported line arithmetic.
Document-wide verification stays restricted throughout. No provider, no network.
"""
import os
import re
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("DOCINT_DIR", tempfile.mkdtemp(prefix="docint_sa_"))
import openpyxl  # noqa: E402
from tools._docint_restricted import context_authorized, context_relation, line_reading  # noqa: E402  (rules 1.17; line_reading rules 1.19)
from backend.docint import analysis, gef, loader, schemas, tables  # noqa: E402

T = Path(tempfile.mkdtemp(prefix="docint_sa_"))
BASE = [["TAX INVOICE"], ["Invoice No:", "NEW-1"], []]
ROWS = [["S.No", "Description", "Qty", "Rate", "Amount"], [1, "Bearing", 2, 9, 9], [2, "Washer", 4, 9, 9]]
DOC_SCOPES = ("SUBTOTAL", "TAXABLE", "TAX", "GRAND", "PAYABLE", "STATED", "SUM_OF")


def book(name, parent, merge=(), extra=(), cached=None):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Invoice"
    for r in BASE + [parent] + ROWS + list(extra):
        ws.append(r)
    for m in merge:
        ws.merge_cells(m)
    p = T / name
    wb.save(p)
    if cached:                                    # the stored result a recalculating application writes
        with zipfile.ZipFile(p) as z:
            parts = {n: z.read(n) for n in z.namelist()}
        xml = parts["xl/worksheets/sheet1.xml"].decode()
        formula, value = cached
        xml = re.sub(r"<f>%s</f>(<v\s*/>|<v></v>)?" % re.escape(formula), "<f>%s</f><v>%s</v>" % (formula, value), xml)
        parts["xl/worksheets/sheet1.xml"] = xml.encode()
        with zipfile.ZipFile(p, "w") as z:
            for n, b in parts.items():
                z.writestr(n, b)
    return p


def card(path):
    return analysis.analyse_document(loader.load_document(str(path), ocr_reader=lambda _: None))


def checks(c):
    return [x for x in (c.get("invoice") or {}).get("checks", [])]


class Base(unittest.TestCase):
    def restricted(self, c):
        for x in checks(c):
            if x["scope"] == "document":
                self.assertFalse(x["status"] in ("PASS", "PASS_ROUNDED", "MISMATCH")
                                 or x["authorization"].get("status") == "AUTHORIZED", x)

    def no_unsupported(self, c):
        self.assertEqual([x for x in checks(c) if x["authorization"].get("status") == "AUTHORIZED"
                          and x["status"] in ("PASS", "PASS_ROUNDED", "MISMATCH")], [])
        self.restricted(c)


class A_HeaderContext(Base):
    WITNESSES = dict(single_parent_col0=(["CGST"], ["A4:E4"]), adjacent_parents=(["Gross", "Zorvex"], ["B4:E4"]),
                     long_parent=([None, None, None, "Central goods and services tax component"], ["D4:E4"]),
                     digit_parent=([None, None, None, "CGST section 9"], ["D4:E4"]))

    def test_witnesses_contained_and_evidence_kept(self):
        for name, (parent, merge) in self.WITNESSES.items():
            c = card(book(name + ".xlsx", parent, merge))
            self.no_unsupported(c)
            exact = [f for f in c["facts"] if f["status"] == "SOURCE_EXACT"
                     and f["key"].startswith(("total.", "label.", "line.rate", "line.amount"))]
            self.assertEqual(exact, [], name)
            cells = {x["ref"]["cell"]: x for t in c["full_extraction"]["tables"] for r in t["rows"] for x in r}
            for ref, text in (("D6", "9"), ("E7", "9"), ("B6", "Bearing")):
                self.assertEqual((cells[ref]["text"], cells[ref]["status"]), (text, "SOURCE_EXACT"), name)
            for ref in ("D6", "E6", "D7", "E7"):           # every parent covers the rate / amount columns
                self.assertEqual(cells[ref]["semantic_status"], "UNRESOLVED", name)
            groups = [g for t in c["full_extraction"]["tables"] for g in t["quality"].get("header_groups") or []]
            self.assertTrue(groups and all(g["status"] == "UNRESOLVED" for g in groups), name)

    def test_merged_prose_row_gets_no_fabricated_label(self):
        c = card(book("prose.xlsx", ["Customer Name: Samir Kumar padhy"], ["A4:E4"]))
        g = [g for t in c["full_extraction"]["tables"] for g in t["quality"].get("header_groups") or []]
        self.assertEqual([x["candidate_parent_label"] for x in g[0]["cells"]], [False])
        self.no_unsupported(c)

    def test_positive_metadata_control(self):
        # P1 final metadata containment (rules 1.16): the positive control is the SOURCE-declared key 'Currency:';
        # the undeclared 'Currency | INR' (original control) is now withheld context -- see
        # test_docint_p1_final_metadata_containment and MAINTAINED_TEST_CHANGE_REGISTER.md
        wb = openpyxl.Workbook()
        ws = wb.active
        for r in [["TAX INVOICE"], ["Currency:", "INR"], ["S.No", "Description", "Quantity", "Rate per piece", "Amount"],
                  [1, "Bearing", "2 pcs", 30, 60], [2, "Washer", "4 pcs", 5, 20], [], ["Subtotal", 80]]:
            ws.append(r)
        p = T / "positive.xlsx"
        wb.save(p)
        c = card(p)
        # rules 1.17 (exemption removed): the declared 'Currency:' is contained like every other preceding row.
        # ORIGINAL: line == [(line n, PASS, AUTHORIZED)] -- now withheld, the comparison retained as a diagnostic
        line = [(x["scope"], x["status"], x["authorization"]["status"]) for x in checks(c) if x["scope"] != "document"]
        self.assertEqual(line, [("line 1", "NOT_CHECKABLE", "UNRESOLVED"), ("line 2", "NOT_CHECKABLE", "UNRESOLVED")])
        self.assertEqual([context_relation(x) for x in checks(c) if x["scope"] != "document"], ["PASS", "PASS"])
        self.assertTrue({"amount", "description", "quantity", "rate", "sl"} <= set(c["invoice"]["lines"][0]["fields"]))
        self.assertEqual(c["invoice"]["header"]["currency"]["value"], "INR")
        self.assertEqual(c["invoice"]["header"]["currency"]["status"], "REQUIRES_REVIEW")
        self.restricted(c)
        # the rules 1.17 positive control: the item table OPENS the sheet, the particulars follow it
        wb = openpyxl.Workbook()
        ws = wb.active
        for r in [["S.No", "Description", "Quantity", "Rate per piece", "Amount"], [1, "Bearing", "2 pcs", 30, 60],
                  [2, "Washer", "4 pcs", 5, 20], [], ["TAX INVOICE"], ["Currency:", "INR"], ["Subtotal", 80]]:
            ws.append(r)
        p = T / "positive_open.xlsx"
        wb.save(p)
        c = card(p)
        # ORIGINAL: (scope, status, authorization) == line n (PASS, AUTHORIZED) (rules 1.19: withdrawn by the registered
        # item-text restriction alone; its PASS kept as the diagnostic)
        line = [(x["scope"],) + line_reading(x) for x in checks(c) if x["scope"] != "document"]
        self.assertEqual(line, [("line 1", "PASS", "ITEM_TEXT_WITHDRAWN"), ("line 2", "PASS", "ITEM_TEXT_WITHDRAWN")])
        self.restricted(c)


class B_FormulaOrigin(Base):
    def test_text_mirror_inherits_formula(self):
        c = card(book("mirror.xlsx", [], extra=[[], ["Grand Total", "=E6+E7"]], cached=("E6\\+E7".replace("\\", ""), "18")))
        totals = [f for f in c["facts"] if "grand_total" in f["key"]]
        self.assertTrue(totals)
        for f in totals:
            self.assertEqual((f["value"], f["status"]), ("18", "REQUIRES_REVIEW"))
            self.assertEqual(f["formula_origin"]["cells"][0]["formula"], "=E6+E7")
            self.assertEqual(f["formula_origin"]["cells"][0]["cached_value_available"], True)
            self.assertEqual(f["ref"]["cell"], "")       # no Excel address fabricated into the locator
        ev = gef.case_evidence([c], "sa")["facts"]
        g = [e for e in ev if "grand_total" in e.fact_key]
        self.assertTrue(g and all(e.verification_state == "UNVERIFIED" and any(
            s.startswith("formula_origin:") for s in e.provenance_chain) for e in g))
        self.restricted(c)

    def test_printed_total_control(self):
        c = card(book("printed.xlsx", [], extra=[[], ["Grand Total", 18]]))
        totals = [f for f in c["facts"] if "grand_total" in f["key"]]
        self.assertTrue(totals and all(f["status"] == "SOURCE_EXACT" and not f.get("formula_origin") for f in totals))


class C_Encoding(Base):
    TEXT = "TAX INVOICE,,,,\nInvoice No:,ENC-1,,,\n,,,,\nS.No,Description,Qty,Rate (é),Amount\n1,Bearing,2,9,9\n2,Washer,4,9,9\n"

    def test_uncertain_encoding_withholds_dependents(self):
        p = T / "cp.csv"
        p.write_bytes(self.TEXT.encode("cp1252"))
        c = card(p)
        self.no_unsupported(c)
        interpreted = [f for f in c["facts"] if not f["key"].startswith("table.")]
        self.assertTrue(interpreted and all(f["status"] == "REQUIRES_REVIEW" and f["semantic_status"] == "UNRESOLVED"
                                            for f in interpreted))
        cells = [x for t in c["full_extraction"]["tables"] for r in t["rows"] for x in r if x["text"]]
        self.assertTrue(any(x["text"] == "9" for x in cells))
        self.assertTrue(all(x["review_reason"] == tables.SOURCE_ENCODING_UNCERTAIN for x in cells))

    def test_utf8_and_bom_controls(self):
        text = self.TEXT.replace("Rate (é)", "Rate (₹)").replace(",9,9\n2", ",9,18\n2").replace(",4,9,9", ",4,9,36")
        for name, data in (("u.csv", text.encode("utf-8")), ("b.csv", b"\xef\xbb\xbf" + text.encode("utf-8"))):
            p = T / name
            p.write_bytes(data)
            c = card(p)
            # ORIGINAL: (line n, PASS, AUTHORIZED). rules 1.17: 'Invoice No:,ENC-1' a blank row above the labels is
            # unresolved context; the ENCODING prerequisite still holds (the counterfactual gate authorizes)
            line = [(x["scope"], context_relation(x), context_authorized(x)) for x in checks(c) if x["scope"] != "document"]
            self.assertEqual(line, [("line 1", "PASS", True), ("line 2", "PASS", True)], name)
            self.restricted(c)


class D_Versions(unittest.TestCase):
    def test_versions(self):
        self.assertEqual(schemas.DOCINT_RULES_VERSION, "docint-rules-1.27")  # rules 1.19 version pin, was "docint-rules-1.18"; rules 1.20 version pin, was "docint-rules-1.19"; P2.1 version pin, was "docint-rules-1.20"; P2.1 closure version pin, was "docint-rules-1.21"; P2.1 conservative closure version pin, was "docint-rules-1.22"; P2.2 version pin, was "docint-rules-1.23"; P2.2 targeted closure version pin, was "docint-rules-1.24"; P2.2 final geometry closure version pin, was "docint-rules-1.25"; P2.3 version pin, was "docint-rules-1.26"
        self.assertEqual(tables.EXTRACTOR_VERSION, "docint-tables-1.20")  # P2.1 version pin, was "docint-tables-1.16"; P2.1 conservative closure version pin, was "docint-tables-1.17"; universal analyser D-001 version pin, was "docint-tables-1.18"; universal analyser final closure D-002 version pin, was "docint-tables-1.19"
        self.assertEqual(loader.EXTRACTOR_VERSION, "docint-loader-1.12")  # P2.1 version pin, was "docint-loader-1.5"; P2.1 closure version pin, was "docint-loader-1.6"; P2.1 conservative closure version pin, was "docint-loader-1.7"; P2.2 version pin, was "docint-loader-1.8"; P2.2 targeted closure version pin, was "docint-loader-1.9"; P2.2 final geometry closure version pin, was "docint-loader-1.10"; universal analyser D-003 version pin, was "docint-loader-1.11"
        self.assertEqual(gef.GEF_ADAPTER_VERSION, "docint-gef-1.7")  # P2.1 version pin, was "docint-gef-1.2"; P2.2 version pin, was "docint-gef-1.3"; P2.3 version pin, was "docint-gef-1.4"; P2.3 strict-equivalence version pin, was "docint-gef-1.5"; P2.3 positive-evidence version pin, was "docint-gef-1.6"


if __name__ == "__main__":
    unittest.main(verbosity=2)
