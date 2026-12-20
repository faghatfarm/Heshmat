"""OCR-02A. Real spawn, pipes, PDF handles, service, persistence and cancellation.

Only model construction and predictions are simulated. No live model or user
cache is touched. File gates make cancellation tests independent of CPU speed.
"""
from concurrent.futures import ThreadPoolExecutor
import multiprocessing as mp
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest

import paddle_worker as P
from ocr_engine import OCRError
from ocr01.fixtures import make_books, open_book


def until(predicate, seconds=20):
    end = time.monotonic() + seconds
    while not predicate():
        if time.monotonic() > end:
            raise TimeoutError("Timed out waiting for the worker test gate")
        time.sleep(.01)


def sample_models(root, language):
    for name in P.paddle_model_kwargs(language).values():
        folder = root / "official_models" / name
        folder.mkdir(parents=True, exist_ok=True)
        for file in ("inference.yml", "inference.json", "inference.pdiparams"):
            (folder/file).write_bytes(b"fixture")


def fixture_model(config):
    """Replace only the heavy model for deterministic subprocess fault injection."""
    root = Path(config.cache)
    (root/"loading").touch()
    until(lambda: not (root/"hold_init").exists())
    if (root/"fail_init").exists():
        raise OCRError("simulated initialization failure")
    with (root/"loads").open("a") as out:
        print(os.getpid(), config.language, config.threads, file=out)

    def simulate(page, number, pipeline, language, cache):
        (root/f"processing{number}").touch()
        until(lambda: not (root/"hold_page").exists() and not (root/f"hold{number}").exists())
        if (root/"crash_once").exists():
            (root/"crash_once").unlink()
            os._exit(22)
        if (root/"crash").exists():
            os._exit(23)
        label = f"{Path(page.parent.name).stem} {language} page {number}"
        return label, {"layout_image_size": [400, 500], "page_points": [400, 500],
                       "layout_lines": [[20, 50, 350, 70, label]]}

    P.workers.paddle_page = simulate
    return object()


def incorrect_reply(conn, config, factory, scratch):
    conn.send(("ready", 0.1))
    token, _, page = conn.recv()
    serial, book, _ = token
    if (Path(config.cache)/"wrong_page").exists():
        conn.send((token, {"page": page+1, "text": "wrong page"}))
    else:
        conn.send(((serial-1, book, page), {"page": page, "text": "stale"}))
    conn.close()


