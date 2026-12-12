"""OCR integration: cache, Heshbil reuse (read-only), background scheduling, Narrator hand-off."""
import hashlib, json, os, shutil, sys, tempfile, time, unittest
from pathlib import Path

import numpy as np
import pymupdf

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import ocr_logic as L
from backend import HeshmatBackend
from narrator_service import NarratorService
from ocr_service import OcrService, friendly_error

PAGE1 = "The first page has plenty of ordinary readable text so that no OCR is needed here at all. " * 3
PAGE3 = "The third page has plenty of ordinary readable text so that no OCR is needed here either. " * 3


def make_pdf(path):
    doc = pymupdf.open()
    for text in (PAGE1, None, PAGE3):          # page 2 has no text layer: it needs OCR
        page = doc.new_page(width=420, height=595)
        if text:
            page.insert_textbox(pymupdf.Rect(40, 40, 380, 500), text, fontsize=11)
    doc.save(str(path))


class FakeConnection:
    def __init__(self): self.sent = []
    def send(self, message): self.sent.append(message)
    def poll(self): return False
    def close(self): pass


class FakeProcess:
    def is_alive(self): return True
    def terminate(self): pass
    def kill(self): pass
    def join(self, timeout=None): pass


class FakePlayer:
    def __init__(self, queue): self.queue = queue
    def start(self): pass
    def stop(self): pass


