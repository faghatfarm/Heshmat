import re
import tempfile
import time
import unittest
from pathlib import Path

import numpy as np

from backend import HeshmatBackend
from narrator import Chunk, PCMQueue, SAMPLE_RATE
from narrator_service import NarratorApiMixin, NarratorService

ROOT = Path(__file__).resolve().parents[1]


class FakePlayer:
    def __init__(self, queue):
        self.queue = queue

    def start(self):
        pass

    def stop(self):
        pass


class QueueSeekTests(unittest.TestCase):
    """The buffer maths behind the 7-second buttons (same rules as Heshbil)."""

    def make_queue(self, *second_lengths, rate=100):
        queue = PCMQueue(rate=rate, start_seconds=0)
        for para, seconds in enumerate(second_lengths):
            queue.add(Chunk(np.ones(int(seconds * rate), np.float32), para))
        queue.rebuffering = False
        return queue

    def test_forward_seek_crosses_chunks_and_walks_back_again(self):
        queue = self.make_queue(1.0, 2.0, 0.5)          # 350 samples at 100 Hz
        queue.idx, queue.pos = 0, 0
        self.assertAlmostEqual(queue.seek(1.5), 1.5)
        self.assertEqual((queue.idx, queue.pos), (1, 50))
        queue.seek(7.0)                                  # only 2 s remain prepared
        self.assertEqual((queue.idx, queue.pos), (3, 0))
        self.assertAlmostEqual(queue.seek(-1.0), -1.0)
        self.assertEqual((queue.idx, queue.pos), (1, 150))
        self.assertAlmostEqual(queue.seek(-5.0), -2.5)   # stops at the beginning
        self.assertEqual((queue.idx, queue.pos), (0, 0))

    def test_forward_seek_can_continue_into_audio_prepared_later(self):
        queue = self.make_queue(1.0)
        queue.idx, queue.pos = 0, 50
        self.assertAlmostEqual(queue.seek(2.0), 0.5)     # only half a second is ready
        self.assertEqual((queue.idx, queue.pos), (1, 0))
        queue.add(Chunk(np.ones(100, np.float32), 1))   # the producer catches up
        self.assertAlmostEqual(queue.seek(0.5), 0.5)
        self.assertEqual((queue.idx, queue.pos), (1, 50))

    def test_seek_keeps_pause_and_can_reopen_a_finished_buffer(self):
        queue = self.make_queue(2.0)
        queue.read(100)                                  # 1.0 s played
        queue.paused = True
        queue.seek(0.5)
        self.assertTrue(queue.paused)
        self.assertEqual(queue.pos, 150)
        queue.finished = True
        self.assertAlmostEqual(queue.seek(-0.5), -0.5)  # finished only because it had run out
        self.assertFalse(queue.finished)
        self.assertEqual(queue.pos, 100)


