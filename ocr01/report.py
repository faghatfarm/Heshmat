"""A single, shareable UTF-8 report. Checkpoints survive worker crashes."""
from collections import Counter
import os
from pathlib import Path
import re
import sys
import tempfile
import time
import traceback
import unittest


def clean(value):
    text = str(value)
    for folder in (Path(__file__).resolve().parents[1], Path(tempfile.gettempdir()),
                   Path(sys.prefix), Path.home()):
        if len(str(folder)) > 3:
            text = re.sub(re.escape(str(folder)), "<local>", text, flags=re.I)
    text = re.sub(r"(?:[a-zA-Z]:[\\/]|/)(?:Users|home)[\\/][^\\/\r\n]+", "<home>", text, flags=re.I)
    return text


def problem(exc):
    trace = traceback.extract_tb(exc.__traceback__)
    where = " > ".join(f"{Path(frame.filename).name}:{frame.lineno}" for frame in trace[-4:])
    return f"{type(exc).__name__} {str(exc)[:400]} [{where}]"


class Report:
    def __init__(self, path):
        self.path = Path(path)
        self.started = time.perf_counter()
        self.details, self.results, self.summary = [], [], []
        self.line("Started " + time.strftime("%Y-%m-%d %H:%M:%S %z"))
        self.save()

    def line(self, message):
        self.details.append(clean(message))

    def progress(self, message):
        print(clean(message), flush=True)
        self.line("\n" + message)
        self.save()

    def bar(self, label, completed, total):
        if total:
            ticks = 16 * completed // total
            print(f"    [{'#'*ticks}{'-'*(16-ticks)}] {completed}/{total} done  |  {label}", flush=True)

    def heartbeat(self, label, started):
        now = time.perf_counter()
        if now - max(started, getattr(self, "_last", 0)) >= 8:
            print(f"    {label}  |  {now-started:.0f} s elapsed", flush=True)
            self._last = now

    def add(self, status, kind, name, reason=""):
        self.results.append((status, kind, clean(name), clean(reason).strip().replace("\n", " ")[:480]))

    def check(self, condition, kind, name, failure):
        self.add("PASS" if condition else "FAIL", kind, name, "" if condition else failure)

    def save(self, final=False):
        counts = Counter(item[0] for item in self.results)
        if not final:
            state = "IN PROGRESS / INCOMPLETE"
        elif counts["ERROR"]:
            state = "ERRORS - review incomplete coverage"
        elif counts["FAIL"]:
            state = "CHECKS FAILED - review findings"
        elif counts["SKIP"]:
            state = "PARTIAL - review untested items"
        else:
            state = "COMPLETED"
        rows = ["HESHMAT    /    OCR-03    /    Diagnostics, accuracy and worker reuse",
                "="*78, state, "    ".join(f"{k} {counts[k]}" for k in ("PASS", "FAIL", "ERROR", "SKIP")) +
                f"    wall {time.perf_counter()-self.started:.1f} s",
                "Only generated PDF pages. No user books, screenshots, voice calls or downloads of models.",
                "", "BENCHMARK SUMMARY   /   real OCR only", "-"*78]
        rows.extend(self.summary or ["No completed OCR comparison yet."])
        rows.extend(["", "FINDINGS AND COVERAGE GAPS", "-"*78])
        def result_line(item):
            status, kind, name, reason = item
            return f"{status:5} [{kind}] {name}" + (f"  |  {reason}" if reason else "")
        rows.extend([result_line(r) for r in self.results if r[0] != "PASS"] or ["No failed or skipped checks recorded."])
        rows.extend(["", "HOW TO READ THIS REPORT", "-"*78,
            "Windows OCR-01 reference 2026-12-16   90 PASS   8 FAIL   0 ERROR   0 SKIP.",
            "Reference Paddle/eng (ms)   init 6348.2   batch cold 18940.7   warm 12386.6",
            "                          current 19571.3   background cold 21006.4   warm 14507.6.",
            "Windows OCR-02B reference 2026-12-27   161 PASS   7 FAIL   0 ERROR   0 SKIP.",
            "Paddle/eng (ms) first batch init 45206, current init 6115, current cold 13980, warm 6492.",
            "02B labels identify recovery measurements. 02A labels identify the service reuse series.",
            "Startup samples show Python locations, not proof of a particular OS or disk bottleneck.",
            "Original checks remain enabled. Totals include the new worker and geometry checks.",
            "SPAWN + MOCK OCR = real worker lifecycle with fake predictions. REAL OCR 02A uses Paddle.",
            "02A repeats are separate service requests. Background switches to its own CPU profile.",
            "Idle RSS sampled 250 ms after work. Growth is descriptive, not a long-term leak verdict.",
            "REAL OCR = installed engines on raster-only PDFs. REAL PDF / LOGIC = actual product code.",
            "FIXTURE = supplied OCR text, boxes or metadata. MOCK = replaced engine or audio output.",
            "FAIL = unmet expectation, including existing defects. ERROR = test/engine could not finish.",
            "SKIP = unavailable prerequisite. Neither SKIP nor MOCK demonstrates real model accuracy.",
            "Cold = fresh spawned process to first page result. OS file caches are not flushed.",
            "Warm = same page, same live worker, full recognition again. Tesseract starts a new CLI per pass.",
            "Cache = actual local OCR store reads after save; never counted as a recognition pass.",
            "Wall timings overlap. Do not sum nested stages. Cold includes probe setup and import overhead.",
            "RSS = sampled resident memory. Tree sums simultaneous RSS, possibly including shared pages twice.",
            "CPU = user + kernel process time; 100% = one logical core. Peaks and child CPU are sampled",
            "at about 25 ms and can miss brief processes. Last child samples are lower-bound estimates.",
            "Near-zero cached timings are subject to clock resolution. Reported times exclude GUI latency.",
            "Accuracy uses explicit print masters, not previously observed OCR output. CER/WER use edit",
            "distance after whitespace normalization (case and punctuation retained). Blank must stay empty.",
            "No live audio, network TTS, speaker/device timing, WebView painting or GUI clicks are tested.",
            "", "MEASUREMENTS", "-"*78, *self.details, "", "ALL CHECKS", "-"*78])
        rows.extend(result_line(item) for item in self.results)
        temp = self.path.with_suffix(".partial")
        temp.write_text(clean("\n".join(rows))+"\n", encoding="utf-8-sig")
        os.replace(temp, self.path)
        return 2 if counts["ERROR"] else 1 if counts["FAIL"] else 3 if counts["SKIP"] else 0