class Persistent(unittest.TestCase):
    kind = "SPAWN + MOCK OCR"

    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.native, cls.scan = make_books(Path(temp.name))

    def setUp(self):
        context = open_book(self.scan, "paddle")
        self.backend, self.service = context.__enter__()
        self.addCleanup(context.__exit__, None, None, None)
        self.service.check_engine = lambda *a, **k: ""
        self.root = self.service.paddle_cache_dir
        sample_models(self.root, "eng")
        self.worker = self.service._paddle = P.PaddleWorker(factory=fixture_model)
        self.config = self.service._paddle_profile("eng", False)

    def request(self, number=0):
        return self.worker.recognize(self.config, self.scan, number, "fixture", threading.Event())

    def start(self, number=0, scope="current"):
        result = self.service.start_job(scope, number)
        self.assertTrue(result["ok"], result)

    def finish(self, state="done"):
        until(lambda: not self.service.is_busy())
        status = self.service.job_status()
        self.assertEqual(status["state"], state, status)
        if state == "done":
            self.assertEqual(status["errors"], 0, status)
        return status

    def background(self, number):
        self.service.background_tick(number, 10, True, False)

    def test_lazy_first_load_independent_pages_and_cache_reopen(self):
        self.assertIsNone(self.worker.stats()["pid"])
        self.assertFalse((self.root/"loads").exists())
        for number in [0, 0, 3]:
            self.start(number)
            self.assertEqual(self.finish()["recognized"], 1)
            self.service.attach_book(self.backend._open_book)
            self.assertEqual(self.service._raw_text(number), f"scan eng page {number}")
            self.assertTrue(self.service._layout_file(number).is_file())
        self.assertEqual(len((self.root/"loads").read_text().splitlines()), 1)
        self.assertEqual(self.worker.stats()["reuses"], 2)

    def test_batch_and_separate_current_share_one_model(self):
        self.start(scope="all")
        total = self.finish()["completed"]
        self.assertEqual(total, self.service._book.page_count)
        self.start(4)
        self.finish()
        self.assertEqual(self.worker.stats()["loads"], 1)
        self.assertEqual(self.worker.stats()["reuses"], total)

    def test_simultaneous_calls_return_only_their_own_page(self):
        pages = [4, 2, 0, 3, 5, 1]
        with ThreadPoolExecutor(max_workers=6) as pool:
            rows = list(pool.map(self.request, pages))
        self.assertEqual([r["text"] for r in rows], [f"scan eng page {n}" for n in pages])
        self.assertEqual(self.worker.stats()["starts"], 1)

    def test_rapid_manual_clicks_and_narration_do_not_duplicate(self):
        self.service.set_setting("auto_ocr", True)
        self.service.begin_session()
        (self.root/"hold_page").touch()
        self.start(1)
        until((self.root/"processing1").exists)
        for _ in range(12):
            self.assertFalse(self.service.start_job("current", 0)["ok"])
            self.background(0)
        self.assertIsNone(self.service._bg_task)
        (self.root/"hold_page").unlink()
        self.finish()
        self.assertEqual(self.worker.stats()["requests"], 1)
        self.assertEqual(set(self.service._book.texts), {1})

    def test_cancel_during_initialization_then_fresh_request(self):
        (self.root/"hold_init").touch()
        self.start()
        until((self.root/"loading").exists)
        self.service.cancel_job()
        self.finish("cancelled")
        self.assertFalse(self.service._book.texts)
        self.assertIsNone(self.worker.stats()["pid"])
        (self.root/"hold_init").unlink()
        self.start(2)
        self.finish()
        self.assertEqual(self.worker.stats()["loads"], 1)

    def test_cancel_mid_batch_keeps_only_committed_pages(self):
        (self.root/"hold1").touch()
        self.start(scope="all")
        until((self.root/"processing1").exists)
        scratch = Path(self.worker._scratch.name)
        (scratch/"incomplete.png").touch()
        self.service.cancel_job()
        self.assertEqual(self.finish("cancelled")["completed"], 1)
        self.assertFalse(scratch.exists())
        self.service.attach_book(self.backend._open_book)
        self.assertEqual(set(self.service._book.texts), {0})
        self.assertFalse(self.service._layout_file(1).exists())

    def test_first_crash_retries_only_the_uncommitted_page(self):
        self.start(0)
        self.finish()
        (self.root/"crash_once").touch()
        self.start(3)
        self.assertEqual(self.finish()["recognized"], 1)
        self.assertEqual(self.worker.stats()["retries"], 1)
        self.assertEqual(self.worker.stats()["loads"], 2)
        self.assertEqual(self.service.text_revision, 2)
        self.assertEqual(self.service._raw_text(3), "scan eng page 3")

    def test_repeated_crash_stops_after_one_retry(self):
        (self.root/"crash").touch()
        self.start()
        self.finish("error")
        self.assertEqual(self.worker.stats()["starts"], 2)
        self.assertIsNone(self.worker.stats()["pid"])
        self.assertFalse(self.service._book.texts)

    def test_model_error_is_not_an_infinite_crash_retry(self):
        (self.root/"fail_init").touch()
        self.start()
        self.assertIn("initialization failure", self.finish("error")["message"])
        self.assertEqual(self.worker.stats()["starts"], 1)
        self.assertIsNone(self.worker.stats()["pid"])

    def test_timeout_during_initialization_and_page(self):
        (self.root/"hold_init").touch()
        self.worker._init_timeout = .3
        with self.assertRaisesRegex(OCRError, "initialization timed out"):
            self.request()
        (self.root/"hold_init").unlink()
        self.worker._init_timeout = 20
        self.worker._page_timeout = .4
        (self.root/"hold_page").touch()
        with self.assertRaisesRegex(OCRError, "page timed out"):
            self.request()
        self.assertEqual(self.worker.stats()["timeouts"], 2)
        self.assertIsNone(self.worker.stats()["pid"])

    def test_warm_worker_found_dead_before_next_request(self):
        self.request()
        process = self.worker._process
        process.terminate()
        process.join(5)
        self.assertEqual(self.request(1)["text"], "scan eng page 1")
        self.assertEqual(self.worker.stats()["loads"], 2)

    def test_request_id_and_page_mismatch_never_reach_cache(self):
        self.worker._target = incorrect_reply
        for wrong_page in (False, True):
            if wrong_page:
                (self.root/"wrong_page").touch()
            self.start()
            self.assertIn("mismatched", self.finish("error")["message"])
            self.assertFalse(self.service._book.texts)
            self.assertFalse(self.service._layout_file(0).exists())

    def test_book_replaced_with_same_id_during_request(self):
        (self.root/"hold_page").touch()
        self.start()
        until((self.root/"processing0").exists)
        self.backend._pdf_service.open(self.native)
        self.service.attach_book(dict(self.backend._open_book, path=str(self.native)))
        self.finish("cancelled")
        self.assertFalse(self.service._book.texts)
        (self.root/"hold_page").unlink()
        self.start()
        self.finish()
        self.assertEqual(self.service._raw_text(0), "print eng page 0")

    def test_inflight_pdf_signature_change_rejects_text_and_boxes(self):
        from unittest.mock import patch
        (self.root/"hold_page").touch()
        self.start()
        until((self.root/"processing0").exists)
        changed = list(self.service._book.signature)
        changed[5] = "changed"
        with patch("ocr_logic.pdf_signature", return_value=changed):
            (self.root/"hold_page").unlink()
            self.assertIn("PDF changed", self.finish("error")["message"])
        self.assertFalse(self.service._book.texts)
        self.assertFalse(self.service._layout_file(0).exists())

    def test_changed_page_during_background_does_not_duplicate_results(self):
        self.service.set_setting("auto_ocr", True)
        self.service.begin_session()
        (self.root/"hold_page").touch()
        self.background(0)
        until((self.root/"processing0").exists)
        self.background(1)
        self.service.end_session()
        (self.root/"hold_page").unlink()
        self.service.begin_session()
        self.background(1)
        until(lambda: not self.service.background_status()["active"])
        self.assertEqual(set(self.service._book.texts), {1})
        self.assertFalse(self.service._layout_file(0).exists())

    def test_navigation_cannot_redirect_result_and_new_edit_wins(self):
        (self.root/"hold_page").touch()
        self.start(2)
        until((self.root/"processing2").exists)
        self.backend.set_page(4)
        self.service.edits.save("fixture", self.service._book.signature, 2, "Corrected while running")
        (self.root/"hold_page").unlink()
        self.finish()
        self.assertEqual(self.service.page_text(2), "Corrected while running")
        self.assertTrue(self.service.restore_original(2))
        self.assertEqual(self.service._raw_text(2), "scan eng page 2")
        self.assertNotIn(4, self.service._book.texts)

    def test_language_engine_and_model_updates_retire_old_profile(self):
        sample_models(self.root, "fas")
        self.start()
        self.finish()
        self.service.set_setting("ocr_language", "fas")
        self.start(1)
        self.finish()
        self.assertEqual(self.service._raw_text(1), "scan fas page 1")
        next(self.root.glob("official_models/*arabic*/inference.yml")).write_bytes(b"new")
        self.start(2)
        self.finish()
        self.assertEqual(self.worker.stats()["loads"], 3)
        self.service.set_setting("ocr_engine", "tesseract")
        until(lambda: self.worker.stats()["pid"] is None)

    def test_engine_change_cancels_pending_result(self):
        (self.root/"hold_page").touch()
        self.start()
        until((self.root/"processing0").exists)
        self.service.set_setting("ocr_engine", "tesseract")
        self.finish("cancelled")
        self.assertFalse(self.service._book.texts)

    def test_model_replaced_in_flight_discards_output(self):
        (self.root/"hold_page").touch()
        self.start()
        until((self.root/"processing0").exists)
        next(self.root.glob("official_models/*/inference.yml")).write_bytes(b"changed")
        (self.root/"hold_page").unlink()
        self.assertIn("changed", self.finish("error")["message"])
        self.assertFalse(self.service._book.texts)

    def test_manual_preempts_background_and_releases_old_process(self):
        self.service.set_setting("auto_ocr", True)
        self.service.begin_session()
        (self.root/"hold0").touch()
        self.background(0)
        until((self.root/"processing0").exists)
        pid = self.worker.stats()["pid"]
        self.start(1)
        self.finish()
        self.assertNotIn(pid, [p.pid for p in mp.active_children()])
        self.assertEqual(set(self.service._book.texts), {1})
        self.assertEqual(self.worker.stats()["loads"], 2)

    def test_background_audio_gate_and_reuse_across_sessions(self):
        self.service.set_setting("auto_ocr", True)
        for page in [0, 2]:
            self.service.begin_session()
            self.service.background_tick(page, 0, False, False)
            self.assertFalse(self.service.background_status()["active"])
            self.background(page)
            until(lambda: not self.service.background_status()["active"])
            self.assertIn(page, self.service._book.texts)
            self.service.end_session()
        self.assertEqual(self.worker.stats()["loads"], 1)
        self.assertEqual((self.root/"loads").read_text().split()[-1], "1")

    def test_idle_expiry_releases_then_reloads(self):
        self.worker._idle_seconds = .15
        self.request()
        until(lambda: self.worker.stats()["pid"] is None)
        self.request()
        self.assertEqual(self.worker.stats()["loads"], 2)

    def test_shutdown_mid_request_is_final_and_idempotent(self):
        (self.root/"hold_page").touch()
        self.start()
        until((self.root/"processing0").exists)
        pid = self.worker.stats()["pid"]
        self.service.shutdown()
        self.service.shutdown()
        self.finish("cancelled")
        self.assertNotIn(pid, [p.pid for p in mp.active_children()])
        self.assertIsNone(self.worker.stats()["pid"])
        self.assertFalse(self.service.start_job("current", 0)["ok"])

    def test_many_requests_keep_one_process_and_no_pending_replies(self):
        import weakref
        import gc
        self.request()
        reader = self.worker._reader
        old_timer = weakref.ref(self.worker._timer)
        for i in range(40):
            self.assertEqual(self.request(i % 5)["page"], i % 5)
        until(lambda: old_timer() is None or not old_timer().is_alive())
        gc.collect()
        self.assertIsNone(old_timer())
        self.assertIs(self.worker._reader, reader)
        self.assertTrue(self.worker._replies.empty())
        self.assertEqual(self.worker.stats()["loads"], 1)
        self.service.shutdown()
        self.assertFalse(reader.is_alive())


