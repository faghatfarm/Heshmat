"""No device, network, voice downloads or desktop bridge required."""
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

from backend import HeshmatBackend
from narrator import Chunk, LivePlayer, PCMQueue, word_marks
from narrator_highlight import HighlightTracker, TextWords, parse_tesseract_tsv
from narrator_service import NarratorService


class AudioClockTests(unittest.TestCase):
    def setUp(self):
        self.now = 0.
        mock = patch("narrator.time.monotonic", lambda: self.now)
        mock.start()
        self.addCleanup(mock.stop)
        self.q = PCMQueue(rate=1000, start_seconds=0, resume_seconds=0)
        self.player = LivePlayer(self.q)

    def send(self, start, delay=.2, frames=100):
        self.now = start
        times = SimpleNamespace(currentTime=100, outputBufferDacTime=100+delay)
        self.player._callback(np.empty((frames, 1), np.float32), frames, times, None)

    def check(self, now, sample):
        self.now = now
        self.assertAlmostEqual(self.q.heard()[1], sample, delta=1)

    def test_output_gap_does_not_count_as_speech(self):
        self.q.add(Chunk(np.ones(400), 0))
        self.send(0)
        self.q.paused = True
        self.send(.1)
        self.q.paused = False
        self.send(.2)
        self.check(.25, 50)
        self.check(.35, 100)
        self.assertEqual(self.q.playback_snapshot()[2], 0)
        self.check(.45, 150)

    def test_buffer_starvation_and_last_partial_block(self):
        self.q.add(Chunk(np.ones(50), 0))
        self.send(0)
        self.assertTrue(self.q.rebuffering)
        self.check(.24, 40)
        self.check(.8, 50)
        self.q.add(Chunk(np.ones(80), 1))
        self.q.mark_done()
        self.send(1.)
        self.assertFalse(self.q.output_finished())
        self.check(1.24, 40)
        self.assertEqual(self.q.heard()[0].para, 1)
        self.now = 1.29
        self.assertTrue(self.q.output_finished())

    def test_hour_of_callbacks_has_no_accumulating_error(self):
        self.q.add(Chunk(np.ones(3600500, np.float32), 0))
        for i in range(36001):
            self.send(i / 10)
            if i and i % 1000 == 0:
                self.check(i / 10 + .037, i * 100 - 163)
        self.assertLessEqual(len(self.q._scheduled), 4)

    def test_active_seek_waits_for_new_pcm_but_paused_seek_is_immediate(self):
        self.q.add(Chunk(np.ones(2500), 0))
        self.send(0)
        self.q.seek(1)
        self.assertIsNone(self.q.playback_snapshot(require_output=True))
        self.q.paused = True
        self.assertEqual(self.q.playback_snapshot(require_output=True)[1], 1100)
        self.q.paused = False
        self.send(.1)
        self.now = .24
        self.assertIsNone(self.q.playback_snapshot(require_output=True))
        self.now = .35
        self.assertAlmostEqual(self.q.playback_snapshot(require_output=True)[1], 1150, delta=1)

    def test_bad_timestamps_are_not_guessed(self):
        marks = word_marks("a b c d", [(float("nan"), .1, "a"), (.4, .1, "b"),
                                        (.1, .2, "c"), (2, .1, "d")], 0, 0, 1000, 1000)
        self.assertEqual(marks, [[400, 500, 2, 3]])


class SheetTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.backend = HeshmatBackend(self.base/"h", self.base/"m")
        self.service = NarratorService(self.backend)
        self.q = PCMQueue(rate=1000, start_seconds=0)
        self.service._session = SimpleNamespace(queue=self.q, stop_event=threading.Event())
        self.service._book_id = "book"
        text = "One two two four"
        self.tracker = self.service._highlight = HighlightTracker(TextWords([text]))
        self.tracker.add(0, text, 0)
        for marks in ([[0, 1000, 0, 3], [1000, 2000, 4, 7]],
                      [[0, 1000, 8, 11], [1000, 2000, 12, 16]]):
            chunk = Chunk(np.ones(2000, np.float32), 0)
            chunk.marks = chunk.base_marks = marks
            self.q.add(chunk)

    def test_missed_polls_and_seek_rebuild_only_the_correct_prefix(self):
        self.q.read(3200)
        frame = self.service.highlight_frame()
        self.assertEqual(frame["sample"], 1200)
        self.assertEqual([x[-1] for x in frame["layout"]["prefix"]], [[(0, 3)], [(4, 7)]])
        self.assertEqual(frame["layout"]["cues"][0][-1], [(8, 11)])
        self.assertNotIn("layout", self.service.highlight_frame(frame["sheet"]))
        self.q.paused = True
        self.q.seek(-3)
        back = self.service.highlight_frame(frame["sheet"])
        self.assertEqual(back["sample"], 200)
        self.assertEqual(back["layout"]["prefix"], [])
        self.assertTrue(back["paused"])
        self.assertEqual(back["ahead"], 0)

    def test_retime_replaces_cached_sheet_and_preserves_played_prefix(self):
        self.q.read(400)
        frame = self.service.highlight_frame()
        self.q.retarget(2.)
        faster = self.service.highlight_frame(frame["sheet"])
        self.assertEqual(faster["layout"]["cues"][1][0], 700)
        self.assertNotEqual(faster["sheet"], frame["sheet"])

    def test_seek_during_mapping_discards_stale_sheet(self):
        self.q.read(300)
        original = self.tracker.timed_layout
        def delayed(*args):
            self.q.seek(2)
            self.service._seek_serial += 1
            return original(*args)
        with patch.object(self.tracker, "timed_layout", delayed):
            self.assertTrue(self.service.highlight_frame()["retry"])
        self.assertEqual(self.service.highlight_frame()["seek"], 1)

    def test_pause_before_first_callback_and_missing_marks(self):
        self.q.paused = True
        self.q.seek(1.4)
        self.assertEqual(self.service.highlight_frame()["sample"], 1400)
        self.q.chunks[0].marks = []
        self.assertFalse(self.service.highlight_frame()["layout"]["cues"])

    def test_ocr_pending_then_two_distinct_lines(self):
        class Scan:
            kind = "pdf"
            rows = None
            def __call__(self, _): return self.rows
        scan = Scan()
        tracker = HighlightTracker(scan)
        tracker.add(0, "product", 0)
        args = (0, [], [[0, 400, 0, 7]])
        self.assertIsNone(tracker.timed_layout(*args))
        scan.rows = parse_tesseract_tsv(
            "5 1 1 1 1 1 75 10 20 5 97 prod-\n5 1 1 1 2 1 5 20 15 5 96 uct".replace(" ", "\t"), 100, 100)
        boxes = tracker.timed_layout(*args)["cues"][0][-1]
        self.assertEqual(boxes, [(.75, .1, .95, .15), (.05, .2, .2, .25)])

    def test_rtl_and_utf16(self):
        tracker = HighlightTracker(TextWords(["🌊 سلام"]))
        tracker.add(0, "سلام", 0)
        cue = tracker.timed_layout(0, [], [[0, 500, 0, 4]])["cues"][0]
        self.assertTrue(cue[3])
        self.assertEqual(cue[4], [(3, 7)])

    def test_all_settings_survive_reopen(self):
        self.service.set_highlight(False)
        for style in ("soft", "silk"):
            for fmt in ("box", "line", "both"):
                data = {"style": style, "format": fmt}
                self.assertTrue(self.backend.save_setting("highlight_appearance", data)["ok"])
                reopened = HeshmatBackend(self.base/"h", self.base/"m")
                self.assertEqual(reopened.get_settings()["highlight_appearance"], data)
                self.assertFalse(NarratorService(reopened).highlight_enabled)
        self.assertFalse(self.backend.save_setting("highlight_appearance", {"style": "no"})["ok"])