class ServiceSeekTests(unittest.TestCase):
    """Seeking through the service must move audio *and* the word highlight."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.backend = HeshmatBackend(Path(temp.name) / "a", Path(temp.name) / "b")
        self.backend._open_book_id = "x"
        self.pages = [self.page_text("p0"), self.page_text("p1")]
        self.backend._text_pages = list(self.pages)
        self.spoken = []

        def synth(text, voice, speed):
            words = text.split()
            self.spoken.append((text, voice))
            marks = [(0.05 + i * 0.4, 0.3, w.strip(".")) for i, w in enumerate(words)]
            samples = np.full(int(len(words) * 0.4 * SAMPLE_RATE), 0.3, dtype=np.float32)
            return samples, SAMPLE_RATE, marks

        self.service = NarratorService(self.backend, synth, FakePlayer)
        self.addCleanup(self.service.stop)

    @staticmethod
    def page_text(prefix):
        # 3 sentences x 5 words = 15 words, 6.0 s of audio at 0.4 s per word.
        sentences = []
        for s in range(3):
            sentences.append(" ".join(f"{prefix}w{s * 5 + k}" for k in range(5)) + ".")
        return " ".join(sentences)

    def wait(self, check, timeout=5.0):
        end = time.time() + timeout
        while not check() and time.time() < end:
            time.sleep(0.02)
        self.assertTrue(check())

    def word_range(self, page, word):
        for match in re.finditer(r"\S+", self.pages[page]):
            if match.group().strip(".") == word:
                return [[match.start(), match.end()]]
        raise AssertionError(f"{word} is not on page {page}")

    def start_two_pages(self):
        self.assertTrue(self.service.play(0)["ok"])
        session = self.service._session
        self.wait(lambda: len(session.queue.chunks) >= 2)
        session.queue.read(int(SAMPLE_RATE * 1.0))       # 1.0 s of page 0 has played
        return session

    def test_seek_buttons_are_exposed_on_the_api_mixin(self):
        class Api(NarratorApiMixin):
            def __init__(self, narrator):
                self._narrator = narrator

        api = Api(self.service)
        self.assertFalse(api.narrator_seek(-7)["ok"])     # nothing is playing yet
        self.assertIn("Start playback", api.narrator_seek(-7)["error"])
        self.assertTrue(self.service.play(0)["ok"])
        self.assertTrue(api.narrator_seek(7)["ok"])

    def test_seek_requires_active_playback_and_a_valid_amount(self):
        for seconds in (-7, 7):
            result = self.service.seek(seconds)
            self.assertFalse(result["ok"])
            self.assertEqual(result["state"], "stopped")
            self.assertIn("Start playback", result["error"])
        self.assertEqual(self.service.seek("nope")["error"], "Invalid seek amount.")
        self.assertEqual(self.service.seek(float("inf"))["error"], "Invalid seek amount.")

    def test_forward_then_backward_updates_position_and_highlight(self):
        session = self.start_two_pages()
        before = self.service.position()
        self.assertEqual(before["page"], 0)
        self.assertEqual(before["ranges"], self.word_range(0, "p0w2"))
        self.assertEqual(before["seek"], 0)
        self.assertEqual(before["key"], f"0:{self.pages[0].index('p0w2')}")

        # +7 s: 1.0 s -> 8.0 s, which is on page 1 (6..12 s), word p1w4.
        forward = self.service.seek(7)
        self.assertTrue(forward["ok"])
        self.assertEqual(forward["state"], "playing")
        self.assertAlmostEqual(forward["moved"], 7.0, places=2)
        self.assertEqual(forward["page"], 1)
        self.assertEqual(forward["seek"], 1)
        after_forward = self.service.position()
        self.assertEqual(after_forward["page"], 1)
        self.assertEqual(after_forward["ranges"], self.word_range(1, "p1w4"))
        self.assertEqual(after_forward["key"], f"1:{self.pages[1].index('p1w4')}")
        self.assertEqual(after_forward["seek"], 1)

        # Back 7 s: 8.0 s -> 1.0 s, back on page 0, word p0w2.
        backward = self.service.seek(-7)
        self.assertTrue(backward["ok"])
        self.assertEqual(backward["state"], "playing")
        self.assertAlmostEqual(backward["moved"], -7.0, places=2)
        self.assertEqual(backward["page"], 0)
        self.assertEqual(backward["seek"], 2)
        after_back = self.service.position()
        self.assertEqual(after_back["page"], 0)
        self.assertEqual(after_back["ranges"], self.word_range(0, "p0w2"))
        self.assertEqual(after_back["seek"], 2)

        # Playback continues from the sought position, not from the old one.
        session.queue.read(int(SAMPLE_RATE * 0.85))      # 1.0 s -> 1.85 s: word p0w4
        resumed = self.service.position()
        self.assertEqual(resumed["page"], 0)
        self.assertEqual(resumed["ranges"], self.word_range(0, "p0w4"))
        self.assertEqual(resumed["seek"], 2)

    def test_seek_works_while_paused_and_keeps_narration_paused(self):
        session = self.start_two_pages()
        self.assertEqual(self.service.toggle_pause()["state"], "paused")
        result = self.service.seek(7)
        self.assertTrue(result["ok"])
        self.assertEqual(result["state"], "paused")
        self.assertTrue(session.queue.paused)
        self.assertAlmostEqual(result["moved"], 7.0, places=2)
        position = self.service.position()
        self.assertTrue(position["paused"])
        self.assertEqual(position["ranges"], self.word_range(1, "p1w4"))
        self.assertEqual(self.service.toggle_pause()["state"], "playing")
        self.assertEqual(self.service.position()["ranges"], self.word_range(1, "p1w4"))

    def test_forward_seek_stops_at_the_end_of_prepared_audio(self):
        self.start_two_pages()
        result = self.service.seek(20)                   # only 11 s are prepared
        self.assertTrue(result["ok"])
        self.assertAlmostEqual(result["moved"], 11.0, places=2)
        self.assertEqual(result["requested"], 20.0)
        self.assertEqual(result["seek"], 1)
        position = self.service.position()
        self.assertEqual(position["page"], 1)
        self.assertEqual(position["ranges"], self.word_range(1, "p1w14"))

    def test_seek_that_moves_nothing_does_not_invalidate_the_highlight(self):
        self.start_two_pages()
        result = self.service.seek(-0.0)
        self.assertTrue(result["ok"])
        self.assertAlmostEqual(result["moved"], 0.0)
        self.assertEqual(result["seek"], 0)


class SeekUiMarkupTests(unittest.TestCase):
    """The two icon-only buttons live beside Play and Stop in the Reading tab."""

    @classmethod
    def setUpClass(cls):
        cls.html = (ROOT / "ui" / "index.html").read_text(encoding="utf-8")
        cls.js = (ROOT / "ui" / "narrator.js").read_text(encoding="utf-8")
        cls.highlight_js = (ROOT / "ui" / "narrator_highlight.js").read_text(encoding="utf-8")
        cls.css = (ROOT / "ui" / "styles.css").read_text(encoding="utf-8")
        start = cls.html.index('<div class="narrator-transport"')
        cls.transport = cls.html[start:cls.html.index("</div>", start)]
        cls.ids = re.findall(r'<button[^>]*\bid="([^"]+)"', cls.transport)

    def test_backward_is_left_of_play_and_forward_is_right_of_stop(self):
        ids = self.ids
        self.assertEqual(ids[:4], ["narratorBack", "narratorPlay", "narratorStop", "narratorForward"])
        self.assertIn("narratorBack", self.transport)
        self.assertLess(self.transport.index('id="narratorBack"'), self.transport.index('id="narratorPlay"'))
        self.assertGreater(self.transport.index('id="narratorForward"'), self.transport.index('id="narratorStop"'))

    def test_seek_buttons_are_icon_only_with_accessible_labels(self):
        for button_id, label, amount in (("narratorBack", "Back 7 seconds", -7),
                                         ("narratorForward", "Forward 7 seconds", 7)):
            match = re.search(rf'<button[^>]*id="{button_id}"[^>]*>(.*?)</button>', self.transport, re.S)
            self.assertIsNotNone(match)
            opening = re.search(rf'<button[^>]*id="{button_id}"[^>]*>', self.transport, re.S).group(0)
            self.assertIn(f'aria-label="{label}"', opening)
            self.assertIn(f'title="{label}"', opening)
            inner = match.group(1)
            self.assertEqual(len(re.findall(r"<svg\b", inner)), 1)
            self.assertEqual(len(re.findall(r"<path\b", inner)), 4)
            self.assertNotRegex(inner, r"<text|<tspan")
            text_inside_svg = re.sub(r"<[^>]+>", "", inner).strip()
            self.assertEqual(text_inside_svg, "")
            text_outside_svg = re.sub(r"<svg\b.*?</svg>", "", inner, flags=re.S).strip()
            self.assertEqual(text_outside_svg, "")
            self.assertIn(f"seekBy({amount})", self.js)
            self.assertIn(f"{'backBtn' if amount < 0 else 'forwardBtn'}.onclick", self.js)

    def test_buttons_follow_narrator_state_and_use_the_backend_seek(self):
        self.assertRegex(self.js, r"backBtn\.disabled=!active")
        self.assertRegex(self.js, r"forwardBtn\.disabled=!active")
        self.assertIn("act('narrator_seek',seconds)", self.js)
        service = (ROOT / "narrator_service.py").read_text(encoding="utf-8")
        self.assertIn("def narrator_seek(self, seconds)", service)
        self.assertIn("def seek(self, seconds)", service)

    def test_highlight_discards_stale_words_and_ignores_old_polls(self):
        self.assertIn("seekSerial", self.highlight_js)
        self.assertIn("acceptPosition(r)", self.highlight_js)
        self.assertIn("noteSeekSerial(e.detail.seek)", self.highlight_js)
        compact = self.highlight_js.replace(" ", "")
        self.assertIn("if(seekSerial!==null&&serial<seekSerial)returnfalse;", compact.replace("\n", ""))
        self.assertIn("if(seekSerial===null||serial>seekSerial){seekSerial=serial;clear();}", compact.replace("\n", ""))
        self.assertIn(".seek-control", self.css)


if __name__ == "__main__":
    unittest.main()
