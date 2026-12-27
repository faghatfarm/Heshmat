"""Optional offline OCR helpers for Heshbil Reader.

The Tesseract executable is installed separately on Windows. Language models are
kept inside %USERPROFILE%/.heshbil_reader/ocr/tessdata so OCR setup never edits a
system-wide Tesseract installation. No PDF text is sent over the network.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import unicodedata
from pathlib import Path


class OCRError(RuntimeError):
    """A clear, user-displayable OCR setup or recognition error."""


LANGUAGES = {
    "fas+eng": "Persian + English",
    "fas": "Persian only",
    "eng": "English only",
}


def find_tesseract(explicit: str | None = None) -> str | None:
    """Find Tesseract without requiring a global PATH modification."""
    candidates: list[str] = []
    if explicit:
        candidates.append(str(explicit))
    env_cmd = os.environ.get("HESHBIL_TESSERACT_CMD")
    if env_cmd:
        candidates.append(env_cmd)
    found = shutil.which("tesseract")
    if found:
        candidates.append(found)

    if os.name == "nt":
        program_files = os.environ.get("ProgramFiles", r"C:\Program Files")
        program_files_x86 = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
        local = os.environ.get("LOCALAPPDATA", "")
        candidates.extend([
            str(Path(program_files) / "Tesseract-OCR" / "tesseract.exe"),
            str(Path(program_files_x86) / "Tesseract-OCR" / "tesseract.exe"),
        ])
        if local:
            candidates.append(str(Path(local) / "Programs" / "Tesseract-OCR" / "tesseract.exe"))

    seen = set()
    for candidate in candidates:
        key = os.path.normcase(os.path.abspath(candidate))
        if key in seen:
            continue
        seen.add(key)
        if Path(candidate).is_file():
            return str(Path(candidate))
    return None


def installed_languages(tesseract_cmd: str, tessdata_dir: str | Path) -> set[str]:
    """Ask the executable which models it can load from our private model folder."""
    command = [str(tesseract_cmd), "--list-langs", "--tessdata-dir", str(tessdata_dir)]
    try:
        result = subprocess.run(command, capture_output=True, timeout=20, check=False,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise OCRError(f"Could not start Tesseract: {exc}") from exc
    output = (result.stdout or b"").decode("utf-8", errors="replace")
    if result.returncode != 0:
        error = (result.stderr or b"").decode("utf-8", errors="replace").strip()
        raise OCRError(error or "Tesseract could not read the OCR language folder.")
    # Tesseract prints a heading followed by one language code per line.
    return {line.strip() for line in output.splitlines()[1:] if line.strip()}


def check_ocr_support(language: str, tessdata_dir: str | Path,
                      tesseract_cmd: str | None = None) -> tuple[str, set[str]]:
    """Return (executable, installed models), or explain exactly what is missing."""
    if language not in LANGUAGES:
        raise OCRError(f"Unsupported OCR language selection: {language}")
    exe = find_tesseract(tesseract_cmd)
    if not exe:
        raise OCRError(
            "Tesseract OCR is not installed. Close Heshbil Reader and run "
            "INSTALL_OCR.bat in the application folder. Then restart Heshbil Reader."
        )
    data_dir = Path(tessdata_dir)
    required = set(language.split("+"))
    missing_files = [code for code in required
                     if not (data_dir / f"{code}.traineddata").is_file()]
    if missing_files:
        raise OCRError(
            "OCR language data is missing: " + ", ".join(missing_files) + ". "
            "Close Heshbil Reader and run INSTALL_OCR.bat to install Persian and English models."
        )
    available = installed_languages(exe, data_dir)
    missing = required - available
    if missing:
        raise OCRError(
            "Tesseract could not load these OCR models: " + ", ".join(sorted(missing)) + ". "
            "Run INSTALL_OCR.bat again, then restart Heshbil Reader."
        )
    return exe, available


def clean_ocr_text(text: str) -> str:
    """Clean control characters while preserving Persian/Arabic Unicode and line layout."""
    text = unicodedata.normalize("NFC", str(text or "")).lstrip("\ufeff")
    text = text.replace("\x00", "").replace("\x0c", "\n")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = [line.rstrip() for line in text.split("\n")]
    # Tesseract may emit a form-feed at EOF or several empty lines.
    out: list[str] = []
    blank_count = 0
    for line in lines:
        line = line.strip()
        if not line:
            blank_count += 1
            if out and blank_count <= 1:
                out.append("")
            continue
        blank_count = 0
        out.append(line)
    return "\n".join(out).strip()


def render_page_png(page, dpi: int = 300, max_edge: int = 4500) -> bytes:
    """Render one PDF page as grayscale PNG, capped to control memory use."""
    try:
        import fitz
    except ImportError as exc:
        raise OCRError("PyMuPDF is not installed. Run SETUP_FIRST_TIME.bat.") from exc
    rect = page.rect
    longest_points = max(float(rect.width), float(rect.height), 1.0)
    scale = float(dpi) / 72.0
    if longest_points * scale > max_edge:
        scale = max_edge / longest_points
    try:
        pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale),
                              colorspace=fitz.csGRAY, alpha=False, annots=False)
        return pix.tobytes("png")
    except Exception as exc:
        raise OCRError(f"Could not render PDF page for OCR: {exc}") from exc


def ocr_text_score(text: str) -> int:
    """Estimate how much readable text a Tesseract pass recovered.

    This is used to choose between page-segmentation modes. It deliberately
    counts Unicode letters and digits, so Persian/Arabic text is scored just
    like Latin text.
    """
    value = clean_ocr_text(text)
    if not value:
        return 0
    words = re.findall(r"\w+", value, flags=re.UNICODE)
    readable = sum(1 for char in value if char.isalnum())
    non_space = sum(1 for char in value if not char.isspace())
    density = readable / max(1, non_space)
    lines = sum(1 for line in value.splitlines() if line.strip())
    return int(readable * (0.8 + 0.2 * density) + len(words) * 5 + lines * 3)


def _needs_ocr_retry(text: str) -> bool:
    """Retry sparse-looking pages; covers title pages and partial text layers."""
    value = clean_ocr_text(text)
    words = re.findall(r"\w+", value, flags=re.UNICODE)
    lines = [line for line in value.splitlines() if line.strip()]
    return len(value) < 180 or len(words) < 22 or len(lines) < 3


def image_has_dark_background(png_bytes: bytes) -> bool:
    """Estimate page polarity from the grayscale median; True for light text on dark paper."""
    try:
        from io import BytesIO
        from PIL import Image, ImageOps
        with Image.open(BytesIO(png_bytes)) as source:
            histogram = ImageOps.grayscale(source).histogram()
        total = sum(histogram)
        if total <= 0:
            return False
        midpoint = (total + 1) // 2
        running = 0
        median = 255
        for value, count in enumerate(histogram):
            running += count
            if running >= midpoint:
                median = value
                break
        return median < 127
    except Exception:
        return False


def _enhance_png_for_ocr(png_bytes: bytes) -> bytes:
    """Build a contrast-normalized grayscale variant, normalizing dark-page polarity."""
    try:
        from io import BytesIO
        from PIL import Image, ImageEnhance, ImageOps
        with Image.open(BytesIO(png_bytes)) as source:
            image = ImageOps.grayscale(source)
            # Some PDFs are designed as white text on a black page. Normalize
            # this polarity for OCR models trained mostly on dark text/light paper.
            if image_has_dark_background(png_bytes):
                image = ImageOps.invert(image)
            image = ImageOps.autocontrast(image, cutoff=1)
            image = ImageEnhance.Contrast(image).enhance(1.35)
            image = ImageEnhance.Sharpness(image).enhance(1.25)
            output = BytesIO()
            image.save(output, format="PNG")
            return output.getvalue()
    except Exception:
        # The original rendered image remains valid; enhancement is optional.
        return png_bytes


def remove_horizontal_underlines_png(png_bytes: bytes, *, rule_fraction: float = .014) -> tuple[bytes, dict]:
    """Remove long, thin horizontal rules (especially text underlines) for OCR.

    Underlined scan text can merge with the baseline and be rejected by text
    detectors or split by recognizers.  We isolate long horizontal ink strokes
    with a morphology opening, retain only thin/wide components, and inpaint
    those strokes.  The original image is never modified and should still be
    tried as a separate OCR candidate.

    OpenCV is optional for the Tesseract-only installation.  PaddleOCR's
    optional dependencies include it, so the Paddle path normally has this
    preprocessing available.  On systems without OpenCV we simply return the
    original image and a clear diagnostic status.
    """
    info = {
        "available": False,
        "segments_removed": 0,
        "pixels_removed": 0,
        "min_segment_width": 0,
        "status": "unchanged",
    }
    try:
        import cv2
        import numpy as np
        from io import BytesIO
        from PIL import Image

        with Image.open(BytesIO(png_bytes)) as source:
            gray = np.asarray(source.convert("L"), dtype=np.uint8)
        height, width = gray.shape[:2]
        if width < 120 or height < 80:
            info["status"] = "image_too_small"
            return png_bytes, info

        # Input should be normalized to dark ink on a light background. Keep a
        # polarity guard here as this helper is also used by Tesseract callers.
        if image_has_dark_background(png_bytes):
            gray = 255 - gray

        # A horizontal opening extracts rules that are much longer than they
        # are thick; ordinary letter strokes mostly disappear at this scale.
        kernel_width = max(21, min(91, int(round(width * 0.018))))
        if kernel_width % 2 == 0:
            kernel_width += 1
        binary = cv2.threshold(gray, 0, 255,
                               cv2.THRESH_BINARY_INV | cv2.THRESH_OTSU)[1]
        kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (kernel_width, 1))
        horizontal = cv2.morphologyEx(binary, cv2.MORPH_OPEN, kernel)
        del binary
        count, labels, stats, _centroids = cv2.connectedComponentsWithStats(
            horizontal, connectivity=8
        )
        min_width = max(32, int(round(width * rule_fraction)))
        max_height = max(3, int(round(height * 0.0025)))
        # Reuse the now-dead uint8 work buffer instead of another full page.
        mask = horizontal
        mask.fill(0)
        kept = 0
        for component in range(1, count):
            x, y, box_width, box_height, area = map(int, stats[component])
            aspect = box_width / max(1, box_height)
            # Exclude page borders and thick table bars. Text underlines are
            # thin, close to a text row, and generally occupy a short fraction
            # of page width (often one word or one paragraph line).
            if (box_width >= min_width and box_height <= max_height and
                    aspect >= 8.0 and area >= min_width):
                # Limit the comparison to this component's bounding rectangle.
                region = (slice(y, y + box_height), slice(x, x + box_width))
                mask[region][labels[region] == component] = 255
                kept += 1

        del labels, stats, _centroids
        if kept == 0:
            info.update({"available": True, "min_segment_width": min_width,
                         "status": "no_horizontal_underlines_found"})
            return png_bytes, info

        # Extend only one pixel above/below the rule so antialiasing is also
        # removed without erasing the lower portions of letters/descenders.
        mask = cv2.dilate(mask, cv2.getStructuringElement(cv2.MORPH_RECT, (1, 3)))
        removed_pixels = int(cv2.countNonZero(mask))
        cleaned = cv2.inpaint(gray, mask, 2.0, cv2.INPAINT_TELEA)
        output = BytesIO()
        Image.fromarray(cleaned).save(output, format="PNG", optimize=True)
        info.update({
            "available": True,
            "segments_removed": int(kept),
            "pixels_removed": removed_pixels,
            "min_segment_width": min_width,
            "status": "underlines_removed",
        })
        return output.getvalue(), info
    except Exception as exc:
        info["status"] = f"preprocessing_unavailable: {type(exc).__name__}: {exc}"
        return png_bytes, info


def _print_rows(png_bytes: bytes):
    """Ink bounds on clean grayscale pages. None means unknown, [] means uniform.

    Use only to corroborate OCR layout, never to crop the recognition input.
    Any noise, skew or split glyphs can veto the layout shortcut.
    """
    try:
        from io import BytesIO
        from PIL import Image
        import numpy as np
        with Image.open(BytesIO(png_bytes)) as image:
            if image.mode != "L":
                return None
            low, high = image.getextrema()
            if high == low:
                return []
            if high < 250 or low > 100:
                return None
            gray = np.asarray(image)
        ink = gray != high
        edges = np.flatnonzero(np.diff(np.r_[False, ink.any(axis=1), False]))
        if len(edges) > 400:
            return None
        rows = []
        for top, end in edges.reshape(-1, 2):
            cols = np.flatnonzero(ink[top:end].any(axis=0))
            if top == 0 or end == gray.shape[0] or not cols.size:
                return None
            if rows and top - rows[-1][3] <= 5:  # detached dots / diacritics
                x, y, right, _ = rows.pop()
                rows.append((min(x, cols[0]), y, max(right, cols[-1]), end))
            else:
                rows.append((cols[0], top, cols[-1], end))
        return rows or None
    except Exception:
        return None


def _regular_wraps(boxes):
    """Find ordinary line steps next to a much larger, visible paragraph gap."""
    import statistics
    if len(boxes) < 5:
        return set()
    height = statistics.median(b[3] - b[1] for b in boxes)
    widths = [b[2] - b[0] for b in boxes]
    width = statistics.median(widths)
    if height <= 0 or width < 6 * height:
        return set()
    steps = [b[1] - a[1] for a, b in zip(boxes, boxes[1:])]
    normal = statistics.median(steps)
    if (normal < height * .9 or normal > height * 2 or min(steps) < .75 * normal
            or max(steps) < 1.55 * normal):
        return set()
    return {i for i, step in enumerate(steps, 1)
            if i < len(steps) and steps[i] >= 1.55 * normal
            and abs(step - normal) <= .12 * normal
            and min(widths[i-1:i+1]) >= width * .8
            and abs(boxes[i][0] - boxes[i-1][0]) <= .2 * height
            and all(.8 * height <= b[3] - b[1] <= 1.2 * height for b in boxes[i-1:i+1])}


def _reconcile_paragraphs(text, rows):
    """Keep ambiguous breaks, indents, short lines and actual paragraph gaps."""
    if not rows or "\n\n" not in text:
        return text
    lines = re.split(r"\n+", text)
    if len(lines) != len(rows):
        return text
    wraps = _regular_wraps(rows)
    if not wraps:
        return text
    breaks = re.findall(r"\n+", text)
    return lines[0] + "".join(("\n" if i in wraps else breaks[i-1]) + line
                              for i, line in enumerate(lines[1:], 1))


def _split_horizontal_bands(png_bytes: bytes, bands: int = 3, overlap: float = 0.06):
    """Yield overlapping full-width bands for pages with widely spaced text."""
    try:
        from io import BytesIO
        from PIL import Image
        with Image.open(BytesIO(png_bytes)) as source:
            image = source.convert("L")
            width, height = image.size
            step = height / max(1, bands)
            margin = int(step * max(0.0, min(overlap, 0.2)))
            for index in range(bands):
                top = max(0, int(index * step) - margin)
                bottom = min(height, int((index + 1) * step) + margin)
                if bottom <= top:
                    continue
                output = BytesIO()
                crop = image.crop((0, top, width, bottom))
                low, high = crop.getextrema()
                if low == high:
                    continue  # Single-character PSM can hallucinate on empty strips.
                crop.save(output, format="PNG")
                yield output.getvalue()
    except Exception:
        return


def _deduplicate_ocr_lines(text: str) -> str:
    """Remove near-identical lines produced by the overlapping OCR bands."""
    from difflib import SequenceMatcher
    kept: list[str] = []
    normalized: list[str] = []
    for line in clean_ocr_text(text).splitlines():
        value = line.strip()
        if not value:
            continue
        key = re.sub(r"\s+", "", unicodedata.normalize("NFKC", value)).casefold()
        if not key:
            continue
        duplicate = False
        for previous in normalized[-12:]:
            if key == previous or (min(len(key), len(previous)) >= 8 and
                    SequenceMatcher(None, key, previous).ratio() >= 0.90):
                duplicate = True
                break
        if not duplicate:
            kept.append(value)
            normalized.append(key)
    return "\n".join(kept).strip()


def _recognize_sparse_bands(png_bytes: bytes, language: str, tesseract_cmd: str,
                            tessdata_dir: str | Path, timeout: int) -> str:
    """Recover isolated headings/paragraphs missed by whole-page layout analysis.

    This is a fallback only. Each overlapping horizontal band is processed as
    sparse text (PSM 11) and single-character mode (PSM 10); the stronger pass is
    retained for that band and duplicate overlap lines are removed.
    """
    recognized = []
    for band in _split_horizontal_bands(png_bytes, bands=3, overlap=0.06):
        candidates = []
        for psm in (11, 10):
            try:
                value = _run_tesseract_pass(
                    band, language, tesseract_cmd, tessdata_dir,
                    psm=psm, timeout=timeout,
                )
                if value:
                    candidates.append((psm, value))
            except OCRError:
                continue
        if candidates:
            sparse = next((value for psm, value in candidates if psm == 11), "")
            single_line = next((value for psm, value in candidates if psm == 10), "")
            # PSM 10 often reads an isolated Persian/Arabic line more accurately
            # than sparse-text mode. Prefer it when coverage is comparable;
            # otherwise keep PSM 11 because it may have found more text blocks.
            if (single_line and sparse and
                    ocr_text_score(single_line) >= ocr_text_score(sparse) * 0.94):
                recognized.append(single_line)
            else:
                recognized.append(max((value for _psm, value in candidates), key=ocr_text_score))
    return _deduplicate_ocr_lines("\n".join(recognized))


def _run_tesseract_pass(png_bytes: bytes, language: str, tesseract_cmd: str,
                        tessdata_dir: str | Path, psm: int, timeout: int) -> str:
    """Run one Tesseract page-segmentation pass."""
    command = [
        str(tesseract_cmd), "stdin", "stdout",
        "--tessdata-dir", str(tessdata_dir),
        "-l", language, "--oem", "1", "--psm", str(psm),
        # PyMuPDF renders at a known DPI but PNGs do not consistently retain
        # that metadata. Tell Tesseract the actual source resolution.
        "-c", "user_defined_dpi=300",
        "-c", "preserve_interword_spaces=1" if language == "eng" else "preserve_interword_spaces=0",
    ]
    env = os.environ.copy()
    env["OMP_THREAD_LIMIT"] = "2"
    try:
        result = subprocess.run(
            command, input=png_bytes, capture_output=True, timeout=timeout,
            check=False, env=env,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except subprocess.TimeoutExpired as exc:
        raise OCRError(f"OCR took longer than {timeout} seconds for one page and was stopped.") from exc
    except OSError as exc:
        raise OCRError(f"Could not start Tesseract: {exc}") from exc
    if result.returncode != 0:
        error = (result.stderr or b"").decode("utf-8", errors="replace").strip()
        raise OCRError(error or f"Tesseract exited with code {result.returncode}.")
    return clean_ocr_text((result.stdout or b"").decode("utf-8", errors="replace"))


def recognize_image_png(png_bytes: bytes, language: str, tesseract_cmd: str,
                        tessdata_dir: str | Path, timeout: int = 180) -> str:
    """Recognize a complete page, retrying sparse results with alternate layouts.

    Tesseract's default automatic layout (PSM 3) can miss text on covers,
    flyers, pages with widely separated headings, or uneven scans. When the
    first pass looks suspiciously short, retry the *whole image* with sparse-
    text (PSM 11) and uniform-block (PSM 6) segmentation. Choose the strongest
    candidate rather than concatenating passes, which would duplicate words.
    """
    return _recognize_print(png_bytes, language, tesseract_cmd, tessdata_dir, timeout,
                            _print_rows(png_bytes))[0]


def _recognize_print(png_bytes, language, tesseract_cmd, tessdata_dir, timeout, rows):
    """Return text and whether independent layouts cover the same visible rows."""
    if language not in LANGUAGES:
        raise OCRError(f"Unsupported OCR language selection: {language}")
    if rows == []:
        return "", True
    first = _run_tesseract_pass(png_bytes, language, tesseract_cmd,
                                tessdata_dir, psm=3, timeout=timeout)

    # Underlined paragraphs are a known weak point for text detectors: the
    # underline can merge with the glyph baseline and make an entire line look
    # like a rule.  When we detect such strokes, run the same page again after
    # removing only thin horizontal rules, even if the first pass looks long
    # enough.  This matters for narration: a page can otherwise appear to have
    # readable text while its first underlined paragraph is entirely absent.
    enhanced = _enhance_png_for_ocr(png_bytes)
    # Enhancement widens glyph strokes. In particular connected Persian
    # letters can look like short rules. Keep the unmodified pass available.
    # On a noisy English scan retain the original sensitivity to thin rules.
    # Broaden the minimum width only where ink rows can be isolated cleanly.
    rule_fraction = (.03 if rows else .014) if language == "eng" else .06
    underline_free, underline_info = remove_horizontal_underlines_png(
        enhanced, rule_fraction=rule_fraction
    )
    candidates = [first]
    if underline_info.get("segments_removed", 0) > 0:
        for psm in (3, 11):
            try:
                candidates.append(_run_tesseract_pass(
                    underline_free, language, tesseract_cmd,
                    tessdata_dir, psm=psm, timeout=timeout,
                ))
            except OCRError:
                continue
    if not _needs_ocr_retry(first):
        return _reconcile_paragraphs(max(candidates, key=ocr_text_score), rows), False

    # Avoid cropped partial lines if three independent layouts agree exactly
    # on every clean row. No such shortcut on noisy pages or marked-up scans.
    def lines(text):
        return [v.strip() for v in text.splitlines() if v.strip()]

    primary = lines(first)
    originals = [primary]
    layouts = ((png_bytes, 11), (png_bytes, 6), (enhanced, 11), (enhanced, 6))
    for idx, (image_data, psm) in enumerate(layouts):
        try:
            candidate = _run_tesseract_pass(
                image_data, language, tesseract_cmd, tessdata_dir, psm=psm, timeout=timeout)
        except OCRError:
            continue
        candidates.append(candidate)
        if idx < 2:
            originals.append(lines(candidate))
        if (len(originals) == 3 and rows and len(primary) == len(rows)
                and not underline_info.get("segments_removed")
                and all(row == primary for row in originals)
                and all(len(re.findall(r"\w+", line)) >= 3 for line in primary)):
            return _reconcile_paragraphs(first, rows), True

    best = max(candidates, key=ocr_text_score)
    # A spurious space earns an extra token. Prefer corroborated readings
    # only if they have comparable coverage, preserving genuine extra lines.
    from collections import Counter
    def signature(value):
        return tuple(re.findall(r"\w+", value))

    votes = Counter(map(signature, candidates))
    agreed = [value for value in candidates if value and votes[signature(value)] >= 2]
    if agreed:
        consensus = max(agreed, key=ocr_text_score)
        if (ocr_text_score(consensus) >= .95 * ocr_text_score(best)
                and len(lines(consensus)) >= len(lines(best))):
            best = consensus
    # PSM 11 drops terminal punctuation. When token content agrees, prefer
    # a full-page pass that actually recognized those sentence endings.
    tokens = signature(best)
    if tokens:
        same = [value for value in candidates if signature(value) == tokens]
        best = max([best, *same], key=lambda s: len(re.findall(r"[.!?؟](?=\s|$)", s)))
    return _reconcile_paragraphs(best, rows), False


def recognize_pdf_page(page, language: str, tesseract_cmd: str,
                       tessdata_dir: str | Path, dpi: int = 300) -> str:
    """Render and OCR the *whole* PDF page before considering spread splitting.

    Automatically splitting every landscape page can discard content when a
    landscape PDF is a single page rather than a two-page book spread. We now
    OCR the full page first. Only if that result is sparse do we compare it with
    a right/left half-page pass and keep the stronger complete candidate.
    """
    image_bytes = render_page_png(page, dpi=dpi)
    rect = page.rect
    rows = _print_rows(image_bytes)
    full_text, covered = _recognize_print(image_bytes, language, tesseract_cmd, tessdata_dir, 180, rows)
    if not _needs_ocr_retry(full_text) or (covered and float(rect.width) < float(rect.height) * 1.2):
        return full_text
    if rows == []:
        return ""
    # A strip boundary can cut a short page through the last line. Repeating
    # that partial line with spelling errors makes a length score look better.
    # Require additional evidence of new content for a band result to win.
    # Covers and pages with separate text blocks can confuse automatic page
    # layout. OCR overlapping horizontal bands so an isolated lower/upper
    # heading cannot be lost just because the full-page layout pass missed it.
    band_text = _recognize_sparse_bands(image_bytes, language, tesseract_cmd,
                                        tessdata_dir, timeout=120)
    if image_has_dark_background(image_bytes):
        normalized_band_text = _recognize_sparse_bands(
            _enhance_png_for_ocr(image_bytes), language, tesseract_cmd,
            tessdata_dir, timeout=120)
        if ocr_text_score(normalized_band_text) > ocr_text_score(band_text) * 1.03:
            band_text = normalized_band_text
    old_lines = len([line for line in full_text.splitlines() if line.strip()])
    new_lines = len([line for line in band_text.splitlines() if line.strip()])
    overcount = rows and old_lines == len(rows) and new_lines > len(rows)
    if not overcount and ocr_text_score(band_text) > ocr_text_score(full_text) * 1.05:
        full_text = band_text
    if (float(rect.width) < float(rect.height) * 1.2 or
            not _needs_ocr_retry(full_text)):
        return full_text

    # A wide PDF page may be a two-page spread. Compare split output only when
    # whole-page recognition was sparse; never throw away the full-page result.
    try:
        from io import BytesIO
        from PIL import Image
        with Image.open(BytesIO(image_bytes)) as image:
            middle = image.width // 2
            left = image.crop((0, 0, middle, image.height))
            right = image.crop((middle, 0, image.width, image.height))
            # Persian books are read right-to-left. For mixed Persian/English,
            # prefer the Persian book layout; English-only remains left-to-right.
            crops = (right, left) if "fas" in language.split("+") else (left, right)
            recognized_parts = []
            for crop in crops:
                output = BytesIO()
                crop.save(output, format="PNG")
                text = recognize_image_png(output.getvalue(), language,
                                           tesseract_cmd, tessdata_dir)
                if text:
                    recognized_parts.append(text)
        split_text = clean_ocr_text("\n\n".join(recognized_parts))
        if ocr_text_score(split_text) > ocr_text_score(full_text) * 1.10:
            return split_text
        return full_text
    except OCRError:
        raise
    except Exception as exc:
        raise OCRError(f"Could not split a two-page PDF scan for OCR: {exc}") from exc
