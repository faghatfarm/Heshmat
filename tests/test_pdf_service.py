import base64
import tempfile
import unittest
from pathlib import Path

import fitz

from pdf_service import PdfDocumentService


class PdfDocumentServiceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.pdf_path = self.root / "sample.pdf"
        doc = fitz.open()
        page = doc.new_page(width=420, height=595)
        page.insert_text((48, 72), "PDF service test page one")
        doc.new_page(width=420, height=595).insert_text((48, 72), "PDF service test page two")
        doc.save(self.pdf_path)
        doc.close()
        self.service = PdfDocumentService()

    def tearDown(self):
        self.service.close()
        self.temp.cleanup()

    def test_open_reports_page_count_and_path(self):
        self.assertEqual(self.service.open(self.pdf_path), 2)
        self.assertTrue(self.service.is_open)
        self.assertEqual(self.service.page_count, 2)
        self.assertEqual(self.service.path, self.pdf_path)

    def test_render_returns_image_native_text_and_page_metadata(self):
        self.service.open(self.pdf_path)
        result = self.service.render_page(0)
        self.assertTrue(result["ok"])
        self.assertEqual(result["page"], 0)
        self.assertEqual(result["page_count"], 2)
        self.assertIn("PDF service test page one", result["text"])
        self.assertEqual(result["source"], "Native")
        self.assertTrue(base64.b64decode(result["image"]).startswith(b"\x89PNG"))

    def test_render_clamps_page_number(self):
        self.service.open(self.pdf_path)
        self.assertEqual(self.service.render_page(99)["page"], 1)
        self.assertEqual(self.service.render_page(-10)["page"], 0)

    def test_failed_replacement_keeps_current_document_open(self):
        self.service.open(self.pdf_path)
        with self.assertRaises(FileNotFoundError):
            self.service.open(self.root / "missing.pdf")
        self.assertTrue(self.service.is_open)
        self.assertEqual(self.service.page_count, 2)
        self.assertIn("PDF service test page one", self.service.render_page(0)["text"])

    def test_close_clears_document_state(self):
        self.service.open(self.pdf_path)
        self.service.close()
        self.assertFalse(self.service.is_open)
        self.assertEqual(self.service.page_count, 0)
        self.assertIsNone(self.service.path)
        self.assertFalse(self.service.render_page(0)["ok"])


if __name__ == "__main__":
    unittest.main()
