"""OCR-01 quality contracts. A violated contract is a failure even on the first run."""
import re
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pymupdf as fitz

import ocr_logic as logic
import paddle_ocr_engine as paddle
from narrator import SAMPLE_RATE
from narrator_highlight import HighlightTracker, PdfWords, parse_tesseract_tsv
from narrator_service import NarratorService
from ocr_engine import clean_ocr_text
from page_text_service import PageTextService
from smart_pause import build_narration_segments, repair_pdf_line_end_hyphenation
from smart_pause_geometry import add_geometry_paragraph_breaks, narration_page_text
from ocr01.fixtures import (BODY, EXPECTED, LEFT, RIGHT, close_box, make_books, open_book,
                            reference_box)


def ordered(text):
    """Check all twelve line starts in logical order even if punctuation varies."""
    anchors = [line.split()[0].casefold() for line in LEFT + RIGHT]
    return [w for w in re.findall(r"\w+", text.casefold()) if w in anchors] == anchors


def layout_fixture():
    return {"layout_image_size": [864, 1152], "page_points": [432, 576],
            "layout_lines": [[64, 80 + i*36, 684, 106 + i*36, line]
                             for i, line in enumerate(BODY)]}


class Contracts(unittest.TestCase):
    kind = "REAL LOGIC"

    def test_persian_english_cleanup_and_boundaries(self):
        self.assertEqual(clean_ocr_text("\ufeff  متن کتاب \r\n\r\n\r\nChapter One\x00\x0c"),
                         "متن کتاب\n\nChapter One")

    def test_select_missing_partial_changed_engine_and_language(self):
        tag = logic.ocr_cache_tag("tesseract", "eng")
        tags = {"0": tag, "1": tag+"|partial", "2": logic.ocr_cache_tag("paddle", "eng"),
                "3": logic.ocr_cache_tag("tesseract", "fas"), "4": logic.NATIVE_MANUAL_SOURCE_TAG}
        pages = [(i, EXPECTED[0]) for i in range(5)]
        self.assertEqual(logic.select_pdf_ocr_pages(6, pages, tags, "eng", engine="tesseract"),
                         [1, 2, 3, 5])

    def test_background_buffer_pause_and_no_retry_loop(self):
        ready = logic.should_start_background_ocr
        self.assertFalse(ready(0))
        self.assertTrue(ready(9))
        self.assertTrue(ready(0, waiting_for_page=True))
        self.assertFalse(ready(9, waiting_for_page=True, paused=True))
        needs = logic.auto_ocr_page_needs_processing
        partial = logic.ocr_cache_tag("paddle", "eng") + "|partial"
        self.assertTrue(needs("abc", partial, False, "paddle", "eng"))
        self.assertFalse(needs("abc", partial, True, "paddle", "eng"))
        self.assertFalse(needs("my edit", logic.PAGE_EDITED_SOURCE_TAG, False, "paddle", "eng"))

    def test_join_discretionary_hyphen_keep_compound(self):
        for raw, wanted in [("EMO-\ntional", "emotional"), ("emo\u00ad\ntional", "emotional"),
                            ("well-\nknown", "well-known"), ("long-\nterm", "long-term")]:
            self.assertEqual(repair_pdf_line_end_hyphenation(raw).lower(), wanted)

    def test_smart_pause_heading_paragraph_and_disabled(self):
        text = "CHAPTER ONE\n\n" + BODY[0] + "\n\n" + BODY[4]
        chunks, pages, cues = build_narration_segments([(0, text)], settings={
            "heading_pause_seconds": .8, "paragraph_pause_seconds": .4})
        self.assertEqual(chunks, ["CHAPTER ONE", BODY[0], BODY[4]])
        self.assertEqual(pages, [0, 0, 0])
        self.assertEqual([c["pause_after"] for c in cues], [.8, .4, 0])
        silent = build_narration_segments([(0, text)], settings={"smart_pauses_enabled": False})
        self.assertEqual(silent[0], chunks)
        self.assertTrue(all(c["pause_before"] == c["pause_after"] == 0 for c in silent[2]))


