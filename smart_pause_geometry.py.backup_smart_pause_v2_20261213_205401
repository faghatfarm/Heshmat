"""Recover real paragraph breaks for PDF narration from OCR word geometry.

Heshmat's OCR display text intentionally keeps ordinary line breaks compact. That
is good for the page preview, but Smart Pause needs paragraph boundaries. This
module builds a narration-only copy with blank lines added where OCR geometry
shows a real paragraph gap. It never edits the saved OCR text or PDF.

PaddleOCR's saved word layout is used first. For Tesseract pages, a TSV layout
pass is made only for the page currently being prepared for speech; the result
is cached for the rest of the narration session. Other pages in the segmenter's
look-ahead window are not OCR-scanned early.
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


_CACHE_LOCK = threading.RLock()
# key -> {"lines": [...], "page_w": float, "page_h": float, "title_groups": [...]} 
_LAYOUT_CACHE: dict[tuple, dict] = {}


def _norm_token(value: str) -> str:
    value = unicodedata.normalize("NFKC", str(value or "")).casefold()
    value = value.translate({ord("\u064a"): "\u06cc", ord("\u0649"): "\u06cc",
                             ord("\u0643"): "\u06a9"})
    return "".join(ch for ch in value if ch.isalnum())


def _cache_key(book, page: int, tag: str):
    return (str(getattr(book, "path", "")), repr(getattr(book, "signature", None)),
            int(page), str(tag or ""))


def _as_paddle_layout(data: dict) -> dict | None:
    """Convert Heshmat/Heshbil's saved Paddle word boxes into ordered text lines."""
    raw = data.get("raw")
    if not isinstance(raw, list) or not raw:
        return None

    grouped: dict[int, list] = {}
    for word in raw:
        try:
            if len(word) < 8 or not str(word[4]).strip():
                continue
            line_id = int(word[5])
            grouped.setdefault(line_id, []).append(word)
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
                "id": line_id,
                "tokens": tokens,
                "text": " ".join(tokens),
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

    # ocr_logic.layout_title_groups returns each title as a list of token-lists,
    # not line indexes. Convert those token groups back to this layout's stable
    # line IDs so the paragraph splitter can keep multi-line display titles intact.
    title_groups = []
    try:
        import ocr_logic
        token_groups = ocr_logic.layout_title_groups({
            "raw": [tuple(w) for w in raw], "page_w": page_w, "page_h": page_h,
        })
        normalized_lines = [
            [_norm_token(token) for token in line["tokens"] if _norm_token(token)]
            for line in lines
        ]
        for token_group in token_groups:
            wanted = [[_norm_token(token) for token in title_line if _norm_token(token)]
                      for title_line in token_group]
            if not wanted:
                continue
            for start in range(0, len(normalized_lines) - len(wanted) + 1):
                if normalized_lines[start:start + len(wanted)] == wanted:
                    title_groups.append([lines[i]["id"] for i in range(start, start + len(wanted))])
                    break
    except Exception:
        title_groups = []

    return {"lines": lines, "page_w": page_w, "page_h": page_h,
            "title_groups": title_groups, "source": "paddle"}


def _saved_paddle_layout(ocr, book, page: int) -> dict | None:
    """Read the layout saved by Heshmat, or reuse Heshbil's layout read-only."""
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
            if data.get("sig") != book.signature:
                continue
            layout = _as_paddle_layout(data)
            if layout:
                return layout
        except (OSError, ValueError, TypeError):
            continue
    return None


