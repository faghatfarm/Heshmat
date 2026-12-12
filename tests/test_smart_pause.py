"""Smart Pause: backend logic, settings and its connection to Narrator playback."""
import sys, tempfile, time, unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend import HeshmatBackend
from narrator_service import NarratorService
from smart_pause import (PdfPageSegmenter, SMART_PAUSE_DEFAULTS, SmartPauseStore,
                         normalize_smart_pause_settings, smart_pause_signature)

LONG = ("The harbour town was quiet and the long afternoon light fell across the water. " * 12).strip()
PAGE = f"""Chapter One

{LONG}

A short ordinary paragraph that ends properly.

First item in a list
Second item in a list
Third item in a list

The closing paragraph of this page ends right here."""


class FakePlayer:
    def __init__(self, queue): self.queue = queue
    def start(self): pass
    def stop(self): pass


def segments(settings=None, text=PAGE):
    return PdfPageSegmenter(1, lambda i: text, "Book", settings).segments_for_page(0, first_in_session=True)


class SmartPauseLogicTests(unittest.TestCase):
    def test_defaults_and_validation(self):
        self.assertEqual(normalize_smart_pause_settings(None), SMART_PAUSE_DEFAULTS)
        bad = normalize_smart_pause_settings({"paragraph_pause_seconds": "99", "long_paragraph_chars": "x",
                                              "heading_pause_seconds": -4})
        self.assertEqual(bad["paragraph_pause_seconds"], 3.0)
        self.assertEqual(bad["heading_pause_seconds"], 0.0)
        self.assertEqual(bad["long_paragraph_chars"], SMART_PAUSE_DEFAULTS["long_paragraph_chars"])
        self.assertNotEqual(smart_pause_signature({"paragraph_pause_seconds": 1.0}), smart_pause_signature(None))

    def test_heading_paragraph_long_and_list_pauses(self):
        out = segments()
        kinds = [c["kind"] for _, c in out]
        self.assertEqual(kinds[:2], ["heading", "paragraph"])
        self.assertIn("unmarked", kinds)
        self.assertEqual(out[0][1]["pause_after"], 0.7)            # after the heading
        self.assertEqual(out[1][1]["pause_after"], 0.8)            # long paragraph
        self.assertEqual(out[2][1]["pause_after"], 0.7)            # ordinary paragraph
        self.assertTrue(all(c["pause_after"] > 0 for _, c in out[3:6]))   # list items are separated
        self.assertEqual(out[0][1]["pause_before"], 0.0)           # nothing before the first words
        self.assertEqual(out[-1][1]["pause_after"], 0.0)

    def test_every_pause_setting_changes_the_cues(self):
        out = segments({"heading_pause_seconds": 1.4, "paragraph_pause_seconds": 0.3,
                        "long_pause_seconds": 2.0, "unmarked_pause_seconds": 0.5})
        self.assertEqual(out[0][1]["pause_after"], 1.4)
        self.assertEqual(out[1][1]["pause_after"], 2.0)
        self.assertEqual(out[2][1]["pause_after"], 0.3)
        short = segments({"long_paragraph_chars": 5000})
        self.assertEqual(short[1][1]["pause_after"], 0.7)          # no longer "long"

    def test_switching_smart_pause_off_removes_all_pauses(self):
        out = segments({"smart_pauses_enabled": False})
        self.assertTrue(all(c["pause_before"] == 0 and c["pause_after"] == 0 for _, c in out))

    def test_running_headers_are_not_read_and_a_split_sentence_is_joined(self):
        pages = {0: "The Test Book of Many Pages\n\nFirst page ends properly.\n\nAnother paragraph that keeps going for quite a while across many ordinary words and then, at the very end of the page, does not stop and",
                 1: "The Test Book of Many Pages\n\ncontinues on the next page and ends here. Then more follows.",
                 2: "The Test Book of Many Pages\n\nThird page text ends properly."}
        seg = PdfPageSegmenter(3, lambda i: pages[i], "The Test Book of Many Pages")
        first = seg.segments_for_page(0, first_in_session=True)
        second = seg.segments_for_page(1)
        joined = " ".join(t for t, _ in first + second)
        self.assertNotIn("Many Pages", joined)
        self.assertIn("does not stop and continues on the next page and ends here.", joined)
        self.assertEqual([t for t, _ in first], ["First page ends properly."])     # cut-off sentence moved on
        self.assertTrue(second[0][0].startswith("Another paragraph that keeps going"))
        self.assertEqual(second[0][1]["pause_before"], 0.0)       # same sentence: no pause inside it

    def test_pause_between_pages_is_not_doubled(self):
        pages = {0: "Alpha paragraph ends here.", 1: "Beta paragraph ends here."}
        seg = PdfPageSegmenter(2, lambda i: pages[i], "")
        a = seg.segments_for_page(0, first_in_session=True)
        b = seg.segments_for_page(1)
        self.assertEqual(a[-1][1]["pause_after"], 0.0)
        self.assertEqual(b[0][1]["pause_before"], 0.7)

    def test_settings_store_roundtrip_keeps_other_settings(self):
        with tempfile.TemporaryDirectory() as temp:
            backend = HeshmatBackend(Path(temp) / "a", Path(temp) / "b")
            backend.save_setting("theme", "sepia")
            store = SmartPauseStore(backend)
            store.update("paragraph_pause_seconds", 1.2)
            store.update("smart_pauses_enabled", False)
            self.assertEqual(store.get()["paragraph_pause_seconds"], 1.2)
            self.assertFalse(store.get()["smart_pauses_enabled"])
            self.assertEqual(backend.get_settings()["theme"], "sepia")
            with self.assertRaises(KeyError):
                store.update("not_a_setting", 1)
            self.assertEqual(store.reset(), SMART_PAUSE_DEFAULTS)


