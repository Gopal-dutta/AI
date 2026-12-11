"""DOCINT-P1 targeted closure: grouped headers, formula evidence, CSV admission / encoding / trailing blanks.

The three mechanisms the independent review rejected, on its exact counterexamples, plus positive controls:
  A-E  a sparse row above an item header is a PARENT header (CGST / SGST ...) unless it is positively metadata
       ('Currency | INR'): joined by the existing two-row join, else every covered cell keeps its candidate
       'PARENT / CHILD' header and is UNRESOLVED (no local arithmetic); the table and every cell are kept;
  F-J  every formula cell (text, the result the FILE stored or its absence, type, format) survives the card, the
       persisted cache and its reload; a formula-only sheet is read source, never EMPTY; nothing is evaluated;
  K-R  a binary file renamed .csv is never read as CSV (upload capability, ingestion, DOCINT agree); UTF-8 / BOM /
       UTF-16 text is; an unproved encoding reaches the card, the API and the reader panel; explicit trailing
       empty fields are kept, missing ones never invented, blank is never 0; quoted multiline records keep
       logical record numbers.
Offline, synthetic, zero provider calls.

Run: venv\\Scripts\\python.exe tools\\test_docint_p1_closure.py
"""
import asyncio
import io
import os
import re
import shutil
import sys
import tempfile
import types
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "frontend"))
import openpyxl  # noqa: E402

from backend.docint import analysis, gef, loader  # noqa: E402
from tools._docint_restricted import context_authorized, context_relation, line_reading  # noqa: E402  (rules 1.17; line_reading rules 1.19)
from backend.rag import document_capabilities as C  # noqa: E402

TMP = tempfile.mkdtemp(prefix="docint_p1_closure_")
DONE = ("PASS", "PASS_ROUNDED", "MISMATCH")


def card_of(path):
    return analysis.analyse_document(loader.load_document(path, ocr_reader=lambda _p: None))


def checks(card):
    return [(c["scope"], c["check"], c["status"], c["authorization"]["status"])
            for c in (card.get("invoice") or {}).get("checks", [])]


def xlsx(name, rows, merges=(), sheets=None):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Invoice"
    for r in rows:
        ws.append(r)
    for m in merges:
        ws.merge_cells(m)
    for title, srows, state in sheets or ():
        s = wb.create_sheet(title)
        for r in srows:
            s.append(r)
        s.sheet_state = state
    p = os.path.join(TMP, name)
    wb.save(p)
    return p


def raw(name, data: bytes):
    p = os.path.join(TMP, name)
    with open(p, "wb") as f:
        f.write(data)
    return p


def with_cached_value(path, sheet_xml, cell, value):
    """A controlled OOXML fixture: the file itself stores <v>value</v> for one formula cell (as Excel would after
    a calculation). The application never computes it; the fixture writes it into the file's own XML."""
    out = path.replace(".xlsx", "_cached.xlsx")
    with zipfile.ZipFile(path) as zin, zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zout:
        for item in zin.infolist():
            data = zin.read(item.filename)
            if item.filename == sheet_xml:
                text = data.decode("utf-8")
                text, n = re.subn(r'(<c r="%s"[^>]*>\s*<f>[^<]*</f>)(\s*<v>\s*</v>|\s*<v/>)?' % cell,
                                  r"\1<v>%s</v>" % value, text, count=1)
                assert n == 1, "fixture cell not found"
                data = text.encode("utf-8")
            zout.writestr(item, data)
    return out


GROUPED = [["TAX INVOICE"], ["Invoice No:", "GROUP-1"], [], [None, None, None, "CGST", "SGST"],
           ["S.No", "Description", "Quantity", "Rate", "Amount"],
           [1, "Bearing", 2, 9, 9], [2, "Washer", 4, 9, 9]]


