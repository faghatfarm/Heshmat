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

import bisect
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
def _ends_sentence(text):
    return str(text).rstrip("\"'”’)]}").endswith((".", "!", "?", "؟", "。", "…"))


class WordStream:
    """Page words joined into one run of letters, remembering which word each came from."""

    def __init__(self, units):                      # units: [(word_text, payload)]
        self.words, self.payloads, self.starts, self.owner, self.exact = [], [], [], [], {}
        self.breaks = set()
        parts = []
        for text, payload in units:
            word = normalize_word(text)
            if not word:
                continue
            index = len(self.words)
            if _ends_sentence(text):
                self.breaks.add(index + 1)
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
        # A complete second/third word distinguishes columns that begin
        # with the same word, even if the remaining phrase is short.
        def continues_phrase(item):
            length, start = item
            last = stream.owner[start + length - 1]
            return (length > near and stream.is_start(start)
                    and last >= stream.owner[start] + 2
                    and start + length == stream.starts[last] + len(stream.words[last]))

        longer = [item for item in scored if item[0] >= near * 1.5 + 8 or continues_phrase(item)]
        if not longer:
            return ahead[0], near
        scored = longer
    length, j = max(scored, key=lambda item: (item[0], item[1] >= position, -abs(item[1] - position)))
    return j, length


def _ordered_matches(tokens, reference, breaks=(), *, edited_breaks=None):
    """Align a read-through to its source, allowing insertions and deletions.

    A maximum-weight increasing chain of whole word pairs. The primary score
    counts anchors. Neighbouring words break ties between repeated occurrences.
    Each reference word can be used once, even across speech segment boundaries.
    """
    result = [[] for _ in tokens]
    indices = [i for i, t in enumerate(tokens) if t]
    spoken = [tokens[i] for i in indices]
    if spoken == reference:
        for j, i in enumerate(indices):
            result[i] = [j]
        return result

    positions = {}
    for j, word in enumerate(reference):
        positions.setdefault(word, []).append(j)
    # Pure insertions of words absent from the source need no search.
    # This also keeps long passages of repeated words cheap to map.
    shared = [i for i in indices if tokens[i] in positions]
    if len(shared) == len(reference) and all(tokens[i] == reference[j] for j, i in enumerate(shared)):
        for j, i in enumerate(shared):
            result[i] = [j]
        return result

    # Fenwick tree of best chains for prefixes of the reference. Only visit
    # actual word matches, not a dense matrix on every narrated page.
    size = len(reference)
    tree = [(0, 0, None)] * (size + 1)

    def best_before(stop):
        best = tree[0]
        while stop:
            if tree[stop][:2] >= best[:2]:
                best = tree[stop]
            stop -= stop & -stop
        return best

    previous = {}
    for i, token in enumerate(spoken):
        current = {}
        # Descending positions prevent two matches for one spoken token.
        for j in reversed(positions.get(token, ())):
            count, score, chain = best_before(j)
            # Prefer consecutive pairs within one sentence. In "People who
            # smoke. People who do not smoke." deleting either sentence must
            # leave the other intact, including its shared first/last words.
            adjacent = previous.get(j - 1)
            if adjacent and j not in breaks and adjacent[0] == count and adjacent[1] + 20 > score:
                count, score, chain = adjacent
                score += 20
            # Prefer the occurrence that still closes its sentence when
            # inserted text quotes part of the following printed phrase.
            context = 0
            if edited_breaks is not None and j + 1 in breaks and i + 1 in edited_breaks:
                context += 5
            for step in (1, -1):
                for distance in range(1, 5):
                    a, b = i + step * distance, j + step * distance
                    if (b if step == 1 else b + 1) in breaks:
                        break
                    if not (0 <= a < len(spoken) and 0 <= b < size and spoken[a] == reference[b]):
                        break
                    context += distance
            item = (count + 1, score + context, (i, j, chain))
            current[j] = item
            k = j + 1
            while k <= size:
                if item[:2] > tree[k][:2]:
                    tree[k] = item
                k += k & -k
        previous = current

    anchors = [(len(spoken), size)]
    chain = best_before(size)[2]
    while chain:
        i, j, chain = chain
        result[indices[i]] = [j]
        anchors.append((i, j))

    # Recover split words (including end-of-line hyphens) only inside a
    # bounded gap whose *entire* letter sequence agrees. An inserted suffix
    # must never be able to borrow letters from the next printed word.
    a = b = 0
    for i, j in reversed(anchors):
        if i > a and j > b:
            if "".join(spoken[a:i]) == "".join(reference[b:j]):
                k, end, offset = b, len(reference[b]), 0
                for n in range(a, i):
                    offset += len(spoken[n])
                    while end < offset:
                        result[indices[n]].append(k)
                        k += 1
                        end += len(reference[k])
                    result[indices[n]].append(k)
                    if end == offset and k + 1 < j:
                        k += 1
                        end += len(reference[k])
            elif (i == a + 1 and j == b + 1
                  and ((a and i < len(spoken)) or (edited_breaks is not None and len(anchors) > 1))):
                # One-for-one correction between anchors, or a single saved
                # change bounded by a page edge and an unchanged neighbour.
                result[indices[a]] = [b]
        a, b = i + 1, j + 1
    return result


