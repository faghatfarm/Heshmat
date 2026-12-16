"""When OCR and hidden text disagree, keep the exact boxes already assigned."""
import unittest
from unittest.mock import Mock

from narrator_highlight import HighlightTracker, PdfWords


class OCRLineTests(unittest.TestCase):
    def layout(self, title="Your First 100 Million", next_line="hs Irish charm",
               hidden="Your First 100 Mill'OIl", tag="tesseract|eng|ocr-v1",
               edited=False, repeat=False, split=False):
        text = title + "\n" + next_line
        ocr = Mock()
        ocr.page_text.return_value = text + ("\n" + title if repeat else "")
        ocr.page_tag.return_value = tag
        ocr.is_page_edited.return_value = edited
        ocr._raw_text.return_value = hidden + "\nhis Irish charm"
        words = PdfWords(None, "", ocr)
        # Native geometry selected by page-wide coverage, before alignment.
        records = []
        for line, row in enumerate([hidden, "his Irish charm"]):
            for i, t in enumerate(row.split()):
                key = ("pdf", line, int(split and i >= 3))
                records.append((t, (.1*i, .1*line, .1*i+.09, .1*line+.04), key))
        words._keep(0, records)
        tracker = HighlightTracker(words)
        tracker.add(0, title, 0)
        tracker.add(1, next_line, 0)
        tracker.locate(1, 0, 2)  # Seek to the following paragraph first.
        marks = []
        offset = 0
        for i, word in enumerate(title.split()):
            marks.append([i*100, i*100+80, offset, offset+len(word)])
            offset += len(word) + 1
        return tracker.timed_layout(0, [], marks)

    def test_two_ocr_errors_across_lines_do_not_erase_title_end(self):
        for engine, line in [("paddle", "中 his Irish charm"), ("tesseract", "hs Irish charm")]:
            with self.subTest(engine=engine):
                data = self.layout(tag=engine+"|eng|ocr-v1", next_line=line)
                self.assertEqual(data["sources"], [[(0, 0)], [(0, 1)], [(0, 2)], [(0, 3)]])
                self.assertAlmostEqual(data["cues"][-1][-1][0][0], .3)

    def test_recovery_is_not_specific_to_one_book(self):
        data = self.layout(title="An Introduction to Geometry", hidden="An Introduction to Geornetry")
        self.assertEqual(data["sources"][-1], [(0, 3)])

    def test_ambiguous_or_unrelated_rows_stay_unmapped(self):
        for kwargs in (dict(repeat=True), dict(split=True), dict(tag=""),
                       dict(hidden="Your First 100 apples"), dict(edited=True),
                       dict(hidden="Your First 100"), dict(title="Your First 100 Million extra")):
            with self.subTest(kwargs=kwargs):
                data = self.layout(**kwargs)
                self.assertEqual(data["sources"][:3], [[(0, 0)], [(0, 1)], [(0, 2)]])
                self.assertEqual(data["sources"][3], [])