class FakeOcr:
    """Minimal stand-in for OcrService: every page is readable immediately."""
    def __init__(self, texts): self.texts, self.sessions = texts, 0
    def has_book(self): return True
    def page_text(self, i): return self.texts[i]
    def prefetch_state(self, i): return "ready"
    def background_tick(self, *a): pass
    def begin_session(self): self.sessions += 1
    def end_session(self): self.sessions -= 1
    def background_status(self): return {"active": False, "message": "", "error": ""}


class NarratorWiringTests(unittest.TestCase):
    def build(self, texts, settings=None):
        temp = tempfile.TemporaryDirectory(); self.addCleanup(temp.cleanup)
        backend = HeshmatBackend(Path(temp.name) / "a", Path(temp.name) / "b")
        backend._open_book_id = "x"; backend._open_book = {"title": "Book"}
        backend._pdf_service._document = object()       # makes the service report "a PDF is open"
        backend._pdf_service.__class__.page_count = property(lambda s: len(texts))
        self.addCleanup(lambda: setattr(backend._pdf_service, "_document", None))
        self.spoken = []
        def synth(text, voice, speed):
            self.spoken.append(text)
            return np.zeros(2400, dtype=np.float32), 24000
        ocr = FakeOcr(texts)
        smart = SmartPauseStore(backend)
        for key, value in (settings or {}).items():
            smart.update(key, value)
        service = NarratorService(backend, synth, FakePlayer, ocr=ocr, smart=smart)
        self.addCleanup(service.stop)
        return service, ocr, smart

    def wait(self, check):
        end = time.time() + 6
        while not check() and time.time() < end:
            time.sleep(0.02)
        self.assertTrue(check())

    def silences(self, service):
        with service._session.queue.lock:
            return [len(c.samples) / 24000 for c in service._session.queue.chunks if c.is_silence]

    def test_pauses_reach_the_audio_queue_as_real_silence(self):
        service, ocr, _ = self.build([PAGE])
        self.assertTrue(service.play(0)["ok"])
        self.wait(lambda: len(self.spoken) >= 6)
        silent = self.silences(service)
        self.assertTrue(any(abs(s - 0.7) < 0.01 for s in silent), silent)     # heading / paragraph
        self.assertTrue(any(abs(s - 0.8) < 0.01 for s in silent), silent)     # long paragraph

    def test_smart_pause_off_queues_no_silence(self):
        service, _, _ = self.build([PAGE], {"smart_pauses_enabled": False})
        self.assertTrue(service.play(0)["ok"])
        self.wait(lambda: len(self.spoken) >= 3)
        self.assertEqual(self.silences(service), [])

    def test_setting_changes_apply_to_the_next_page(self):
        service, _, smart = self.build(["First page paragraph ends here.", "Second page paragraph ends here.",
                                        "Third page paragraph ends here."])
        smart.update("paragraph_pause_seconds", 2.5)
        self.assertTrue(service.play(0)["ok"])
        self.wait(lambda: len(self.spoken) == 3)
        self.assertTrue(any(abs(s - 2.5) < 0.01 for s in self.silences(service)))
        self.assertEqual(service.status()["page_count"], 3)

    def test_session_registers_with_ocr_and_releases_it(self):
        service, ocr, _ = self.build(["Only page ends here."])
        service.play(0)
        self.assertEqual(ocr.sessions, 1)
        service.stop()
        self.assertEqual(ocr.sessions, 0)


if __name__ == "__main__":
    unittest.main()