def _layout_matches(stream, tokens, cursor=0):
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
            i = token_start[number] + len(tokens[number])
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


def align(stream, tokens, cursor=0):
    """Map reading order to physical order, including PDFs with reversed columns."""
    if cursor:
        return _layout_matches(stream, tokens, cursor)
    ordered = _ordered_matches(tokens, stream.words, stream.breaks)
    if any(t and not hit for t, hit in zip(tokens, ordered)):
        # Only allow a jump when physical extraction actually rearranged
        # complete runs of text. Never use this path for edits to a transcript.
        layout, end = _layout_matches(stream, tokens)
        flat = [w for row in layout for w in row]
        if (len(flat) == len(set(flat)) and flat != sorted(flat)
                and sum(map(bool, layout)) > sum(map(bool, ordered))
                and all(not row or "".join(stream.words[w] for w in row) == t
                        for row, t in zip(layout, tokens))):
            return layout, end
    last = next((row[-1] for row in reversed(ordered) if row), None)
    return ordered, 0 if last is None else stream.starts[last] + len(stream.words[last])


def merge_rects(rects):
    """Join boxes of one printed line; a word hyphenated over two lines keeps two boxes."""
    merged = []
    for rect in sorted(rects, key=lambda r: (r[1], r[0])):
        for other in merged:
            height = min(other[3] - other[1], rect[3] - rect[1])
            same_line = min(other[3], rect[3]) - max(other[1], rect[1]) > 0.5 * height
            if same_line and max(rect[0] - other[2], other[0] - rect[2]) <= min(.012, .6 * height):
                other[0], other[1] = min(other[0], rect[0]), min(other[1], rect[1])
                other[2], other[3] = max(other[2], rect[2]), max(other[3], rect[3])
                break
        else:
            merged.append(list(rect))
    return [[round(value, 5) for value in rect] for rect in merged]


