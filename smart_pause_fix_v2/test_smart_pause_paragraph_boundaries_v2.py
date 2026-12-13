import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve()
PROJECT_ROOT = next((parent for parent in HERE.parents
                     if (parent / "narrator_service.py").is_file()), None)
if PROJECT_ROOT is None:
    raise RuntimeError("Run this test from the extracted patch folder inside the Heshmat project.")
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from smart_pause_geometry import add_geometry_paragraph_breaks


def _line(index, text, y0, y1, x0=40, x1=250, rtl=False):
    if rtl:
        text = text
    return {"id": index, "text": text, "tokens": text.split(),
            "box": [x0, y0, x1, y1], "paragraph_id": None}


class OcrIndentTests(unittest.TestCase):
    def test_book_first_line_indent_creates_paragraph_break(self):
        text = ("The opening paragraph ends with a complete thought. "
                "A second paragraph begins with an indent and wraps to another line.")
        layout = {"page_w": 600, "page_h": 800, "lines": [
            _line(0, "The opening paragraph ends with a complete thought.", 20, 30, 40, 260),
            _line(1, "A second paragraph begins with an indent", 32, 42, 52, 260),
            _line(2, "and wraps to another line.", 44, 54, 40, 260),
        ]}
        result = add_geometry_paragraph_breaks(text, layout)
        self.assertIn("thought.\n\nA second paragraph", result)

    def test_normal_wrapped_lines_do_not_get_split(self):
        text = "This is one paragraph whose lines wrap normally and continue below."
        layout = {"page_w": 600, "page_h": 800, "lines": [
            _line(0, "This is one paragraph whose lines", 20, 30, 40, 260),
            _line(1, "wrap normally and continue below.", 32, 42, 40, 260),
        ]}
        result = add_geometry_paragraph_breaks(text, layout)
        self.assertNotIn("\n\n", result)

    def test_persian_rtl_first_line_indent_is_detected(self):
        text = "این پاراگراف اول تمام می‌شود. پاراگراف دوم از اینجا شروع می‌شود و ادامه دارد."
        layout = {"page_w": 600, "page_h": 800, "lines": [
            _line(0, "این پاراگراف اول تمام می‌شود.", 20, 30, 330, 500),
            _line(1, "پاراگراف دوم از اینجا شروع می‌شود", 32, 42, 330, 488),
            _line(2, "و ادامه دارد.", 44, 54, 330, 500),
        ]}
        result = add_geometry_paragraph_breaks(text, layout)
        self.assertIn("می‌شود.\n\nپاراگراف دوم", result)

    def test_title_lines_marked_as_group_stay_together(self):
        text = "A Large Display Title Continues The body paragraph starts here."
        layout = {"page_w": 600, "page_h": 800, "lines": [
            _line(0, "A Large Display", 20, 34, 100, 250),
            _line(1, "Title Continues", 38, 52, 100, 250),
            _line(2, "The body paragraph starts here.", 82, 94, 40, 260),
        ], "title_groups": [[0, 1]]}
        result = add_geometry_paragraph_breaks(text, layout)
        self.assertNotIn("Display\n\nTitle", result)
        self.assertIn("Continues\n\nThe body", result)

    def test_big_vertical_gap_still_creates_a_boundary(self):
        text = "First paragraph ends here. Second paragraph begins here."
        layout = {"page_w": 600, "page_h": 800, "lines": [
            _line(0, "First paragraph ends here.", 20, 30),
            _line(1, "Second paragraph begins here.", 60, 70),
        ]}
        self.assertIn("here.\n\nSecond paragraph", add_geometry_paragraph_breaks(text, layout))

    def test_existing_blank_line_is_not_duplicated(self):
        text = "First paragraph ends here.\n\nSecond paragraph begins here."
        layout = {"page_w": 600, "page_h": 800, "lines": [
            _line(0, "First paragraph ends here.", 20, 30),
            _line(1, "Second paragraph begins here.", 60, 70),
        ]}
        self.assertEqual(add_geometry_paragraph_breaks(text, layout).count("\n\n"), 1)