class LayoutRevision(unittest.TestCase):
    kind = "FIXTURE"

    def test_stale_sidecar_rejected_after_identical_tag_rerun_and_reopen(self):
        from narrator_highlight import PdfWords
        from ocr01.test_regression import layout_fixture
        from smart_pause_geometry import _cache_key, _saved_paddle_layout
        with tempfile.TemporaryDirectory() as tmp:
            _, scan = make_books(Path(tmp))
            with open_book(scan, "paddle") as (backend, ocr):
                ocr._apply_page_result(0, "Original", layout_fixture(), "", "paddle", "eng", False)
                path = ocr._layout_file(0)
                data = path.read_bytes()
                words = PdfWords(backend, scan, ocr)
                self.assertTrue(words._saved_line_boxes(0))
                self.assertTrue(_saved_paddle_layout(ocr, ocr._book, 0))
                key = _cache_key(ocr._book, 0, ocr.page_tag(0))
                ocr._apply_page_result(0, "Replacement", None, "", "paddle", "eng", False)
                self.assertFalse(path.exists())
                path.write_bytes(data)  # simulate a stale file restored after the text commit
                ocr.attach_book(backend._open_book)
                self.assertNotEqual(key, _cache_key(ocr._book, 0, ocr.page_tag(0)))
                self.assertFalse(words._saved_line_boxes(0))
                self.assertIsNone(_saved_paddle_layout(ocr, ocr._book, 0))


