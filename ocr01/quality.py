"""Text oracles and post-OCR timings. Cache reads must be genuine and byte-for-byte stable."""
import re
import statistics
import time
import unicodedata
from pathlib import Path

import pymupdf as fitz

from narrator_highlight import HighlightTracker, PdfWords
from ocr_service import OcrService
from smart_pause import build_narration_segments, repair_pdf_line_end_hyphenation
from smart_pause_geometry import narration_page_text
from ocr01.fixtures import BODY, EXPECTED, NAMES, close_box, reference_box, open_book
from ocr01.resources import stage
from ocr01.test_regression import Narration, ordered


def normalized(text):
    return " ".join(unicodedata.normalize("NFC", text).split())


def distance(a, b):
    """Levenshtein edits, defined for words as well as characters."""
    if a == b:
        return 0
    prev = list(range(len(b)+1))
    for i, x in enumerate(a, 1):
        curr = [i]
        for j, y in enumerate(b, 1):
            curr.append(min(prev[j]+1, curr[-1]+1, prev[j-1]+(x != y)))
        prev = curr
    return prev[-1]


def accuracy(report, title, rows):
    seen = set()
    for row in rows:
        number = row["page"]
        if row["error"] or number in seen:
            continue
        seen.add(number)
        want, got = normalized(EXPECTED[number]), normalized(row["text"])
        name = f"{title} {NAMES[number]}"
        if want:
            cer = distance(want, got)/len(want)
            wer = distance(want.split(), got.split())/len(want.split())
            diff = f"CER {cer:.2%}  WER {wer:.2%}"
        else:
            diff = f"expected zero characters, got {len(got)}"
        report.line(f"  {name}: {diff}")
        if want != got:
            report.line("    expected: " + repr(want) + "\n    observed: " + repr(got[:650]))
        report.check(want == got, "REAL OCR", name+" text", diff)
        if number == 3:
            report.check(ordered(got), "REAL OCR", name+" order", "Missing or interleaved column anchors")
        if number == 4:
            joined = repair_pdf_line_end_hyphenation(row["text"])
            report.check("emotional" in joined and "well-known" in joined, "REAL OCR", name+" speech",
                         "Expected emotional and well-known after speech repair")


def time_calls(func, count, expected):
    samples = []
    for _ in range(count):
        start = time.perf_counter_ns()
        actual = func()
        samples.append((time.perf_counter_ns()-start)/1e6)
        if actual != expected:
            raise AssertionError("Cache miss or text changed; comparison rejected")
    return statistics.median(samples)