class LayoutFixtures(unittest.TestCase):
    kind = "FIXTURE"

    def test_tsv_word_box_normalization_and_line_identity(self):
        words = parse_tesseract_tsv("bad row\n5\t1\t3\t4\t2\t1\t100\t40\t60\t20\t97\tMillion\n"
                                    "5\t1\t3\t4\t3\t1\t100\t70\t20\t20\t95\tnew", 400, 200)
        self.assertEqual(words[0][0:2], ("Million", (.25, .20, .40, .30)))
        self.assertNotEqual(words[0][2], words[1][2])

    def test_rtl_and_ltr_word_boxes(self):
        data = logic.layout_words_from_diagnostic({
            "layout_lines": [[20, 50, 180, 90, "سلام دنیا"], [20, 100, 180, 140, "Hello world"]],
            "layout_image_size": [200, 300], "page_points": [100, 150]})
        a, b, c, d = data["raw"]
        self.assertEqual([w[4] for w in (a, b, c, d)], ["سلام", "دنیا", "Hello", "world"])
        self.assertGreaterEqual(a[0], b[2])
        self.assertLessEqual(c[2], d[0])
        self.assertEqual([a[1], d[3]], [25, 70])

    def test_paddle_two_columns_shuffled_boxes(self):
        blocks = [{"box": (x, 50 + 24*i, x+210, 66 + 24*i), "text": text, "score": .99}
                  for i, pair in enumerate(zip(LEFT, RIGHT))
                  for x, text in zip((25, 300), pair)]
        result = paddle._layout_paddle_blocks(blocks[::-1], "eng", page_size=(540, 648))
        self.assertTrue(ordered(result), result)
        self.assertEqual(" ".join(result.split()), EXPECTED[3])

    def test_overlap_recovery_keeps_distant_repetitions(self):
        blocks = [{"text": BODY[0], "score": .95, "box": (10, y, 300, y+20)}
                  for y in [10, 11, 130]]
        self.assertEqual(len(paddle._deduplicate_paddle_blocks(blocks)), 2)

    def test_geometry_inserts_only_real_paragraph_break(self):
        lines = [{"tokens": s.split(), "text": s, "box": [30, y, 393, y+14]}
                 for s, y in zip(BODY, (40, 58, 76, 94, 135, 153, 171, 189))]
        layout = {"lines": lines, "page_w": 432, "page_h": 576}
        result = add_geometry_paragraph_breaks(EXPECTED[0], layout)
        self.assertEqual(result, " ".join(BODY[:4]) + "\n\n" + " ".join(BODY[4:]))
        self.assertEqual(add_geometry_paragraph_breaks(result, layout), result)


class PDFCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.folder = Path(temp.name)
        cls.native, cls.scan = make_books(cls.folder)


class NativePDF(PDFCase):
    kind = "REAL PDF"

    def test_no_hidden_text_in_scan(self):
        with open_book(self.scan) as (_, ocr):
            self.assertEqual(ocr.native_text(0).strip(), "")
            self.assertEqual(ocr.page_source(0)["kind"], "empty")

    def test_native_paragraph_order(self):
        with open_book(self.native) as (_, ocr):
            paragraphs = ocr.page_text(0).split("\n\n")
            self.assertEqual([" ".join(p.split()) for p in paragraphs],
                             [" ".join(BODY[:4]), " ".join(BODY[4:])])

    def test_native_two_column_reading_order(self):
        with open_book(self.native) as (_, ocr):
            text = ocr.page_text(3)
            self.assertTrue(ordered(text), "Native text interleaves or loses left/right lines")

    def test_hyphenated_highlight_stays_on_both_lines(self):
        with open_book(self.native) as (backend, ocr):
            raw = ocr.page_text(4)
            self.assertIn("emo-\n", raw)
            text = repair_pdf_line_end_hyphenation(raw)
            self.assertIn("well-known", text)
            start = text.index("emotional")
            h = HighlightTracker(PdfWords(backend, self.native, ocr))
            h.add(0, text, 4)
            rects = h.locate(0, start, start+9)["rects"]
            self.assertEqual(len(rects), 2)
            self.assertLess(rects[0][1], rects[1][1])
            self.assertEqual(ocr.page_text(4), raw)

    def test_timed_highlight_prefix_and_word_coordinates(self):
        with open_book(self.native) as (backend, ocr):
            tracker = HighlightTracker(PdfWords(backend, self.native, ocr))
            tracker.add(0, BODY[0], 0)
            sheet = tracker.timed_layout(0, [[[0, 50, 0, 3]]], [[75, 235, 4, 11], [260, 440, 12, 19]])
            self.assertEqual(sheet["prefix"][0][:3], [0, 50, 0])
            self.assertEqual([cue[:3] for cue in sheet["cues"]], [[75, 235, 0], [260, 440, 0]])
            for cue, token in zip(sheet["cues"], ["Million", "readers"]):
                self.assertTrue(close_box(cue[4][0], reference_box(self.native, token), .001))
            self.assertEqual(sheet["sources"], [[(0, 0)], [(0, 1)], [(0, 2)]])

    def test_highlight_does_not_span_column_gutter(self):
        with open_book(self.native) as (backend, ocr):
            tracker = HighlightTracker(PdfWords(backend, self.native, ocr))
            tracker.add(0, EXPECTED[3], 3)
            left = tracker.locate(0, 0, 5)["rects"]
            start = EXPECTED[3].index("Garden")
            right = tracker.locate(0, start, start+6)["rects"]
            self.assertTrue(left and right)
            self.assertLess(left[0][2], .5)
            self.assertGreater(right[0][0], .5)

    def test_editor_save_reopen_restore_and_source_priority(self):
        with open_book(self.native) as (backend, ocr):
            edit = PageTextService(backend, ocr)
            self.assertEqual(edit.load("fixture", 0)["kind"], "native")
            self.assertTrue(edit.save("fixture", 0, "My new text.")["ok"])
            ocr.attach_book(backend._open_book)
            self.assertEqual(edit.load("fixture", 0)["kind"], "edited")
            self.assertEqual(narration_page_text(ocr, 0), "My new text.")
            self.assertTrue(edit.restore("fixture", 0)["ok"])
            self.assertEqual(ocr.page_text(0), ocr.native_text(0))


