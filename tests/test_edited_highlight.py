"""Regression cases for reading a saved edit over unchanged PDF and OCR boxes."""
import re
import unittest
from unittest.mock import Mock

from narrator_highlight import HighlightTracker, PdfWords

PRINT = """Making speeches to large groups of people.
Drinking buttermilk.
Remembering people's names.
Mowing the lawn.
Eating a horsemeat steak.
People with different colored skins.
The Catholic Church.
Money.
People who smoke.
People who do not smoke.
Policemen."""
INSERT = "s s s s ds ds ds sd asdadaf"


def tracker_for(text, source=PRINT, scan=False, physical=None):
    ocr = Mock()
    ocr.is_page_edited.return_value = True
    ocr._raw_text.return_value = source
    ocr.page_text.return_value = text
    words = PdfWords(None, "", ocr)
    rows = [(t, (i / 100, .1, (i + 1) / 100, .12), ("tesseract" if scan else "pdf", i))
            for i, t in enumerate((physical or source).split())]
    words._native = Mock(return_value=[] if scan else rows)
    words._saved_line_boxes = Mock(return_value=[])
    words._scan = Mock(return_value=rows if scan else [])
    return HighlightTracker(words)


def orders(tracker, number, text):
    marks = [[i * 100, i * 100 + 80, *m.span()] for i, m in enumerate(re.finditer(r"\S+", text))]
    sheet = tracker.timed_layout(number, [], marks)
    return [[order for _, order in row] for row in sheet["sources"]]


class EditedHighlightTests(unittest.TestCase):
    def test_insert_after_money_does_not_match_tail_of_of_people(self):
        for scan in (False, True):
            with self.subTest(scan=scan):
                text = PRINT.replace("Money.", "Money. " + INSERT)
                tracker = tracker_for(text, scan=scan)
                tracker.add(0, text, 0)
                expected = [[i] for i in range(len(PRINT.split()))]
                expected[28:28] = [[] for _ in INSERT.split()]
                self.assertEqual(orders(tracker, 0, text), expected)
                # Seek to the last People first, back to the first, then to the one after the edit.
                for phrase, order in (("People who do", 31), ("people.", 6), ("People who smoke", 28)):
                    at = text.index(phrase)
                    self.assertEqual(tracker.locate(0, at, at + 6)["rects"][0][0], order / 100)
                self.assertEqual(tracker.words._scan.call_count, int(scan))

    def test_insertion_can_contain_an_existing_phrase_and_span_batches(self):
        before, after = PRINT.split("Money.")
        pieces = [before + "Money.", "People who wonder.", after.strip()]
        tracker = tracker_for(" ".join(pieces))
        for i, part in enumerate(pieces):
            tracker.add(i, part, 0)
        self.assertEqual(orders(tracker, 2, pieces[2]), [[i] for i in range(28, 37)])
        self.assertEqual(orders(tracker, 1, pieces[1]), [[], [], []])
        sheet = tracker.timed_layout(1, [], [[0, 100, 0, 6]])
        self.assertFalse(sheet["unavailable"])
        self.assertEqual(orders(tracker, 0, pieces[0]), [[i] for i in range(28)])

    def test_quotation_does_not_take_the_following_sentence(self):
        text = PRINT.replace("Money.", "Money. People who smoke and")
        tracker = tracker_for(text)
        tracker.add(0, text, 0)
        self.assertEqual(orders(tracker, 0, text)[28:35], [[], [], [], [], [28], [29], [30]])

    def test_single_corrections_at_page_edges(self):
        text = PRINT.replace("Making", "Giving").replace("Policemen.", "Officers.")
        tracker = tracker_for(text)
        tracker.add(0, text, 0)
        self.assertEqual(orders(tracker, 0, text), [[i] for i in range(37)])

    def test_deleting_either_sentence_preserves_the_other_as_a_unit(self):
        for removed, missing in (("People who smoke.", range(28, 31)),
                                 ("People who do not smoke.", range(31, 36))):
            for scan in (False, True):
                with self.subTest(removed=removed, scan=scan):
                    text = PRINT.replace(removed, "")
                    tracker = tracker_for(text, scan=scan)
                    tracker.add(0, text, 0)
                    self.assertEqual(orders(tracker, 0, text), [[i] for i in range(37) if i not in missing])

    def test_corrected_word_between_anchors_keeps_its_position(self):
        tracker = tracker_for(PRINT, PRINT.replace("People who smoke", "Peop1e who smoke"), scan=True)
        tracker.add(0, PRINT, 0)
        self.assertEqual(orders(tracker, 0, PRINT), [[i] for i in range(37)])

    def test_edited_reference_keeps_reading_order_of_reversed_columns(self):
        left, right = "People like music.", "People love stories."
        text = left + " New words. " + right
        tracker = tracker_for(text, left + " " + right, physical=right + " " + left)
        tracker.add(0, text, 0)
        self.assertEqual(orders(tracker, 0, text), [[3], [4], [5], [], [], [0], [1], [2]])

    def test_pending_scan_retries_and_preserves_a_split_word(self):
        text = "The new product works."
        tracker = tracker_for(text, "The product works.", scan=True, physical="The prod- uct works.")
        tracker.words._scan.side_effect = [None, tracker.words._scan.return_value]
        tracker.add(0, text, 0)
        self.assertIsNone(tracker.timed_layout(0, [], [[0, 80, 0, 3]]))
        self.assertEqual(orders(tracker, 0, text), [[0], [], [1, 2], [3]])

    def test_inserted_carry_cannot_reuse_words_from_the_preceding_page(self):
        class Pages:
            kind = "pdf"

            def edit_sources(self, page):
                return ("People sing.", "People sing. People") if page == 0 else None

            def __call__(self, page):
                return [(w, (0, .1, .2, .2)) for w in (["People", "sing."] if page == 0 else ["listen."])]

        tracker = HighlightTracker(Pages())
        tracker.add(0, "People sing.", 0)
        tracker.add(1, "People listen.", 1, first_page=0, carry="People")
        self.assertEqual(orders(tracker, 1, "People listen."), [[], [0]])
        self.assertEqual(orders(tracker, 0, "People sing."), [[0], [1]])
