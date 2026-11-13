"""Synthetic regression only. The real Midland documents are not installed.

Run: venv/Scripts/python.exe -B tools/test_midland_fire_corrections.py
"""

if __name__ == '__main__':
    if __package__:
        from ._test_workspace import contain_legacy_test
    else:
        from _test_workspace import contain_legacy_test
    contain_legacy_test(__file__, __name__)

import copy
import json
import multiprocessing
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


class FireCorrections(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from tools import _report_quality_fixture as FX
        cls.tmp = tempfile.TemporaryDirectory(prefix="midland_corrections_")
        FX.offline(cls.tmp.name)
        from backend.api import report
        from backend.ocr import engine
        from backend.rag import fire_coverage, affected_items
        cls.R, cls.E, cls.FC, cls.AI = report, engine, fire_coverage, affected_items

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def fixture(self):
        rows = [{"item": "Title %d" % i, "quantity": str(i + 1), "unit": "books",
                 "group": "Damaged book stock", "row_id": "inventory#%d" % i,
                 "source_document": "inventory.txt", "condition": "Wet", "verification_status": "NOT_PHYSICALLY_VERIFIED"}
                for i in range(39)]
        fields = {"fire_policy_occupancy": "Book shop", "fire_item_rows_source": json.dumps(rows),
                  "_fire_property_schedule": json.dumps([{"description": "Stock in trade"},
                     {"description": "Office equipment"}, {"description": "Building"}])}
        return rows, fields

    def test_evidence_supported_property_categories(self):
        rows, fields = self.fixture()
        mapped = self.FC.assessment(fields, [r["item"] for r in rows] + ["Printer", "Keyboard", "Ceiling paint"])
        self.assertTrue(all(r["property_categories"] == ["stock"] for r in mapped[:39]))
        self.assertEqual(mapped[-3]["potential_schedule_entries"], ["Office equipment"])
        self.assertEqual(mapped[-1]["potential_schedule_entries"], ["Building"])
        # Neither a guessed title nor books kept for another purpose become stock.
        self.assertEqual(self.FC.assessment({}, ["Unknown title"], [{"description": "Stock"}])[0]["potential_schedule_entries"], [])
        self.assertEqual(self.FC.assessment({}, ["Books"], [{"description": "Stock"}])[0]["potential_schedule_entries"], [])
        self.assertEqual(self.FC.assessment(fields, ["Personal reference books"])[0]["potential_schedule_entries"], [])
        self.assertEqual(self.FC.assessment(fields, ["Title 1"], [{"description": "Contents"}])[0]["property_categories"], ["stock"])

    def test_grouped_purview_and_lossless_presentation(self):
        rows, fields = self.fixture()
        original = copy.deepcopy(rows)
        text = self.FC.preliminary_text(fields, [r["item"] for r in rows] + ["Printer", "Keyboard", "Ceiling paint"])
        self.assertEqual(text.count("potentially relevant scheduled cover is Stock in trade"), 1)
        self.assertEqual(text.count("potentially relevant scheduled cover is Office equipment"), 1)
        self.assertIn("No final coverage conclusion", text)
        extra = [{"item": "Printer", "quantity": "1"}, {"item": "Keyboard", "quantity": "1"}, {"item": "Ceiling paint", "quantity": ""}]
        table = self.AI.rows_from_source(rows + extra)
        shown = self.AI.consolidate_book_rows(table, fields)
        self.assertEqual(len(shown), 4)
        self.assertEqual([r["item"] for r in shown[1:]], ["Printer", "Keyboard", "Ceiling paint"])
        self.assertEqual(shown[0]["source_rows"], table[:39])
        self.assertEqual(rows, original)
        self.assertNotIn("1099", json.dumps(shown))
        self.assertNotIn("1,099", json.dumps(shown))
        # A separately sourced total is not added to its constituent titles.
        total = self.AI.rows_from_source([dict(rows[0], item="Total books presented", quantity="1099", source_document="JIR.txt")])[0]
        shown = self.AI.consolidate_book_rows(table + [total], fields)
        self.assertEqual(shown[-1]["quantity"], "1099 books")
        self.assertEqual(len(shown), 5)

    def test_failed_ocr_is_not_a_complete_cache(self):
        bad = {"page_count": 4, "pages": [
            {"page": 1, "text": "accepted", "method": "native_pdf"},
            {"page": 2, "text": "", "method": "sarvam_empty"},
            {"page": 3, "text": "", "method": "timeout"}]}
        self.assertEqual([r["code"] for r in self.E.page_failures(bad)],
                         ["OCR_EMPTY_RESPONSE", "OCR_TIMEOUT", "OCR_PAGE_MISSING"])
        with patch.object(self.E, "_load_cache", return_value=bad), patch.object(self.E, "PLUMBER_OK", False), \
                patch("backend.ocr.sarvam_doc_ai.selected", return_value=False):
            self.assertFalse(self.E.extract_pdf_text("synthetic.pdf")["cached"])
        good = {"page_count": 1, "pages": [{"page": 1, "text": "native", "method": "native_pdf"}]}
        with patch.object(self.E, "_load_cache", return_value=good), patch("backend.ocr.sarvam_doc_ai.selected", return_value=False):
            self.assertTrue(self.E.extract_pdf_text("synthetic.pdf")["cached"])
        from backend.ocr import sarvam_ocr as SO
        with tempfile.TemporaryDirectory() as cache, patch.object(SO, "_CACHE_DIR", cache):
            Path(cache, "partial.json").write_text(json.dumps({"pages": ["read", ""]}))
            self.assertIsNone(SO._cache_get("partial"))

    def test_missing_repo_and_outer_timeout_have_diagnostics(self):
        R = self.R
        req = R.ReportRequest(session_id="missing", department="Fire", report_type="ILA", sub_type="Fire")
        keys = R._FIRE_ILA_NARRATIVE_KEYS
        with patch("backend.rag.doc_repo.load_repo", return_value=None):
            result = R._gen_report_narrative(req, {}, keys, "ila")
        self.assertEqual(set(result["failed"]), set(keys))
        self.assertEqual(set(result["failure_reasons"].values()), {"SOURCE_REPOSITORY_MISSING"})
        import httpx
        with patch("backend.rag.doc_repo.load_repo", side_effect=httpx.ReadTimeout("synthetic")):
            result = R._gen_report_narrative(req, {}, keys, "ila")
        self.assertTrue(all(r.startswith("TIMEOUT") for r in result["failure_reasons"].values()))

    def test_normal_ocr_saves_failed_page_as_incomplete(self):
        import fitz
        with tempfile.TemporaryDirectory() as folder:
            path = str(Path(folder, "scan.pdf"))
            doc = fitz.open()
            # This is an OCR-failure fixture, so both source pages must contain
            # marks. Truly blank originals now correctly bypass OCR entirely.
            doc.new_page().draw_line((20, 20), (40, 40))
            doc.new_page().draw_line((20, 20), (40, 40))
            doc.save(path)
            doc.close()
            with patch.dict("os.environ", {"LLM_MODE": "local"}), \
                    patch("backend.ocr.sarvam_doc_ai.selected", return_value=False), \
                    patch.object(self.E, "_load_cache", return_value=None), \
                    patch.object(self.E, "_save_cache") as save, patch.object(self.E, "_save_partial"), \
                    patch.object(self.E, "PDF2IMAGE_OK", False), \
                    patch("backend.ocr.page_workers.run_pages", return_value=iter([(0, "", "timeout"), (1, "read page", "synthetic")])):
                result = self.E.extract_pdf_text(path)
            self.assertTrue(result["partial"])
            self.assertEqual(result["status"], "incomplete")
            self.assertEqual(result["page_failures"][0]["code"], "OCR_TIMEOUT")
            self.assertEqual(save.call_args.args[1]["status"], "incomplete")

    def test_partial_success_not_marked_complete_and_manual_edit_preserved(self):
        R = self.R
        keys = R._FIRE_ILA_NARRATIVE_KEYS
        req = R.ReportRequest(session_id="partial", department="Fire", report_type="ILA", sub_type="Fire")
        fields = {"source_revision": "evidence1", "fire_circumstances": "Surveryor's own description."}
        prov = {"fire_circumstances": {"source": "manual"}}
        made = {"fire_circumstances": "New model text.", "fire_nature_extent": "The books were recorded as wet.",
                "fire_observations": "The inspection recorded wet stock.", "fire_semantic": "{}"}
        with patch.object(R, "narrative_state", return_value=(None, None, {})), patch.object(R, "_saved_narrative", return_value={}), \
                patch.object(R, "_gen_report_narrative", return_value={"fields": made, "failed": ["fire_pp_cause"],
                    "failure_reasons": {"fire_pp_cause": "TRUNCATED_RESPONSE_AFTER_CONTROLLED_RETRY"}}):
            failed = R._resolve_narrative_locked(req, fields, prov, {}, "ILA", False, keys, False)
        self.assertEqual(failed, ["fire_pp_cause"])
        self.assertEqual(fields["fire_circumstances"], "Surveryor's own description.")
        self.assertIn("wet", fields["fire_nature_extent"])
        self.assertFalse(fields.get(R.NARRATIVE_ASSET_KEY))
        saved = json.loads(Path(R._narrative_asset_path("partial", "ILA")).read_text())
        self.assertIn("fire_nature_extent", saved["_partial_narrative"]["fields"])
        status = json.loads(fields["_narrative_status"])
        self.assertEqual(status["fire_pp_cause"]["state"], "TRUNCATED_RESPONSE")
        partial = R._read_partial_narrative("partial", "ILA", {"source_revision": "evidence1"}, {}, keys)
        self.assertIn("fire_nature_extent", partial)
        self.assertEqual(R._read_partial_narrative("partial", "ILA", {"source_revision": "changed"}, {}, keys), {})
        one = {R.NARRATIVE_ASSET_KEY: R.narrative_marker("ILA", "Fire"), "fire_circumstances": "Some text."}
        self.assertFalse(R._finished(one, keys))
        self.assertTrue(R._finished(dict(one, fire_nature_extent="Recorded damage.", fire_observations="Recorded observations.", fire_pp_cause="Cause unconfirmed.", fire_semantic="{}"), keys))
        # A retry requests failed/missing work, and the manual section survives.
        with patch.object(R, "narrative_state", return_value=(None, None, {})), patch.object(R, "_saved_narrative", return_value={}), \
                patch.object(R, "_gen_report_narrative", return_value={"fields": {"fire_pp_cause": "The mechanism remains subject to confirmation.", "fire_semantic": "{}"}, "failed": []}) as generate:
            self.assertIsNone(R._resolve_narrative_locked(req, fields, prov, {}, "ILA", False, keys, False))
        self.assertNotIn("fire_nature_extent", generate.call_args.args[2])
        self.assertTrue(fields[R.NARRATIVE_ASSET_KEY])
        self.assertEqual(fields["fire_circumstances"], "Surveryor's own description.")
        completed = json.loads(Path(R._narrative_asset_path("partial", "ILA")).read_text())
        self.assertNotIn(R.GENERATION_FAILED_KEY, completed)
        self.assertNotIn("_partial_narrative", completed)

    def test_failure_states_are_distinct(self):
        from backend.rag.narrative_status import failure_state
        states = [failure_state(r) for r in ["MISSING_SOURCE_EVIDENCE", "OCR_EMPTY_RESPONSE", "TIMEOUT", "NETWORK",
                    "TRUNCATED_RESPONSE_AFTER_CONTROLLED_RETRY", "EMPTY_AFTER_POSTPROCESSING", "UNUSABLE_AFTER_VALIDATION"]]
        self.assertEqual(len(set(states)), len(states))

    def test_exception_diagnostics_work_without_unstaged_router_helpers(self):
        from backend.rag.narrative_status import exception_kind
        from backend.llm import router
        import httpx
        with patch.object(router, "failure_kind", None, create=True):
            self.assertEqual(exception_kind(httpx.ReadTimeout("synthetic")), "TIMEOUT")
            self.assertEqual(exception_kind(httpx.ConnectError("synthetic")), "NETWORK")
            self.assertEqual(exception_kind(ValueError("synthetic")), "MALFORMED_RESPONSE")

    def test_population_count_requires_accepted_jir_source(self):
        rows, fields = self.fixture()
        repo = {"documents": {"survey.txt": {"doc_type": "JIR"}},
                "_cache_bundle": "===== DOCUMENT: survey.txt (TYPE: JIR) =====\n[p9]\nThe insured presented 1,099 damaged books.",
                "_page_kinds": {"survey.txt": {"9": "ocr"}}}
        self.assertEqual(self.FC.verified_book_count(repo), {})
        original = repo["_cache_bundle"]
        repo["_page_kinds"]["survey.txt"]["9"] = "digital"
        for sentence in ("No 1,099 damaged books were presented.", "About 1,099 damaged books were reported.", "The insured presented 1,,099 damaged books."):
            repo["_cache_bundle"] = original.split("[p9]")[0] + "[p9]\n" + sentence
            self.assertEqual(self.FC.verified_book_count(repo), {})
        repo["_cache_bundle"] = original
        repo["_page_kinds"]["survey.txt"]["9"] = "digital"
        count = self.FC.verified_book_count(repo)
        self.assertEqual(count["count"], 1099)
        fields["_fire_book_count"] = json.dumps(count)
        shown = self.AI.consolidate_book_rows(self.AI.rows_from_source(rows), fields)
        self.assertEqual(shown[0]["quantity"], "1,099 books (JIR record)")
        self.assertEqual(len(shown[0]["source_rows"]), 39)
        total = self.AI.rows_from_source([dict(rows[0], item="Total damaged books", quantity="1099", source_document="survey.txt")])
        shown_with_total = self.AI.consolidate_book_rows(self.AI.rows_from_source(rows) + total, fields)
        self.assertEqual(sum("1099" in r["quantity"] or "1,099" in r["quantity"] for r in shown_with_total), 1)
        repo["_cache_bundle"] += "\n[p10]\nThe insured presented 1,098 damaged books."
        repo["_page_kinds"]["survey.txt"]["10"] = "digital"
        self.assertEqual(self.FC.verified_book_count(repo), {})

    def test_composer_consolidates_without_false_dropped_row_findings(self):
        rows, fields = self.fixture()
        extra = [dict(item="Printer", quantity="1", unit="no.", condition="Reported damage", source_document="survey.txt"),
                 dict(item="Keyboard", quantity="1", unit="no.", condition="Reported damage", source_document="survey.txt"),
                 dict(item="Ceiling paint", condition="Water staining", source_document="survey.txt")]
        fields["fire_item_rows_source"] = json.dumps(rows + extra)
        fields["fire_semantic"] = json.dumps({"property_match": {"insured_category": "Stock", "damaged_items": "Book stock, printer, keyboard and ceiling paint", "comes_under_definition": "yes"}})
        original = fields["fire_item_rows_source"]
        model = self.R.compose_fire_ila({"raw_fields": fields, "field_provenance": {}})
        table = json.loads(model["values"]["affected_items_rows"])
        self.assertEqual(len(table), 4)
        self.assertEqual(fields["fire_item_rows_source"], original)
        prop = model["values"]["fire_pp_property"]
        self.assertEqual(prop.count("potentially relevant scheduled cover is Stock in trade"), 1)
        findings = json.loads(model["values"].get("_narrative_consistency") or "[]")
        self.assertFalse(any(r.get("code") == "AFFECTED_ROW_DROPPED" for r in findings))

    def test_injected_timeout_truncation_and_malformed_semantic(self):
        from backend.rag import repo_narrative as RN
        from backend.llm import router as RT
        import httpx
        repo = {"documents": {"survey.txt": {"doc_type": "JIR", "fields": {}}},
                "_cache_bundle": "===== DOCUMENT: survey.txt (TYPE: JIR) =====\n[p1]\nThe survey recorded wet books.", "_department": "Fire"}
        class Router:
            calls = 0
            def cached_complete(self, *args, **kwargs):
                self.calls += 1
                RT._set_truncated(True)
                return "The books were wet and"
        router = Router()
        result = RN.generate_narrative(repo, {}, router, keys={"fire_nature_extent"}, only_missing=False)
        self.assertEqual(router.calls, 2)
        self.assertIn("TRUNCATED", result["failure_reasons"]["fire_nature_extent"])
        class Timeout:
            def cached_complete(self, *args, **kwargs):
                raise httpx.ReadTimeout("synthetic timeout")
        result = RN.generate_narrative(repo, {}, Timeout(), keys={"fire_nature_extent"}, only_missing=False)
        self.assertIn("ReadTimeout", result["failure_reasons"]["fire_nature_extent"])
        class Malformed:
            def cached_complete(self, *args, **kwargs):
                return "not JSON"
        result = RN.generate_narrative(repo, {}, Malformed(), keys={"fire_semantic"}, only_missing=False)
        self.assertIn("fire_semantic", result["failed"])

    def test_health_names_actual_configured_ocr_provider_without_secrets(self):
        from backend.api.health import health_ocr
        with patch.dict("os.environ", {"LLM_MODE": "cloud", "OCR_CLOUD_PROVIDER": "sarvam", "SARVAM_API_KEY": "synthetic-secret"}):
            result = health_ocr()
        self.assertEqual(result["provider"], "sarvam")
        self.assertNotIn("google_vision", result)
        self.assertNotIn("synthetic-secret", json.dumps(result))

    def test_page_specific_ocr_diagnostic_reaches_report_input(self):
        from backend.rag import report_prefetch as PF
        import fitz
        with tempfile.TemporaryDirectory() as folder:
            doc = fitz.open()
            doc.new_page()
            doc.new_page()
            doc.save(str(Path(folder, "survey.pdf")))
            doc.close()
            result = {"page_count": 2, "pages": [{"page": 1, "text": "A readable survey page.", "method": "native_pdf"},
                       {"page": 2, "text": "", "method": "sarvam_empty"}]}
            with patch("backend.rag.ingestion.session_upload_dir", return_value=folder), \
                    patch("backend.rag.ingestion.inactive_documents", return_value=[]), \
                    patch.object(self.E, "extract_pdf_text", return_value=result) as extract, \
                    patch.object(self.E, "_scanned_page_set", return_value={1}):
                pages = PF._get_all_pages("synthetic_ocr_failure")
                warnings = list(PF._COVERAGE_NOTES["synthetic_ocr_failure"])
                # Unchanged PDF bytes must not freeze a failed page in the
                # process memo after the underlying OCR service recovers.
                recovered = copy.deepcopy(result)
                recovered["pages"][1].update(text="Recovered page", method="cloud_sarvam")
                extract.return_value = recovered
                again = PF._get_all_pages("synthetic_ocr_failure")
                self.assertEqual(extract.call_count, 2)
                self.assertEqual(len(again), 2)
            self.assertEqual(len(pages), 1)
            self.assertTrue(any("OCR_EMPTY_RESPONSE" in s and "page 2" in s for s in warnings))
            self.assertFalse(any("OCR_EMPTY_RESPONSE" in s for s in PF._COVERAGE_NOTES["synthetic_ocr_failure"]))


class PageDeadline(unittest.TestCase):
    @unittest.skipUnless(sys.platform == "win32", "Windows process tree cleanup")
    def test_windows_worker_cleanup_terminates_native_children(self):
        from backend.ocr.page_workers import run_pages
        from tools._ocr_worker_fixture import worker_with_child
        import ctypes
        from ctypes import wintypes
        result = list(run_pages([(0, ())], 1, 20, target=worker_with_child))
        self.assertEqual(result[0][2], "child_created")
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.GetExitCodeProcess.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
        kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
        handle = kernel.OpenProcess(0x1000, False, int(result[0][1]))
        if handle:
            code = wintypes.DWORD()
            try:
                self.assertTrue(kernel.GetExitCodeProcess(handle, ctypes.byref(code)))
                self.assertNotEqual(code.value, 259, "Native child remained active")
            finally:
                kernel.CloseHandle(handle)

    def test_early_consumer_close_reaps_remaining_children(self):
        from backend.ocr.page_workers import run_pages
        from tools._ocr_worker_fixture import worker
        before = {p.pid for p in multiprocessing.active_children()}
        pages = run_pages([(0, (0, 0, False)), (1, (1, 30, False))], 2, 20, target=worker)
        self.assertEqual(next(pages)[2], "synthetic")
        pages.close()
        self.assertEqual({p.pid for p in multiprocessing.active_children()}, before)

    def test_stop_closes_reaped_windows_process_handle(self):
        from backend.ocr.page_workers import _stop
        from unittest.mock import Mock
        process = Mock()
        process.is_alive.return_value = False
        _stop(process)
        process.join.assert_called_once_with(timeout=.2)
        process.close.assert_called_once()
        process.terminate.assert_not_called()

    def test_real_native_page_worker_needs_no_provider(self):
        from backend.ocr.page_workers import run_pages
        import fitz
        with tempfile.TemporaryDirectory() as folder:
            path = str(Path(folder, "native.pdf"))
            doc = fitz.open()
            page = doc.new_page()
            page.insert_textbox(fitz.Rect(40, 40, 550, 750),
                "The survey records the condition of the insured property and the inspection of the stock. " * 6)
            doc.save(path)
            doc.close()
            result = list(run_pages([(0, (path, 0, None, 1, "synthetic"))], 1, 60))
            self.assertEqual(result[0][2], "native_pdf")
            self.assertIn("survey records", result[0][1])

    def test_spawn_deadline_kills_worker(self):
        from backend.ocr.page_workers import run_pages
        from tools._ocr_worker_fixture import worker
        before = {p.pid for p in multiprocessing.active_children()}
        started = time.monotonic()
        result = list(run_pages([(0, (0, 30, False))], 1, .3, target=worker))
        self.assertEqual(result, [(0, "", "timeout")])
        self.assertLess(time.monotonic() - started, 3)
        self.assertEqual({p.pid for p in multiprocessing.active_children()}, before)

    def test_success_and_crashed_worker_accounted(self):
        from backend.ocr.page_workers import run_pages
        from tools._ocr_worker_fixture import worker
        results = sorted(run_pages([(0, (0, 0, False)), (1, (1, 0, True))], 2, 20, target=worker))
        self.assertEqual(results, [(0, "synthetic page", "synthetic"), (1, "", "failed")])


if __name__ == "__main__":
    unittest.main(verbosity=2)