class Results(unittest.TestResult):
    """Preserve the distinction between an assertion, an error and a skip."""
    def __init__(self, report, default_kind="FIXTURE", *, group="", total=0):
        super().__init__()
        self.report, self.default = report, default_kind
        self.group, self.total = group, total

    def stopTest(self, test):
        super().stopTest(test)
        if self.total and (self.testsRun == self.total or self.testsRun % 4 == 0):
            self.report.bar(self.group, self.testsRun, self.total)

    def record(self, test, status, reason=""):
        self.report.add(status, getattr(test, "kind", self.default),
                        test.id().split(".")[-1].removeprefix("test_").replace("_", " "), reason)

    def addSuccess(self, test):
        super().addSuccess(test)
        self.record(test, "PASS")

    def addFailure(self, test, err):
        super().addFailure(test, err)
        self.record(test, "FAIL", problem(err[1]))

    def addError(self, test, err):
        super().addError(test, err)
        self.record(test, "ERROR", problem(err[1]))

    def addSkip(self, test, reason):
        super().addSkip(test, reason)
        self.record(test, "SKIP", reason)

    def addSubTest(self, test, subtest, err):
        super().addSubTest(test, subtest, err)
        if err:
            self.record(subtest, "FAIL" if issubclass(err[0], AssertionError) else "ERROR", problem(err[1]))
