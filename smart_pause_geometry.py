"""Paragraph-boundary recovery for PDF narration.

Uses the actual OCR line boxes. It recognizes both a real vertical paragraph gap
and the common book-layout convention where a new paragraph starts with an
indent while wrapped lines return to the normal text margin. It never rewrites
stored OCR text or the PDF preview.
"""
from __future__ import annotations

import json
import os
import re
import statistics
import subprocess
import threading
import unicodedata
from pathlib import Path

SMART_PAUSE_GEOMETRY_VERSION = 2
_CACHE_LOCK = threading.RLock()
_LAYOUT_CACHE: dict[tuple, dict] = {}


def _norm_token(value: str) -> str:
    value = unicodedata.normalize("NFKC", str(value or "")).casefold()
    value = value.translate({ord("\u064a"): "\u06cc", ord("\u0649"): "\u06cc",
                             ord("\u0643"): "\u06a9"})
    return "".join(ch for ch in value if ch.isalnum())


def _is_rtl(value: str) -> bool:
    for char in str(value or ""):
        if "\u0590" <= char <= "\u08ff" or "\ufb1d" <= char <= "\ufdff" or "\ufe70" <= char <= "\ufeff":
            return True
        if char.isalpha():
            return False
    return False


def _starts_lowercase(value: str) -> bool:
    for char in str(value or ""):
        if char.isalpha():
            return char.islower()
        if char.isdigit():
            return False
    return False


_DANGLING_END_WORDS = frozenset({
    "a", "an", "the", "of", "to", "in", "on", "at", "by", "for", "with", "from",
    "and", "or", "but", "as", "into", "upon", "about", "your", "my", "our", "his",
    "her", "its", "their", "this", "that", "than", "between", "through", "over", "under",
})
_LIST_START_RE = re.compile(r"^\s*(?:[-*+•●▪◦○]|\d{1,3}[.)]|\[[ xX✓✔]?\])\s+")


def _ends_dangling(value: str) -> bool:
    words = re.findall(r"[^\W_]+", str(value or ""), flags=re.UNICODE)
    if not words:
        return False
    last = words[-1].casefold()
    return last in _DANGLING_END_WORDS


def _leading_edge(box, text: str) -> float:
    x0, _y0, x1, _y1 = (float(v) for v in box)
    return -x1 if _is_rtl(text) else x0


def _indent_boundary(previous: dict, current: dict, following: dict,
                     median_height: float, page_width: float, page_height: float) -> bool:
    """True only for a clear first-line indent, not normal wrapped-line variation.

    The previous and following lines must share the same margin, while the
    current line is inset. This triple-line check prevents unrelated columns,
    centered headings, and hanging list continuations from being joined.
    """
    try:
        pbox, cbox, nbox = previous["box"], current["box"], following["box"]
        px0, py0, px1, py1 = (float(v) for v in pbox)
        cx0, cy0, cx1, cy1 = (float(v) for v in cbox)
        nx0, ny0, nx1, ny1 = (float(v) for v in nbox)
    except (KeyError, TypeError, ValueError):
        return False

    p_rtl, c_rtl, n_rtl = (_is_rtl(previous.get("text", "")),
                           _is_rtl(current.get("text", "")),
                           _is_rtl(following.get("text", "")))
    if p_rtl != c_rtl or c_rtl != n_rtl:
        return False
    p_edge = _leading_edge(pbox, previous.get("text", ""))
    c_edge = _leading_edge(cbox, current.get("text", ""))
    n_edge = _leading_edge(nbox, following.get("text", ""))

    baseline_tolerance = max(2.0, median_height * 0.48, page_width * 0.003)
    indent_threshold = max(2.0, median_height * 0.28, page_width * 0.002)
    if abs(p_edge - n_edge) > baseline_tolerance:
        return False
    if c_edge - max(p_edge, n_edge) < indent_threshold:
        return False

    # The current row must be a normal body line between its neighbours, not a
    # page/column jump. Large vertical gaps are handled by the gap detector.
    max_adjacent_gap = max(2.2 * median_height, page_height * 0.018)
    if (cy0 - py1 > max_adjacent_gap) or (ny0 - cy1 > max_adjacent_gap):
        return False
    current_text = str(current.get("text") or "").strip()
    if not current_text or _starts_lowercase(current_text) or _LIST_START_RE.match(current_text):
        return False
    if _ends_dangling(previous.get("text", "")):
        return False
    return True