def cache_and_geometry(report, config, row, native):
    engine, lang = config["engine"], config["language"]
    title = f"{engine}/{lang}"
    page = row["page"]
    if row["error"] or not row["text"].strip():
        report.add("SKIP", "REAL OCR", title+" cache and geometry", "No successful first result")
        return
    report.progress(title+"   CACHE / SMART PAUSE / HIGHLIGHT")
    with open_book(config["pdf"], engine, lang, config["command"], config["tessdata"]) as (backend, ocr):
        with stage(report, "merge + native lookup + layout/text save"):
            ocr._apply_page_result(page, row["text"], row.get("diagnostic"), "", engine, lang, False)
        text = ocr.page_text(page)
        want = (row["text"].strip(), text, ocr.page_tag(page))
        def disk_load():
            again = OcrService(backend)
            again.attach_book(backend._open_book)
            return again._book.texts.get(page), again.page_text(page), again.page_tag(page)
        with stage(report, "5 fresh service instances, attach + disk cache read"):
            disk = time_calls(disk_load, 5, want)
        with stage(report, "100 existing service page_text lookups"):
            memory = time_calls(lambda: ocr.page_text(page), 100, text)
        report.summary.append(f"{title} [{NAMES[page]}] | cache disk reopen median {disk:.3f} ms (n=5)"
                              f" | existing service median {memory:.4f} ms (n=100)")
        report.check(bool(text) and want[2].startswith(engine+"|"+lang+"|"), "REAL OCR",
                     title+" cache round trip", "Empty text or wrong cached engine/language")
        if page != 0:
            return
        with stage(report, "Smart Pause geometry + paragraph detection, first call"):
            speech = narration_page_text(ocr, page)
        with stage(report, "Smart Pause geometry, repeated call"):
            repeat = narration_page_text(ocr, page)
        report.check(speech == repeat and normalized(speech) == normalized(text), "REAL OCR",
                     title+" speech preserves OCR text", "Geometry changed words or was inconsistent")
        paragraphs = [normalized(p) for p in re.split(r"\n\s*\n", speech) if p.strip()]
        report.line("  raw OCR line breaks: "+repr(text[:650]))
        report.line("  narration paragraph starts: "+repr([p[:35] for p in paragraphs]))
        report.check(paragraphs == [" ".join(BODY[:4]), " ".join(BODY[4:])], "REAL OCR",
                     title+" two paragraphs", f"Expected two exact paragraphs; observed {len(paragraphs)}")
        with stage(report, "Smart Pause segment and cue construction"):
            parts, pages, cues = build_narration_segments([(page, speech)],
                                                          settings={"paragraph_pause_seconds": .4})
        report.line("  speech cues (type, seconds after): " +
                    repr([(cue["kind"], cue["pause_after"]) for cue in cues]))
        report.check(len(parts) == 2 and pages == [0, 0] and cues[0]["pause_after"] == .4
                     and normalized(" ".join(parts)) == normalized(speech), "REAL OCR",
                     title+" speech segmentation", f"Observed {len(parts)} segment(s) or incorrect pause")
        with stage(report, "Highlight positions incl. asynchronous TSV fallback"):
            words = PdfWords(backend, config["pdf"], ocr)
            deadline = time.monotonic() + 155
            records = words(page)
            while records is None:
                if time.monotonic() > deadline:
                    raise TimeoutError("Highlight preparation exceeded 155 seconds")
                time.sleep(.015)
                records = words(page)
        sources = sorted({str(line[0]) for _, _, line in records if line})
        report.line(f"  word geometry: {len(records)} words from {sources or ['unavailable']}")
        report.check(bool(records) and all(0 <= a < c <= 1 and 0 <= b < d <= 1
                                          for _, (a,b,c,d), _ in records),
                     "REAL OCR", title+" coordinate bounds", "Missing or out-of-bounds word boxes")
        for token in ("Million", "garden.", "sunset"):
            matches = [box for word, box, _ in records if word == token]
            expected = reference_box(native, token)
            report.check(len(matches) == 1 and close_box(matches[0], expected), "REAL OCR",
                         title+" printed box "+token,
                         f"Expected one box within 1.5% of each page dimension; got {matches[:2]}")
        with stage(report, "HighlightTracker map first utterance (supplied word times)"):
            tracker = HighlightTracker(words)
            tracker.add(0, normalized(speech), page)
            position = normalized(speech).find("Million")
            sheet = tracker.timed_layout(0, [], [[10, 250, position, position+7]]) if position >= 0 else None
        rects = sheet["cues"][0][4] if sheet else []
        report.check(len(rects) == 1 and close_box(rects[0], reference_box(native, "Million")),
                     "REAL OCR + MOCK TIMING", title+" timed Million",
                     "Missing word or inaccurate coordinate after scan")
    # One page prevents the feeder from starting a second page during the controlled seek.
    single = Path(native).with_name(f"single_{engine}_{lang}.pdf")
    with fitz.open(config["pdf"]) as doc:
        doc.select([0])
        doc.save(single)
    test = title+" scan -> edit -> audio queue -> +/-7 s highlight -> restore"
    with stage(report, "Narrator integration (synthetic audio; includes highlight preparation)"):
        try:
            Narration().check_sync(single, native, row["text"], row.get("diagnostic"),
                                   engine, lang, config["command"], config["tessdata"])
        except AssertionError as exc:
            report.add("FAIL", "REAL OCR + MOCK AUDIO", test, str(exc))
        else:
            report.add("PASS", "REAL OCR + MOCK AUDIO", test)