# ---------------------------------------------------------------- where the words are
def pdf_page_words(page):
    """Word boxes plus the PDF's own block/line identity, in page-relative coordinates."""
    width, height = float(page.rect.width) or 1.0, float(page.rect.height) or 1.0
    words = []
    for item in page.get_text("words", sort=False):
        box = fitz.Rect(item[:4]) * page.rotation_matrix
        line_id = ("pdf", int(item[5]), int(item[6])) if len(item) > 6 else None
        words.append((item[4], (box.x0 / width, box.y0 / height, box.x1 / width, box.y1 / height), line_id))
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
    """Tesseract's word boxes with block/paragraph/line identity."""
    words = []
    for line in output.splitlines():
        cols = line.split("\t")
        if len(cols) < 12 or cols[0] != "5" or not cols[11].strip():
            continue
        try:
            left, top, w, h = (int(v) for v in cols[6:10])
            line_id = ("tesseract", int(cols[2]), int(cols[3]), int(cols[4]))
        except (ValueError, IndexError):
            continue
        words.append((cols[11].strip(), (left / width, top / height, (left + w) / width, (top + h) / height), line_id))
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
        self._layout_versions = {}
        self._page_aspect = {}                       # page -> page height / width

    def edit_sources(self, page):
        """Keep the original PDF/OCR reading order separate from the user's text."""
        if self.ocr is not None and getattr(self.ocr, "is_page_edited", lambda _: False)(page):
            return self.ocr._raw_text(page), self.ocr.page_text(page)
        return None

    def _layout_version(self, page):
        book = getattr(self.ocr, "_book", None)
        return getattr(book, "layout_ids", {}).get(str(page))

    def __call__(self, page):
        with self._lock:
            if page in self._cache and self._layout_versions.get(page) != self._layout_version(page):
                self._cache.pop(page, None)
                self._layout_versions.pop(page, None)
            if page in self._cache:
                return self._cache[page]
            if page in self._scans and self._scans[page] is None:
                return None                          # still measuring: do not extract again
            native = self._native(page)
            if self.ocr is None:
                return self._keep(page, native)
            edit = self.edit_sources(page)
            source = (edit[0] or edit[1]) if edit else self.ocr.page_text(page)
            wanted = {normalize_word(t) for t in source.split()} - {""}
            if not wanted:
                return native

            def coverage(words):
                return len(wanted & {normalize_word(record[0]) for record in words}) / len(wanted)

            best, score = native, coverage(native)
            if score >= 0.9:                         # embedded PDF text has real word boxes
                return self._keep(page, best)

            # Paddle's saved geometry is a line box divided proportionally between
            # words; it is useful as a fallback, but not accurate enough to prefer
            # over Tesseract's actual per-word boxes.
            saved = self._saved_line_boxes(page)
            if saved and coverage(saved) > score:
                best, score = saved, coverage(saved)

            # When available, use exact Tesseract TSV word boxes for OCR pages even
            # when Paddle recognized the text correctly. A pending scan returns None
            # so the tracker retries instead of permanently caching approximate boxes.
            scanned = self._scan(page)
            if scanned is None:
                return None
            scanned_score = coverage(scanned) if scanned else 0.0
            # Prefer true TSV geometry when it still recognizes most of the OCR
            # text; fall back to Paddle only when Tesseract coverage is too poor.
            if scanned and scanned_score >= max(0.60, score * 0.78):
                best, score = scanned, scanned_score
            return self._keep(page, best)

    def recover_ocr_line(self, page, stream, tokens, hits, *, edit=None):
        """Recover one unused native box on an independently verified OCR line.

        Two adjacent transcription errors can straddle a line break and defeat
        the usual single-word substitution. Never move a hit, realign the page,
        or infer a box from words introduced by an edit. On edited pages
        verify the original OCR line and its exact mapping to the saved text.
        """
        if not self.ocr or not stream.words or not any(t and not h for t, h in zip(tokens, hits)):
            return
        # Before edits are projected, the stream holds individual PDF
        # records. The ordinary playback stream wraps each in a list.
        records = stream.payloads if edit else [row[0] for row in stream.payloads]
        if not records[0][3] or records[0][3][0] != "pdf":
            return
        # page_tag masks the original OCR source once a correction is saved.
        tag = getattr(self.ocr, "_stored_tag" if edit else "page_tag", lambda _: "")(page)
        if not isinstance(tag, str) or not tag.startswith(("paddle|", "tesseract|")):
            return
        from collections import Counter
        from difflib import SequenceMatcher

        def line_tokens(text):
            for line in text.splitlines():
                yield tuple(filter(None, map(normalize_word, line.split())))

        if edit:
            original, saved, alignment = edit
            lines = Counter(line_tokens(original))
            # Only a unique, intact row whose words still refer to the
            # original indices may inherit a recovered box.
            unchanged = set()
            offset = 0
            saved_lines = list(line_tokens(saved))
            counts = Counter(saved_lines)
            for line in saved_lines:
                mapped = alignment[offset:offset + len(line)]
                offset += len(line)
                if len(line) < 3 or counts[line] != 1 or len(mapped) != len(line) or not mapped[0]:
                    continue
                first = mapped[0][0]
                if (tuple(tokens[first:first + len(line)]) == line
                        and all(hit == [first + k] for k, hit in enumerate(mapped))):
                    unchanged.add((first, line))
        else:
            lines = Counter(line_tokens(self.ocr.page_text(page)))
        rows = {}
        for j, record in enumerate(records):
            rows.setdefault(record[3], []).append(j)
        used = {j for row in hits for j in row}
        exact = {row[0]: i for i, row in enumerate(hits)
                 if len(row) == 1 and tokens[i] == stream.words[row[0]]}
        for row in rows.values():
            if len(row) < 3 or row[-1] - row[0] + 1 != len(row):
                continue
            missing = [j for j in row if j not in used]
            if len(missing) != 1:
                continue
            j = missing[0]
            starts = {exact[k] - (k - row[0]) for k in row if k in exact}
            if len(starts) != 1 or any(k != j and k not in exact for k in row):
                continue
            start = starts.pop()
            if start < 0 or start + len(row) > len(tokens):
                continue
            i = start + j - row[0]
            line = tuple(tokens[start:start + len(row)])
            if hits[i] or lines[line] != 1 or (edit and (start, line) not in unchanged):
                continue
            spoken, printed = tokens[i], stream.words[j]
            if (min(len(spoken), len(printed)) >= 5 and spoken[:2] == printed[:2]
                    and spoken not in stream.exact and tokens.count(spoken) == 1
                    and SequenceMatcher(None, spoken, printed).ratio() >= .70):
                hits[i] = [j]

    def _keep(self, page, words):
        self._layout_versions[page] = self._layout_version(page)
        self._cache[page] = words
        while len(self._cache) > 16:
            oldest = next(iter(self._cache))
            self._cache.pop(oldest)
            self._layout_versions.pop(oldest, None)
        return words

    def cell_box(self, page, order):
        """Expand a word only into the whitespace shared with its immediate same-line neighbours.

        Source line IDs (PDF block/line, Paddle detected line, or Tesseract TSV line)
        are preferred. A strict baseline-and-gap fallback handles PDFs that split one
        visual line into multiple text blocks. The gap cap prevents page-wide highlights.
        """
        with self._lock:
            words = self._cache.get(page)
            if not words or not (0 <= int(order) < len(words)):
                return None
            try:
                current = words[int(order)]
                box = tuple(float(v) for v in current[1])
                line_id = current[2] if len(current) > 2 else None
            except (TypeError, ValueError, IndexError):
                return None
            if len(box) != 4:
                return None
            x0, y0, x1, y1 = box
            if x1 <= x0 or y1 <= y0:
                return None

            group = []
            for index, record in enumerate(words):
                try:
                    other = tuple(float(v) for v in record[1])
                    other_line = record[2] if len(record) > 2 else None
                except (TypeError, ValueError, IndexError):
                    continue
                if len(other) != 4 or other[2] <= other[0] or other[3] <= other[1]:
                    continue
                overlap = min(y1, other[3]) - max(y0, other[1])
                geometric_line = (overlap > 0.60 * min(y1 - y0, other[3] - other[1])
                                  and abs((y0 + y1 - other[1] - other[3]) / 2)
                                      <= 0.35 * max(y1 - y0, other[3] - other[1]))
                same_id = line_id is not None and other_line == line_id
                same_line = same_id or geometric_line
                if same_line:
                    group.append((index, other, same_id))

            group.sort(key=lambda item: (item[1][0], item[1][2]))
            position = next((i for i, item in enumerate(group) if item[0] == int(order)), None)
            if position is None:
                return list(box)

            aspect = max(0.1, float(self._page_aspect.get(page, 1.4)))
            line_top = min(item[1][1] for item in group)
            line_bottom = max(item[1][3] for item in group)
            height = max(y1 - y0, 0.0001)
            # Typical inter-word spaces are much smaller. The 4%-page cap is
            # deliberately strict to protect column gutters and distant text blocks.
            gap_limit = min(0.04, max(0.006, 1.65 * height * aspect))
            fallback_gap_limit = min(0.012, max(0.003, 0.90 * height * aspect))

            # Extend only the trailing edge in this word's reading direction.
            # That assigns the complete space to the word just read, so its mark
            # meets the next word without leaving a gap or covering that next word.
            rtl = False
            for character in str(current[0] or ""):
                direction = unicodedata.bidirectional(character)
                if direction in ("R", "AL"):
                    rtl = True
                    break
                if direction == "L":
                    break
            if rtl and position > 0:
                neighbour = group[position - 1]
                following = neighbour[1]                 # next word in RTL reading order
                limit = gap_limit if neighbour[2] else fallback_gap_limit
                gap = x0 - following[2]
                if 0 <= gap <= limit:
                    x0 = following[2]
            elif not rtl and position + 1 < len(group):
                neighbour = group[position + 1]
                following = neighbour[1]                 # next word in LTR reading order
                limit = gap_limit if neighbour[2] else fallback_gap_limit
                gap = following[0] - x1
                if 0 <= gap <= limit:
                    x1 = following[0]

            # Keep the cell inside its own text line, never the surrounding page.
            return [round(x0, 6), round(line_top, 6), round(x1, 6), round(line_bottom, 6)]

    def _native(self, page):
        with self.backend._lock:
            with fitz.open(self.path) as document:
                pdf_page = document.load_page(page)
                self._page_aspect[page] = (float(pdf_page.rect.height) or 1.0) / (float(pdf_page.rect.width) or 1.0)
                return pdf_page_words(pdf_page)

    def _saved_line_boxes(self, page):
        """Word boxes OCR already saved for this page (PaddleOCR keeps its line boxes). Read only."""
        try:
            with self.ocr._lock:
                book = self.ocr._book
                if book is None:
                    return []
                path, signature = self.ocr._layout_file(page), book.signature
                revision = getattr(book, "layout_ids", {}).get(str(page))
                tag = getattr(book, "tags", {}).get(str(page), "")
                if tag.startswith("tesseract|"):
                    return []
                data = json.loads(path.read_text(encoding="utf-8"))
            if data.get("sig") != signature or data.get("layout_id") != revision:
                return []
            width, height = float(data["page_w"]), float(data["page_h"])
            self._page_aspect[page] = height / width
            return [(w[4], (w[0] / width, w[1] / height, w[2] / width, w[3] / height),
                     ("paddle", int(w[5]))) for w in data["raw"]]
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
                self._page_aspect[page] = height / max(1, width)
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
        self.text = text
        self.spans = [m.span() for m in re.finditer(r"\S+", text)]
        self.tokens = [normalize_word(text[a:b]) for a, b in self.spans]
        self.page = int(page)
        # A sentence cut at the bottom of a page is spoken with the next page's text.
        self.first_page = max(0, self.page - 2, min(int(first_page), self.page)) if carry else self.page
        self.carry_chars = len(normalize_text(carry))


