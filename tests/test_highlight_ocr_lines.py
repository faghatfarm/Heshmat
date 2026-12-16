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

class SavedEditRecoveryTests(unittest.TestCase):
    def heading(self, saved, tag="paddle|eng|ocr-v1", original="Your First 100 Million"):
        ocr = Mock()
        ocr.is_page_edited.return_value = True
        ocr.page_tag.return_value = "native-manual|edited"
        ocr._stored_tag.return_value = tag
        ocr._raw_text.return_value = original + "\nhs Irish charm"
        ocr.page_text.return_value = saved
        words = PdfWords(None, "", ocr)
        records = []
        for line, text in enumerate(["Your First 100 Mill'OIl", "his Irish charm"]):
            for i, t in enumerate(text.split()):
                records.append((t, (.1*i, .1*line, .1*i+.09, .1*line+.04), ("pdf", line, 0)))
        words._keep(0, records)
        tracker = HighlightTracker(words)
        for i, text in enumerate(saved.splitlines()):
            tracker.add(i, text, 0)
        tracker.locate(1, 0, 2)
        return tracker

    def test_edit_elsewhere_preserves_original_box_after_seek(self):
        for engine in ("paddle", "tesseract"):
            with self.subTest(engine=engine):
                tracker = self.heading("Your First 100 Million\nhs Irish charm plus notes", engine+"|eng|ocr-v1")
                sheet = tracker.timed_layout(0, [], [[125, 390, 15, 22]])
                self.assertEqual(sheet["sources"], [[(0, 3)]])
                self.assertEqual(sheet["cues"][0][:2], [125, 390])
                self.assertAlmostEqual(tracker.locate(0, 15, 22)["rects"][0][0], .3)

    def test_inserted_occurrence_does_not_inherit_the_printed_box(self):
        tracker = self.heading("Your First 100 Million\nhs Irish charm\nMillion is repeated.")
        self.assertTrue(tracker.locate(0, 15, 22)["rects"])
        self.assertFalse(tracker.locate(2, 0, 7)["rects"])

    def test_modified_line_duplicate_line_and_missing_provenance_are_excluded(self):
        for heading, tail, tag in [
                ("Your First 100 Millions", "", "paddle|eng|ocr-v1"),
                ("Your First 100 Million", "\nYour First 100 Million", "paddle|eng|ocr-v1"),
                ("Your First 100 Million", "", "native-manual")]:
            with self.subTest(heading=heading, tail=tail, tag=tag):
                tracker = self.heading(heading + "\nhs Irish charm" + tail, tag)
                self.assertFalse(tracker.locate(0, 15, len(heading))["rects"])
