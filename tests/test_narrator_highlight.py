import tempfile, time, unittest
from pathlib import Path

import numpy as np
import pymupdf as fitz

from backend import HeshmatBackend
from narrator import SAMPLE_RATE, Chunk, Narration, PCMQueue, word_marks
from narrator_highlight import HighlightTracker, WordStream, align, normalize_word, text_page_words
from narrator_service import NarratorService


class FakePlayer:
    def __init__(self, queue): self.queue = queue
    def start(self): pass
    def stop(self): pass


class Pages:
    kind = "pdf"

    def __init__(self, *pages):                    # each page: list of words, one box per word
        self.pages = [[(w, (i / 100, p / 10, (i + 1) / 100, p / 10 + .05)) for i, w in enumerate(words.split())]
                      for p, words in enumerate(pages)]

    def __call__(self, page): return self.pages[page]


def located(tracker, index, text, word):
    at = text.index(word)
    return tracker.locate(index, at, at + len(word))


class WordTimingTests(unittest.TestCase):
    def test_marks_follow_the_engine_times_after_trimming(self):
        marks = word_marks("Go, then go.", [(.2, .1, "Go"), (.4, .1, "then"), (.6, .1, "missing"), (.8, .1, "go")],
                           piece_start=10, trimmed_start=int(.1 * SAMPLE_RATE), length=SAMPLE_RATE)
        self.assertEqual([m[2:] for m in marks], [[10, 12], [14, 18], [19, 21]])
        self.assertEqual(marks[0][0], int(.1 * SAMPLE_RATE))

    def make_queue(self):
        queue = PCMQueue(start_seconds=0)
        chunk = Chunk(np.ones(48000, np.float32), 0)
        chunk.marks = [[2400, 4800, 0, 3], [24000, 26000, 4, 7]]
        chunk.base_marks = list(chunk.marks)
        queue.add(chunk)
        queue.mark_done()
        return queue, chunk

    def test_word_follows_the_samples_really_played(self):
        queue, _ = self.make_queue()
        narration = Narration.__new__(Narration)
        narration.queue = queue
        self.assertIsNone(narration.current_word())          # nothing has played
        queue.read(1000)
        self.assertIsNone(narration.current_word())          # before the first word
        queue.read(2000)
        self.assertEqual(narration.current_word(), (0, 0, 3))
        queue.read(22000)
        self.assertEqual(narration.current_word(), (0, 4, 7))

    def test_output_delay_keeps_the_highlight_from_running_ahead(self):
        queue, _ = self.make_queue()
        queue.output_delay = 0.5
        queue.read(25000)                                    # handed to the card, not yet heard
        _, position = queue.heard()
        self.assertLess(position, 24000)

    def test_speed_change_moves_the_words_with_the_audio(self):
        queue, chunk = self.make_queue()
        queue.read(4000)
        queue.retarget(2.0)
        self.assertEqual(chunk.marks[0][0], 2400)            # already played: unchanged
        self.assertEqual(chunk.marks[1][0], 4000 + (24000 - 4000) // 2)


class MatchingTests(unittest.TestCase):
    def test_hyphenated_word_and_running_header(self):
        tracker = HighlightTracker(Pages("Harbour Stories Harbour stories are a prod- uct of time"))
        text = "Harbour stories are a product of time"
        tracker.add(0, text, 0)
        first = located(tracker, 0, text, "Harbour")["rects"]
        self.assertAlmostEqual(first[0][0], .02)             # the body, not the running header
        product = located(tracker, 0, text, "product")["rects"]
        self.assertAlmostEqual(product[0][0], .06)
        self.assertAlmostEqual(product[0][2], .08)           # both halves

    def test_two_columns_listed_out_of_order(self):
        stream = WordStream([(w, i) for i, w in enumerate("delta epsilon zeta alpha beta gamma".split())])
        words, _ = align(stream, [normalize_word(w) for w in "alpha beta gamma delta epsilon zeta".split()])
        self.assertEqual(words, [[3], [4], [5], [0], [1], [2]])

    def test_sentence_carried_to_the_next_page_stays_on_its_own_page(self):
        tracker = HighlightTracker(Pages("It began here. The night was", "very long indeed."))
        text = "The night was very long indeed."
        tracker.add(0, text, 1, first_page=0, carry="The night was")
        self.assertEqual(located(tracker, 0, text, "night")["page"], 0)
        self.assertEqual(located(tracker, 0, text, "long")["page"], 1)

    def test_text_offsets_count_like_javascript(self):
        self.assertEqual([box for _, box in text_page_words("a \U0001F30A b")], [(0, 1), (2, 4), (5, 6)])


class ServiceTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.backend = HeshmatBackend(Path(temp.name) / "a", Path(temp.name) / "b")
        path = Path(temp.name) / "book.pdf"
        with fitz.open() as document:
            document.new_page().insert_text((72, 72), "Hello quiet harbour.")
            document.save(path)
        self.backend.import_files([str(path)])
        self.backend.open_book(self.backend.get_library()["books"][0]["id"])

        def synth(text, voice, speed):
            words = [(i * .5 + .01, .4, w.strip(".")) for i, w in enumerate(text.split())]
            return np.full(SAMPLE_RATE * 2, .3, np.float32), SAMPLE_RATE, words

        self.service = NarratorService(self.backend, synth, FakePlayer)
        self.addCleanup(self.service.stop)

    def test_position_and_toggle_without_restarting(self):
        self.assertTrue(self.service.play(0)["ok"])
        session = self.service._session
        end = time.time() + 5
        while session.queue.buffered_seconds() < 1.5 and time.time() < end:
            time.sleep(.02)
        session.queue.read(int(SAMPLE_RATE * .7))
        found = self.service.position()
        self.assertEqual(found["page"], 0)
        self.assertEqual(len(found["rects"]), 1)
        self.assertFalse(self.service.set_highlight(False)["enabled"])
        self.assertNotIn("rects", self.service.position())
        self.assertFalse(self.backend.get_settings()["narrator_highlight"])
        session.queue.read(SAMPLE_RATE // 2)
        self.service.set_highlight(True)
        self.assertGreater(self.service.position()["rects"][0][0], found["rects"][0][0])
        self.assertIs(self.service._session, session)


if __name__ == "__main__":
    unittest.main()
