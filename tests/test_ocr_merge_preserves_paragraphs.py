"""Regression tests for the OCR merge patch embedded in the local installer."""
import re
import runpy
import unicodedata
import unittest
from pathlib import Path


PATCH = runpy.run_path(str(Path(__file__).resolve().parents[1] / "apply_smart_pause_fix.py"))
_NAMESPACE = {"re": re, "unicodedata": unicodedata}
exec(compile(PATCH["NEW_MERGE_FUNCTION"], "ocr_logic.merge_distinct_ocr_lines", "exec"), _NAMESPACE)
merge_distinct_ocr_lines = _NAMESPACE["merge_distinct_ocr_lines"]


class OcrParagraphMergeTests(unittest.TestCase):
    def test_primary_ocr_blank_lines_are_preserved(self):
        primary = "First paragraph line one.\nFirst paragraph line two.\n\nSecond paragraph."
        result = merge_distinct_ocr_lines(primary, "First paragraph line one.\nSecond paragraph.")
        self.assertEqual(result, primary)

    def test_unique_fallback_text_is_added_as_separate_block(self):
        primary = "First OCR paragraph.\n\nSecond OCR paragraph."
        result = merge_distinct_ocr_lines(primary, "Second OCR paragraph.\nUnique fallback line.")
        self.assertEqual(result, primary + "\n\nUnique fallback line.")

    def test_empty_primary_returns_fallback_without_flattening(self):
        fallback = "Heading\n\nFirst paragraph\ncontinued.\n\nSecond paragraph."
        self.assertEqual(merge_distinct_ocr_lines("", fallback), fallback)


if __name__ == "__main__":
    unittest.main(verbosity=2)
