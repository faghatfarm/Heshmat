"""Narrator highlight: where on the page is the word that is being spoken?

The narrator knows *which characters* of which segment the voice is saying right
now (narrator.py, from the engine's word boundaries and the sound card's real
play position). This module answers where those characters are:

* PDF pages: boxes on the rendered page, as fractions of its width and height.
  They come from the PDF's own words; for scanned pages from the line boxes
  PaddleOCR saved, or from a Tesseract pass that only asks for word positions.
* EPUB / TXT / DOCX: character ranges of the page text shown in Reading.

Nothing here changes page text, audio, the OCR cache or the book. Words are
matched by their letters and digits only, so hyphenation, spacing and
punctuation differences between the spoken text and the page do not matter. A
word that cannot be found is left unmarked rather than guessed.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import threading
import traceback
import unicodedata

import pymupdf as fitz

from narrator import normalize_text

GRAM = 6            # letters needed to pick up the thread again after a mismatch
KEEP_PAGES = 4      # matched pages kept in memory behind the current one

_FOLD = {ord("\u064a"): "\u06cc", ord("\u0649"): "\u06cc", ord("\u0643"): "\u06a9"}   # Arabic yeh / kaf -> Persian
_FOLD.update({ord(c): str(i) for i, c in enumerate("\u06f0\u06f1\u06f2\u06f3\u06f4\u06f5\u06f6\u06f7\u06f8\u06f9")})
_FOLD.update({ord(c): str(i) for i, c in enumerate("\u0660\u0661\u0662\u0663\u0664\u0665\u0666\u0667\u0668\u0669")})


def normalize_word(word):
    value = unicodedata.normalize("NFKC", str(word or "")).casefold().translate(_FOLD)
    return "".join(ch for ch in value if ch.isalnum())


# ---------------------------------------------------------------- matching
class WordStream:
    """Page words joined into one run of letters, remembering which word each came from."""

    def __init__(self, units):                      # units: [(word_text, payload)]
        self.words, self.payloads, self.starts, self.owner, self.exact = [], [], [], [], {}
        parts = []
        for text, payload in units:
            word = normalize_word(text)
            if not word:
                continue
            index = len(self.words)
            self.words.append(word)
            self.payloads.append(payload)
            self.starts.append(len(self.owner))
            self.owner.extend([index] * len(word))
            self.exact.setdefault(word, []).append(index)
            parts.append(word)
        self.text = "".join(parts)

    def is_start(self, position):
        return self.starts[self.owner[position]] == position

    def nearest(self, word, position, reach=250):
        """The closest page word that is exactly ``word`` (looking ahead is preferred)."""
        best, best_distance = None, reach + 1
        for index in self.exact.get(word, ()):
            start = self.starts[index]
            distance = start - position if start >= position else (position - start) * 2
            if distance < best_distance:
                best, best_distance = index, distance
        return best


def _best_match(stream, spoken, i, position, word_start):
    """``(page_position, length)`` of the best continuation for ``spoken[i:]``, or None."""
    page = stream.text
    size = min(GRAM, len(spoken) - i)
    gram = spoken[i:i + size]
    limit = len(spoken) - i

    def length_at(j):
        n = size
        while n < limit and j + n < len(page) and spoken[i + n] == page[j + n]:
            n += 1
        return n

    def occurrences(start, stop):
        found, j = [], page.find(gram, start)
        while 0 <= j < stop and len(found) < 8:
            if not (word_start and size < GRAM and not stream.is_start(j)):
                found.append(j)
            j = page.find(gram, j + 1)
        return found

    ahead = occurrences(position, len(page))
    if size < 4:                                     # too short to search the whole page
        ahead = [j for j in ahead if j - position <= 40]
        behind = []
    else:
        behind = occurrences(0, position)
    if not ahead and not behind:
        return None
    scored = [(length_at(j), j) for j in ahead + behind]
    if ahead and ahead[0] - position <= 300:
        near = length_at(ahead[0])
        # The next words win, unless another place continues far longer (a running
        # header or a pull quote repeating the first words of the text).
        longer = [item for item in scored if item[0] >= near * 1.5 + 8]
        if not longer:
            return ahead[0], near
        scored = longer
    length, j = max(scored, key=lambda item: (item[0], item[1] >= position, -abs(item[1] - position)))
    return j, length


def align(stream, tokens, cursor=0):
    """Match normalized spoken ``tokens`` to page words.

    Returns ``(words_per_token, end_position)``. The page words need not be in
    reading order (two columns): matching follows the spoken order and jumps to
    wherever the next words are.
    """
    spoken = "".join(tokens)
    owner, token_start = [], []
    for number, token in enumerate(tokens):
        token_start.append(len(owner))
        owner.extend([number] * len(token))
    hits = [{} for _ in tokens]

    def record(i, j, length):
        for k in range(length):
            found, word = hits[owner[i + k]], stream.owner[j + k]
            found[word] = found.get(word, 0) + 1

    i, position, end = 0, max(0, min(int(cursor), len(stream.text))), None
    while i < len(spoken):
        number = owner[i]
        word_start = i == token_start[number]
        match = _best_match(stream, spoken, i, position, word_start)
        if match is None and word_start:             # short words, or words listed in another order
            index = stream.nearest(tokens[number], position)
            if index is not None:
                match = stream.starts[index], len(tokens[number])
        if match is None:
            i += 1
            continue
        j, length = match
        record(i, j, length)
        i += length
        position = end = j + length

    result = []
    for token, found in zip(tokens, hits):
        # A page word belongs to the token only if a real share of it matched (not a stray letter).
        words = [w for w, n in found.items() if n * 2 >= min(len(stream.words[w]), len(token))]
        matched = sum(found[w] for w in words)
        result.append(words if token and matched * 2 >= len(token) else [])
    return result, (end if end is not None else int(cursor))


def merge_rects(rects):
    """Join boxes of one printed line; a word hyphenated over two lines keeps two boxes."""
    merged = []
    for rect in sorted(rects, key=lambda r: (r[1], r[0])):
        for other in merged:
            height = min(other[3] - other[1], rect[3] - rect[1])
            same_line = min(other[3], rect[3]) - max(other[1], rect[1]) > 0.5 * height
            if same_line and rect[0] - other[2] < 1.5 * height and other[0] - rect[2] < 1.5 * height:
                other[0], other[1] = min(other[0], rect[0]), min(other[1], rect[1])
                other[2], other[3] = max(other[2], rect[2]), max(other[3], rect[3])
                break
        else:
            merged.append(list(rect))
    return [[round(value, 5) for value in rect] for rect in merged]


# ---------------------------------------------------------------- where the words are
def pdf_page_words(page):
    """``[(word, (x0, y0, x1, y1))]`` as fractions of the page as it is shown (rotation included)."""
    width, height = float(page.rect.width) or 1.0, float(page.rect.height) or 1.0
    words = []
    for item in page.get_text("words", sort=False):
        box = fitz.Rect(item[:4]) * page.rotation_matrix
        words.append((item[4], (box.x0 / width, box.y0 / height, box.x1 / width, box.y1 / height)))
    return words


def text_page_words(text):
    """``[(word, (start, end))]`` with offsets counted the way JavaScript counts them (UTF-16)."""
    def units(value):
        return len(value.encode("utf-16-le", "surrogatepass")) // 2

    words, offset, last = [], 0, 0
    for match in re.finditer(r"\S+", text or ""):
        offset += units(text[last:match.start()])
        length = units(match.group())
        words.append((match.group(), (offset, offset + length)))
        offset, last = offset + length, match.end()
    return words


def parse_tesseract_tsv(output, width, height):
    words = []
    for line in output.splitlines():
        cols = line.split("\t")
        if len(cols) < 12 or cols[0] != "5" or not cols[11].strip():
            continue
        left, top, w, h = (int(v) for v in cols[6:10])
        words.append((cols[11].strip(), (left / width, top / height, (left + w) / width, (top + h) / height)))
    return words


class TextWords:
    """Word positions of EPUB / TXT / DOCX pages."""

    kind = "text"

    def __init__(self, pages):
        self.pages = list(pages)
        self._cache = {}

    def __call__(self, page):
        if page not in self._cache:
            self._cache[page] = text_page_words(self.pages[page]) if 0 <= page < len(self.pages) else []
        return self._cache[page]


class PdfWords:
    """Word boxes of the open PDF. Returns None while a scanned page is still being measured."""

    kind = "pdf"

    def __init__(self, backend, path, ocr=None):
        self.backend, self.path, self.ocr = backend, str(path), ocr
        self._lock = threading.RLock()
        self._scan_lock = threading.Lock()           # one Tesseract at a time
        self._cache = {}
        self._scans = {}                             # page -> None while running, else words

    def __call__(self, page):
        with self._lock:
            if page in self._cache:
                return self._cache[page]
            if page in self._scans and self._scans[page] is None:
                return None                          # still measuring: do not extract again
            native = self._native(page)
            if self.ocr is None:
                return self._keep(page, native)
            wanted = {normalize_word(t) for t in self.ocr.page_text(page).split()} - {""}
            if not wanted:
                return native

            def coverage(words):
                return len(wanted & {normalize_word(t) for t, _ in words}) / len(wanted)

            best, score = native, coverage(native)
            if score < 0.9:                          # scanned page, or a poor hidden text layer
                saved = self._saved_line_boxes(page)
                if saved and coverage(saved) > score:
                    best, score = saved, coverage(saved)
            if score < 0.6:
                scanned = self._scan(page)
                if scanned is None:
                    return None
                if coverage(scanned) > score:
                    best = scanned
            return self._keep(page, best)

    def _keep(self, page, words):
        self._cache[page] = words
        while len(self._cache) > 16:
            self._cache.pop(next(iter(self._cache)))
        return words

    def _native(self, page):
        with self.backend._lock:
            with fitz.open(self.path) as document:
                return pdf_page_words(document.load_page(page))

    def _saved_line_boxes(self, page):
        """Word boxes OCR already saved for this page (PaddleOCR keeps its line boxes). Read only."""
        try:
            with self.ocr._lock:
                book = self.ocr._book
                if book is None:
                    return []
                path, signature = self.ocr._layout_file(page), book.signature
            data = json.loads(path.read_text(encoding="utf-8"))
            if data.get("sig") != signature:
                return []
            width, height = float(data["page_w"]), float(data["page_h"])
            return [(w[4], (w[0] / width, w[1] / height, w[2] / width, w[3] / height)) for w in data["raw"]]
        except (OSError, ValueError, KeyError, TypeError, IndexError, ZeroDivisionError):
            return []

    def _scan(self, page):
        if page in self._scans:
            return self._scans[page]
        language = self.ocr.settings()["language"]
        if self.ocr.check_engine("tesseract", language):      # not installed: nothing to measure with
            self._scans[page] = []
            return []
        self._scans[page] = None
        threading.Thread(target=self._scan_worker, args=(page, language), daemon=True).start()
        return None

    def _scan_worker(self, page, language):
        words = []
        try:
            from ocr_engine import find_tesseract, render_page_png
            with self._scan_lock:
                command = find_tesseract(self.ocr.settings()["tesseract_cmd"] or None)
                with self.backend._lock:
                    with fitz.open(self.path) as document:
                        png = render_page_png(document.load_page(page), dpi=300)
                width, height = int.from_bytes(png[16:20], "big"), int.from_bytes(png[20:24], "big")
                done = subprocess.run(
                    [str(command), "stdin", "stdout", "--tessdata-dir", str(self.ocr.tessdata_dir),
                     "-l", language, "--oem", "1", "--psm", "3", "-c", "user_defined_dpi=300",
                     "-c", "tessedit_create_tsv=1"],
                    input=png, capture_output=True, timeout=120, check=False,
                    env={**os.environ, "OMP_THREAD_LIMIT": "2"},
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                if done.returncode == 0:
                    words = parse_tesseract_tsv(done.stdout.decode("utf-8", errors="replace"), width, height)
        except Exception:
            traceback.print_exc()
        self._scans[page] = words


# ---------------------------------------------------------------- one narration session
class _Segment:
    def __init__(self, text, page, first_page, carry):
        text = normalize_text(text)
        self.spans = [m.span() for m in re.finditer(r"\S+", text)]
        self.tokens = [normalize_word(text[a:b]) for a, b in self.spans]
        self.page = int(page)
        # A sentence cut at the bottom of a page is spoken with the next page's text.
        self.first_page = max(0, self.page - 2, min(int(first_page), self.page)) if carry else self.page
        self.carry_chars = len(normalize_text(carry))
        self.carry_letters = len(normalize_word(carry))


class HighlightTracker:
    """Matches the segments of one narration session to the page, on demand."""

    def __init__(self, words):
        self.words = words                           # PdfWords or TextWords
        self.kind = words.kind
        self._lock = threading.RLock()
        self._segments = {}
        self._by_page = {}
        self._matched = {}                           # segment -> [[payload, ...] per token]

    def add(self, index, text, page, first_page=None, carry=""):
        segment = _Segment(text, page, page if first_page is None else first_page, carry)
        with self._lock:
            self._segments[index] = segment
            self._by_page.setdefault(segment.page, []).append(index)

    def prepare(self, page):
        """Measure a page ahead of the voice (scanned pages take a few seconds)."""
        self.words(page)

    def _stream(self, first_page, page):
        units = []
        for number in range(first_page, page + 1):
            words = self.words(number)
            if words is None:
                return None
            units.extend((text, (number, order, box)) for order, (text, box) in enumerate(words))
        return WordStream(units)

    def _match(self, index):
        if index in self._matched:
            return self._matched[index]
        page = self._segments[index].page
        last = None                                  # (page, order) of the last matched word
        for number in self._by_page[page]:           # earlier segments first: repeated phrases stay in order
            segment = self._segments[number]
            if number not in self._matched:
                stream = self._stream(segment.first_page, page)
                if stream is None:
                    return None
                cursor = 0
                own = next((i for i, p in enumerate(stream.payloads) if p[0] == page), None)
                if segment.first_page < page:
                    end = stream.starts[own] if own is not None else len(stream.text)
                    cursor = max(0, end - segment.carry_letters - 200)
                elif last is not None:
                    for i, payload in enumerate(stream.payloads):
                        if payload[:2] == last:
                            cursor = stream.starts[i] + len(stream.words[i])
                            break
                words, _ = align(stream, segment.tokens, cursor)
                self._matched[number] = [[stream.payloads[w] for w in found] for found in words]
            for found in self._matched[number]:
                if found and found[-1][0] == page:
                    last = found[-1][:2]
            if number == index:
                break
        for number in [n for n in self._matched if self._segments[n].page < page - KEEP_PAGES]:
            del self._matched[number]
        return self._matched[index]

    def locate(self, index, start, end):
        """Where characters ``start:end`` of segment ``index`` are:
        ``{"page", "kind", "rects" | "ranges"}`` (empty if the word is not on the page)."""
        with self._lock:
            segment = self._segments.get(index)
            if segment is None:
                return None
            fallback = segment.first_page if start < segment.carry_chars else segment.page
            result = {"kind": self.kind, "page": fallback, "rects": [], "ranges": []}
            matched = self._match(index)
            if matched is None:
                result["pending"] = True
                return result
            numbers = [n for n, (a, b) in enumerate(segment.spans) if a < end and b > start]
            payloads = [p for n in numbers for p in matched[n]]
            if not payloads:
                earlier = next((matched[n] for n in range(numbers[0] - 1 if numbers else -1, -1, -1)
                                if matched[n]), None)
                if earlier:
                    result["page"] = earlier[-1][0]
                if not self.words(result["page"]):
                    result["unavailable"] = True     # no word positions at all on this page
                return result
            page = result["page"] = payloads[0][0]
            boxes = [p[2] for p in payloads if p[0] == page]
            if self.kind == "pdf":
                result["rects"] = merge_rects(boxes)
            else:
                result["ranges"] = [list(box) for box in sorted(set(boxes))]
            return result