class CachedOCR(PDFCase):
    kind = "FIXTURE"

    def test_background_result_respects_edit_and_restore_uses_ocr(self):
        with open_book(self.scan) as (backend, ocr):
            editor = PageTextService(backend, ocr)
            editor.load("fixture", 0)
            edited = "A hand corrected sentence."
            self.assertTrue(editor.save("fixture", 0, edited)["ok"])
            ocr._apply_page_result(0, EXPECTED[0], layout_fixture(), "", "paddle", "eng", True)
            ocr.attach_book(backend._open_book)
            self.assertEqual(narration_page_text(ocr, 0), edited)
            self.assertEqual(ocr.page_source(0)["kind"], "edited")
            self.assertTrue(editor.restore("fixture", 0)["ok"])
            self.assertEqual(ocr.page_source(0)["kind"], "ocr")
            self.assertEqual(ocr.page_text(0), EXPECTED[0])

    def test_old_geometry_not_reused_after_replacement(self):
        with open_book(self.scan) as (backend, ocr):
            ocr._apply_page_result(0, EXPECTED[0], layout_fixture(), "", "paddle", "eng", False)
            self.assertTrue(PdfWords(backend, self.scan, ocr)._saved_line_boxes(0))
            ocr._apply_page_result(0, "New unrelated text.", None, "", "tesseract", "eng", False)
            self.assertEqual(ocr._raw_text(0), "New unrelated text.")
            stale = PdfWords(backend, self.scan, ocr)._saved_line_boxes(0)
            self.assertFalse(bool(stale), "Old Paddle coordinates still available after replacing the OCR result")

    def test_pdf_replacement_rejects_stale_text_and_edits(self):
        with open_book(self.scan) as (backend, ocr):
            ocr._apply_page_result(0, EXPECTED[0], None, "", "tesseract", "eng", False)
            ocr.edits.save("fixture", ocr._book.signature, 0, "My text")
            backend._pdf_service.open(self.native)
            ocr.attach_book(dict(backend._open_book, path=str(self.native)))
            self.assertFalse(ocr.is_page_edited(0))
            self.assertEqual(ocr.page_source(0)["kind"], "native")

    def test_failed_ocr_does_not_erase_text(self):
        with open_book(self.scan) as (_, ocr):
            ocr._apply_page_result(0, EXPECTED[0], None, "", "tesseract", "eng", False)
            ocr._apply_page_result(0, "", None, "Engine failed", "tesseract", "eng", False)
            self.assertEqual(ocr.page_text(0), EXPECTED[0])

    def test_edit_elsewhere_preserves_million_and_new_word_stays_unmapped(self):
        with open_book(self.native) as (backend, ocr):
            ocr._apply_page_result(0, EXPECTED[0], None, "", "tesseract", "eng", False)
            edited = EXPECTED[0].replace("garden.", "garden today.")
            ocr.edits.save("fixture", ocr._book.signature, 0, edited)
            tracker = HighlightTracker(PdfWords(backend, self.native, ocr))
            tracker.add(0, edited, 0)
            i = edited.index("today")
            self.assertFalse(tracker.locate(0, i, i+5)["rects"])
            sheet = tracker.timed_layout(0, [], [[10, 20, 4, 11]])
            self.assertTrue(close_box(sheet["cues"][0][4][0], reference_box(self.native, "Million")))


class SilentOutput:
    def __init__(self, queue):
        self.queue = queue

    def start(self):
        pass

    def stop(self):
        pass


