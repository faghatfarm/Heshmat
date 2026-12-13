from pathlib import Path
import shutil
import sys

ROOT = Path(__file__).resolve().parent
TARGET = ROOT / "narrator_highlight.py"
SERVICE = ROOT / "narrator_service.py"
UI = ROOT / "ui" / "narrator_highlight.js"

REPLACEMENTS = [
    (
'''def pdf_page_words(page):
    """``[(word, (x0, y0, x1, y1))]`` as fractions of the page as it is shown (rotation included)."""
    width, height = float(page.rect.width) or 1.0, float(page.rect.height) or 1.0
    words = []
    for item in page.get_text("words", sort=False):
        box = fitz.Rect(item[:4]) * page.rotation_matrix
        words.append((item[4], (box.x0 / width, box.y0 / height, box.x1 / width, box.y1 / height)))
    return words
''',
'''def pdf_page_words(page):
    """Word boxes plus the PDF's own block/line identity, in page-relative coordinates."""
    width, height = float(page.rect.width) or 1.0, float(page.rect.height) or 1.0
    words = []
    for item in page.get_text("words", sort=False):
        box = fitz.Rect(item[:4]) * page.rotation_matrix
        line_id = ("pdf", int(item[5]), int(item[6])) if len(item) > 6 else None
        words.append((item[4], (box.x0 / width, box.y0 / height, box.x1 / width, box.y1 / height), line_id))
    return words
'''),
    (
'''def parse_tesseract_tsv(output, width, height):
    words = []
    for line in output.splitlines():
        cols = line.split("\\t")
        if len(cols) < 12 or cols[0] != "5" or not cols[11].strip():
            continue
        left, top, w, h = (int(v) for v in cols[6:10])
        words.append((cols[11].strip(), (left / width, top / height, (left + w) / width, (top + h) / height)))
    return words
''',
'''def parse_tesseract_tsv(output, width, height):
    """Tesseract's word boxes with block/paragraph/line identity."""
    words = []
    for line in output.splitlines():
        cols = line.split("\\t")
        if len(cols) < 12 or cols[0] != "5" or not cols[11].strip():
            continue
        try:
            left, top, w, h = (int(v) for v in cols[6:10])
            line_id = ("tesseract", int(cols[2]), int(cols[3]), int(cols[4]))
        except (ValueError, IndexError):
            continue
        words.append((cols[11].strip(), (left / width, top / height, (left + w) / width, (top + h) / height), line_id))
    return words
'''),
    (
'''        self._cache = {}
        self._scans = {}                             # page -> None while running, else words
''',
'''        self._cache = {}
        self._scans = {}                             # page -> None while running, else words
        self._page_aspect = {}                       # page -> page height / width
'''),
    (
'''            def coverage(words):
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
''',
'''            def coverage(words):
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
'''),
    (
'''    def _native(self, page):
        with self.backend._lock:
            with fitz.open(self.path) as document:
                return pdf_page_words(document.load_page(page))
''',
'''    def cell_box(self, page, order):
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
'''),
    (
'''            width, height = float(data["page_w"]), float(data["page_h"])
            return [(w[4], (w[0] / width, w[1] / height, w[2] / width, w[3] / height)) for w in data["raw"]]
''',
'''            width, height = float(data["page_w"]), float(data["page_h"])
            self._page_aspect[page] = height / width
            return [(w[4], (w[0] / width, w[1] / height, w[2] / width, w[3] / height),
                     ("paddle", int(w[5]))) for w in data["raw"]]
'''),
    (
'''                width, height = int.from_bytes(png[16:20], "big"), int.from_bytes(png[20:24], "big")
                done = subprocess.run(
''',
'''                width, height = int.from_bytes(png[16:20], "big"), int.from_bytes(png[20:24], "big")
                self._page_aspect[page] = height / max(1, width)
                done = subprocess.run(
'''),
    (
'''            units.extend((text, (number, order, box)) for order, (text, box) in enumerate(words))
''',
'''            for order, record in enumerate(words):
                text, box = record[0], record[1]
                line_id = record[2] if len(record) > 2 else None
                units.append((text, (number, order, box, line_id)))
'''),
    (
'''            boxes = [p[2] for p in payloads if p[0] == page]
            if self.kind == "pdf":
                result["rects"] = merge_rects(boxes)
            else:
                result["ranges"] = [list(box) for box in sorted(set(boxes))]
''',
'''            boxes = [p[2] for p in payloads if p[0] == page]
            if self.kind == "pdf":
                # Use the word's same-line cell so adjacent words meet at the
                # midpoint of their actual space. Keep each fragment independent.
                cells = []
                for payload in payloads:
                    if payload[0] != page:
                        continue
                    cell = self.words.cell_box(payload[0], payload[1]) if hasattr(self.words, "cell_box") else None
                    cells.append(tuple(cell or payload[2]))
                result["rects"] = [list(rect) for rect in dict.fromkeys(cells)] if cells else merge_rects(boxes)
            else:
                result["ranges"] = [list(box) for box in sorted(set(boxes))]
'''),
]


def fail(message):
    print(f"ERROR: {message}")
    return 1


def main():
    if not TARGET.is_file() or not SERVICE.is_file() or not UI.is_file():
        return fail("Copy this fix into the Heshmat project root first, keeping the ui folder structure.")

    service_text = SERVICE.read_text(encoding="utf-8")
    if "char_count=max(1, int(end)" not in service_text or "progress=progress" not in service_text:
        return fail("The previous smooth character-progress patch is not installed. No files were changed.")

    source = TARGET.read_text(encoding="utf-8")
    if "def cell_box(self, page, order):" in source and "Tesseract's actual per-word boxes" in source:
        print("Already applied: same-line spacing and OCR geometry fix is present.")
        return 0

    updated = source
    for old, new in REPLACEMENTS:
        count = updated.count(old)
        if count != 1:
            return fail(f"A safe patch point was not found exactly once (found {count}). No source files were changed.")
        updated = updated.replace(old, new, 1)

    try:
        compile(updated, str(TARGET), "exec")
    except SyntaxError as exc:
        return fail(f"Patched Python source failed syntax validation: {exc}")

    backup = TARGET.with_name("narrator_highlight.py.before_line_geometry.bak")
    if not backup.exists():
        shutil.copy2(TARGET, backup)
    TARGET.write_text(updated, encoding="utf-8", newline="")
    print("SUCCESS: narrator_highlight.py updated.")
    print("SUCCESS: Python syntax validation passed.")
    print("SUCCESS: same-line cells fill inter-word spaces without joining separate lines/columns.")
    print("SUCCESS: Tesseract per-word coordinates are preferred over Paddle's proportional fallback when available.")
    print("Backup saved as narrator_highlight.py.before_line_geometry.bak.")
    print("The GitHub repository was not changed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
