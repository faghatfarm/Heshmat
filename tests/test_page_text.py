"""Workflow checks for Check This Page's Text, using the real app classes.

Only the sound device and the online voice are replaced by fakes. The OCR cases are
skipped when Tesseract with English data is not installed.
"""
import hashlib, json, os, sys, tempfile, time, unittest
from pathlib import Path

import numpy as np
import pymupdf

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import main
import ocr_logic as L
from backend import HeshmatBackend

NATIVE1 = ("The first page has plenty of ordinary readable text so that no OCR is needed here at all. "
           "It keeps going for a while with more ordinary words. ") * 2
NATIVE3 = ("The third page also carries enough ordinary readable text to be read without any help. "
           "It too keeps going for a while with more words. ") * 2

def scanned_png(words):
    src = pymupdf.open(); page = src.new_page(width=420, height=595)
    page.insert_textbox(pymupdf.Rect(40, 60, 380, 400), words, fontsize=18)
    return page.get_pixmap(dpi=200)


def make_pdf(path, first=NATIVE1):
    doc = pymupdf.open()
    for text in (first, None, NATIVE3):
        page = doc.new_page(width=420, height=595)
        if text:
            page.insert_textbox(pymupdf.Rect(40, 40, 380, 500), text, fontsize=11)
        else:
            page.insert_image(page.rect, pixmap=scanned_png("This scanned page says hello harbour lights tonight."))
    doc.save(str(path))


class FakePlayer:
    def __init__(self, queue): self.queue = queue
    def start(self): pass
    def stop(self): pass