class Narration(PDFCase):
    kind = "FIXTURE + MOCK AUDIO"

    def test_edited_ocr_pdf_pause_seek_and_word_sync(self):
        # Native geometry with a supplied OCR cache. Also exercised on real OCR in quality.py.
        path = self.folder/"one.pdf"
        with fitz.open(self.native) as doc:
            doc.select([0])
            doc.save(path)
        self.check_sync(path, self.native, EXPECTED[0], None)

    def check_sync(self, path, master, text, diagnostic, engine="tesseract", lang="eng",
                   command="", tessdata=None):
        spoken = []

        def synth(text, voice, speed):
            spoken.append(text)
            tokens = text.split()
            marks = [(.05 + .5*i, .4, token.strip(".")) for i, token in enumerate(tokens)]
            return np.full(len(tokens)*SAMPLE_RATE//2, .2, np.float32), SAMPLE_RATE, marks

        with open_book(path, engine, lang, command, tessdata) as (backend, ocr):
            ocr._apply_page_result(0, text, diagnostic, "", engine, lang, False)
            self.assertTrue(" ".join(ocr.page_text(0).split()).startswith(" ".join(BODY[:3])),
                            "First three OCR lines differ from the printed source before the edit")
            edited = " ".join(ocr.page_text(0).split())[:len(" ".join(BODY[:3]))].replace("friends", "guests")
            ocr.edits.save("fixture", ocr._book.signature, 0, edited)
            svc = NarratorService(backend, synth, SilentOutput, ocr=ocr)
            try:
                self.assertTrue(svc.play(0)["ok"])
                q = svc._session.queue
                deadline = time.monotonic() + 8
                while sum(len(chunk.samples) for chunk in q.chunks) < SAMPLE_RATE * 9:
                    if time.monotonic() > deadline:
                        self.fail("Audio queue did not fill")
                    time.sleep(.02)
                self.assertEqual(" ".join(spoken), edited)
                q.read(int(.75*SAMPLE_RATE))
                first = svc.position()
                deadline = time.monotonic()+155
                while first.get("pending") and time.monotonic() < deadline:
                    time.sleep(.025)
                    first = svc.position()
                self.assertTrue(first.get("rects"), "No coordinates for Million after editing")
                self.assertTrue(close_box(first["rects"][0], reference_box(master, "Million")))
                self.assertTrue(0 < first["progress"] < 1)
                frame = svc.highlight_frame()
                self.assertEqual(frame["seek"], first["seek"])
                self.assertTrue(close_box(frame["layout"]["cues"][1][4][0], reference_box(master, "Million")))
                self.assertNotIn("layout", svc.highlight_frame(frame["sheet"]))
                self.assertEqual(svc.toggle_pause()["state"], "paused")
                self.assertAlmostEqual(svc.seek(7)["moved"], 7)
                later = svc.position()
                self.assertTrue(later["paused"])
                self.assertEqual(later["seek"], first["seek"]+1)
                self.assertEqual(svc.highlight_frame()["seek"], later["seek"])
                token = edited.split()[15]
                self.assertTrue(later.get("rects"), "No highlight after +7 seconds")
                self.assertTrue(close_box(later["rects"][0], reference_box(master, token)))
                self.assertAlmostEqual(svc.seek(-7)["moved"], -7)
                self.assertEqual(svc.position()["rects"], first["rects"])
                self.assertEqual(svc.highlight_frame()["seek"], first["seek"]+2)
                self.assertEqual(svc.toggle_pause()["state"], "playing")
                editor = PageTextService(backend, ocr, svc)
                self.assertEqual(editor.restore("fixture", 0)["reason"], "narrating")
                self.assertTrue(svc.is_active())
                self.assertTrue(editor.restore("fixture", 0, stop_narration=True)["ok"])
                self.assertFalse(svc.is_active())
                self.assertEqual(ocr._raw_text(0), text.strip())
            finally:
                svc.stop()
            self.assertFalse(svc.position()["active"])


class MockRecovery(unittest.TestCase):
    kind = "MOCK OCR"

    def test_successful_first_pass_survives_failed_retries(self):
        import ocr_engine as engine
        with patch.object(engine, "_run_tesseract_pass", side_effect=["Short title"] + [
                engine.OCRError("retry failed") for _ in range(4)]) as call, \
             patch.object(engine, "remove_horizontal_underlines_png", return_value=(b"", {})), \
             patch.object(engine, "_enhance_png_for_ocr", return_value=b""):
            self.assertEqual(engine.recognize_image_png(b"", "eng", "", ""), "Short title")
            self.assertGreater(call.call_count, 1)


class AdaptiveRecovery(unittest.TestCase):
    """Real pixel checks. Synthetic box metadata, no model inference."""
    kind = "FIXTURE"

    @staticmethod
    def image(mark=None):
        from io import BytesIO
        from PIL import Image, ImageDraw
        image = Image.new("L", (500, 900), 255)
        draw = ImageDraw.Draw(image)
        blocks = []
        for y in (70, 110, 150, 320, 360):
            draw.rectangle((30, y, 412, y+18), fill=0)
            blocks.append(dict(text="A complete line of body text for the sample page.",
                               confidence=.996, box=(27, y-3, 416, y+22)))
        if mark:
            image.putpixel(mark, 254)
        buf = BytesIO()
        image.save(buf, format="PNG")
        return buf.getvalue(), blocks

    def covered(self, data, blocks, strategy="top_to_bottom"):
        return paddle._covered_paragraph_gap(
            data, blocks, {"layout_strategy": strategy}, 5)

    def test_isolated_bands_with_verified_blank_gap(self):
        self.assertTrue(self.covered(*self.image()))

    def test_faint_ink_in_gap_or_margins_preserves_recovery(self):
        for mark in [(70, 225), (0, 0), (499, 899), (490, 114)]:
            with self.subTest(mark=mark):
                self.assertFalse(self.covered(*self.image(mark)))

    def test_uncertain_geometry_or_confidence_preserves_recovery(self):
        data, blocks = self.image()
        self.assertFalse(self.covered(data, blocks, "two_columns"))
        self.assertFalse(self.covered(data, blocks[:-1]))
        self.assertFalse(self.covered(b"unreadable", blocks))
        for change in (dict(confidence=None), dict(confidence=.8), dict(confidence=float("nan")),
                       dict(text="یک نمونه"), dict(box=None), dict(box=(28, 60, 410, 92))):
            with self.subTest(change=change):
                self.assertFalse(self.covered(data, [dict(blocks[0], **change), *blocks[1:]]))

    def test_omit_only_uniform_light_crops_and_keep_original_offsets(self):
        from io import BytesIO
        from PIL import Image
        def tiles(mark, level=255):
            img = Image.new("L", (510, 940), level)
            if mark:
                img.putpixel(mark, level-1)
            buf = BytesIO()
            img.save(buf, format="PNG")
            return (paddle._make_recovery_tiles(buf.getvalue()),
                    paddle._make_recovery_tiles(buf.getvalue(), omit_blank=True))
        before, after = tiles(None)
        self.assertEqual(len(before), 2)
        self.assertEqual(after, [])
        for mark, keep in [((0, 5), [0]), ((505, 910), [1]), ((215, 475), [0, 1])]:
            before, after = tiles(mark)
            self.assertEqual(after, [before[i] for i in keep])
        self.assertEqual(len(tiles(None, 180)[1]), 2)


class AdaptiveRouting(unittest.TestCase):
    """Simulated primary predictions to verify fallback routing."""
    kind = "MOCK OCR"

    def test_only_a_gap_can_use_the_paragraph_shortcut(self):
        data, blocks = AdaptiveRecovery.image()
        for case in ("gap", "underline", "dark", "missing_top", "persian", "mixed",
                     "short", "failed", "preprocessing_fallback", "low_score"):
            with self.subTest(case=case):
                prep = dict(dark_background_inverted=case=="dark", preprocess_seconds=0,
                            preprocess_status=("fallback_original" if case=="preprocessing_fallback"
                                               else "no_horizontal_underlines_found"),
                            underline_segments_removed=int(case=="underline"))
                lang = {"persian":"fas", "mixed":"fas+eng"}.get(case, "eng")
                rows = blocks[:3] if case=="short" else blocks
                if case=="missing_top":
                    rows = [dict(b, box=(27, y, 416, y+25)) for b,y in zip(blocks,[230,270,310,500,540])]
                if case=="low_score":
                    rows = [dict(b, text="word") for b in rows]
                with patch.object(paddle, "prepare_paddle_fast_input", return_value=(data, prep)), \
                     patch.object(paddle, "_run_predict", side_effect=RuntimeError("test") if case=="failed" else None), \
                     patch.object(paddle, "_paddle_result_blocks", return_value=rows), \
                     patch.object(paddle, "_find_ink_content_bounds", return_value=(0, 0, 500, 900)), \
                     patch.object(paddle, "_make_recovery_tiles", return_value=[]) as recovery:
                    _, diag = paddle.recognize_image_png_detailed(data, object(), lang)
                self.assertEqual(recovery.called, case!="gap")
                self.assertEqual(diag["verified_paragraph_gap"], case=="gap")