class Base(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(); self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.pdf = self.root / "book.pdf"
        make_pdf(self.pdf)
        self.backend = HeshmatBackend(self.root / "heshbil", self.root / "heshmat")
        self.backend.import_files([str(self.pdf)])
        self.book_id = self.backend.get_library()["books"][0]["id"]
        self.backend.open_book(self.book_id)
        self.addCleanup(self.backend.shutdown)
        self.ocr = OcrService(self.backend)
        self.ocr.attach_book(self.backend._open_book)
        self.addCleanup(self.ocr.shutdown)

    def fake_worker(self):
        """A stand-in background worker: records the requests it is sent."""
        task = {"process": FakeProcess(), "connection": FakeConnection(), "ready": True, "busy_page": None,
                "book_id": self.book_id, "engine": "tesseract", "language": "eng"}
        self.ocr._start_background_worker = lambda s: (setattr(self.ocr, "_bg_task", task) or task)
        return task


class CacheAndSourceTests(Base):
    def test_native_pages_are_read_without_ocr(self):
        self.assertIn("first page", self.ocr.page_text(0))
        self.assertEqual(self.ocr.page_source(0)["kind"], "native")
        self.assertEqual(self.ocr.page_source(1)["kind"], "empty")
        self.assertEqual(self.ocr.render_source(0, "Native"), "Native")       # Heshmat's own wording is kept

    def test_ocr_result_is_merged_tagged_and_survives_a_restart(self):
        self.ocr.set_setting("ocr_language", "eng")
        with self.ocr._lock:
            self.assertTrue(self.ocr._apply_page_result(1, "Recognized words from the scanned page.", {}, "",
                                                        "tesseract", "eng", background=False))
        self.assertEqual(self.ocr.page_source(1)["label"], "OCR · Tesseract")
        again = OcrService(self.backend)
        again.attach_book(self.backend._open_book)
        self.assertEqual(again.page_text(1), "Recognized words from the scanned page.")
        self.assertEqual(again.overview()["ocr_pages"], 1)
        self.assertTrue((self.root / "heshmat" / "texts" / f"{self.book_id}.pages.json").is_file())

    def test_a_changed_pdf_does_not_reuse_the_cache(self):
        with self.ocr._lock:
            self.ocr._apply_page_result(1, "Old OCR text for this page.", {}, "", "tesseract", "eng", False)
        doc = pymupdf.open(str(self.pdf)); doc.new_page(); doc.save(str(self.root / "changed.pdf"))
        os.replace(self.root / "changed.pdf", self.pdf)
        again = OcrService(self.backend)
        again.attach_book(self.backend._open_book)
        self.assertEqual(again.page_text(1), "")

    def test_use_native_text_is_a_manual_choice(self):
        self.assertTrue(self.ocr.use_native_text(0)["ok"])
        self.assertEqual(self.ocr.page_tag(0), L.NATIVE_MANUAL_SOURCE_TAG)
        self.assertFalse(self.ocr.use_native_text(1)["ok"])       # image-only page has no native text

    def test_settings_are_validated(self):
        self.assertFalse(self.ocr.set_setting("ocr_engine", "bogus")["ok"])
        self.assertFalse(self.ocr.set_setting("ocr_language", "xx")["ok"])
        self.assertFalse(self.ocr.set_setting("anything_else", 1)["ok"])
        self.assertEqual(self.ocr.set_setting("ocr_engine", "paddle")["settings"]["engine"], "paddle")
        self.assertEqual(self.backend.get_settings()["ocr_engine"], "paddle")

    def test_heshbil_messages_are_rewritten_for_heshmat(self):
        text = friendly_error("Close Heshbil Reader and run INSTALL_PADDLEOCR.bat in the application folder.")
        self.assertNotIn("Heshbil", text)
        self.assertIn("Heshmat", text)


class HeshbilReuseTests(Base):
    def test_existing_heshbil_ocr_is_reused_and_heshbil_files_are_untouched(self):
        sig = L.pdf_signature(self.pdf)
        heshbil = self.root / "heshbil"
        (heshbil / "texts").mkdir(parents=True, exist_ok=True)
        (heshbil / "texts" / f"{self.book_id}.pages.json").write_text(json.dumps(
            {"schema": 2, "sig": sig, "pages": [[0, PAGE1], [1, "Text Heshbil recognized earlier."], [2, PAGE3]]}),
            encoding="utf-8")
        record = {"id": self.book_id, "title": "Book", "path": str(self.pdf), "format": "pdf", "page_count": 3,
                  "ocr_pages": {"1": "tesseract|eng|ocr-v10"}}
        (heshbil / "library.json").write_text(json.dumps([record]), encoding="utf-8")
        before = {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in heshbil.rglob("*") if p.is_file()}
        # a fresh Heshmat data folder, so nothing is cached yet
        backend = HeshmatBackend(heshbil, self.root / "heshmat2")
        self.addCleanup(backend.shutdown)
        backend.open_book(self.book_id)
        service = OcrService(backend)
        service.attach_book(backend._open_book)
        self.addCleanup(service.shutdown)
        self.assertEqual(service.page_text(1), "Text Heshbil recognized earlier.")
        self.assertEqual(service.page_tag(1), "tesseract|eng|ocr-v10")
        after = {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in heshbil.rglob("*") if p.is_file()}
        self.assertEqual(before, after)


class BackgroundOcrTests(Base):
    def test_only_the_scanned_page_is_pending_and_attempts_are_remembered(self):
        self.ocr.begin_session()
        self.assertEqual(self.ocr.prefetch_state(0), "ready")
        self.assertEqual(self.ocr.prefetch_state(1), "pending")
        self.ocr.set_setting("auto_ocr", False)
        self.assertEqual(self.ocr.prefetch_state(1), "empty")        # background OCR switched off
        self.ocr.set_setting("auto_ocr", True)
        self.ocr._bg_attempted.add(1)
        self.assertEqual(self.ocr.prefetch_state(1), "empty")        # already tried this session

    def test_one_job_per_page_and_no_work_without_an_audio_buffer(self):
        task = self.fake_worker()
        self.ocr.begin_session()
        self.ocr.background_tick(1, 0.5, False, False)               # little audio buffered: wait
        self.assertEqual(task["connection"].sent, [])
        for _ in range(5):                                           # enough buffer: one request only
            self.ocr.background_tick(1, 9.0, False, False)
        self.assertEqual(task["connection"].sent, [{"op": "ocr_page", "page": 1}])
        self.ocr.background_tick(0, 9.0, False, False)               # a readable page never needs OCR
        self.assertEqual(len(task["connection"].sent), 1)

    def test_paused_narration_starts_no_ocr(self):
        task = self.fake_worker()
        self.ocr.begin_session()
        self.ocr.background_tick(1, 9.0, False, True)
        self.assertEqual(task["connection"].sent, [])

    def test_failed_or_empty_result_is_not_retried(self):
        task = self.fake_worker()
        self.ocr.begin_session()
        with self.ocr._lock:
            self.ocr._on_background_result(task, {"page": 1, "text": "", "error": "boom"})
        self.assertEqual(self.ocr.prefetch_state(1), "empty")
        self.assertTrue(self.ocr.page_tag(1).endswith("|error"))


class NarratorHandOffTests(Base):
    def test_next_page_is_ocred_in_the_background_and_read_in_order(self):
        task = self.fake_worker()
        spoken = []
        def synth(text, voice, speed):
            spoken.append(text)
            return np.zeros(24000, dtype=np.float32), 24000
        service = NarratorService(self.backend, synth, FakePlayer, ocr=self.ocr)
        self.addCleanup(service.stop)
        self.assertTrue(service.play(0)["ok"])
        end = time.time() + 8
        while not task["connection"].sent and time.time() < end:     # OCR was requested for page 2 (index 1)
            time.sleep(0.02)
        self.assertEqual(task["connection"].sent, [{"op": "ocr_page", "page": 1}])
        self.assertFalse(any("Recognized" in t for t in spoken))     # ...and nothing was invented meanwhile
        with self.ocr._lock:
            task["busy_page"] = None
            self.ocr._on_background_result(task, {"page": 1, "text": "Recognized text of the scanned page."})
        end = time.time() + 8
        while not any("Recognized" in t for t in spoken) and time.time() < end:
            time.sleep(0.02)
        self.assertTrue(any("Recognized" in t for t in spoken))
        end = time.time() + 8
        while not any("third page" in t for t in spoken) and time.time() < end:
            time.sleep(0.02)
        order = [next(i for i, t in enumerate(spoken) if key in t) for key in ("first page", "Recognized", "third page")]
        self.assertEqual(order, sorted(order))

    def test_without_a_working_engine_scanned_pages_are_skipped_with_a_reason(self):
        self.ocr._bg_unavailable = (self.ocr.settings()["engine"], self.ocr.settings()["language"],
                                    self.ocr.settings()["tesseract_cmd"])
        self.ocr._bg_error = "OCR language data is missing: fas."
        spoken = []
        def synth(text, voice, speed):
            spoken.append(text); return np.zeros(2400, dtype=np.float32), 24000
        service = NarratorService(self.backend, synth, FakePlayer, ocr=self.ocr)
        self.addCleanup(service.stop)
        self.assertTrue(service.play(0)["ok"])
        end = time.time() + 8
        while not any("third page" in t for t in spoken) and time.time() < end:
            time.sleep(0.02)
        self.assertTrue(any("third page" in t for t in spoken))      # reading carried on past the scanned page


@unittest.skipUnless(shutil.which("tesseract"), "Tesseract is not installed")
class RealTesseractTests(Base):
    def test_ocr_page_job_recognizes_a_scanned_page(self):
        src = pymupdf.open(); page = src.new_page(width=420, height=595)
        page.insert_textbox(pymupdf.Rect(40, 60, 380, 300), "This scanned page says hello harbour lights tonight.", fontsize=18)
        pix = page.get_pixmap(dpi=200)
        scanned = pymupdf.open(); target = scanned.new_page(width=420, height=595); target.insert_image(target.rect, pixmap=pix)
        path = self.root / "scan.pdf"; scanned.save(str(path))
        self.backend.import_files([str(path)])
        book = next(b for b in self.backend.get_library()["books"] if b["path"].endswith("scan.pdf"))
        self.backend.open_book(book["id"])
        self.ocr.attach_book(self.backend._open_book)
        prefix = os.environ.get("TESSDATA_PREFIX") or "/usr/share/tesseract-ocr/5/tessdata"
        os.environ["TESSDATA_PREFIX"] = prefix
        self.ocr.set_setting("ocr_language", "eng")
        if self.ocr.check_engine("tesseract", "eng", force=True):
            self.skipTest("Tesseract English data is not available")
        self.assertTrue(self.ocr.start_job("current", 0)["ok"])
        end = time.time() + 90
        while self.ocr.job_status()["active"] and time.time() < end:
            time.sleep(0.3)
        self.assertEqual(self.ocr.job_status()["state"], "done", self.ocr.job_status())
        self.assertIn("harbour", self.ocr.page_text(0).lower())
        self.assertEqual(self.ocr.page_source(0)["label"], "OCR · Tesseract")


if __name__ == "__main__":
    unittest.main()