def _cache_key(book, page: int, tag: str):
    return (str(getattr(book, "path", "")), repr(getattr(book, "signature", None)),
            int(page), str(tag or ""), getattr(book, "layout_ids", {}).get(str(page)))


def _as_paddle_layout(data: dict) -> dict | None:
    """Convert saved Paddle word boxes into line records."""
    raw = data.get("raw")
    if not isinstance(raw, list) or not raw:
        return None
    grouped: dict[int, list] = {}
    for word in raw:
        try:
            if len(word) < 8 or not str(word[4]).strip():
                continue
            grouped.setdefault(int(word[5]), []).append(word)
        except (TypeError, ValueError, IndexError):
            continue

    lines = []
    for line_id, words in grouped.items():
        try:
            words.sort(key=lambda word: int(word[7]))
            tokens = [str(word[4]).strip() for word in words if str(word[4]).strip()]
            if not tokens:
                continue
            lines.append({
                "id": line_id, "tokens": tokens, "text": " ".join(tokens),
                "box": [min(float(w[0]) for w in words), min(float(w[1]) for w in words),
                        max(float(w[2]) for w in words), max(float(w[3]) for w in words)],
                "paragraph_id": None,
            })
        except (TypeError, ValueError, IndexError):
            continue
    if not lines:
        return None
    try:
        page_w, page_h = float(data["page_w"]), float(data["page_h"])
    except (KeyError, TypeError, ValueError):
        return None

    title_groups = []
    try:
        import ocr_logic
        token_groups = ocr_logic.layout_title_groups({
            "raw": [tuple(w) for w in raw], "page_w": page_w, "page_h": page_h,
        })
        normalized_lines = [[_norm_token(t) for t in line["tokens"] if _norm_token(t)] for line in lines]
        for group in token_groups:
            wanted = [[_norm_token(t) for t in title_line if _norm_token(t)] for title_line in group]
            if not wanted:
                continue
            for start in range(max(0, len(normalized_lines) - len(wanted) + 1)):
                if normalized_lines[start:start + len(wanted)] == wanted:
                    title_groups.append([lines[i]["id"] for i in range(start, start + len(wanted))])
                    break
    except Exception:
        title_groups = []
    return {"lines": lines, "page_w": page_w, "page_h": page_h,
            "title_groups": title_groups, "source": "paddle"}


def _saved_paddle_layout(ocr, book, page: int) -> dict | None:
    candidates = []
    try:
        candidates.append(Path(ocr._layout_file(page)))
    except Exception:
        pass
    try:
        root = Path(ocr.backend.heshbil_data_dir) / "texts"
        candidates.append(root / f"{book.book_id}.ocrwords.layout.{int(page)}.json")
    except Exception:
        pass
    for path in candidates:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if (data.get("sig") != book.signature
                    or data.get("layout_id") != getattr(book, "layout_ids", {}).get(str(page))):
                continue
            layout = _as_paddle_layout(data)
            if layout:
                return layout
        except (OSError, ValueError, TypeError):
            continue
    return None