class Base(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(); self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.pdf = self.root / "book.pdf"; make_pdf(self.pdf)
        self.other = self.root / "other.pdf"; make_pdf(self.other, "A different book entirely. " * 12)
        self.apps = []
        self.addCleanup(self.stop_apps)
        self.api = self.start_app()
        self.api._backend.import_files([str(self.pdf), str(self.other)])
        books = self.api.get_library()["books"]
        self.book = next(b["id"] for b in books if b["path"].endswith("book.pdf"))
        self.book2 = next(b["id"] for b in books if b["path"].endswith("other.pdf"))
        self.api.open_book(self.book)
        self.api.ocr_set("ocr_language", "eng")
        self.api.ocr_set("auto_ocr", False)

    def start_app(self):
        """A fresh WindowApi over the same data folder: the same as closing and reopening Heshmat."""
        api = main.WindowApi(HeshmatBackend(self.root / "heshbil", self.root / "heshmat"))
        self.apps.append(api)
        return api

    def stop_apps(self):
        for api in self.apps:
            api.narrator_stop(); api.ocr_shutdown(); api._backend.shutdown()

    @property
    def svc(self):
        return self.api._page_text

    def ocr_run(self, scope, page=None):
        result = self.api.ocr_run(scope, page)
        self.assertTrue(result["ok"], result)
        end = time.time() + 90
        while self.api._ocr.job_status()["active"] and time.time() < end:
            time.sleep(0.2)
        self.assertEqual(self.api._ocr.job_status()["state"], "done", self.api._ocr.job_status())

    def spoken_from(self, page, wait_for="third page"):
        spoken = []
        def synth(text, voice, speed):
            spoken.append(text)
            return np.zeros(2400, dtype=np.float32), 24000
        narrator = self.api._narrator
        narrator.synth, narrator.player_factory = synth, FakePlayer
        narrator.voice_key = "edge_guy"
        result = self.api.narrator_play(page)
        self.assertTrue(result["ok"], result)
        end = time.time() + 10
        while time.time() < end and not any(wait_for in t for t in spoken):
            time.sleep(0.02)
        self.api.narrator_stop()
        return " || ".join(spoken)


class EditAndPersist(Base):
    def test_edit_save_reopen_switch_books_restore(self):
        first = self.svc.load(self.book, 0)
        self.assertTrue(first["ok"]); self.assertFalse(first["edited"])
        self.assertIn("first page", first["text"])
        self.assertTrue(self.svc.save(self.book, 0, "My corrected page one.\r\n\r\nSecond paragraph here.")["ok"])
        shown = self.svc.load(self.book, 0)
        self.assertEqual(shown["text"], "My corrected page one.\n\nSecond paragraph here.")
        self.assertTrue(shown["edited"]); self.assertEqual(shown["source"], "Text edited by you")
        # switch books: the other book's page 1 is untouched; switching back keeps the edit
        self.api.open_book(self.book2)
        self.assertIn("different book", self.svc.load(self.book2, 0)["text"])
        self.assertFalse(self.svc.load(self.book2, 0)["edited"])
        self.api.open_book(self.book)
        self.assertIn("My corrected page one", self.svc.load(self.book, 0)["text"])
        # close and reopen Heshmat
        self.api = self.start_app()
        opened = self.api.open_book(self.book)
        self.assertEqual(opened["render"]["source"], "Text edited by you")
        self.assertIn("My corrected page one", self.svc.load(self.book, 0)["text"])
        self.assertNotIn("corrected", self.svc.load(self.book, 2)["text"])          # per page
        self.assertTrue(self.svc.restore(self.book, 0)["ok"])
        restored = self.svc.load(self.book, 0)
        self.assertFalse(restored["edited"]); self.assertEqual(restored["text"], first["text"])
        self.assertFalse(self.svc.restore(self.book, 0)["ok"])
        self.api = self.start_app(); self.api.open_book(self.book)
        self.assertEqual(self.svc.load(self.book, 0)["text"], first["text"])

    def test_draft_saved_after_the_reader_moved_to_another_book(self):
        self.svc.load(self.book, 0)
        self.api.open_book(self.book2)
        self.assertEqual(self.svc.load(self.book, 0)["reason"], "book_changed")
        self.assertTrue(self.svc.save(self.book, 0, "Typed before switching.")["ok"])
        self.assertIn("different book", self.svc.load(self.book2, 0)["text"])
        self.api.open_book(self.book)
        self.assertEqual(self.svc.load(self.book, 0)["text"], "Typed before switching.")

    def test_bad_input_and_changed_pdf(self):
        self.svc.load(self.book, 0)
        self.assertFalse(self.svc.save(self.book, 0, "   \n ")["ok"])
        self.assertFalse(self.svc.save(self.book, 99, "x")["ok"])
        self.assertFalse(self.svc.save("nope", 0, "x")["ok"])
        self.assertTrue(self.svc.save(self.book, 0, "Kept for this PDF only.")["ok"])
        self.api._backend.close_book()
        make_pdf(self.root / "changed.pdf", "A replaced file with different content. " * 9)
        os.replace(self.root / "changed.pdf", self.pdf)
        self.assertFalse(self.svc.save(self.book, 0, "stale")["ok"])
        self.api.open_book(self.book)
        self.assertIn("replaced file", self.svc.load(self.book, 0)["text"])          # not applied

    def test_a_damaged_edit_file_is_kept_not_overwritten(self):
        self.svc.load(self.book, 0)
        path = self.api._ocr.edits.path(self.book)
        path.parent.mkdir(parents=True, exist_ok=True); path.write_text("{broken", encoding="utf-8")
        self.assertIn("first page", self.svc.load(self.book, 0)["text"])
        self.assertEqual(len(list(path.parent.glob(path.name + ".damaged-*"))), 1)

    def test_render_and_theme_and_request(self):
        self.svc.load(self.book, 1)
        small = self.svc.render(self.book, 1, 600); big = self.svc.render(self.book, 1, 3000)
        self.assertTrue(small["image"].startswith("data:image/png;base64,"))
        self.assertGreater(len(big["image"]), len(small["image"]))
        self.assertEqual((small["page_width"], small["page_height"]), (420.0, 595.0))
        self.api.save_setting("theme", "sepia")
        self.assertEqual(self.svc.poll()["theme"], "sepia")
        self.assertTrue(self.svc.open_request(2)["ok"])
        self.assertEqual(self.svc.poll()["request"]["page"], 2)


class OcrPriority(Base):
    def setUp(self):
        super().setUp()
        if self.api._ocr.check_engine("tesseract", "eng", force=True):
            self.skipTest("Tesseract English data not available")

    def test_ocr_text_is_shown_and_a_rerun_replaces_the_saved_edit(self):
        self.assertEqual(self.svc.load(self.book, 1)["text"], "")
        self.ocr_run("current", 1)
        ocr = self.svc.load(self.book, 1)
        self.assertIn("harbour", ocr["text"].lower()); self.assertEqual(ocr["source"], "OCR · Tesseract")
        self.assertTrue(self.svc.save(self.book, 1, "Hand typed replacement.")["ok"])
        self.assertEqual(self.svc.load(self.book, 1)["text"], "Hand typed replacement.")
        digest = self.svc.load(self.book, 1)["digest"]
        self.ocr_run("current", 1)
        again = self.svc.load(self.book, 1)
        self.assertIn("harbour", again["text"].lower()); self.assertFalse(again["edited"])
        self.assertNotEqual(again["digest"], digest)
        self.api = self.start_app(); self.api.open_book(self.book)                    # persisted
        self.assertIn("harbour", self.svc.load(self.book, 1)["text"].lower())

    def test_restore_after_ocr_returns_the_ocr_text(self):
        self.ocr_run("current", 1)
        before = self.svc.load(self.book, 1)["text"]
        self.svc.save(self.book, 1, "Changed.")
        self.assertTrue(self.svc.restore(self.book, 1)["ok"])
        self.assertEqual(self.svc.load(self.book, 1)["text"], before)

    def test_ocr_replaces_native_text_and_native_button_brings_it_back(self):
        native = self.svc.load(self.book, 0)["text"]
        self.ocr_run("current", 0)
        ocr = self.svc.load(self.book, 0)
        self.assertEqual(ocr["source"], "OCR · Tesseract")
        self.assertTrue(self.api.ocr_use_native(0)["ok"])
        self.assertEqual(" ".join(self.svc.load(self.book, 0)["text"].split()), " ".join(native.split()))

    def test_missing_keeps_edits_but_all_replaces_them(self):
        self.svc.load(self.book, 1); self.svc.save(self.book, 1, "Typed for the scanned page.")
        self.ocr_run("missing")
        self.assertEqual(self.svc.load(self.book, 1)["text"], "Typed for the scanned page.")
        self.assertEqual(self.api.ocr_state()["book"]["edited_count"], 1)
        self.ocr_run("all")
        self.assertIn("harbour", self.svc.load(self.book, 1)["text"].lower())
        self.assertEqual(self.api.ocr_state()["book"]["edited_count"], 0)

    def test_background_results_never_remove_an_edit(self):
        self.svc.load(self.book, 1); self.svc.save(self.book, 1, "Mine stays.")
        ocr = self.api._ocr
        with ocr._lock:
            ocr._apply_page_result(1, "late background text", {}, "", "tesseract", "eng", background=True)
        self.assertEqual(ocr.page_text(1), "Mine stays.")
        self.api.ocr_set("auto_ocr", True)
        self.assertEqual(ocr.prefetch_state(1), "ready")

    def test_an_edit_saved_while_ocr_was_running_wins(self):
        self.svc.load(self.book, 1)
        ocr = self.api._ocr
        started = time.time(); time.sleep(0.05)
        self.svc.save(self.book, 1, "Saved after the run began.")
        with ocr._lock:
            ocr._apply_page_result(1, "result of the older run", {}, "", "tesseract", "eng",
                                   background=False, edits_before=started)
        self.assertEqual(ocr.page_text(1), "Saved after the run began.")

    def test_page_typed_in_heshbil_can_be_restored_and_heshbil_is_not_written(self):
        sig = L.pdf_signature(self.pdf)
        heshbil = self.root / "hb2"; (heshbil / "texts").mkdir(parents=True)
        (heshbil / "texts" / f"{self.book}.pages.json").write_text(json.dumps(
            {"schema": 2, "sig": sig, "pages": [[1, "Typed in Heshbil."]]}))
        (heshbil / "texts" / f"{self.book}.originals.json").write_text(json.dumps(
            {"1": {"text": "Heshbil OCR before typing.", "tag": "tesseract|eng|ocr-v10"}}))
        (heshbil / "library.json").write_text(json.dumps([{"id": self.book, "title": "B", "path": str(self.pdf),
            "format": "pdf", "page_count": 3, "ocr_pages": {"1": "native-manual|edited"}}]))
        hashes = lambda: {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in heshbil.rglob("*") if p.is_file()}
        before = hashes()
        api = main.WindowApi(HeshmatBackend(heshbil, self.root / "hm2")); self.apps.append(api)
        api.open_book(self.book); svc = api._page_text
        shown = svc.load(self.book, 1)
        self.assertEqual((shown["text"], shown["edited"]), ("Typed in Heshbil.", True))
        self.assertTrue(svc.restore(self.book, 1)["ok"])
        after = svc.load(self.book, 1)
        self.assertEqual((after["text"], after["edited"]), ("Heshbil OCR before typing.", False))
        self.assertEqual(before, hashes())


class NarratorUsesSavedText(Base):
    def test_narrator_reads_the_edit_and_then_the_original_again(self):
        self.svc.load(self.book, 0)
        self.svc.save(self.book, 0, "Zebras juggle quietly in the orchard.")
        spoken = self.spoken_from(0)
        self.assertIn("Zebras juggle", spoken); self.assertNotIn("first page", spoken)
        self.assertLess(spoken.index("Zebras"), spoken.index("third page"))
        self.api = self.start_app(); self.api.open_book(self.book)                    # after a restart
        self.assertIn("Zebras juggle", self.spoken_from(0))
        self.svc.load(self.book, 0); self.svc.restore(self.book, 0)
        spoken = self.spoken_from(0)
        self.assertIn("first page", spoken); self.assertNotIn("Zebras", spoken)

    def test_edit_of_a_middle_page_is_read_in_place(self):
        self.svc.load(self.book, 1)
        self.svc.save(self.book, 1, "Walruses narrate the second sheet.")
        spoken = self.spoken_from(0)
        positions = [spoken.index(k) for k in ("first page", "Walruses", "third page")]
        self.assertEqual(positions, sorted(positions))
        self.assertIn("Walruses", self.spoken_from(1))

    def test_typed_text_is_not_reshaped_by_ocr_layout(self):
        if self.api._ocr.check_engine("tesseract", "eng", force=True):
            self.skipTest("no tesseract")
        self.ocr_run("current", 1)
        self.svc.load(self.book, 1)
        typed = "This scanned page says hello\nharbour lights tonight."
        self.svc.save(self.book, 1, typed)
        from smart_pause_geometry import narration_page_text
        self.assertEqual(narration_page_text(self.api._ocr, 1, focus_page=1), typed)

    def test_no_saving_or_restoring_while_narrating(self):
        self.svc.load(self.book, 0); self.svc.save(self.book, 0, "Original edit stays.")
        narrator = self.api._narrator
        narrator.synth, narrator.player_factory = (lambda *a: (np.zeros(2400, dtype=np.float32), 24000)), FakePlayer
        self.assertTrue(self.api.narrator_play(0)["ok"])
        self.assertEqual(self.svc.save(self.book, 0, "new")["reason"], "narrating")
        self.assertEqual(self.svc.restore(self.book, 0)["reason"], "narrating")
        self.api.narrator_toggle_pause()
        self.assertEqual(self.svc.save(self.book, 0, "new")["reason"], "narrating")
        self.api.narrator_stop()
        self.assertTrue(self.svc.save(self.book, 0, "new")["ok"])


class StopOnRequest(Base):
    def playing(self):
        narrator = self.api._narrator
        narrator.synth, narrator.player_factory = (lambda *a: (np.zeros(2400, dtype=np.float32), 24000)), FakePlayer
        self.assertTrue(self.api.narrator_play(0)["ok"])

    def test_save_and_restore_stop_narration_only_when_agreed(self):
        original = self.svc.load(self.book, 0)["text"]
        self.playing()
        self.assertEqual(self.svc.save(self.book, 0, "Agreed edit.")["reason"], "narrating")
        self.assertTrue(self.api._narrator.is_active())
        self.assertTrue(self.svc.save(self.book, 0, "Agreed edit.", stop_narration=True)["ok"])
        self.assertFalse(self.api._narrator.is_active())
        self.playing()
        self.assertEqual(self.svc.restore(self.book, 0)["reason"], "narrating")
        self.assertTrue(self.svc.restore(self.book, 0, stop_narration=True)["ok"])
        self.assertFalse(self.api._narrator.is_active())
        self.assertEqual(self.svc.load(self.book, 0)["text"], original)

    def test_a_refused_request_does_not_stop_narration(self):
        self.svc.load(self.book, 0)
        self.playing()
        self.assertFalse(self.svc.save(self.book, 0, "  ", stop_narration=True)["ok"])
        self.assertFalse(self.svc.restore(self.book, 0, stop_narration=True)["ok"])    # nothing to restore
        self.assertTrue(self.api._narrator.is_active())


class SettingsAndWindow(Base):
    def test_apply_theme_to_page_survives_a_restart(self):
        self.assertNotIn("page_theme", self.api.get_settings())
        self.assertTrue(self.api.save_setting("page_theme", True)["ok"])
        self.api.save_setting("theme", "sepia")
        self.api = self.start_app()
        self.assertIs(self.api.get_settings()["page_theme"], True)
        self.assertIs(self.svc.poll()["page_theme"], True)

    def test_bringing_the_window_forward_uses_only_win32_calls(self):
        import window_chrome
        calls = []

        class Window:                                     # no WinForms properties may be set
            class native:
                class Handle:
                    ToInt64 = staticmethod(lambda: 77)
            def __setattr__(self, name, value):
                raise AssertionError(f"set {name}: deadlocks from a background thread on Windows")

        class Win32:
            iconic = True
            def is_iconic(self, hwnd): return self.iconic
            def show_window(self, hwnd, command): calls.append(("show", hwnd, command))
            def set_foreground(self, hwnd): calls.append(("front", hwnd))

        api = Win32()
        self.assertTrue(window_chrome.bring_to_front(Window(), api))
        self.assertEqual(calls, [("show", 77, window_chrome.SW_RESTORE), ("front", 77)])
        calls.clear(); api.iconic = False                 # a maximized window stays maximized
        window_chrome.bring_to_front(Window(), api)
        self.assertEqual(calls, [("front", 77)])
        self.api._page_text_window = Window()
        original, window_chrome._api = window_chrome._api, lambda: api
        try:
            calls.clear(); self.api._raise_page_text_window()
        finally:
            window_chrome._api = original
            self.api._page_text_window = None
        self.assertEqual(calls, [("front", 77)])


if __name__ == "__main__":
    unittest.main()