class HighlightTracker:
    """Matches the segments of one narration session to the page, on demand."""

    def __init__(self, words):
        self.words = words                           # PdfWords or TextWords
        self.kind = words.kind
        self._lock = threading.RLock()
        self._segments = {}
        self._by_page = {}
        self._edited_with_geometry = set()
        self._matched = {}                           # segment -> [[payload, ...] per token]

    def add(self, index, text, page, first_page=None, carry=""):
        segment = _Segment(text, page, page if first_page is None else first_page, carry)
        with self._lock:
            self._segments[index] = segment
            group = self._by_page.setdefault(segment.page, [])
            if group and group[0] in self._matched:
                for number in group:
                    self._matched.pop(number, None)
            group.append(index)

    def prepare(self, page):
        """Measure a page ahead of the voice (scanned pages take a few seconds)."""
        self.words(page)

    def _edited_units(self, page, physical, original, edited):
        # Bind original reading order to geometry first. Only this step may
        # jump columns. Keep one slot per edited word, including empty slots
        # for insertions. Use the full saved page even when Smart Pause has
        # carried its last sentence into the next page's audio.
        stream = WordStream(physical)
        source = WordStream((t, None) for t in original.split()) if original else stream
        boxes, _ = align(stream, source.words)
        transcript = WordStream((t, t) for t in edited.split())
        hits = _ordered_matches(transcript.words, source.words, source.breaks, edited_breaks=transcript.breaks)
        if original and isinstance(self.words, PdfWords):
            self.words.recover_ocr_line(page, stream, source.words, boxes, edit=(original, edited, hits))
        return [(t, [stream.payloads[w] for j in row for w in boxes[j]])
                for t, row in zip(transcript.payloads, hits)]

    def _map_page(self, first, page, tokens, tail=False):
        units = []
        edited = False
        for number in range(first, page + 1):
            words = self.words(number)
            if words is None:
                return None
            physical = [(r[0], (number, i, r[1], r[2] if len(r) > 2 else None))
                        for i, r in enumerate(words)]
            edit = self.words.edit_sources(number) if hasattr(self.words, "edit_sources") else None
            if edit:
                edited = True
                if physical:
                    self._edited_with_geometry.add(number)
                units.extend(self._edited_units(number, physical, *edit))
            else:
                units.extend((t, [payload]) for t, payload in physical)

        stream = WordStream(units)
        if tail:
            # Matching a carried suffix from its end favours the last occurrence.
            size = len(stream.words)
            hits = _ordered_matches(tokens[::-1], stream.words[::-1], {size - b for b in stream.breaks})
            hits = [[size - 1 - w for w in reversed(row)] for row in reversed(hits)]
        elif edited:
            hits = _ordered_matches(tokens, stream.words, stream.breaks)
        else:
            hits, _ = align(stream, tokens)
            if isinstance(self.words, PdfWords):
                self.words.recover_ocr_line(page, stream, tokens, hits)
        return [[box for j in row for box in stream.payloads[j]] for row in hits]

    def _match(self, index):
        if index in self._matched:
            return self._matched[index]
        page = self._segments[index].page
        group = self._by_page[page]
        tokens, carries = [], {}
        for number in group:
            segment = self._segments[number]
            cut = 0
            if segment.first_page < page:
                cut = sum(a < segment.carry_chars for a, _ in segment.spans)
                carries[number] = self._map_page(segment.first_page, page - 1, segment.tokens[:cut], tail=True)
                if carries[number] is None:
                    return None
            tokens.extend(segment.tokens[cut:])
        mapped = self._map_page(page, page, tokens)
        if mapped is None:
            return None
        offset = 0
        for number in group:
            prefix = carries.get(number, [])
            end = offset + len(self._segments[number].tokens) - len(prefix)
            self._matched[number] = prefix + mapped[offset:end]
            offset = end
        for number in [n for n in self._matched if self._segments[n].page < page - KEEP_PAGES]:
            del self._matched[number]
        return self._matched[index]

    def timed_layout(self, index, previous, marks):
        """One immutable map per audio chunk, with a timed paragraph prefix.
        Use unexpanded ink boxes. Only the renderer knows which spaces connect
        two already spoken words. A gap in engine timing stays unmarked.
        """
        with self._lock:
            segment = self._segments.get(index)
            if segment is None:
                return None
            matched = self._match(index)
            if matched is None:
                return None  # OCR geometry is still pending. Never cache this.
            ends = [b for a, b in segment.spans]
            # Keep source line identity and reading order alongside the raw
            # boxes. A justified space and a narrow column gutter can have
            # the same width, particularly on a two-page spread.
            line_ids, geometry = {}, []

            def locate(mark):
                first, last, start, end = mark
                page = segment.first_page if start < segment.carry_chars else segment.page
                boxes, sources = [], []
                for n in range(bisect.bisect_right(ends, start), len(matched)):
                    if segment.spans[n][0] >= end:
                        break
                    for number, order, box, line in matched[n]:
                        if not boxes:
                            page = number
                        if number == page and (not boxes or boxes[-1] != box):
                            boxes.append(box)
                            if self.kind == "pdf":
                                key = (page, line)
                                row = line_ids.setdefault(key, len(line_ids)) if line is not None else None
                                sources.append((row, order))
                if self.kind == "pdf":
                    geometry.append(sources)
                direction = next((d for d in map(unicodedata.bidirectional, segment.text[start:end])
                                  if d in ("L", "R", "AL")), "L")
                return [first, last, page, direction != "L", boxes]

            prefix = [locate(m) for group in previous for m in group]
            cues = [locate(m) for m in marks]
            return {"kind": self.kind, "segment": index, "page": segment.page,
                    "prefix": prefix, "cues": cues, "sources": geometry,
                    # An inserted passage with no printed counterpart is normal.
                    "unavailable": bool(cues and not any(row[4] for row in cues)
                                        and not all(row[2] in self._edited_with_geometry for row in cues))}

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
                # Use the word's same-line cell so adjacent words meet at the
                # midpoint of their actual space. Keep each fragment independent.
                cells = []
                for payload in payloads:
                    if payload[0] != page:
                        continue
                    cell = self.words.cell_box(payload[0], payload[1]) if hasattr(self.words, "cell_box") else None
                    cells.append(tuple(cell or payload[2]))
                result["rects"] = merge_rects(cells or boxes)
            else:
                result["ranges"] = [list(box) for box in sorted(set(boxes))]
            return result
