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


def remove_horizontal_underlines_png(png_bytes: bytes) -> tuple[bytes, dict]:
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
        count, labels, stats, _centroids = cv2.connectedComponentsWithStats(
            horizontal, connectivity=8
        )
        min_width = max(32, int(round(width * 0.014)))
        max_height = max(3, int(round(height * 0.0025)))
        mask = np.zeros((height, width), dtype=np.uint8)
        kept = 0
        for component in range(1, count):
            x, y, box_width, box_height, area = map(int, stats[component])
            aspect = box_width / max(1, box_height)
            # Exclude page borders and thick table bars. Text underlines are
            # thin, close to a text row, and generally occupy a short fraction
            # of page width (often one word or one paragraph line).
            if (box_width >= min_width and box_height <= max_height and
                    aspect >= 8.0 and area >= min_width):
                mask[labels == component] = 255
                kept += 1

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
                image.crop((0, top, width, bottom)).save(output, format="PNG")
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
    sparse text (PSM 11) and single-line text (PSM 10); the stronger pass is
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
        "-c", "preserve_interword_spaces=1",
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
    if language not in LANGUAGES:
        raise OCRError(f"Unsupported OCR language selection: {language}")
    first = _run_tesseract_pass(png_bytes, language, tesseract_cmd,
                                tessdata_dir, psm=3, timeout=timeout)

    # Underlined paragraphs are a known weak point for text detectors: the
    # underline can merge with the glyph baseline and make an entire line look
    # like a rule.  When we detect such strokes, run the same page again after
    # removing only thin horizontal rules, even if the first pass looks long
    # enough.  This matters for narration: a page can otherwise appear to have
    # readable text while its first underlined paragraph is entirely absent.
    underline_free, underline_info = remove_horizontal_underlines_png(
        _enhance_png_for_ocr(png_bytes)
    )
    if underline_info.get("segments_removed", 0) > 0:
        candidates = [first]
        for psm in (3, 11):
            try:
                candidates.append(_run_tesseract_pass(
                    underline_free, language, tesseract_cmd,
                    tessdata_dir, psm=psm, timeout=timeout,
                ))
            except OCRError:
                continue
        best = max(candidates, key=ocr_text_score)
        # Keep the strongest full-page reading.  The original and cleaned
        # variants are not concatenated because that can duplicate a whole
        # paragraph or disturb reading order.
        return best

    if not _needs_ocr_retry(first):
        return first

    candidates = [first]
    enhanced = _enhance_png_for_ocr(png_bytes)
    # The alternate passes are only used when the first pass is sparse. They
    # are intentionally bounded to two threads to avoid monopolizing the CPU.
    for image_data, psm in (
        (png_bytes, 11),       # sparse text against original pixels
        (enhanced, 11),        # sparse text with contrast/polarity normalization
        (png_bytes, 6),        # uniform-block layout against original pixels
        (enhanced, 6),         # uniform-block layout with normalization
    ):
        try:
            candidates.append(_run_tesseract_pass(
                image_data, language, tesseract_cmd, tessdata_dir,
                psm=psm, timeout=timeout,
            ))
        except OCRError:
            # A failed fallback must not discard a successful first pass.
            continue
    return max(candidates, key=ocr_text_score)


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
    full_text = recognize_image_png(image_bytes, language, tesseract_cmd, tessdata_dir)
    if not _needs_ocr_retry(full_text):
        return full_text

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
    if ocr_text_score(band_text) > ocr_text_score(full_text) * 1.05:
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