def _tesseract_layout(ocr, book, page: int, language: str) -> dict | None:
    """Get Tesseract TSV line geometry for one page if saved Paddle geometry is absent."""
    try:
        from ocr_engine import find_tesseract, render_page_png, _regular_wraps
        import pymupdf as fitz
        settings = ocr.settings()
        command = find_tesseract(settings.get("tesseract_cmd") or None)
        if not command:
            return None
        ocr._ensure_tessdata(language)
        with ocr.backend._lock:
            with fitz.open(str(book.path)) as document:
                pdf_page = document.load_page(int(page))
                page_w, page_h = float(pdf_page.rect.width), float(pdf_page.rect.height)
                png = render_page_png(pdf_page, dpi=300)
        image_w = int.from_bytes(png[16:20], "big")
        image_h = int.from_bytes(png[20:24], "big")
        if not image_w or not image_h or page_w <= 0 or page_h <= 0:
            return None
        command_line = [str(command), "stdin", "stdout", "--tessdata-dir", str(ocr.tessdata_dir),
                        "-l", language, "--oem", "1", "--psm", "3",
                        "-c", "user_defined_dpi=300", "-c", "tessedit_create_tsv=1"]
        env = os.environ.copy()
        env["OMP_THREAD_LIMIT"] = "2"
        result = subprocess.run(command_line, input=png, capture_output=True, timeout=90,
                                check=False, env=env,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if result.returncode != 0:
            return None
        sx, sy = page_w / image_w, page_h / image_h
        grouped: dict[tuple[int, int, int], dict] = {}
        for raw_line in result.stdout.decode("utf-8", errors="replace").splitlines():
            cols = raw_line.split("\t")
            if len(cols) < 12 or cols[0] != "5" or not cols[11].strip():
                continue
            try:
                block_id, par_id, line_id, word_id = (int(cols[i]) for i in (2, 3, 4, 5))
                left, top, width, height = (float(cols[i]) for i in (6, 7, 8, 9))
            except (TypeError, ValueError, IndexError):
                continue
            item = grouped.setdefault((block_id, par_id, line_id),
                                      {"words": [], "paragraph_id": (block_id, par_id)})
            item["words"].append((word_id, cols[11].strip(), left, top, left + width, top + height))
        lines = []
        for line_id, item in enumerate(grouped.values()):
            words = sorted(item["words"], key=lambda value: value[0])
            if not words:
                continue
            lines.append({
                "id": line_id, "tokens": [w[1] for w in words],
                "text": " ".join(w[1] for w in words),
                "box": [min(w[2] for w in words) * sx, min(w[3] for w in words) * sy,
                        max(w[4] for w in words) * sx, max(w[5] for w in words) * sy],
                "paragraph_id": item["paragraph_id"],
            })
        if len(lines) < 2:
            return None
        # Some text-only model directories lack configs/tsv. After requesting
        # TSV explicitly, corroborate paragraph IDs with the same OCR geometry.
        for index in sorted(_regular_wraps([line["box"] for line in lines])):
            lines[index]["paragraph_id"] = lines[index-1]["paragraph_id"]
        title_groups = []
        try:
            import ocr_logic
            title_groups = ocr_logic.title_line_groups(
                [{"text": line["text"], "box": tuple(line["box"])} for line in lines],
                (page_w, page_h))
        except Exception:
            pass
        return {"lines": lines, "page_w": page_w, "page_h": page_h,
                "title_groups": title_groups, "source": "tesseract"}
    except Exception:
        return None


def _map_line_to_text(line_tokens: list[str], text_tokens: list[str], cursor: int):
    expected = [_norm_token(token) for token in line_tokens]
    expected = [token for token in expected if token]
    if not expected:
        return None
    search_end = min(len(text_tokens), cursor + max(24, len(expected) * 3))
    for start in range(cursor, search_end):
        if text_tokens[start] != expected[0]:
            continue
        matched = [start]
        probe = start + 1
        for token in expected[1:]:
            found = None
            for candidate in range(probe, min(len(text_tokens), probe + 4)):
                if text_tokens[candidate] == token:
                    found = candidate
                    break
            if found is not None:
                matched.append(found)
                probe = found + 1
        ratio = len(matched) / len(expected)
        required = 1.0 if len(expected) <= 2 else 0.70
        if ratio >= required:
            return matched[0], matched[-1], matched
    return None


def _title_line_pairs(groups) -> set[tuple[int, int]]:
    pairs = set()
    for group in groups or []:
        try:
            ids = [int(value) for value in group]
        except (TypeError, ValueError):
            continue
        pairs.update(zip(ids, ids[1:]))
    return pairs


def add_geometry_paragraph_breaks(text: str, layout: dict) -> str:
    """Insert paragraph separators for vertical gaps and first-line indentation."""
    if not text or not isinstance(layout, dict):
        return text
    lines = layout.get("lines") or []
    if len(lines) < 2:
        return text
    spans = list(re.finditer(r"\S+", text))
    if len(spans) < 3:
        return text
    text_tokens = [_norm_token(match.group()) for match in spans]
    heights = []
    for line in lines:
        try:
            x0, y0, x1, y1 = (float(v) for v in line["box"])
            if x1 > x0 and y1 > y0:
                heights.append(y1 - y0)
        except (KeyError, TypeError, ValueError):
            continue
    if not heights:
        return text
    median_height = statistics.median(heights)
    page_w = max(1.0, float(layout.get("page_w") or 1.0))
    page_h = max(1.0, float(layout.get("page_h") or 1.0))
    reset_limit = max(median_height * 1.5, page_h * 0.018)
    title_pairs = _title_line_pairs(layout.get("title_groups"))

    mapped, cursor = [], 0
    for index, line in enumerate(lines):
        match = _map_line_to_text(line.get("tokens") or [], text_tokens, cursor)
        if match is None:
            continue
        first, last, _matched = match
        try:
            box = [float(value) for value in line["box"]]
        except (KeyError, TypeError, ValueError):
            continue
        mapped.append({"index": int(line.get("id", index)), "first": first, "last": last,
                       "box": box, "text": str(line.get("text") or ""),
                       "paragraph_id": line.get("paragraph_id")})
        cursor = last + 1
    if len(mapped) < 2:
        return text

    insertion_positions = []
    for index in range(1, len(mapped)):
        previous, current = mapped[index - 1], mapped[index]
        following = mapped[index + 1] if index + 1 < len(mapped) else None
        if (previous["index"], current["index"]) in title_pairs:
            continue
        px0, py0, px1, py1 = previous["box"]
        cx0, cy0, cx1, cy1 = current["box"]
        previous_height = max(1.0, py1 - py0)
        current_height = max(1.0, cy1 - cy0)
        vertical_gap = cy0 - py1
        y_reset = (cy0 < py0 - reset_limit and
                   abs(((cx0 + cx1) / 2) - ((px0 + px1) / 2)) > page_w * 0.18)
        paragraph_changed = (current.get("paragraph_id") is not None and
                             previous.get("paragraph_id") is not None and
                             current["paragraph_id"] != previous["paragraph_id"])
        geometric_gap = vertical_gap >= max(2.5, min(previous_height, current_height) * 0.55)
        paragraph_gap = paragraph_changed and vertical_gap >= max(2.0, median_height * 0.42)
        indented = False
        if following is not None and (previous["last"] + 4 >= current["first"]):
            indented = _indent_boundary(previous, current, following, median_height, page_w, page_h)
        if y_reset or geometric_gap or paragraph_gap or indented:
            position = spans[current["first"]].start()
            previous_end = spans[previous["last"]].end()
            if position > previous_end and not re.search(r"\n[ \t]*\n", text[previous_end:position]):
                insertion_positions.append(position)
    for position in sorted(set(insertion_positions), reverse=True):
        text = text[:position].rstrip() + "\n\n" + text[position:].lstrip()
    return text


def narration_page_text(ocr, page: int, focus_page: int | None = None) -> str:
    """Return a narration-only OCR page with layout-derived paragraph boundaries."""
    text = ocr.page_text(int(page))
    try:
        if getattr(ocr, "is_page_edited", None) and ocr.is_page_edited(int(page)):
            return text                  # the user's own text is read exactly as typed
        with ocr._lock:
            book = ocr._book
            if book is None:
                return text
            tag = str(book.tags.get(str(int(page)), "") or "")
            if not tag or not tag.startswith(("tesseract|", "paddle|")):
                return text
            tag_parts = set(tag.split("|"))
            if "edited" in tag_parts or ("native-kept" in tag_parts and "mixed" not in tag_parts):
                return text
            key = _cache_key(book, int(page), tag)
    except Exception:
        return text

    with _CACHE_LOCK:
        layout = _LAYOUT_CACHE.get(key)
    if layout is None:
        try:
            layout = _saved_paddle_layout(ocr, book, int(page)) if tag.startswith("paddle|") else None
            if layout is None and (focus_page is None or int(focus_page) == int(page)):
                language_parts = tag.split("|")
                language = language_parts[1] if len(language_parts) > 1 else ocr.settings()["language"]
                layout = _tesseract_layout(ocr, book, int(page), language)
            if layout is not None:
                with _CACHE_LOCK:
                    if key not in _LAYOUT_CACHE and len(_LAYOUT_CACHE) >= 48:
                        _LAYOUT_CACHE.pop(next(iter(_LAYOUT_CACHE)))
                    _LAYOUT_CACHE[key] = layout
        except Exception:
            layout = None
    if layout is None:
        return text
    try:
        return add_geometry_paragraph_breaks(text, layout)
    except Exception:
        return text
