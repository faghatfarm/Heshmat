"""Native PDF text extraction helpers copied from Heshbil Reader V2.11.59.

This module keeps the existing geometric extraction and column-order logic intact.
No OCR or narration is performed here.
"""
from __future__ import annotations
import math
import re


def normalize_text(text):
    return re.sub(r"\s+", " ", text or "").strip()

def _line_looks_garbled(line: str) -> bool:
    """Conservatively identify OCR-like noise lines without a full dictionary.

    This is deliberately not a general spelling checker. It targets lines with
    dense punctuation or implausible mixed-case fragments, which are common in
    broken hidden OCR layers and are usually not normal prose.
    """
    value = str(line or "").strip()
    if len(value) < 9:
        return False
    letters = sum(char.isalpha() for char in value)
    digits = sum(char.isdigit() for char in value)
    symbols = sum(not char.isalnum() and not char.isspace() for char in value)
    total = letters + digits + symbols
    if letters >= 5 and symbols >= 4 and symbols / max(1, total) >= 0.24:
        return True

    tokens = re.findall(r"[A-Za-z]+", value)
    if len(tokens) < 6 or letters < 16:
        return False
    mixed = sum(1 for token in tokens
                if len(token) >= 3 and token[0].islower() and any(c.isupper() for c in token[1:]))
    all_caps = sum(1 for token in tokens if len(token) >= 2 and token.isupper())
    title_case = sum(1 for token in tokens
                     if len(token) >= 2 and token[0].isupper() and token[1:].islower())
    short_ratio = sum(1 for token in tokens if len(token) <= 3) / max(1, len(tokens))
    return ((mixed >= 2 and all_caps >= 2 and short_ratio >= 0.65) or
            (all_caps >= 2 and title_case >= 2 and short_ratio >= 0.70 and letters >= 14))

def _tall_share(words):
    return sum(1 for w in words if (w[3] - w[1]) > (w[2] - w[0])) / max(1, len(words))

def _unrotate_box(box, rot, vis_w, vis_h):
    """Convert (x0,y0,x1,y1) from the unrotated page to what is seen on screen."""
    x0, y0, x1, y1 = (float(v) for v in box[:4])
    if rot == 90:
        return (vis_w - y1, x0, vis_w - y0, x1)
    if rot == 270:
        return (y0, vis_h - x1, y1, vis_h - x0)
    return (x0, y0, x1, y1)

def _join_lines(lines):
    """Join text lines into one string, repairing words split by a line-end hyphen."""
    out = ""
    for line in lines:
        line = line.strip()
        if not line:
            continue
        if out and re.search(r"[A-Za-z\u00C0-\u024F\u0600-\u06FF]-$", out) and line[:1].islower():
            out = out[:-1] + line
        else:
            out = f"{out} {line}".strip()
    return re.sub(r"\s+", " ", out).strip()

def _join_pdf_word_tokens(tokens):
    """Join PyMuPDF word tokens without adding spaces around punctuation."""
    out = ""
    closing = set(",.;:!?%)]}،؛؟»”’…")
    opening = set("([{«“‘")
    for token in tokens or ():
        token = str(token or "").strip()
        if not token:
            continue
        if not out:
            out = token
            continue
        first = token[0]
        last = out[-1]
        if (first in closing or last in opening or last in "-\u2010\u00ad/" or
                (first in "'’\u2019" and last.isalnum())):
            out += token
        else:
            out += " " + token
    return out.strip()

