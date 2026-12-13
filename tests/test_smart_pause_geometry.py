import sys
import types
import threading
import unittest
from unittest.mock import patch
from unittest.mock import patch
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from smart_pause_geometry import (add_geometry_paragraph_breaks, _as_paddle_layout, narration_page_text)


def line(index, text, y0, y1, x0=10, x1=190, paragraph_id=None):
    return {"id": index, "text": text, "tokens": text.split(),
            "box": [x0, y0, x1, y1], "paragraph_id": paragraph_id}


class GeometryParagraphTests(unittest.TestCase):
    def test_wrapped_lines_stay_inside_one_paragraph(self):
        text = "This is the first wrapped line\nand this is the second line."
        layout = {"page_w": 600, "page_h": 800, "lines": [
            line(0, "This is the first wrapped line", 20, 30),
            line(1, "and this is the second line.", 32, 42),
        ]}
        result = add_geometry_paragraph_breaks(text, layout)
        self.assertNotIn("\n\n", result)

    def test_real_vertical_gap_adds_one_paragraph_boundary(self):
        text = ("The first paragraph continues\nonto its next line.\n"
                "A separate paragraph begins\nand continues here.")
        layout = {"page_w": 600, "page_h": 800, "lines": [
            line(0, "The first paragraph continues", 20, 30),
            line(1, "onto its next line.", 32, 42),
            line(2, "A separate paragraph begins", 62, 72),
            line(3, "and continues here.", 74, 84),
        ]}
        result = add_geometry_paragraph_breaks(text, layout)
        self.assertEqual(result.count("\n\n"), 1)
        self.assertIn("onto its next line.\n\nA separate paragraph", result)

    def test_column_reset_is_separated_not_joined(self):
        text = "Left column ends here.\nRight column starts here."
        layout = {"page_w": 600, "page_h": 800, "lines": [
            line(0, "Left column ends here.", 700, 712, 40, 260),
            line(1, "Right column starts here.", 30, 42, 350, 570),
        ]}
        result = add_geometry_paragraph_breaks(text, layout)
        self.assertIn("Left column ends here.\n\nRight column starts here.", result)

    def test_title_lines_are_not_split_from_each_other(self):
        text = "A Large Display\nTitle Continues\nThe body paragraph begins here."
        layout = {"page_w": 600, "page_h": 800, "lines": [
            line(0, "A Large Display", 20, 42),
            line(1, "Title Continues", 48, 70),
            line(2, "The body paragraph begins here.", 105, 117),
        ], "title_groups": [[0, 1]]}
        result = add_geometry_paragraph_breaks(text, layout)
        self.assertNotIn("A Large Display\n\nTitle Continues", result)
        self.assertIn("Title Continues\n\nThe body paragraph", result)

    def test_tesseract_paragraph_id_is_a_secondary_signal(self):
        text = "First paragraph ends here.\nSecond paragraph starts here."
        layout = {"page_w": 600, "page_h": 800, "lines": [
            line(0, "First paragraph ends here.", 20, 30, paragraph_id=(1, 1)),
            line(1, "Second paragraph starts here.", 35, 45, paragraph_id=(1, 2)),
        ]}
        result = add_geometry_paragraph_breaks(text, layout)
        self.assertIn("First paragraph ends here.\n\nSecond paragraph", result)



    def test_mixed_native_kept_ocr_page_still_uses_ocr_geometry(self):
        text = "First paragraph ends here.\nSecond paragraph starts here."
        layout = {"page_w": 600, "page_h": 800, "lines": [
            line(0, "First paragraph ends here.", 20, 30),
            line(1, "Second paragraph starts here.", 60, 70),
        ]}
        book = types.SimpleNamespace(
            path="book.pdf", signature=["sig"], book_id="book",
            tags={"0": "tesseract|eng|ocr-v1|mixed|native-kept"},
        )
        ocr = types.SimpleNamespace(
            _lock=threading.RLock(), _book=book,
            page_text=lambda _page: text,
        )
        with patch("smart_pause_geometry._tesseract_layout", return_value=layout):
            result = narration_page_text(ocr, 0, focus_page=0)
        self.assertIn("First paragraph ends here.\n\nSecond paragraph", result)

    def test_native_kept_page_without_ocr_contribution_is_left_unchanged(self):
        text = "Native text keeps its original layout."
        book = types.SimpleNamespace(
            path="book.pdf", signature=["sig"], book_id="book",
            tags={"0": "tesseract|eng|ocr-v1|native-kept"},
        )
        ocr = types.SimpleNamespace(_lock=threading.RLock(), _book=book,
                                    page_text=lambda _page: text)
        with patch("smart_pause_geometry._tesseract_layout") as measure:
            self.assertEqual(narration_page_text(ocr, 0, focus_page=0), text)
            measure.assert_not_called()

    def test_paddle_multiline_title_groups_are_mapped_to_line_ids(self):
        raw = [
            [10, 10, 25, 20, "A", 0, 0, 0],
            [28, 10, 48, 20, "Large", 0, 0, 1],
            [10, 25, 40, 35, "Title", 1, 1, 0],
            [43, 25, 60, 35, "Here", 1, 1, 1],
            [10, 60, 30, 70, "Body", 2, 2, 0],
            [33, 60, 55, 70, "starts.", 2, 2, 1],
        ]
        fake_ocr_logic = types.SimpleNamespace(
            layout_title_groups=lambda _layout: [[ ["a", "large"], ["title", "here"] ]]
        )
        with patch.dict(sys.modules, {"ocr_logic": fake_ocr_logic}):
            result = _as_paddle_layout({"raw": raw, "page_w": 600, "page_h": 800})
        self.assertIsNotNone(result)
        self.assertEqual(result["title_groups"], [[0, 1]])

    def test_existing_blank_paragraphs_are_not_duplicated(self):
        text = "First paragraph.\n\nSecond paragraph."
        layout = {"page_w": 600, "page_h": 800, "lines": [
            line(0, "First paragraph.", 20, 30),
            line(1, "Second paragraph.", 60, 70),
        ]}
        result = add_geometry_paragraph_breaks(text, layout)
        self.assertEqual(result.count("\n\n"), 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
