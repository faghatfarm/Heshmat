"""OCR-03 regressions. Independent print expectations live in the original suite."""
from contextlib import redirect_stdout
from io import BytesIO, StringIO
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

from PIL import Image, ImageDraw

import ocr_engine as tess
import paddle_ocr_engine as paddle
from pdf_text import _native_columns
from ocr01.fixtures import make_books, open_book
from ocr01.startup import Startup
from ocr01.test_persistent import fixture_model, sample_models, until


class Paper(unittest.TestCase):
    kind = "REAL LOGIC"

    @staticmethod
    def image(box=None):
        data = BytesIO()
        img = Image.new("L", (360, 480), 255)
        if box:
            ImageDraw.Draw(img).rectangle(box, fill=15)
        img.save(data, format="PNG")
        return data.getvalue()

    def test_uniform_page_needs_no_single_character_fallback(self):
        empty = self.image()
        self.assertEqual(tess.recognize_image_png(empty, "eng", "unused", ""), "")
        self.assertEqual(list(tess._split_horizontal_bands(empty)), [])

    def test_faint_or_isolated_mark_does_not_count_as_blank(self):
        ink = self.image((50, 180, 51, 182))
        self.assertNotEqual(tess._print_rows(ink), [])
        self.assertEqual(len(list(tess._split_horizontal_bands(ink))), 1)
        level = Image.new("L", (30, 30), 255)
        level.putpixel((1, 1), 254)
        data = BytesIO()
        level.save(data, format="PNG")
        self.assertIsNone(tess._print_rows(data.getvalue()))


class Sparse(unittest.TestCase):
    kind = "MOCK OCR"

    def test_disagreeing_sparse_passes_do_not_bypass_recovery(self):
        values = ["one two three", "one two three four", "one two three"] + [""] * 4
        with patch.object(tess, "_run_tesseract_pass", side_effect=values):
            _, covered = tess._recognize_print(Paper.image((5, 5, 80, 14)), "eng", "", "", 10, [(1, 2, 88, 14)])
        self.assertFalse(covered)


class Paragraphs(unittest.TestCase):
    kind = "FIXTURE"

    def test_normal_leading_before_wide_gap_does_not_create_third_paragraph(self):
        boxes = [(5, y, 150, y+10) for y in (10, 25, 40, 55, 87, 102)]
        text = "A\nB\nC\n\nD\n\nE\nF"
        self.assertEqual(tess._reconcile_paragraphs(text, boxes), "A\nB\nC\nD\n\nE\nF")
        self.assertEqual(tess._reconcile_paragraphs(text, boxes[:-1]), text)
        for replacement in [(19, 55, 150, 65), (5, 55, 36, 65)]:
            boxes[3] = replacement
            self.assertEqual(tess._reconcile_paragraphs(text, boxes), text)


class Layout(unittest.TestCase):
    kind = "FIXTURE"

    @staticmethod
    def lines(word="Three separate words"):
        return [dict(text=word+f" {x}-{y}", bbox=(x, y, x+190, y+14))
                for y in (40, 60, 80, 100) for x in (10, 290)]

    def test_left_continues_below_shorter_right_column(self):
        rows = self.lines()[:-1]
        heading = dict(text="Title", bbox=(200, 1, 300, 20))
        foot = dict(text="End", bbox=(230, 129, 290, 140))
        groups = _native_columns([(None, [heading, *rows, foot])], 500)
        self.assertEqual([items for _, items in groups], [[heading], rows[::2], rows[1::2], [foot]])

    def test_right_first_for_persian_columns(self):
        rows = self.lines("متن ستون آزمایشی")
        groups = _native_columns([(None, rows)], 500)
        self.assertEqual([lines for _, lines in groups], [rows[1::2], rows[::2]])

    def test_ambiguous_gutters_or_short_tables_are_not_reordered(self):
        rows = self.lines()
        rows.append(dict(text="spanning line", bbox=(25, 70, 453, 78)))
        for data in (rows, self.lines("ID")[:4], self.lines("")):
            self.assertIsNone(_native_columns([(None, data)], 500))

    def test_positioned_recovery_corrects_same_line_without_moving_it(self):
        main = dict(text="Elephnt family 3", box=(0, 0, 160, 30), confidence=.9, source="full_page")
        retry = dict(text="Elephant family 3", box=(3, 6, 159, 23), confidence=.99, source="content_tile_1")
        kept = paddle._deduplicate_paddle_blocks([main, retry])
        self.assertEqual([(b["text"], b["box"]) for b in kept], [(retry["text"], main["box"])])
        self.assertEqual(main["text"], "Elephnt family 3")
        for diff in (dict(text="Elephant family 7"), dict(text="Elephant, family 3"),
                     dict(box=(3, 35, 159, 52)), dict(box=(200, 6, 355, 23))):
            self.assertEqual(len(paddle._deduplicate_paddle_blocks([main, dict(retry, **diff)])), 2)

    def test_strong_recovery_winner_keeps_its_own_geometry(self):
        main = dict(text="A complete sentence", box=(0, 0, 166, 25), confidence=.6, source="full_page")
        tile = dict(main, box=(3, 1, 164, 23), confidence=.94, source="content_tile_1")
        self.assertEqual(paddle._deduplicate_paddle_blocks([main, tile]), [tile])

    def test_persian_letter_mapping_is_scoped_and_preserves_bounds(self):
        data = dict(rec_texts=["يك Item 12!"], rec_boxes=[[1, 3, 90, 14]])
        for lang, expected in (("eng", "يك Item 12!"), ("fas", "یک Item 12!"), ("fas+eng", "یک Item 12!")):
            block, = paddle._paddle_result_blocks(data, lang, 10, 20)
            self.assertEqual((block["text"], block["box"]), (expected, (11, 23, 100, 34)))


class Diagnostics(unittest.TestCase):
    kind = "REAL LOGIC"

    def test_startup_records_independent_stages_on_failure_and_stops_observer(self):
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaisesRegex(ValueError, "test exception"):
                with redirect_stdout(StringIO()), Startup(folder) as timer:
                    timer.step("test pipeline")
                    raise ValueError("test exception")
            self.assertFalse(timer.thread.is_alive())
            record = Path(folder, f"init-{os.getpid()}.log").read_text(encoding="utf-8")
            self.assertIn("test pipeline", record)
            self.assertIn("process CPU", record)
            self.assertNotIn("test exception", record)


class Lifecycle(unittest.TestCase):
    kind = "SPAWN + MOCK OCR"

    def test_no_model_at_open_and_close_retires_idle_worker(self):
        with tempfile.TemporaryDirectory() as folder:
            _, scan = make_books(folder)
            with open_book(scan, "paddle") as (_, ocr):
                owner = ocr._paddle
                self.assertEqual(owner.stats()["starts"], 0)
                owner._factory = fixture_model
                sample_models(ocr.paddle_cache_dir, "eng")
                cfg = ocr._paddle_profile("eng", False)
                owner.recognize(cfg, scan, 0, "test", threading.Event())
                self.assertIsNotNone(owner.stats()["pid"])
                ocr.attach_book(None)
                until(lambda: owner.stats()["pid"] is None)
                self.assertEqual(owner.stats()["forced"], 0)