class ProductionInputs(unittest.TestCase):
    def test_exact_png_and_pdf_points_at_normal_and_capped_sizes(self):
        import pymupdf as fitz
        from unittest.mock import patch
        with fitz.open() as doc:
            for width, height in ((432, 576), (1200, 360)):
                page = doc.new_page(width=width, height=height)
                page.insert_text((32, 54), "One Million readers.")
                scale = min(240/72, 3200/max(width, height))
                png = page.get_pixmap(matrix=fitz.Matrix(scale, scale), colorspace=fitz.csRGB,
                                      alpha=False, annots=False).tobytes("png")
                with patch("paddle_ocr_engine.recognize_image_png_detailed", return_value=("ok", {})) as predict:
                    _, diag = P.workers.paddle_page(page, page.number, None, "eng", "cache")
                self.assertTrue(predict.call_args.args[0] == png, "Rendered bytes changed")
                self.assertEqual(predict.call_args.kwargs["page_number"], page.number + 1)
                self.assertEqual(diag["page_points"], [width, height])

    def test_incomplete_model_rejected_before_spawn_without_repair(self):
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp)
            partial = cache/"official_models"/"ocr02a_missing_fixture"/"inference.yml"
            partial.parent.mkdir(parents=True)
            partial.write_bytes(b"partial")
            with patch.object(P, "paddle_model_kwargs",
                              return_value={"text_detection_model_name": partial.parent.name}):
                with self.assertRaisesRegex(OCRError, "No complete local"):
                    P.profile("eng", cache, False)
            self.assertEqual(partial.read_bytes(), b"partial")

    kind = "REAL INPUT + MOCK OCR"
