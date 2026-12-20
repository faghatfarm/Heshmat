"""Harness self-checks. No production model or network is needed."""
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from ocr01.quality import distance, normalized, time_calls
from ocr01.report import Report
from ocr01.probe import Timings, offline_paddle


class Harness(unittest.TestCase):
    kind = "HARNESS"

    def test_distance_counts_insertions_deletions_substitutions(self):
        self.assertEqual(distance("kitten", "sitting"), 3)
        self.assertEqual(distance(["hello", "world"], ["hello"]), 1)
        self.assertEqual(distance([], ["ghost"]), 1)
        self.assertNotEqual(normalized("One Million"), normalized("One Million\nOo"))

    def test_cache_miss_is_not_a_hit(self):
        with self.assertRaises(AssertionError):
            time_calls(lambda: "", 3, "expected")

    def test_observer_preserves_results_and_errors(self):
        original = object()
        probe = Timings()
        obj = SimpleNamespace(work=lambda x: original if x else 1/0)
        probe.observe(obj, "work", "sample")
        self.assertIs(obj.work(True), original)
        with self.assertRaises(ZeroDivisionError):
            obj.work(False)
        self.assertEqual([x[-1] for x in probe.take()], [True, False])
        self.assertEqual(probe.take(), [])

    def test_summary_never_masks_failure_or_skip(self):
        with tempfile.TemporaryDirectory() as tmp:
            report = Report(Path(tmp)/"test.txt")
            report.add("SKIP", "MOCK", "unavailable")
            self.assertEqual(report.save(True), 3)
            report.add("FAIL", "MOCK", "unwanted text")
            self.assertEqual(report.save(True), 1)
            report.add("ERROR", "MOCK", "incomplete")
            self.assertEqual(report.save(True), 2)

    def test_lazy_crop_timer_excludes_time_spent_in_consumer(self):
        bands = SimpleNamespace(_split_horizontal_bands=lambda: iter([1, 2]))
        probe = Timings()
        probe.observe_bands(bands)
        with patch("ocr01.probe.time.perf_counter", side_effect=[1, 1.01, 3, 3.02, 4]):
            self.assertEqual(list(bands._split_horizontal_bands()), [1, 2])
        self.assertAlmostEqual(sum(ms for _, ms, _ in probe.take()), 30)


class SimulatedPredictors(unittest.TestCase):
    kind = "MOCK OCR"

    def test_paddle_guard_rejects_missing_files_and_network(self):
        import paddle_ocr_engine as paddle
        engine = SimpleNamespace(paddle_model_kwargs=paddle.paddle_model_kwargs,
                                 _paddlex_model_dir_is_complete=lambda folder: True)
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ), patch("sys.addaudithook") as hook:
            offline_paddle(engine, "eng", tmp)
            opts = engine.paddle_model_kwargs("eng")
            for role in ("detection", "recognition"):
                key = "text_" + role + "_model_"
                self.assertEqual(Path(opts[key+"dir"]), Path(tmp)/"official_models"/opts[key+"name"])
            with self.assertRaises(OSError):
                hook.call_args.args[0]("socket.connect", ())
            engine._paddlex_model_dir_is_complete = lambda folder: False
            with self.assertRaises(FileNotFoundError):
                engine.paddle_model_kwargs("eng")

    def test_distinct_nested_predictor_timings(self):
        class Predictor:
            def process(self, value):
                return value
        det, rec = Predictor(), Predictor()
        pipeline = SimpleNamespace(paddlex_pipeline=SimpleNamespace(
            _pipeline=SimpleNamespace(text_det_model=det, text_rec_model=rec)))
        probe = Timings()
        probe.bind_predictors(pipeline)
        self.assertEqual(rec.process(det.process("abc")), "abc")
        self.assertEqual([x[0] for x in probe.take()], ["detection", "recognition"])

    def test_incomplete_models_are_skipped_without_loading(self):
        import ocr01.benchmark as bench
        with tempfile.TemporaryDirectory() as tmp, \
             patch.object(bench.paddle, "_paddlex_model_dir_is_complete", return_value=False), \
             patch.object(bench.paddle, "create_paddle_ocr") as load:
            reason = bench.prepare_paddle("eng", Path(tmp), Report(Path(tmp)/"log.txt"))
            self.assertIn("No complete local", reason)
            load.assert_not_called()