def _join_pdf_span_text(spans, direction=(1.0, 0.0)):
    """Conservatively restore spaces between adjacent native PDF text spans.

    This is a fallback for pages where MuPDF does not return word identifiers.
    The gap is measured along the text baseline, so rotated and right-to-left
    lines can be handled without blindly inserting a space at every span edge.
    """
    try:
        dx, dy = float(direction[0]), float(direction[1])
    except (TypeError, ValueError, IndexError):
        dx, dy = 1.0, 0.0
    length = math.hypot(dx, dy)
    if length > 0:
        dx, dy = dx / length, dy / length
    else:
        dx, dy = 1.0, 0.0

    def projected_interval(span):
        try:
            x0, y0, x1, y1 = (float(value) for value in span.get("bbox", ()))
            projections = (x0 * dx + y0 * dy, x0 * dx + y1 * dy,
                           x1 * dx + y0 * dy, x1 * dx + y1 * dy)
            return min(projections), max(projections)
        except (TypeError, ValueError, IndexError):
            return None

    out = ""
    previous_interval = None
    previous_size = 0.0
    closing = set(",.;:!?%)]}،؛؟»”’…")
    opening = set("([{«“‘")
    for span in spans or ():
        raw = str(span.get("text", ""))
        if not raw.strip():
            continue
        value = raw
        if out:
            left = out[-1:]
            right = value[:1]
            explicit_space = left.isspace() or right.isspace()
            no_space_boundary = (
                right in closing or left in opening or left in "-\u2010\u00ad/" or
                (right in "'’\u2019" and left.isalnum())
            )
            current_interval = projected_interval(span)
            gap = None
            if previous_interval is not None and current_interval is not None:
                # Whichever interval ordering is positive gives the physical
                # inter-span gap. This also tolerates RTL span order variations.
                forward_gap = current_interval[0] - previous_interval[1]
                reverse_gap = previous_interval[0] - current_interval[1]
                gap = max(forward_gap, reverse_gap)
            try:
                current_size = float(span.get("size", 0.0) or 0.0)
            except (TypeError, ValueError):
                current_size = 0.0
            # PDF OCR layers often separate a word into adjacent style spans
            # with a physical gap smaller than a normal font-size heuristic.
            # A 6% font-size threshold recovers those missing spaces while
            # remaining above ordinary glyph kerning gaps in typical book fonts.
            threshold = max(0.55, max(previous_size, current_size) * 0.06)
            if not explicit_space and not no_space_boundary and gap is not None and gap >= threshold:
                out += " "
        out += value
        previous_interval = projected_interval(span)
        try:
            previous_size = float(span.get("size", 0.0) or 0.0)
        except (TypeError, ValueError):
            previous_size = 0.0
    return out.strip()


# ---- Smart Pause paragraph indentation support (shared by native PDF layout) ----
def _sp_line_is_rtl(text):
    for char in str(text or ""):
        if "\u0590" <= char <= "\u08ff" or "\ufb1d" <= char <= "\ufdff" or "\ufe70" <= char <= "\ufeff":
            return True
        if char.isalpha():
            return False
    return False


def _sp_line_starts_lowercase(text):
    for char in str(text or ""):
        if char.isalpha():
            return char.islower()
        if char.isdigit():
            return False
    return False


def _sp_line_is_dangling(text):
    words = re.findall(r"[^\W_]+", str(text or ""), flags=re.UNICODE)
    if not words:
        return False
    return words[-1].casefold() in {
        "a", "an", "the", "of", "to", "in", "on", "at", "by", "for", "with", "from",
        "and", "or", "but", "as", "into", "upon", "about", "your", "my", "our", "his",
        "her", "its", "their", "this", "that", "than", "between", "through", "over", "under",
    }


def _sp_line_indent_boundary(lines, index, median_height, page_width, page_height):
    """Detect an indented first line only when the adjacent rows share one margin."""
    if index <= 0 or index + 1 >= len(lines):
        return False
    previous, current, following = lines[index - 1:index + 2]
    try:
        pbox = previous.get("bbox", previous.get("box"))
        cbox = current.get("bbox", current.get("box"))
        nbox = following.get("bbox", following.get("box"))
        px0, py0, px1, py1 = (float(v) for v in pbox)
        cx0, cy0, cx1, cy1 = (float(v) for v in cbox)
        nx0, ny0, nx1, ny1 = (float(v) for v in nbox)
    except (TypeError, ValueError, KeyError):
        return False
    ptext, ctext, ntext = (str(previous.get("text") or ""),
                           str(current.get("text") or ""),
                           str(following.get("text") or ""))
    rtl = _sp_line_is_rtl(ctext)
    if _sp_line_is_rtl(ptext) != rtl or _sp_line_is_rtl(ntext) != rtl:
        return False
    p_edge, c_edge, n_edge = ((-px1, -cx1, -nx1) if rtl else (px0, cx0, nx0))
    baseline_tolerance = max(2.0, median_height * 0.48, page_width * 0.003)
    indent_threshold = max(2.0, median_height * 0.28, page_width * 0.002)
    if abs(p_edge - n_edge) > baseline_tolerance:
        return False
    if c_edge - max(p_edge, n_edge) < indent_threshold:
        return False
    max_gap = max(2.2 * median_height, page_height * 0.018)
    if cy0 - py1 > max_gap or ny0 - cy1 > max_gap:
        return False
    if not ctext.strip() or _sp_line_starts_lowercase(ctext):
        return False
    if re.match(r"^\s*(?:[-*+•●▪◦○]|\d{1,3}[.)]|\[[ xX✓✔]?\])\s+", ctext):
        return False
    if _sp_line_is_dangling(ptext):
        return False
    return True