class A_GroupedHeaders(unittest.TestCase):
    def test_A_exact_grouped_cgst_sgst_counterexample(self):
        c = card_of(xlsx("A.xlsx", GROUPED))
        self.assertFalse([x for x in checks(c) if x[2] in DONE or x[3] == "AUTHORIZED"],
                         "no line arithmetic over tax columns read as item rate / amount")
        lines = c["invoice"]["lines"]
        self.assertEqual(len(lines), 2, "both rows kept")
        for ln in lines:
            self.assertNotIn("rate", ln["fields"])
            self.assertNotIn("amount", ln["fields"])
            self.assertTrue({"cgst_rate", "sgst"} <= set(ln["fields"]), "tax context kept from the parent row")
        # every original tax cell is still evidence
        cells = {f["ref"].get("cell") for f in c["facts"]}
        self.assertTrue({"D6", "E6", "D7", "E7"} <= cells)
        groups = [g for t in c["tables"] for g in t["quality"].get("header_groups", [])]
        self.assertTrue(groups and groups[0]["status"] == "JOINED")

    def test_B_sparse_merged_parent_tax_headers(self):
        c = card_of(xlsx("B.xlsx", [["TAX INVOICE"], ["Invoice No:", "GROUP-2"], [],
                                     [None] * 5 + ["CGST", None, "SGST", None],
                                     ["S.No", "Description", "Qty", "Rate", "Amount", "Rate", "Amount", "Rate",
                                      "Amount"],
                                     [1, "Bearing", 2, 50, 100, 9, 9, 9, 9],
                                     [2, "Washer", 4, 5, 20, 9, 1.8, 9, 1.8]], ["F4:G4", "H4:I4"]))
        ln = c["invoice"]["lines"][0]["fields"]
        self.assertEqual((ln["rate"]["value"], ln["amount"]["value"]), ("50", "100"), "item rate / amount")
        self.assertEqual((ln["cgst_rate"]["value"], ln["cgst"]["value"]), ("9", "9"), "tax rate / tax amount apart")
        line_amount = [x for x in checks(c) if x[1] == "LINE_AMOUNT"]
        # ORIGINAL: [x[2] ...] == ["PASS", "PASS"] (rules 1.19: authority withdrawn by the registered item-text
        # restriction alone; the numerical PASS is kept as the diagnostic)
        la_checks = [x for x in c["invoice"]["checks"] if x["check"] == "LINE_AMOUNT"]
        self.assertEqual([line_reading(x) for x in la_checks], [("PASS", "ITEM_TEXT_WITHDRAWN")] * 2,
                         "supported item arithmetic kept as its diagnostic")

    def test_C_metadata_row_then_grouped_header(self):
        c = card_of(xlsx("B2.xlsx", [["TAX INVOICE"], ["Currency", "INR"]] + GROUPED[3:]))
        self.assertFalse([x for x in checks(c) if x[2] in DONE])
        t = [t for t in c["tables"] if t["quality"].get("header_groups")][0]
        self.assertIn(1, t["quality"]["metadata_rows"], "Currency | INR stays metadata")

    def test_D_exact_addendum_witness_unchanged(self):
        body = [["S.No", "Description", "Quantity", "Rate per piece", "Amount"],
                [1, "Bearing", "2 pcs", 30, 60], [2, "Washer", "4 pcs", 5, 20], [], ["Subtotal", 80]]
        # P1 final metadata containment (rules 1.16), registered capability withdrawal: the undeclared two-cell
        # 'Currency | INR' directly above the labels is unproved header context -> exact cells kept, no line, no
        # authorized check. The original expectations below now hold for the source-declared key 'Currency:'.
        w = card_of(xlsx("C_undeclared.xlsx", [["TAX INVOICE"], ["Currency", "INR"]] + body))
        self.assertEqual([x for x in checks(w) if x[3] == "AUTHORIZED"], [])
        # ORIGINAL: lines == [] -- rules 1.17: its rows are CANDIDATE lines (extraction kept), never supported
        self.assertTrue(w["invoice"]["lines"] and all(ln["candidate"] for ln in w["invoice"]["lines"]))
        g = [x for t in w["tables"] for x in t["quality"].get("header_groups") or []]
        self.assertEqual([(x["status"], [c["text"] for c in x["cells"]]) for x in g], [("UNRESOLVED", ["Currency", "INR"])])
        c = card_of(xlsx("C.xlsx", [["TAX INVOICE"], ["Currency:", "INR"]] + body))
        # ORIGINAL: line n (PASS, AUTHORIZED). rules 1.17: the declared key is contained too; withheld, comparison kept
        self.assertEqual(checks(c), [("line 1", "LINE_AMOUNT", "NOT_CHECKABLE", "UNRESOLVED"),
                                     ("line 2", "LINE_AMOUNT", "NOT_CHECKABLE", "UNRESOLVED"),
                                     ("document", "SUM_OF_LINES", "NOT_CHECKABLE", "UNRESOLVED")])
        lc = [x for x in c["invoice"]["checks"] if x["scope"] != "document"]
        self.assertEqual([(context_relation(x), context_authorized(x)) for x in lc], [("PASS", True), ("PASS", True)])
        o = card_of(xlsx("C_open.xlsx", body[:3] + [[], ["TAX INVOICE"], ["Currency:", "INR"], ["Subtotal", 80]]))
        # ORIGINAL: checks(o)[:2] == line n (PASS, AUTHORIZED), the 1.17 positive control (rules 1.19: withdrawn by the
        # registered item-text restriction alone; its PASS kept as the diagnostic)
        self.assertEqual([(x["scope"],) + line_reading(x) for x in o["invoice"]["checks"] if x["scope"] != "document"][:2],
                         [("line 1", "PASS", "ITEM_TEXT_WITHDRAWN"), ("line 2", "PASS", "ITEM_TEXT_WITHDRAWN")])
        ln = c["invoice"]["lines"][0]["fields"]
        self.assertEqual(ln["sl"]["value"], "1")
        self.assertEqual((ln["rate"]["value"], ln["amount"]["value"]), ("30", "60"))

    def test_E_ambiguous_group_withheld_never_discarded(self):
        c = card_of(xlsx("E.xlsx", [["TAX INVOICE"], ["Invoice No:", "GROUP-3"], [], [None, None, None, "Tax"],
                                     ["S.No", "Description", "Qty", "Price", "Value"],
                                     [1, "Bearing", 2, 9, 18], [2, "Washer", 4, 9, 36]]))
        self.assertFalse([x for x in checks(c) if x[3] == "AUTHORIZED"], "no local authority under an open group")
        t = [t for t in c["tables"] if t["quality"].get("header_groups")][0]
        g = t["quality"]["header_groups"][0]
        self.assertEqual(g["status"], "UNRESOLVED")
        self.assertEqual(g["covered_columns"], [3, 4])
        cells = {f["ref"].get("cell") for f in c["facts"]}
        self.assertTrue({"A6", "B6", "C6", "D6", "E6", "D7", "E7"} <= cells, "every cell kept as evidence")