def _tesseract_layout(ocr, book, page: int, language: str) -> dict | None:
    """Obtain line/paragraph geometry with Tesseract TSV for one OCR page."""
    try:
        from ocr_engine import find_tesseract, render_page_png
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

        command_line = [
            str(command), "stdin", "stdout", "--tessdata-dir", str(ocr.tessdata_dir),
            "-l", language, "--oem", "1", "--psm", "3",
            "-c", "user_defined_dpi=300", "tsv",
        ]
        env = os.environ.copy()
        env["OMP_THREAD_LIMIT"] = "2"
        result = subprocess.run(
            command_line, input=png, capture_output=True, timeout=90, check=False,
            env=env, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if result.returncode != 0:
            return None

        sx, sy = page_w / image_w, page_h / image_h
        grouped: dict[tuple[int, int, int], dict] = {}
        decoded = result.stdout.decode("utf-8", errors="replace")
        for raw_line in decoded.splitlines():
            cols = raw_line.split("\t")
            if len(cols) < 12 or cols[0] != "5" or not cols[11].strip():
                continue
            try:
                block_id, par_id, line_id, word_id = (int(cols[i]) for i in (2, 3, 4, 5))
                left, top, width, height = (float(cols[i]) for i in (6, 7, 8, 9))
            except (TypeError, ValueError, IndexError):
                continue
            text = cols[11].strip()
            key = (block_id, par_id, line_id)
            item = grouped.setdefault(key, {"words": [], "paragraph_id": (block_id, par_id)})
            item["words"].append((word_id, text, left, top, left + width, top + height))

        lines = []
        for line_id, (key, item) in enumerate(grouped.items()):
            words = sorted(item["words"], key=lambda value: value[0])
            if not words:
                continue
            lines.append({
                "id": line_id,
                "tokens": [word[1] for word in words],
                "text": " ".join(word[1] for word in words),
                "box": [min(word[2] for word in words) * sx,
                        min(word[3] for word in words) * sy,
                        max(word[4] for word in words) * sx,
                        max(word[5] for word in words) * sy],
                "paragraph_id": item["paragraph_id"],
            })
        if len(lines) < 2:
            return None

        title_groups = []
        try:
            import ocr_logic
            title_groups = ocr_logic.title_line_groups(
                [{"text": line["text"], "box": tuple(line["box"])} for line in lines],
                (page_w, page_h),
            )
        except Exception:
            title_groups = []

        return {"lines": lines, "page_w": page_w, "page_h": page_h,
                "title_groups": title_groups, "source": "tesseract"}
    except Exception:
        # Paragraph detection must never make opening or reading a PDF fail.
        return None


def _map_line_to_text(line_tokens: list[str], text_tokens: list[str], cursor: int):
    """Find one OCR line in the page text, allowing a small number of OCR mismatches."""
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
        for a, b in zip(ids, ids[1:]):
            pairs.add((a, b))
    return pairs


def add_geometry_paragraph_breaks(text: str, layout: dict) -> str:
    """Insert blank lines only at matched, geometrically supported paragraph boundaries."""
    if not text or not isinstance(layout, dict):
        return text
    lines = layout.get("lines") or []
    if len(lines) < 2:
        return text

    spans = list(re.finditer(r"\S+", text))
    if len(spans) < 4:
        return text
    text_tokens = [_norm_token(match.group()) for match in spans]

    valid_boxes = []
    for line in lines:
        try:
            x0, y0, x1, y1 = (float(value) for value in line["box"])
            if x1 > x0 and y1 > y0:
                valid_boxes.append(y1 - y0)
        except (KeyError, TypeError, ValueError):
            continue
    if not valid_boxes:
        return text
    median_height = statistics.median(valid_boxes)
    page_w = max(1.0, float(layout.get("page_w") or 1.0))
    page_h = max(1.0, float(layout.get("page_h") or 1.0))
    gap_limit = max(2.5, median_height * 0.60)
    reset_limit = max(median_height * 1.5, page_h * 0.018)
    title_pairs = _title_line_pairs(layout.get("title_groups"))

    mapped = []
    cursor = 0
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
                       "box": box, "paragraph_id": line.get("paragraph_id")})
        cursor = last + 1

    if len(mapped) < 2:
        return text

    insertion_positions = []
    previous = None
    for current in mapped:
        if previous is None:
            previous = current
            continue
        if (previous["index"], current["index"]) in title_pairs:
            previous = current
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
        geometric_gap = vertical_gap >= max(2.5, min(previous_height, current_height) * 0.60)
        # Tesseract's paragraph IDs help when the physical gap is slightly smaller,
        # but are not accepted alone: some Tesseract builds number each text row as
        # a separate block. This prevents a pause after every wrapped line.
        paragraph_gap = paragraph_changed and vertical_gap >= max(2.5, median_height * 0.42)
        if y_reset or geometric_gap or paragraph_gap:
            position = spans[current["first"]].start()
            previous_end = spans[previous["last"]].end()
            if position > previous_end and not re.search(r"\n[ \t]*\n", text[previous_end:position]):
                insertion_positions.append(position)
        previous = current

    if not insertion_positions:
        return text
    for position in sorted(set(insertion_positions), reverse=True):
        # Preserve text already present and add just one paragraph separator.
        text = text[:position].rstrip() + "\n\n" + text[position:].lstrip()
    return text


def narration_page_text(ocr, page: int, focus_page: int | None = None) -> str:
    """Return page text for Smart Pause, enriched with OCR-measured paragraph gaps.

    `focus_page` is the page currently being queued. The segmenter looks several
    pages ahead for running headers, but expensive Tesseract TSV measurement is
    limited to the focus page. Previously measured pages are served from cache.
    """
    text = ocr.page_text(int(page))
    try:
        with ocr._lock:
            book = ocr._book
            if book is None:
                return text
            tag = str(book.tags.get(str(int(page)), "") or "")
            if not tag or not str(tag).startswith(("tesseract|", "paddle|")):
                return text
            tag_parts = set(tag.split("|"))
            # A native-kept page without "mixed" is still using its untouched
            # embedded layer. A mixed page does contain active OCR text, so its
            # OCR geometry is still needed to reconstruct the lost paragraph gaps.
            if "edited" in tag_parts or ("native-kept" in tag_parts and "mixed" not in tag_parts):
                return text
            book_id = str(book.book_id)
            signature = repr(book.signature)
        key = _cache_key(book, int(page), tag)
    except Exception:
        return text

    with _CACHE_LOCK:
        layout = _LAYOUT_CACHE.get(key)
    if layout is None:
        try:
            # Saved word sidecars belong to PaddleOCR. Do not accidentally reuse
            # stale Paddle geometry for a page whose active text came from Tesseract.
            layout = (_saved_paddle_layout(ocr, book, int(page))
                      if tag.startswith("paddle|") else None)
            if layout is None and (focus_page is None or int(focus_page) == int(page)):
                # Tesseract is also a useful geometry fallback for older PaddleOCR
                # caches (for example OCR text imported from Heshbil without its
                # original layout sidecar). Word coordinates are matched back to
                # the active page text before any paragraph break is inserted.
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