def _sp_words_to_line_records(words):
    """Group positioned PDF word tuples into line text and physical boxes."""
    clean = [(float(w[0]), float(w[1]), float(w[2]), float(w[3]), str(w[4]))
             for w in words if len(w) >= 5 and str(w[4]).strip()]
    if not clean:
        return []
    heights = sorted(max(1.0, w[3] - w[1]) for w in clean)
    median_h = heights[len(heights) // 2]
    tolerance = 0.55 * median_h
    ordered = sorted(clean, key=lambda w: (w[1] + w[3]) / 2)
    rows, current, current_mean = [], [], 0.0
    for word in ordered:
        center = (word[1] + word[3]) / 2
        if current and abs(center - current_mean) <= tolerance:
            current.append(word)
            current_mean = sum((item[1] + item[3]) / 2 for item in current) / len(current)
        else:
            if current:
                rows.append(current)
            current, current_mean = [word], center
    if current:
        rows.append(current)

    records = []
    for row in rows:
        rtl = _sp_line_is_rtl(" ".join(item[4] for item in row))
        row.sort(key=lambda item: item[0], reverse=rtl)
        records.append({
            "text": " ".join(item[4] for item in row),
            "bbox": (min(item[0] for item in row), min(item[1] for item in row),
                     max(item[2] for item in row), max(item[3] for item in row)),
            "center_y": sum((item[1] + item[3]) / 2 for item in row) / len(row),
        })
    return records


def _words_to_lines(words):
    """Group words (x0,y0,x1,y1,text) into text lines, top to bottom, left to right.
    Returns a list of (line_center_y, line_text)."""
    if not words:
        return []
    heights = sorted(w[3] - w[1] for w in words)
    median_h = heights[len(heights) // 2] or 8.0
    tolerance = 0.55 * median_h
    ordered = sorted(words, key=lambda w: (w[1] + w[3]) / 2)
    lines, current, current_mean = [], [], 0.0
    for w in ordered:
        yc = (w[1] + w[3]) / 2
        if current and abs(yc - current_mean) <= tolerance:
            current.append(w)
            current_mean = sum((x[1] + x[3]) / 2 for x in current) / len(current)
        else:
            if current:
                lines.append((current_mean, current))
            current, current_mean = [w], yc
    if current:
        lines.append((current_mean, current))
    result = []
    for yc, ws in lines:
        ws.sort(key=lambda w: w[0])
        result.append((yc, " ".join(str(w[4]) for w in ws)))
    return result

def spread_page_text(words, page_w, page_h):
    """Extract a two-page landscape spread without flattening paragraph layout.

    Each physical half is ordered independently. Wrapped rows stay in one spoken
    paragraph; a real vertical gap or a first-line indent starts a new paragraph.
    The left half remains before the right half, matching the existing reader order.
    """
    words = [(float(w[0]), float(w[1]), float(w[2]), float(w[3]), str(w[4]))
             for w in words if len(w) >= 5 and str(w[4]).strip()]
    if not words:
        return ""
    mid = float(page_w) / 2.0
    crossing = sum(1 for w in words if w[0] < mid - 3 and w[2] > mid + 3)
    if crossing > 0.08 * len(words):
        return None

    parts = []
    halves = ([w for w in words if (w[0] + w[2]) / 2 < mid],
              [w for w in words if (w[0] + w[2]) / 2 >= mid])
    for half in halves:
        lines = _sp_words_to_line_records(half)
        lines = [line for line in lines
                 if not (re.fullmatch(r"[0-9ivxlcdmIVXLCDM]{1,4}", line["text"].strip()) and
                         (line["center_y"] < page_h * 0.08 or line["center_y"] > page_h * 0.85))]
        if not lines:
            continue
        heights = sorted(max(1.0, line["bbox"][3] - line["bbox"][1]) for line in lines)
        median_h = heights[len(heights) // 2]
        paragraphs, current = [], []
        for index, line in enumerate(lines):
            boundary = False
            if current and index > 0:
                previous = lines[index - 1]
                vertical_gap = line["bbox"][1] - previous["bbox"][3]
                boundary = vertical_gap >= max(2.5, median_h * 0.58)
                if not boundary:
                    boundary = _sp_line_indent_boundary(lines, index, median_h,
                                                         float(page_w), float(page_h))
            if boundary and current:
                paragraphs.append(" ".join(current).strip())
                current = []
            current.append(line["text"].strip())
        if current:
            paragraphs.append(" ".join(current).strip())
        if paragraphs:
            parts.append("\n\n".join(value for value in paragraphs if value))
    return "\n\n".join(parts)


def _pdf_words_for_line(page_words, line_bbox, direction=(1.0, 0.0)):
    """Find word records belonging to a line by geometry, never block numbers.

    ``dict`` and ``words`` extraction can enumerate image/text blocks
    differently. Bounding-box overlap keeps the two outputs aligned even when
    an image block appears before the first text block.
    """
    try:
        x0, y0, x1, y1 = (float(value) for value in line_bbox[:4])
        dx, dy = float(direction[0]), float(direction[1])
    except (TypeError, ValueError, IndexError):
        return []
    length = math.hypot(dx, dy)
    if length <= 0:
        dx, dy = 1.0, 0.0
    else:
        dx, dy = dx / length, dy / length
    nx, ny = -dy, dx

    def project_box(box, vx, vy):
        bx0, by0, bx1, by1 = (float(value) for value in box[:4])
        values = (bx0 * vx + by0 * vy, bx0 * vx + by1 * vy,
                  bx1 * vx + by0 * vy, bx1 * vx + by1 * vy)
        return min(values), max(values)

    line_along = project_box((x0, y0, x1, y1), dx, dy)
    line_normal = project_box((x0, y0, x1, y1), nx, ny)
    normal_size = max(1.0, line_normal[1] - line_normal[0])
    selected = []
    for word in page_words or ():
        try:
            if len(word) < 5 or not str(word[4]).strip():
                continue
            box = tuple(float(value) for value in word[:4])
            along = project_box(box, dx, dy)
            normal = project_box(box, nx, ny)
            overlap = max(0.0, min(line_normal[1], normal[1]) - max(line_normal[0], normal[0]))
            ratio = overlap / max(1.0, min(normal_size, normal[1] - normal[0]))
            center = (along[0] + along[1]) / 2.0
            if ratio < 0.35 or center < line_along[0] - 1.5 or center > line_along[1] + 1.5:
                continue
            selected.append((center, str(word[4]).strip()))
        except (TypeError, ValueError, IndexError):
            continue
    selected.sort(key=lambda item: item[0])
    return [value for _position, value in selected]

def _compact_pdf_text(value):
    return re.sub(r"[^\w]", "", str(value or ""), flags=re.UNICODE).casefold()

def _line_is_garbled_margin_text(text, bbox, page_height):
    """Drop only strongly garbled text in the physical page margins."""
    try:
        top, bottom = float(bbox[1]), float(bbox[3])
        height = max(1.0, float(page_height))
    except (TypeError, ValueError, IndexError):
        return False
    in_margin = (top <= height * 0.12) or (bottom >= height * 0.93)
    return in_margin and _line_looks_garbled(text)

def _native_columns(blocks, width):
    """Split a shared MuPDF block only across a sustained, empty gutter.

    Some PDFs paint both columns in alternating order *inside* a single
    text block. Block-level sorting cannot disambiguate the resulting rows.
    Require paired lines with a real horizontal separation and keep any
    spanning heading/footer outside the column region.
    """
    lines = [line for _, group in blocks for line in group]
    if len(lines) < 6:
        return None
    left, right, center = [], [], []
    for line in lines:
        x0, y0, x1, y1 = line["bbox"]
        if x1 <= x0 or y1 <= y0:
            return None
        if x1 <= width * .49:
            left.append(line)
        elif x0 >= width * .51:
            right.append(line)
        else:
            center.append(line)
    if min(len(left), len(right)) < 3:
        return None

    def body(side):
        return sorted((line for line in side
                       if line["bbox"][2] - line["bbox"][0] >= width * .16
                       and len(line["text"].split()) >= 3), key=lambda r: r["bbox"][1])

    # Sweep rather than comparing every pair of lines on dense pages.
    a, b = body(left), body(right)
    i = j = 0
    pairs = []
    while i < len(a) and j < len(b):
        x, y = a[i]["bbox"], b[j]["bbox"]
        overlap = min(x[3], y[3]) - max(x[1], y[1])
        if overlap >= .5 * min(x[3]-x[1], y[3]-y[1]) and y[0]-x[2] >= .05 * width:
            pairs.append((x, y))
            i += 1
            j += 1
        elif x[3] < y[3]:
            i += 1
        else:
            j += 1
    if len(pairs) < 3 or len(pairs) * 2 < min(len(a), len(b)):
        return None
    top = min(box[1] for box in pairs[0])
    bottom = max(box[3] for box in pairs[-1])
    if any(line["bbox"][3] > top and line["bbox"][1] < bottom for line in center):
        return None
    # Include uneven column tails and leading lines until a spanning
    # heading, footer or a wide vertical gap. Do not mix in margin folios.
    header = max((r["bbox"][3] for r in center if r["bbox"][3] <= top), default=0)
    footer = min((r["bbox"][1] for r in center if r["bbox"][1] >= bottom), default=float("inf"))
    for line in sorted(a + b, key=lambda r: r["bbox"][1], reverse=True):
        _, y, _, end = line["bbox"]
        if header <= y < top and top-end < 2 * (end-y):
            top = y
    for line in sorted(a + b, key=lambda r: r["bbox"][1]):
        _, y, _, end = line["bbox"]
        if bottom < end <= footer and y-bottom < 2 * (end-y):
            bottom = end
    # Leave existing block ordering alone when there is no shared block.
    if not any(any(r["bbox"][2] <= width * .49 for r in group)
               and any(r["bbox"][0] >= width * .51 for r in group)
               for _, group in blocks):
        return None
    rtl = sum(_sp_line_is_rtl(line["text"]) for line in a + b) > (len(a) + len(b)) / 2
    lanes = [[], [], [], []]
    for _, group in blocks:
        buckets = [[], [], [], []]
        for line in group:
            x0, y0, x1, y1 = line["bbox"]
            lane = 0 if y1 <= top else 3 if y0 >= bottom else 1 if x1 <= width * .49 else 2
            buckets[lane].append(line)
        for lane, items in zip(lanes, buckets):
            if items:
                items.sort(key=lambda r: r["bbox"][1])
                rects = [r["bbox"] for r in items]
                box = (min(r[0] for r in rects), min(r[1] for r in rects),
                       max(r[2] for r in rects), max(r[3] for r in rects))
                lane.append((box, items))
    if rtl:
        lanes[1], lanes[2] = lanes[2], lanes[1]
    return [entry for lane in lanes for entry in sorted(lane, key=lambda e: (e[0][1], e[0][0]))]


def _block_page_text(page, unrotated=False, page_words=None):
    """Extract native PDF text while preserving visual paragraph/heading layout.

    PyMuPDF's plain ``blocks`` text can flatten several paragraphs into one
    continuous block. Also, joining styled ``dict`` spans directly can remove
    word spaces when the PDF positions text runs geometrically instead of
    storing literal spaces. Prefer MuPDF's word tokens (which reconstruct
    spaces from positions), with a geometry-based span fallback. Keep line
    geometry and font sizes for paragraph gaps and display-heading cues.
    The existing block/column ordering is retained.
    """
    page_width = float(page.rect.width) or 1.0
    rot = int(getattr(page, "rotation", 0) or 0) % 360
    vis_w, vis_h = float(page.rect.width), float(page.rect.height)

    try:
        structured = page.get_text("dict", sort=False)
    except Exception:
        structured = None

    if page_words is None:
        try:
            page_words = page.get_text("words", sort=False)
        except Exception:
            page_words = None
    structured_blocks = []
    font_sizes = []
    if isinstance(structured, dict):
        for block_index, block in enumerate(structured.get("blocks", [])):
            if int(block.get("type", 0) or 0) != 0:
                continue
            line_records = []
            for line_index, line in enumerate(block.get("lines", [])):
                spans = [span for span in line.get("spans", [])
                         if str(span.get("text", "")).strip()]
                try:
                    bbox = tuple(float(value) for value in line.get("bbox", block.get("bbox", (0, 0, 0, 0))))
                    if unrotated:
                        bbox = _unrotate_box(bbox, rot, vis_w, vis_h)
                except Exception:
                    bbox = (0.0, 0.0, 0.0, 0.0)
                direction = line.get("dir", (1.0, 0.0))
                # Span text plus physical gaps is the primary source. This can
                # restore missing spaces inside a MuPDF word token when the PDF
                # stores adjacent words in separate styled text spans.
                span_text = _join_pdf_span_text(spans, direction)
                # If spans are absent or empty, recover words by their actual
                # bounding boxes. Do not use (block_index, line_index): image
                # blocks can shift the identifiers between PyMuPDF APIs.
                if span_text:
                    text = span_text
                    geometry_tokens = _pdf_words_for_line(page_words, bbox, direction)
                    if geometry_tokens:
                        word_text = _join_pdf_word_tokens(geometry_tokens)
                        if (_compact_pdf_text(word_text) == _compact_pdf_text(span_text)
                                and len(word_text.split()) > len(span_text.split())):
                            text = word_text
                else:
                    geometry_tokens = _pdf_words_for_line(page_words, bbox, direction)
                    text = _join_pdf_word_tokens(geometry_tokens)
                if not text:
                    continue
                # Remove only obvious OCR garbage in top/bottom page margins.
                # Ordinary running titles, page numbers and body text survive.
                if _line_is_garbled_margin_text(text, bbox, vis_h):
                    continue
                sizes = [float(span.get("size", 0.0) or 0.0) for span in spans
                         if float(span.get("size", 0.0) or 0.0) > 0]
                font_sizes.extend(sizes)
                line_records.append({
                    "text": text,
                    "bbox": bbox,
                    "font_size": max(sizes) if sizes else 0.0,
                })
            if line_records:
                try:
                    bbox = tuple(float(value) for value in block.get("bbox", (0, 0, 0, 0)))
                    if unrotated:
                        bbox = _unrotate_box(bbox, rot, vis_w, vis_h)
                except Exception:
                    bbox = (0.0, 0.0, 0.0, 0.0)
                structured_blocks.append((bbox, line_records))

    if structured_blocks:
        sorted_fonts = sorted(font_sizes)
        page_median_font = (sorted_fonts[len(sorted_fonts) // 2] if sorted_fonts else 0.0)
        all_line_heights = [max(1.0, line["bbox"][3] - line["bbox"][1])
                            for _bbox, lines in structured_blocks for line in lines
                            if line["bbox"][3] > line["bbox"][1]]
        sorted_heights = sorted(all_line_heights)
        median_line_height = (sorted_heights[len(sorted_heights) // 2]
                              if sorted_heights else 10.0)
        # Typical leading is smaller than a paragraph gap. A 0.58 line-height
        # threshold catches paragraph spacing but leaves ordinary wrapped lines
        # in the same speech unit.
        paragraph_gap_threshold = max(2.5, median_line_height * 0.58)

        blocks = []
        columns = _native_columns(structured_blocks, page_width)
        for bbox, lines in columns or structured_blocks:
            parts = []
            previous_line = None
            previous_was_heading = False
            local_heights = sorted(max(1.0, float(line["bbox"][3]) - float(line["bbox"][1]))
                                   for line in lines if line.get("bbox"))
            local_median_height = local_heights[len(local_heights) // 2] if local_heights else median_line_height
            indent_starts = {index for index in range(1, len(lines) - 1)
                             if _sp_line_indent_boundary(lines, index, local_median_height,
                                                         page_width, vis_h)}
            for line_index, line in enumerate(lines):  # retain PyMuPDF's content order within a block
                text = re.sub(r"[ \t]+", " ", line["text"]).strip()
                if not text:
                    continue
                font_size = float(line.get("font_size", 0.0) or 0.0)
                # Heading text is separated only when both its typography and
                # lexical shape look like a standalone heading. This avoids
                # pausing on every bold phrase or list item.
                heading_style = (
                    page_median_font > 0 and font_size >= page_median_font * 1.20 and
                    _looks_like_heading_unit(text)
                )
                if previous_line is not None:
                    previous_bottom = float(previous_line["bbox"][3])
                    current_top = float(line["bbox"][1])
                    vertical_gap = current_top - previous_bottom
                    separator = "\n\n" if (
                        vertical_gap >= paragraph_gap_threshold or
                        line_index in indent_starts or
                        heading_style or previous_was_heading
                    ) else "\n"
                    parts.append(separator)
                elif heading_style:
                    # A heading at the top of a block is already separated from
                    # previous blocks when blocks are joined below.
                    pass
                parts.append(text)
                previous_line = line
                previous_was_heading = heading_style
            value = "".join(parts).strip()
            if not value:
                continue
            x0, y0, x1, y1 = bbox
            blocks.append((float(y0), float(x0), float(y1), float(x1), value))
        if columns:
            return "\n\n".join(b[4] for b in blocks).strip()
    else:
        # Compatibility fallback for lightweight/mock pages and older PyMuPDF
        # builds without dict output. Preserve any newlines rather than erasing
        # every potential paragraph boundary with a blanket whitespace regex.
        raw_blocks = page.get_text("blocks", sort=False)
        blocks = []
        for block in raw_blocks:
            if len(block) < 7 or int(block[6]) != 0:
                continue
            if unrotated:
                bx = _unrotate_box(block, rot, vis_w, vis_h)
                block = (bx[0], bx[1], bx[2], bx[3]) + tuple(block[4:])
            value = str(block[4])
            value = re.sub(r"(?<=\w)-[ \t]*\n[ \t]*(?=\w)", "", value)
            value = re.sub(r"[ \t]+", " ", value).strip()
            if value:
                blocks.append((float(block[1]), float(block[0]),
                               float(block[3]), float(block[2]), value))

    if not blocks:
        return ""
    narrow = [b for b in blocks if (b[3] - b[1]) < page_width * 0.72]
    split_x = None
    if len(narrow) >= 4:
        x_positions = sorted(b[1] for b in narrow)
        gaps = [(x_positions[i + 1] - x_positions[i], i)
                for i in range(len(x_positions) - 1)]
        if gaps:
            gap, idx = max(gaps)
            if (gap >= page_width * 0.12 and idx + 1 >= 2
                    and len(x_positions) - idx - 1 >= 2):
                split_x = (x_positions[idx] + x_positions[idx + 1]) / 2
    if split_x is None:
        ordered = sorted(blocks, key=lambda b: (b[0], b[1]))
    else:
        full = [b for b in blocks if (b[3] - b[1]) >= page_width * 0.72]
        cols = [b for b in blocks if b not in full]
        left = sorted((b for b in cols if (b[1] + b[3]) / 2 < split_x),
                      key=lambda b: (b[0], b[1]))
        right = sorted((b for b in cols if (b[1] + b[3]) / 2 >= split_x),
                       key=lambda b: (b[0], b[1]))
        column_items = left + right
        if full:
            full = sorted(full, key=lambda b: (b[0], b[1]))
            first_col_y = min((b[0] for b in column_items), default=0)
            last_col_y = max((b[2] for b in column_items), default=0)
            before = [b for b in full if b[0] <= first_col_y]
            after = [b for b in full if b[0] >= last_col_y]
            middle = [b for b in full if b not in before and b not in after]
            ordered = before + column_items + middle + after
        else:
            ordered = column_items
    return "\n\n".join(b[4] for b in ordered).strip()

def _page_uses_unrotated_word_coordinates(rotation, words, book_unrotated=None):
    """Infer PyMuPDF's word-coordinate orientation for one rotated page.

    A document-wide median can be wrong for PDFs that mix scanned spreads,
    portrait pages, and pages saved with different rotation metadata. When a
    page has enough words, inspect that page directly; use the document-level
    result only for sparse pages where a local estimate would be unreliable.
    """
    rotation = int(rotation or 0) % 360
    if rotation not in (90, 270):
        return False
    valid_words = [word for word in (words or ()) if len(word) >= 5 and str(word[4]).strip()]
    if len(valid_words) >= 30:
        return _tall_share(valid_words) >= 0.60
    return bool(book_unrotated)

def _extract_native_page_text(page, unrotated=None, page_words=None, return_layout=False):
    """Use the same rotation- and spread-aware path for full extraction and Undo OCR.

    `return_layout=True` returns (text, "spread"|"blocks") for extraction
    diagnostics. A single-page restore infers orientation from its own words;
    whole-book extraction can pass its document-level fallback for sparse pages.
    """
    try:
        words = page.get_text("words", sort=False) if page_words is None else page_words
    except Exception:
        words = []
    rotation = int(getattr(page, "rotation", 0) or 0) % 360
    page_width = float(page.rect.width) or 1.0
    page_height = float(page.rect.height) or 1.0
    if unrotated is None:
        unrotated = _page_uses_unrotated_word_coordinates(rotation, words, None)
    else:
        unrotated = bool(unrotated and rotation in (90, 270))
    if unrotated:
        words = [_unrotate_box(word, rotation, page_width, page_height) + tuple(word[4:])
                 for word in words]

    # A wide landscape scan is often two physical book pages in one PDF page.
    # Read the entire left page before the right page. If it is not a spread,
    # preserve the normal geometry-aware block/column extractor.
    if page_width >= page_height * 1.2:
        spread_text = spread_page_text(words, page_width, page_height)
        if spread_text is not None:
            return (spread_text, "spread") if return_layout else spread_text
    text = _block_page_text(page, unrotated, words)
    return (text, "blocks") if return_layout else text

def _looks_like_heading_unit(text):
    """Conservative text-only heading detector for isolated PDF text blocks.

    This deliberately avoids trying to infer font size from flattened OCR text.
    It recognizes obvious all-caps/title-case headings and short, standalone
    display phrases, while rejecting normal sentence/list paragraphs.
    """
    value = normalize_text(text)
    if not value or len(value) > 160:
        return False
    words = re.findall(r"[^\W_]+(?:['’][^\W_]+)?", value, flags=re.UNICODE)
    if not 2 <= len(words) <= 20:
        return False
    if re.match(r"^(?:\d+[.)]|[•●▪◦*-])\s*", value):
        return False
    if value[-1:] in ".!;:,؟۔":
        return False
    # A block containing internal sentence/phrase punctuation is body text.
    # One terminal question mark is allowed for display headings phrased as a
    # question (common in marketing books and magazine layouts).
    terminal_question = value.endswith("?")
    punctuation_count = sum(value.count(mark) for mark in ".!?؟۔;:,")
    if punctuation_count > (1 if terminal_question else 0):
        return False

    letters = [char for char in value if char.isalpha()]
    if not letters:
        return False
    uppercase_ratio = sum(char.isupper() for char in letters) / len(letters)
    titlecase_ratio = sum(bool(word[:1].isupper()) for word in words) / len(words)
    strong_heading_style = uppercase_ratio >= 0.55 or titlecase_ratio >= 0.65
    if strong_heading_style:
        return True
    if terminal_question:
        return False

    # Some printed display headings use sentence case rather than title case
    # (for example, "Prepare yourself to write"). Keep this fallback short and
    # reject common sentence openings to avoid pausing every short sentence.
    first = words[0].casefold()
    sentence_openers = {
        "a", "an", "and", "as", "at", "because", "but", "for", "from",
        "he", "here", "however", "i", "if", "in", "it", "on", "or",
        "she", "so", "that", "the", "there", "they", "this", "to",
        "we", "when", "where", "which", "while", "who", "you",
    }
    return (len(value) <= 58 and 3 <= len(words) <= 8 and first not in sentence_openers)

def extract_native_page_text(page, return_layout=False):
    """Public Heshmat wrapper around Heshbil's existing extraction routine."""
    return _extract_native_page_text(page, unrotated=None, page_words=None,
                                    return_layout=return_layout)