class B_Formulas(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Invoice"
        for r in (["TAX INVOICE"], ["Invoice No:", "F-1"], [], ["Description", "Qty", "Rate", "Amount"],
                  ["Bearing", 2, 5, "=B5*C5"]):
            ws.append(r)
        wb.create_sheet("Empty")
        fo = wb.create_sheet("Formula only")
        fo["A1"] = "=1+1"
        hid = wb.create_sheet("Hidden")
        hid["A1"] = "note"
        hid.sheet_state = "hidden"
        cls.path = os.path.join(TMP, "F.xlsx")
        wb.save(cls.path)
        cls.card = card_of(cls.path)
        cls.units = {u["sheet"]: u for u in cls.card["source_inventory"]["units"]}

    def test_F_G_formula_with_and_without_stored_result(self):
        f = self.units["Invoice"]["formula_cells"][0]
        self.assertEqual((f["cell"], f["address"], f["formula"]), ("D5", "Invoice!D5", "=B5*C5"))
        self.assertIs(f["cached_value_available"], False)
        self.assertIsNone(f["cached_value"], "an absent stored result is absent, never 0")
        self.assertEqual(f["interpretation"], "NOT_EVALUATED")
        self.assertEqual(self.units["Invoice"]["formula_results"], "NONE_STORED")
        cached = card_of(with_cached_value(self.path, "xl/worksheets/sheet1.xml", "D5", "10"))
        g = cached["source_inventory"]["units"][0]["formula_cells"][0]
        self.assertEqual((g["formula"], g["cached_value_available"], g["cached_value"]), ("=B5*C5", True, 10))
        self.assertEqual(cached["source_inventory"]["units"][0]["formula_results"], "ALL_STORED")
        self.assertFalse([x for x in checks(cached) if x[3] == "AUTHORIZED"],
                         "a formula's stored result never authorises the arithmetic it computed")
        d5 = [f for f in cached["facts"] if f["ref"].get("cell") == "D5"]
        self.assertTrue(d5 and all(f["value"] == "10" and f["status"] == "REQUIRES_REVIEW" and f["formula"] == "=B5*C5"
                                   for f in d5), "stored result kept, labelled, never presented as verified")
        ev, _ = gef.to_evidence(cached, "closure")
        self.assertTrue([e for e in ev if e.locator.cell == "D5"])
        self.assertTrue(all(e.verification_state != "SOURCE_EXACT" for e in ev if e.locator.cell == "D5"))

    def test_H_I_formula_only_vs_empty_sheet(self):
        self.assertEqual(self.units["Formula only"]["status"], "EXTRACTED")
        self.assertEqual(self.units["Formula only"]["content"], "FORMULAS_ONLY")
        self.assertEqual(self.units["Formula only"]["formula_cells"][0]["formula"], "=1+1")
        self.assertEqual(self.units["Empty"]["status"], "EMPTY")
        self.assertEqual(self.units["Hidden"]["sheet_state"], "hidden", "hidden sheet kept")
        self.assertTrue(any(w.startswith("FORMULA_RESULT_NOT_STORED") for w in self.card["review_points"]))

    def test_no_formula_derived_amount(self):
        vals = [f["value"] for f in self.card["facts"] if f["ref"].get("cell") == "D5"]
        self.assertFalse([v for v in vals if v not in (None, "")], "no amount produced for the formula cell")

    def test_J_cache_reload_and_api_projection(self):
        from backend.docint import service
        tmp = tempfile.mkdtemp(prefix="docint_p1_closure_state_")
        try:
            with patch.dict(os.environ, {"DOCINT_DIR": tmp, "OCR_CACHE_DIR": os.path.join(tmp, "ocr")}):
                import hashlib
                d = dict(name="F.xlsx", path=self.path, sha256=hashlib.sha256(open(self.path, "rb").read()).hexdigest())
                first = service.analyse_documents("closure-synthetic", [d])
                second = service.analyse_documents("closure-synthetic", [d])
                self.assertEqual(second["stats"]["reused"], ["F.xlsx"], "reloaded from the persisted cache")
                for res in (first, second):
                    u = {x["sheet"]: x for x in res["cards"][0]["source_inventory"]["units"]}
                    self.assertEqual(u["Formula only"]["formula_cells"][0]["formula"], "=1+1")
                    self.assertEqual(u["Invoice"]["formula_cells"][0]["formula"], "=B5*C5")
                compact = service.card_view(second["cards"][0])
                cu = {x["sheet"]: x for x in compact["source_inventory"]["units"]}
                self.assertEqual(cu["Invoice"]["formula_cells_in_full_card"], 1)
                self.assertEqual(cu["Invoice"]["formulas_without_cached_value"], 1)
                self.assertNotIn("formula_cells", cu["Invoice"])
                self.assertEqual(second["cards"][0]["source_inventory"]["units"][0]["formula_cells"][0]["formula"],
                                 "=B5*C5", "compact projection never deletes the canonical card's formulas")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


def _view(card):
    sys.modules.setdefault("streamlit", types.ModuleType("streamlit"))
    svc = types.ModuleType("services")
    svc.workspace = types.ModuleType("services.workspace")
    sys.modules.setdefault("services", svc)
    sys.modules.setdefault("services.workspace", svc.workspace)
    from components.document_analysis import build_view
    return build_view(card)


class C_Csv(unittest.TestCase):
    def test_K_encoding_uncertainty_reaches_card_and_reader(self):
        p = raw("uncertain.csv", "Description,Qty,Rate,Amount\nCaf\xe9,2,5,10\n".encode("cp1252"))
        c = card_of(p)
        u = c["source_inventory"]["units"][0]
        self.assertEqual((u["encoding"], u["encoding_status"]), ("cp1252", "UNCERTAIN"))
        self.assertTrue(any(w.startswith("SOURCE_ENCODING_UNCERTAIN") for w in c["source_inventory"]["warnings"]))
        self.assertTrue(any(w.startswith("SOURCE_ENCODING_UNCERTAIN") for w in c["review_points"]))
        cafe = [f for f in c["facts"] if "Caf" in str(f.get("raw_text") or f.get("value"))]
        self.assertTrue(cafe and all(f["status"] == "REQUIRES_REVIEW" for f in cafe))
        ev, _ = gef.to_evidence(c, "closure")
        self.assertTrue([e for e in ev if "Caf" in str(e.value)])
        self.assertTrue(all(e.verification_state != "SOURCE_EXACT" for e in ev if "Caf" in str(e.value)),
                        "GEF never presents an uncertain decoding as exact")
        self.assertTrue([e for e in ev if e.value == "10" and e.verification_state == "SOURCE_EXACT"],
                        "plain ASCII figures read the same in every 8-bit encoding: still exact")
        v = _view(c)
        self.assertIn("character encoding uncertain", v["units"][0]["state"])
        self.assertTrue(any("cp1252" in n for n in v["notices"]))

    def test_L_binary_renamed_csv_contained_everywhere(self):
        from backend.rag import ingestion
        for name, data in (("binary.csv", b"%PDF-1.7\x00\x00\nnot a CSV\n"),
                           ("late_nul.csv", b"Description,Qty\nBearing,2\n" + b"\x00" * 8)):
            p = raw(name, data)
            if name == "binary.csv":
                self.assertEqual(C.assess(name, data[:16])["status"], C.REVIEW_REQUIRED, "upload capability")
            with self.assertRaises(ValueError) as e:
                ingestion._extract_text_from_file(p)
            self.assertIn("SOURCE_UNREADABLE", str(e.exception))
            c = card_of(p)
            self.assertIn(c["source_inventory"]["status"], ("NOT_ADMITTED", "UNREADABLE"))
            self.assertFalse(c.get("facts"))

    def test_M_valid_utf8_bom_utf16(self):
        for name, data, enc in (("u8.csv", "Description,Qty\nCaf\xe9 ₹,2\n".encode("utf-8"), "utf-8"),
                                ("bom.csv", b"\xef\xbb\xbf" + "Description,Qty\n\xc4xle,2\n".encode("utf-8"), "utf-8"),
                                ("u16.csv", "Description,Qty\nBearing न,2\n".encode("utf-16"), "utf-16")):
            p = raw(name, data)
            self.assertEqual(C.assess(name, data[:16])["status"], C.SUPPORTED)
            r = loader.read_csv(p)
            self.assertEqual(r["encoding"], enc)
            self.assertNotIn("SOURCE_ENCODING_UNCERTAIN", r["flags"])
            self.assertEqual(r["rows"][1][1], ("B2", "2"))
            self.assertNotIn("\x00", r["rows"][1][0][1])
            self.assertEqual(card_of(p)["source_inventory"]["status"], "COMPLETE")

    def test_N_O_Q_trailing_empty_missing_blank_zero(self):
        r = loader.read_csv(raw("t.csv", b"Description,Qty,Rate,Amount,Remark\nBearing,2,50,100,\nWasher,4,5,20\n"
                                         b"Pin,0,,,\n"))
        self.assertEqual(r["row_widths"], [5, 5, 4, 5])
        self.assertEqual(r["rows"][1][-1], ("E2", ""), "explicit trailing empty field kept")
        self.assertEqual(len(r["rows"][2]), 4, "a missing field is never invented")
        self.assertEqual(r["rows"][3][1:], [("B4", "0"), ("C4", ""), ("D4", ""), ("E4", "")], "0 is not blank")
        c = card_of(raw("t2.csv", b"Description,Qty,Rate,Amount,Remark\nBearing,2,50,100,\nWasher,4,5,20\n"))
        self.assertEqual(c["source_inventory"]["units"][0]["record_widths"], [5, 5, 4])
        self.assertEqual(c["source_inventory"]["units"][0]["trailing_empty_fields"], ["E2"])
        self.assertEqual([x["header"] for x in c["tables"]][0][:4], ["Description", "Qty", "Rate", "Amount"],
                         "explicit trailing blanks never re-segment the table")

    def test_P_quoted_multiline_logical_records(self):
        r = loader.read_csv(raw("m.csv", b'Description,Qty\n"Valve, ""brass""\nassembly",2\nPin,1\n'))
        self.assertEqual(r["rows"][1][0], ("A2", 'Valve, "brass"\nassembly'))
        self.assertEqual(r["row_numbers"], [1, 2, 3], "logical record numbers")
        self.assertEqual(r["physical_lines"], [1, 2, 4], "physical lines differ after a quoted break")
        r2 = loader.read_csv(raw("f.csv", b"Description,Qty\n=1+1,2\n"))
        self.assertEqual(r2["rows"][1][0], ("A2", "=1+1"), "a formula-like string is text, never executed")


class R_Application(unittest.TestCase):
    def test_R_upload_ingestion_api_reader(self):
        from fastapi import BackgroundTasks, FastAPI
        from fastapi.testclient import TestClient
        from backend.rag import ingestion
        import backend.api.upload as U
        import backend.api.query as api
        from backend.docint import service
        tmp = tempfile.mkdtemp(prefix="docint_p1_closure_app_")
        try:
            env = {"DOCINT_DIR": os.path.join(tmp, "docint"), "UPLOAD_DIR": os.path.join(tmp, "uploads"),
                   "OCR_CACHE_DIR": os.path.join(tmp, "ocr")}
            with patch.dict(os.environ, env), patch.object(U, "save_message"), \
                    patch.object(api, "save_message"), \
                    patch.object(api, "nyaai_query", side_effect=AssertionError("provider")) as sentinel:
                files = {"good.csv": "Description,Qty,Rate,Amount,Remark\nCaf\xe9,2,5,10,\n".encode("cp1252"),
                         "renamed.csv": b"%PDF-1.7\x00\x00\nnot a CSV\n"}

                class _Up:
                    def __init__(self, n, b):
                        self.filename, self._b = n, b

                    async def read(self):
                        return self._b
                bt = BackgroundTasks()
                asyncio.run(U.upload_files(bt, session_id="closure-case",
                                           files=[_Up(n, b) for n, b in files.items()]))
                recs = ingestion.document_records("closure-case")
                self.assertEqual(recs["renamed.csv"]["capability"]["status"], C.REVIEW_REQUIRED)
                self.assertEqual(recs["good.csv"]["capability"]["status"], C.SUPPORTED)
                # the ingestion step's own extractor (ingest_files records a raising file as failed)
                folder = ingestion.session_upload_dir("closure-case")
                upd = {}
                for n in files:
                    try:
                        ingestion._extract_text_from_file(os.path.join(folder, n))
                        upd[n] = {"status": "indexed", "indexed": True}
                    except ValueError as e:
                        upd[n] = {"status": "failed", "indexed": False, "error": str(e)}
                ingestion.IngestionPipeline("closure-case").set_file_records(upd)
                self.assertEqual(upd["renamed.csv"]["status"], "failed")
                app = FastAPI()
                app.include_router(api.router)
                with TestClient(app) as client:
                    case = client.get("/docint/closure-case").json()
                    self.assertEqual([c["identification"]["name"] for c in case["cards"]], ["good.csv"])
                    self.assertIn("renamed.csv", [d["name"] for d in case["not_processed"]])
                    full = client.get("/docint/closure-case/document?name=good.csv").json()
                    again = client.get("/docint/closure-case/document?name=good.csv").json()
                self.assertEqual(full["source_inventory"]["units"][0]["encoding_status"], "UNCERTAIN")
                self.assertEqual(again["source_inventory"], full["source_inventory"], "cache reload identical")
                self.assertEqual(full["source_inventory"]["units"][0]["record_widths"], [5, 5])
                v = _view(full)
                self.assertTrue(v["notices"] and "cp1252" in v["notices"][0])
                self.assertTrue(any("SOURCE_ENCODING_UNCERTAIN" in x for x in case["cards"][0]["review_points"]))
            sentinel.assert_not_called()
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
