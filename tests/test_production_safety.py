"""Offline regressions for the narrow production-safety hardening pass."""
from __future__ import annotations

import os
import socket
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


class OfflineOnly(unittest.TestCase):
    """Every regression is explicitly offline; any accidental socket is a failure."""

    def setUp(self):
        self._socket = socket.socket
        socket.socket = self._blocked_socket
        self.td = tempfile.TemporaryDirectory()
        self.addCleanup(self.td.cleanup)
        self.addCleanup(setattr, socket, "socket", self._socket)

    @staticmethod
    def _blocked_socket(*args, **kwargs):
        raise AssertionError("network access is forbidden in production-safety tests")

    def _pdf(self, name="three_pages.pdf"):
        import fitz
        path = Path(self.td.name) / name
        doc = fitz.open()
        for text in ("PAGE ONE TEXT", "", "PAGE THREE KNOWN TEXT"):
            page = doc.new_page()
            if text:
                page.insert_text((72, 72), text)
        doc.save(path)
        doc.close()
        return path

    def test_blank_pdf_page_preserves_ingestion_provenance(self):
        from backend.rag.ingestion import _extract_pdf_documents
        # Short/blank pages require OCR; fake its exact page transcription.
        with patch('backend.ocr.engine.extract_pdf_text', return_value={'pages': [
                {'page': 1, 'text': 'PAGE ONE TEXT', 'method': 'fake_ocr'},
                {'page': 2, 'text': '', 'method': 'fake_ocr'},
                {'page': 3, 'text': 'PAGE THREE KNOWN TEXT', 'method': 'fake_ocr'}]}):
            docs = _extract_pdf_documents(str(self._pdf()), "three_pages.pdf")
        pages = {d.metadata["page"]: d.text for d in docs}
        self.assertEqual(set(pages), {1, 3})
        self.assertIn("[Page 3 of three_pages.pdf]", pages[3])
        self.assertIn("PAGE THREE KNOWN TEXT", pages[3])

    def test_prefetches_are_isolated_by_department_and_storage_is_temporary(self):
        from backend.rag.ingestion import IngestionPipeline
        with patch.dict(os.environ, {"UPLOAD_DIR": self.td.name}, clear=False):
            pipe = IngestionPipeline("case/42")
            pipe.set_report_prefetch({"status": "ready", "department": "Engineering",
                                      "fields": {"marker": "engineering"}}, "Engineering")
            pipe.set_report_prefetch({"status": "ready", "department": "Fire",
                                      "fields": {"marker": "fire"}}, "Fire")
            self.assertEqual(pipe.get_report_prefetch("Engineering")["fields"]["marker"], "engineering")
            self.assertEqual(pipe.get_report_prefetch("Fire")["fields"]["marker"], "fire")
            self.assertTrue(str(pipe.meta_path).startswith(self.td.name))

    def test_override_prefetch_profile_is_department_aware(self):
        from backend.api.overrides import _extracted_fields
        from backend.rag.ingestion import IngestionPipeline
        with patch.dict(os.environ, {"UPLOAD_DIR": self.td.name}, clear=False):
            pipe = IngestionPipeline("override-case")
            pipe.set_report_prefetch({"status": "ready", "department": "Engineering",
                                      "fields": {"source": "engineering"}}, "Engineering")
            pipe.set_report_prefetch({"status": "ready", "department": "Fire",
                                      "fields": {"source": "fire"}}, "Fire")
            self.assertEqual(_extracted_fields("override-case", "Fire")["source"], "fire")
            self.assertEqual(_extracted_fields("override-case", "Engineering")["source"], "engineering")
            self.assertEqual(_extracted_fields("override-case")["source"], "fire")

    def test_empty_ocr_page_is_cached_and_not_retried(self):
        from backend.ocr import engine
        pdf = self._pdf("ocr_empty.pdf")
        calls = []

        def empty_provider(*args, **kwargs):
            calls.append(args[1])
            return args[1], "", "stub_empty"

        with patch.dict(os.environ, {"OCR_CACHE_DIR": self.td.name, "LLM_MODE": "local"}, clear=False), \
             patch.object(engine, "_process_page", side_effect=empty_provider), \
             patch.object(engine, "_scanned_page_set", return_value={0, 1, 2}):
            first = engine.extract_pdf_text(str(pdf), force_ocr=True)
            second = engine.extract_pdf_text(str(pdf))
        self.assertEqual(calls, [0, 1, 2])
        self.assertTrue(second["cached"])
        self.assertTrue(all(p["method"] == "stub_empty" and not p["text"]
                            for p in first["pages"]))

    def test_empty_sarvam_prepass_is_not_sent_to_paid_page_ocr_again(self):
        from backend.ocr import engine
        pdf = self._pdf("sarvam_empty.pdf")
        with patch.dict(os.environ, {"OCR_CACHE_DIR": self.td.name, "LLM_MODE": "cloud",
                                     "OCR_CLOUD_PROVIDER": "sarvam"}, clear=False), \
             patch("backend.ocr.sarvam_ocr.sarvam_prepass",
                   return_value={0: "", 1: "", 2: ""}) as prepass, \
             patch.object(engine, "_process_page", side_effect=AssertionError("duplicate OCR")):
            result = engine.extract_pdf_text(str(pdf), force_ocr=True)
        prepass.assert_called_once_with(str(pdf), include_empty=True, unaligned=set())
        self.assertEqual([p["method"] for p in result["pages"]],
                         ["sarvam_empty", "sarvam_empty", "sarvam_empty"])

    def test_business_lookup_is_off_unless_explicitly_enabled(self):
        from backend.rag import business_lookup
        business_lookup.lookup_insured_business.cache_clear()
        with patch.dict(os.environ, {"INSURED_BUSINESS_WEB_LOOKUP": "false"}, clear=False), \
             patch.object(business_lookup, "_web_lookup", side_effect=AssertionError("must not call web")):
            self.assertEqual(business_lookup.lookup_insured_business("Acme Industries Pvt Ltd"), "")