class SpokenWordRegressionTests(unittest.TestCase):
    @staticmethod
    def align(text, phones, references):
        from kokoro_timing import boundaries
        # The isolation and connected-speech forms can differ. These phone
        # times are deliberately uneven so letter-count interpolation fails.
        timings = []
        end = 0.
        for i, phone in enumerate(phones):
            begin, end = end, end + .02 + (i % 5) * .007
            timings.append(SimpleNamespace(phoneme=phone, start=begin, end=end))
        tokenizer = SimpleNamespace(phonemize=lambda *_: references)
        return boundaries(text, timings, end, tokenizer, "en-gb"), timings

    def test_reduced_vowel_and_joined_words_use_exact_encoder_intervals(self):
        text = "certainly a distinct possibility he had been on the side of the road"
        phones = "sɜʔnli ɐ dɪstɪŋkt pɑsəbɪlᵻɾi hi hɐdbɪn ɔnðə saɪd ʌvðə ɹoʊd"
        refs = "sɜʔnli; eɪ; dɪstɪŋkt; pɑsəbɪlᵻɾi; hi; hæd; bɪn; ɔn; ðə; saɪd; ʌv; ðə; ɹoʊd"
        words, t = self.align(text, phones, refs)
        self.assertEqual([x[2] for x in words], text.split())
        cursor = 0
        for i, token in enumerate(("sɜʔnli", "ɐ", "dɪstɪŋkt", "pɑsəbɪlᵻɾi", "hi", "hɐd",
                                  "bɪn", "ɔn", "ðə", "saɪd", "ʌv", "ðə", "ɹoʊd")):
            start = phones.index(token, cursor)
            cursor = start + len(token)
            self.assertAlmostEqual(words[i][0], t[start].start)
            self.assertAlmostEqual(sum(words[i][:2]), t[start+len(token)-1].end)
        markers = word_marks(text, words, 0, 0, 240000)
        self.assertEqual([text[x:y] for _, _, x, y in markers], text.split())

    def test_linking_r_before_vowel_and_reduced_to(self):
        words, t = self.align("there is time to go he had been",
                              "ðeəɹ ɪz taɪm tə ɡəʊ hi hɐdbɪn",
                              "ðeə; ɪz; taɪm; tu; ɡəʊ; hi; had; bin")
        self.assertEqual([x[2] for x in words], "there is time to go he had been".split())
        self.assertAlmostEqual(sum(words[0][:2]), t[3].end)

    def test_missing_sound_is_not_invented(self):
        words, _ = self.align("red dog blue", "ɹɛd blu", "ɹɛd; dɔɡ; blu")
        self.assertEqual([x[2] for x in words], ["red", "blue"])

    def test_boundary_casing_and_apostrophe_do_not_skip_the_first_occurrence(self):
        text = "It’s here and it’s here."
        reported = [(i*.2, .15, word) for i, word in enumerate("it's here and it's here".split())]
        marks = word_marks(text, reported, 0, 0, 24000)
        self.assertEqual([text[a:b] for _, _, a, b in marks], ["It’s", "here", "and", "it’s", "here"])

    def test_ocr_line_identity_is_preserved_across_streaming_batches(self):
        class Scan:
            kind = "pdf"
            def __call__(self, _):
                return [("certainly", (.10, .10, .20, .13), ("ocr", 1)),
                        ("a", (.22, .11, .23, .13), ("ocr", 1)),
                        ("distinct", (.25, .10, .34, .13), ("ocr", 1)),
                        ("next", (.53, .10, .60, .13), ("ocr", 2))]
        tracker = HighlightTracker(Scan())
        tracker.add(0, "certainly a distinct next", 0)
        data = tracker.timed_layout(0, [[[0, 300, 0, 9]]],
                                    [[0, 50, 10, 11], [50, 300, 12, 20], [300, 400, 21, 25]])
        self.assertEqual(data["sources"], [[(0, 0)], [(0, 1)], [(0, 2)], [(1, 3)]])
        self.assertEqual(len(data["prefix"]), 1)
        self.assertTrue(all(cue[4] for cue in data["cues"]))

    def test_audio_owns_settings_and_reading_keeps_one_shortcut(self):
        html = (Path(__file__).resolve().parents[1]/"ui"/"index.html").read_text(encoding="utf-8")
        reading, audio = html.split('<section class="page" id="reading">')[1].split('<section class="page" id="audio">')
        audio = audio.split('<section class="page" id="ocr">')[0]
        self.assertEqual(reading.count('id="highlightToggle"'), 1)
        self.assertNotIn('id="speechMarks"', reading)
        self.assertEqual(audio.count('id="speechMarks"'), 1)
        self.assertEqual(audio.count('id="hlSwitch"'), 1)
        self.assertEqual(audio.count("data-hl-style="), 2)
        self.assertEqual(audio.count("data-hl-format="), 3)


if __name__ == "__main__":
    unittest.main()