class NativeIndentHelperTests(unittest.TestCase):
    def test_native_pdf_line_helper_detects_first_line_indent(self):
        from pdf_text import _sp_line_indent_boundary
        lines = [
            {"text": "The first paragraph ends.", "bbox": (40, 20, 260, 30)},
            {"text": "A new paragraph starts.", "bbox": (52, 32, 260, 42)},
            {"text": "It continues on this line.", "bbox": (40, 44, 260, 54)},
        ]
        self.assertTrue(_sp_line_indent_boundary(lines, 1, 10, 600, 800))


class NativeSpreadTests(unittest.TestCase):
    def test_spread_extraction_preserves_indented_paragraphs_and_two_page_order(self):
        from pdf_text import spread_page_text
        words = []
        def add_line(text, x, y):
            cursor = x
            for token in text.split():
                width = max(5, len(token) * 4)
                words.append((cursor, y, cursor + width, y + 10, token))
                cursor += width + 5
        add_line("First paragraph starts here.", 45, 20)
        add_line("It continues on the next line.", 30, 34)
        add_line("Second paragraph begins here.", 45, 48)
        add_line("It has another wrapped line.", 30, 62)
        add_line("Right page starts over here.", 350, 25)
        add_line("Its second line follows here.", 350, 39)
        result = spread_page_text(words, 600, 800)
        self.assertIn("line.\n\nSecond paragraph", result)
        self.assertLess(result.index("First paragraph"), result.index("Right page"))
        self.assertIn("\n\nRight page starts", result)


class SmartPauseCueIntegrationTests(unittest.TestCase):
    def test_detected_indent_produces_a_real_paragraph_pause_cue(self):
        from smart_pause import build_narration_segments
        text = ("The first paragraph contains a complete thought and ends here. "
                "A second paragraph begins with an indent and continues below.")
        layout = {"page_w": 600, "page_h": 800, "lines": [
            _line(0, "The first paragraph contains a complete thought and ends here.", 20, 30, 40, 260),
            _line(1, "A second paragraph begins with an indent", 32, 42, 52, 260),
            _line(2, "and continues below.", 44, 54, 40, 260),
        ]}
        enriched = add_geometry_paragraph_breaks(text, layout)
        chunks, _pages, cues = build_narration_segments(
            [(0, enriched)], book_title="",
            settings={"smart_pauses_enabled": True, "paragraph_pause_seconds": 0.8,
                      "heading_pause_seconds": 0.0, "unmarked_pause_seconds": 0.0,
                      "long_pause_seconds": 0.0, "long_paragraph_chars": 600},
        )
        self.assertGreaterEqual(len(chunks), 2)
        self.assertAlmostEqual(cues[1]["pause_before"], 0.8)

    def test_native_spread_paragraphs_also_create_pause_cues(self):
        from pdf_text import spread_page_text
        from smart_pause import build_narration_segments
        words = []
        def add_line(value, x, y):
            cursor = x
            for token in value.split():
                width = max(5, len(token) * 4)
                words.append((cursor, y, cursor + width, y + 10, token))
                cursor += width + 5
        add_line("The first native paragraph ends here.", 45, 20)
        add_line("It continues on this wrapped line.", 30, 34)
        add_line("A second native paragraph begins here.", 45, 48)
        add_line("It continues below as well.", 30, 62)
        page_text = spread_page_text(words, 600, 800)
        _chunks, _pages, cues = build_narration_segments(
            [(0, page_text)], book_title="",
            settings={"smart_pauses_enabled": True, "paragraph_pause_seconds": 0.8,
                      "heading_pause_seconds": 0.0, "unmarked_pause_seconds": 0.0,
                      "long_pause_seconds": 0.0, "long_paragraph_chars": 600},
        )
        self.assertGreaterEqual(len(cues), 2)
        self.assertAlmostEqual(cues[1]["pause_before"], 0.8)


if __name__ == "__main__":
    unittest.main(verbosity=2)
