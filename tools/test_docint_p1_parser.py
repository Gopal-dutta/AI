"""DOCINT-P1: ISLA-assisted invoice / document parser, offline, synthetic, bounded.

What P1 added to the canonical DOCINT pipeline, and what it must never weaken:
  - native CSV intake (quoted commas, escaped quotes, multiline fields, blank vs '0', delimiter / encoding named);
  - a native XLSX metadata row ('Currency | INR') above the real item header: the header still maps S.No -> sl,
    the metadata row keeps its text with no semantic role; formula TEXT and merged ranges kept; every sheet kept;
  - header candidates from ISLA's aliases (quotation / estimate / job card / reference numbers, delivery /
    dispatch / due / payment dates, payment terms) -- each its own role, never the invoice's date or number;
  - column aliases (Unit Cost -> rate, 'No. of units' -> quantity, Remarks) under the existing header authority;
  - several unlabelled GSTINs with no party context: none is the supplier's, all kept as candidates;
  - a per-page / per-sheet source inventory on the card (UNREADABLE is never EMPTY);
  - the frontend panel's pure view: printed text verbatim, line arithmetic vs unverified diagnostics.
Unsafe ISLA behaviours are absent: no quantity 1 for a missing quantity, no amount = qty x rate, no row dropped,
no document-wide verification (rules 1.12 contract preserved).

Run: venv\\Scripts\\python.exe tools\\test_docint_p1_parser.py
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "frontend"))
import openpyxl  # noqa: E402

from backend.docint import analysis, gef, invoice, loader, schemas, tables  # noqa: E402
from backend.rag import document_capabilities as C  # noqa: E402
from tools._docint_restricted import context_authorized, context_relation  # noqa: E402  (rules 1.17)

TMP = tempfile.mkdtemp(prefix="docint_p1_")
DONE = ("PASS", "PASS_ROUNDED", "MISMATCH")


def card_of(path):
    return analysis.analyse_document(loader.load_document(path, ocr_reader=lambda _p: None))


def write(name, text, enc="utf-8"):
    p = os.path.join(TMP, name)
    with open(p, "w", encoding=enc, newline="") as f:
        f.write(text)
    return p


def book(name, meta=0, extra_sheet=False, formula=False, hidden=False):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Invoice"
    ws.append(["TAX INVOICE"])
    ws.append(["Supplier:", "Kestrel Mills"])
    ws.append(["Invoice No:", "KM-77"])
    if meta == 2:
        ws.append([])
        ws.append(["Currency", "INR"])
    elif meta == 1:
        ws.append(["Currency", "INR"])
    elif meta == 3:                 # P1 final metadata containment: the SOURCE declares the key ('Currency:')
        ws.append(["Currency:", "INR"])
    else:
        ws.append([])
    ws.append(["S.No", "Description", "Qty", "Rate", "Amount"])
    ws.append([1, "Bearing 6316 C3", 2, 500, 1000])
    ws.append([2, "Motor 75 kW", 1, 9000, "=C7*D7" if formula else 9000])
    ws.append([])
    ws.append(["Total", None, None, None, 10000])
    if extra_sheet:
        s2 = wb.create_sheet("Depreciation schedule")
        s2.append(["Asset", "Year", "Rate %"])
        s2.append(["Motor", 2019, 10])
        s2.merge_cells("A4:C4")
        s2["A4"] = "Prepared by accounts"
    if hidden:
        s3 = wb.create_sheet("Notes")
        s3.append(["internal"])
        s3.sheet_state = "hidden"
    p = os.path.join(TMP, name)
    wb.save(p)
    return p


def lines(c):
    return [{k: f.get("value") for k, f in ln["fields"].items()} for ln in (c["invoice"] or {}).get("lines") or []]


def supported_lines(c):
    """rules 1.17: lines whose column roles are supported (no unresolved header context)."""
    return [{k: f.get("value") for k, f in ln["fields"].items()} for ln in (c["invoice"] or {}).get("lines") or []
            if not ln.get("candidate")]


def candidate_lines(c):
    """rules 1.17: rows under unresolved header context, still extracted (fields never SOURCE_EXACT)."""
    out = [ln for ln in (c["invoice"] or {}).get("lines") or [] if ln.get("candidate")]
    assert all(f["status"] != "SOURCE_EXACT" and f["semantic_status"] == "UNRESOLVED"
               for ln in out for f in ln["fields"].values()), out
    return [{k: f.get("value") for k, f in ln["fields"].items()} for ln in out]


def diag(c):
    return [(x["scope"], (x.get("diagnostic") or {}).get("computed_relation"))
            for x in (c["invoice"] or {}).get("checks") or [] if x["scope"].startswith("line ") and x.get("diagnostic")]


def checks(c):
    return [(x["scope"], x["status"], (x.get("authorization") or {}).get("scope"),
             (x.get("authorization") or {}).get("status")) for x in (c["invoice"] or {}).get("checks") or []]


class Base(unittest.TestCase):
    def authority_preserved(self, c):
        """rules 1.12: only LINE_ARITHMETIC is ever AUTHORIZED; no document-scope check keeps a verdict."""
        inv = c["invoice"] or {}
        for scope, a in (inv.get("calculation_authorization") or {}).items():
            if scope != "LINE_ARITHMETIC":
                self.assertNotEqual(a.get("status"), "AUTHORIZED", scope)
        for s, status, ascope, astat in checks(c):
            if not s.startswith("line "):
                self.assertNotIn(status, DONE, (s, status))


class A_Xlsx(Base):
    def test_metadata_row_above_header(self):
        # P1 final metadata containment (rules 1.16), registered capability withdrawal: an undeclared two-cell
        # 'Currency | INR' directly above the labels is shaped like an unmerged parent heading as much as a key / value
        # line, so it is header CONTEXT: its cells stay exact, its pairing is a candidate, the columns it may head are
        # withheld (no line, no check). Original expectation (lines sl 1, 2 / line 1, 2 PASS) is retained for the
        # source-DECLARED key 'Currency:' (meta=3), the supported control.
        # rules 1.17: the declared key ('Currency:', meta=3) no longer grants authority either (exemption removed); every
        # variant is contained and its rows are extracted as CANDIDATE lines with unverified diagnostics.
        # ORIGINAL (1.16): lines(c) == [] for meta 1/2; meta 3 lines sl 1, 2 + line 1, 2 PASS + metadata_rows recorded.
        for meta in (1, 2, 3):
            c = card_of(book("meta%d.xlsx" % meta, meta))
            self.assertEqual(supported_lines(c), [], meta)
            self.assertEqual([ln["sl"] for ln in candidate_lines(c)], ["1", "2"], meta)
            self.assertEqual(diag(c), [("line 1", "PASS"), ("line 2", "PASS")], meta)
            self.assertEqual([x for x in checks(c) if x[3] == "AUTHORIZED"], [], meta)
            t = [t for t in c["tables"] if t.get("quality", {}).get("header_groups")]
            self.assertTrue(t and t[0]["quality"]["header_groups"][0]["status"] == "UNRESOLVED", meta)
            self.assertNotIn("SOURCE_EXACT", {f["status"] for f in c["facts"] if f["key"] == "label.currency"})
            self.authority_preserved(c)

    def test_metadata_text_kept_without_role(self):
        doc = loader.load_document(book("meta_cells.xlsx", 1), ocr_reader=lambda _p: None)
        ts = tables.extract_tables(doc)
        cells = [c for t in ts for r in t.rows for c in r if c.text in ("Currency", "INR")]
        self.assertTrue(cells)
        self.assertTrue(all(c.semantic_header == "" for c in cells))
        self.assertTrue(all(c.ref.cell for c in cells), "sheet cell coordinates kept")

    def test_plain_control_unchanged(self):
        c = card_of(book("plain.xlsx", 0))
        self.assertEqual([ln["sl"] for ln in lines(c)], ["1", "2"])

    def test_numeric_column_never_a_serial(self):
        # a sheet whose first header is 'Code' with ordinal-looking values: never the sl role
        wb = openpyxl.Workbook()
        ws = wb.active
        for r in (["TAX INVOICE"], ["Currency", "INR"], ["Code", "Description", "Qty", "Rate", "Amount"],
                  [1, "Valve", 1, 50, 50], [2, "Pipe", 2, 10, 20]):
            ws.append(r)
        p = os.path.join(TMP, "code.xlsx")
        wb.save(p)
        self.assertTrue(all("sl" not in ln for ln in lines(card_of(p))))

    def test_addendum_witness_rate_per_piece(self):
        # the final-acceptance XLSX witness: metadata row directly under the title, 'Rate per piece' header,
        # quantity printed with its unit; S.No must map to sl and only LINE arithmetic may be authorised
        wb = openpyxl.Workbook()
        ws = wb.active
        for r in (["TAX INVOICE"], ["Currency", "INR"], ["S.No", "Description", "Quantity", "Rate per piece", "Amount"],
                  [1, "Bearing", "2 pcs", 30, 60], [2, "Washer", "4 pcs", 5, 20], [], ["Subtotal", 80]):
            ws.append(r)
        p = os.path.join(TMP, "witness.xlsx")
        wb.save(p)
        # P1 final metadata containment: the undeclared 'Currency | INR' is unproved header context -> withheld
        w = card_of(p)
        self.assertEqual(supported_lines(w), [])       # ORIGINAL: lines(w) == [] (rules 1.17: candidates kept)
        self.assertEqual([ln["amount"] for ln in candidate_lines(w)], ["60", "20"])
        self.assertEqual([x for x in w["invoice"]["checks"] if x["authorization"]["status"] == "AUTHORIZED"], [])
        ws["A2"] = "Currency:"          # rules 1.17: the declared key is contained too (exemption removed)
        wb.save(p)
        d = card_of(p)
        self.assertEqual(supported_lines(d), [])
        self.assertEqual(diag(d), [("line 1", "PASS"), ("line 2", "PASS")])
        self.assertEqual([x for x in d["invoice"]["checks"] if x["authorization"]["status"] == "AUTHORIZED"], [])
        c = card_of(p)
        self.assertEqual([ln["sl"] for ln in lines(c)], ["1", "2"])
        checks = c["invoice"]["checks"]
        # ORIGINAL: (scope, status, authorization) == (line n, PASS, AUTHORIZED) -- rules 1.17: read through the
        # header-context counterfactual; the real status is withheld (NOT_CHECKABLE / UNRESOLVED)
        self.assertEqual([(x["scope"], context_relation(x), context_authorized(x)) for x in checks if x["scope"] != "document"],
                         [("line 1", "PASS", True), ("line 2", "PASS", True)])
        self.assertEqual([x["authorization"]["status"] for x in checks if x["scope"] != "document"], ["UNRESOLVED"] * 2)
        self.assertTrue(all(x["authorization"]["status"] != "AUTHORIZED" for x in checks if x["scope"] == "document"))

    def test_formula_merged_sheets_inventory(self):
        c = card_of(book("multi.xlsx", 1, extra_sheet=True, formula=True, hidden=True))
        sheets = [u["sheet"] for u in c["source_inventory"]["units"]]
        self.assertEqual(sheets, ["Invoice", "Depreciation schedule", "Notes"], "every sheet kept, in order")
        notes = [u for u in c["source_inventory"]["units"] if u["sheet"] == "Notes"][0]
        self.assertEqual(notes["sheet_state"], "hidden")
        inv_unit = [u for u in c["source_inventory"]["units"] if u["sheet"] == "Invoice"][0]
        self.assertEqual(inv_unit["formulas"], 1)
        dep = [u for u in c["source_inventory"]["units"] if u["sheet"] == "Depreciation schedule"][0]
        self.assertEqual(dep["merged_ranges"], 1)
        doc = loader.load_document(os.path.join(TMP, "multi.xlsx"), ocr_reader=lambda _p: None)
        g = [g for g in doc["grids"] if g["sheet"] == "Invoice"][0]
        self.assertEqual(list(g["formulas"].values()), ["=C7*D7"], "formula text, never evaluated")


class B_Csv(Base):
    def test_csv_admitted(self):
        self.assertEqual(C.capability("bill.csv")["status"], C.SUPPORTED)

    def test_quoted_multiline_blank_zero(self):
        p = write("bill.csv", 'TAX INVOICE,,,,\nInvoice No:,CS-12,,,\nSupplier:,"Orion Pumps, Pvt Ltd",,,\n'
                  ',,,,\nS.No,Description,Qty,Rate,Amount\n'
                  '1,"Impeller ""A"" type,\n75 kW",2,500,1000\n2,Washer,0,0,0\n3,Gasket set,,,\n')
        doc = loader.load_document(p, ocr_reader=lambda _p: None)
        rows = doc["grids"][0]["rows"]
        flat = {ref: v for r in rows for ref, v in r}
        self.assertEqual(flat["B3"], "Orion Pumps, Pvt Ltd")
        self.assertEqual(flat["B6"], 'Impeller "A" type,\n75 kW', "multiline + escaped quote kept exactly")
        self.assertEqual(flat["C7"], "0")
        self.assertNotIn("C8", {ref for r in rows for ref, v in r if v not in ("", None)}, "blank stays blank")
        c = analysis.analyse_document(doc)
        ls = lines(c)
        self.assertEqual(ls[0]["description"], 'Impeller "A" type, 75 kW')
        self.assertEqual(ls[1]["quantity"], "0", "a printed zero is kept, never dropped")
        self.assertNotIn("Gasket set", [ln.get("description") for ln in ls], "no quantity / rate invented")
        un = [r["text"] for r in c["invoice"]["item_coverage"]["unresolved_rows"]]
        self.assertTrue(any("Gasket set" in t for t in un), "the incomplete row is retained, unresolved")
        self.authority_preserved(c)

    def test_semicolon_cp1252(self):
        p = write("eu.csv", "Description;Qty;Rate;Amount\nCaf\xe9 motor;1;10;10\n", enc="cp1252")
        doc = loader.load_document(p, ocr_reader=lambda _p: None)
        self.assertEqual(doc["pages"][0]["signals"]["delimiter"], ";")
        self.assertIn("SOURCE_ENCODING_UNCERTAIN", doc["pages"][0].get("flags") or
                      doc["grids"][0].get("flags") or [], doc["pages"][0])


class C_Header(Base):
    TEXT = ("TAX INVOICE\nSupplier: Orion Pumps Pvt Ltd\nGSTIN: 27AAACO1234F1Z5\nInvoice No: OP/24/118\n"
            "Delivery Date: 05/03/2026\nInvoice Date: 02/03/2026\nPO No: 4500012\nPO Date: 15/02/2026\n"
            "Payment Terms: 30 days from invoice\nDue Date: 01/04/2026\nBuyer: Sunrise Textiles Ltd\n"
            "GSTIN: 24AAACS5678K1Z2\n\nS.No | Description | Qty | Unit Cost | Amount\n"
            "1 | Impeller 75 kW | 1 | 4500.00 | 4500.00\n")

    def test_date_roles_and_aliases(self):
        c = card_of(write("roles.txt", self.TEXT))
        h = {k: f["value"] for k, f in c["invoice"]["header"].items()}
        self.assertEqual(h["invoice_date"], "02/03/2026")
        self.assertEqual(h["delivery_date"], "05/03/2026")
        self.assertEqual(h["due_date"], "01/04/2026")
        self.assertEqual(h["po_date"], "15/02/2026")
        self.assertEqual(h["payment_terms"], "30 days from invoice")
        self.assertEqual(h["supplier_gstin"], "27AAACO1234F1Z5")
        self.assertEqual(h["buyer_gstin"], "24AAACS5678K1Z2")
        self.assertNotIn("invoice_date", c["invoice"]["conflicts"])
        self.assertEqual(lines(c)[0]["rate"], "4500", "Unit Cost maps to the rate role")
        x = c["invoice"]["checks"][0]           # ORIGINAL: checks(c)[0][:2] == ("line 1", "PASS") (rules 1.17)
        self.assertEqual((x["scope"], context_relation(x)), ("line 1", "PASS"))

    def test_quotation(self):
        c = card_of(write("quote.txt", "QUOTATION\nVega Electricals\nQuotation No: VQ-2201\nQuotation Date: "
                                       "10/01/2026\nRef No: ENQ/77\n\nS.No | Description | Qty | Rate | Amount | "
                                       "Remarks\n1 | Rewinding 75 kW motor | 1 | 18000 | 18000 | urgent\n"))
        h = {k: f["value"] for k, f in c["invoice"]["header"].items()}
        self.assertEqual((h["quotation_number"], h["quotation_date"], h["reference_number"]),
                         ("VQ-2201", "10/01/2026", "ENQ/77"))
        self.assertNotIn("invoice_number", h)
        self.assertEqual(lines(c)[0]["remarks"], "urgent")
        x = c["invoice"]["checks"][0]           # ORIGINAL: checks(c)[0][:2] == ("line 1", "PASS") (rules 1.17)
        self.assertEqual((x["scope"], context_relation(x)), ("line 1", "PASS"))

    def test_quotation_prose_is_not_parsed(self):
        c = card_of(write("qprose.txt", "QUOTATION\nA retail invoice will follow installation.\n"
                                        "Offer valid for 30 days.\n"))
        self.assertIsNone(c["invoice"])

    def test_letter_classified_quotation_not_parsed_on_a_guess(self):
        # real-corpus shape (P1 corpus delta): a letter typed QUOTATION whose only 'particular' was a layout guess
        c = card_of(write("qletter.txt", "QUOTATION\nDear Sir,\nYou are engaged in the business of trading in "
                                         "grain. Your premises comprise of a pucca construction Pvt Ltd.\n"
                                         "We regret that the loss is not payable.\nRegards\n"))
        if c["classification"]["primary"] == "QUOTATION":
            self.assertIsNone(c["invoice"])

    def test_remark_with_figure_withholds_line(self):
        c = card_of(write("rem.txt", "TAX INVOICE\nInvoice No: R-1\n\nS.No | Description | Qty | Rate | Amount | "
                                     "Remarks\n1 | Valve | 2 | 50 | 100 | less 10% discount\n"))
        self.assertEqual(lines(c)[0]["remarks"], "less 10% discount")
        self.assertNotIn(checks(c)[0][1], DONE, "a remark carrying an adjustment never lets the line verify")

    def test_ambiguous_gstin(self):
        c = card_of(write("gst.txt", "TAX INVOICE\nInvoice No: GX-9\nGSTIN: 27AAACO1234F1Z5\n"
                                     "GSTIN: 24AAACS5678K1Z2\n\nS.No | Description | Qty | Rate | Amount\n"
                                     "1 | Gasket | 2 | 10.00 | 20.00\n"))
        inv = c["invoice"]
        self.assertNotIn("supplier_gstin", inv["header"], "no party context: never the supplier's")
        self.assertEqual(sorted(f["value"] for f in inv["conflicts"]["gstin_party_unresolved"]),
                         ["24AAACS5678K1Z2", "27AAACO1234F1Z5"])
        self.assertIn("supplier_gstin", inv["unresolved"])

    def test_single_gstin_kept_layout_inferred(self):
        c = card_of(write("gst1.txt", "TAX INVOICE\nOrion Pumps Pvt Ltd\nGSTIN: 27AAACO1234F1Z5\nInvoice No: G-1\n"))
        self.assertEqual(c["invoice"]["header"]["supplier_gstin"]["status"], schemas.LAYOUT_INFERRED)

    def test_missing_values_never_invented(self):
        c = card_of(write("miss.txt", "TAX INVOICE\nInvoice No: M-1\n\nS.No | Description | Qty | Rate | Amount\n"
                                      "1 | Bush | 3 |  | 30.00\n2 | Pin |  | 5.00 | 10.00\n"))
        for ln in lines(c):
            self.assertFalse("rate" in ln and ln.get("description") == "Bush")
            self.assertFalse("quantity" in ln and ln.get("description") == "Pin")
        self.assertTrue(all(st not in ("PASS", "MISMATCH") for _s, st, *_ in checks(c)))
        self.authority_preserved(c)


class D_Inventory(Base):
    def test_unreadable_is_not_empty(self):
        doc = dict(name="scan.pdf", sha256="0" * 64, pages=[dict(page=1, text="", method="ocr_pending",
                                                                    ocr_required=True, ocr_available=False)],
                   grids=[], abstained=[], capability=dict(status="SUPPORTED"))
        self.assertEqual(analysis.source_inventory(doc)["status"], "UNREADABLE")
        doc["pages"][0].update(ocr_required=False)
        self.assertEqual(analysis.source_inventory(doc)["status"], "EMPTY")

    def test_empty_sheet_and_empty_csv_are_empty(self):
        wb = openpyxl.Workbook()
        wb.active.title = "Empty"
        p = os.path.join(TMP, "empty_sheet.xlsx")
        wb.save(p)
        self.assertEqual(card_of(p)["source_inventory"]["status"], "EMPTY")
        self.assertEqual(card_of(write("empty.csv", ""))["source_inventory"]["status"], "EMPTY")

    def test_error_card_unreadable(self):
        self.assertEqual(analysis.error_card("x.pdf", "0" * 64, ValueError("bad"))["source_inventory"]["status"],
                         "UNREADABLE")


class E_GefAndVersions(Base):
    def test_gef_lineage(self):
        c = card_of(book("gef.xlsx", 3))     # P1 final containment: the declared 'Currency:' metadata row
        facts, _links = gef.to_evidence(c, "SYN-P1")
        lf = [f for f in facts if f.fact_key.startswith("docint.line.")]
        self.assertTrue(lf)
        for f in lf:
            self.assertEqual(f.locator.sheet, "Invoice", "sheet identity carried")
            self.assertTrue(f.locator.cell, "cell coordinate carried")
            self.assertEqual(f.source_hash, c["identification"]["sha256"])
            self.assertEqual(f.extraction_method, "docint:xlsx")
        sl = [f for f in lf if f.fact_key == "docint.line.sl"]
        self.assertEqual([f.locator.cell for f in sl], ["A6", "A7"], "S.No under the real header, exact cells")
        unres = [f for f in facts if f.fact_key == "docint.gstin_party_unresolved"]
        self.assertEqual(unres, [])

    def test_versions_moved(self):
        self.assertEqual(schemas.DOCINT_RULES_VERSION, "docint-rules-1.27")  # rules 1.19 version pin, was "docint-rules-1.18"; rules 1.20 version pin, was "docint-rules-1.19"; P2.1 version pin, was "docint-rules-1.20"; P2.1 closure version pin, was "docint-rules-1.21"; P2.1 conservative closure version pin, was "docint-rules-1.22"; P2.2 version pin, was "docint-rules-1.23"; P2.2 targeted closure version pin, was "docint-rules-1.24"; P2.2 final geometry closure version pin, was "docint-rules-1.25"; P2.3 version pin, was "docint-rules-1.26"
        self.assertEqual(invoice.PARSER_VERSION, "docint-invoice-1.21")  # rules 1.19 version pin, was "docint-invoice-1.19"; rules 1.20 version pin, was "docint-invoice-1.20"
        self.assertEqual(tables.EXTRACTOR_VERSION, "docint-tables-1.20")  # P2.1 version pin, was "docint-tables-1.16"; P2.1 conservative closure version pin, was "docint-tables-1.17"; universal analyser D-001 version pin, was "docint-tables-1.18"; universal analyser final closure D-002 version pin, was "docint-tables-1.19"
        self.assertEqual(loader.EXTRACTOR_VERSION, "docint-loader-1.12")  # P2.1 version pin, was "docint-loader-1.5"; P2.1 closure version pin, was "docint-loader-1.6"; P2.1 conservative closure version pin, was "docint-loader-1.7"; P2.2 version pin, was "docint-loader-1.8"; P2.2 targeted closure version pin, was "docint-loader-1.9"; P2.2 final geometry closure version pin, was "docint-loader-1.10"; universal analyser D-003 version pin, was "docint-loader-1.11"


class F_FrontendView(Base):
    def test_view_verbatim_and_diagnostic(self):
        import types
        sys.modules.setdefault("streamlit", types.ModuleType("streamlit"))
        svc = types.ModuleType("services")
        svc.workspace = types.ModuleType("services.workspace")
        sys.modules.setdefault("services", svc)
        sys.modules.setdefault("services.workspace", svc.workspace)
        from components.document_analysis import build_view
        c = card_of(write("fv.txt", "TAX INVOICE\nInvoice No: F-1\n\nS.No | Description | Qty | Rate | Amount\n"
                                    "1 | Impeller | 2 | 50.00 | 100.00\n\nSub Total: 100.00\nGrand Total: 100.00\n"))
        v = build_view(c)
        self.assertEqual(v["items"][0]["Amount"], "100.00", "printed text, never re-formatted")
        res = {x["scope"]: x["result"] for x in v["checks"]}
        # ORIGINAL: res["line 1"] == "agrees" -- rules 1.17: 'Invoice No: F-1' above the table is unresolved context, so
        # the reader shows the line as an unverified diagnostic; the comparison itself is retained and agrees
        self.assertEqual(res["line 1"], "unverified diagnostic - not a verification")
        self.assertEqual(context_relation(c["invoice"]["checks"][0]), "PASS")
        self.assertTrue(all(r.startswith("unverified diagnostic") for s, r in res.items() if not s.startswith("line ")))
        self.assertTrue(any(t["printed"] == "100.00" for t in v["totals"]))


if __name__ == "__main__":
    unittest.main(verbosity=2)
