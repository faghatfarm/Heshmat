"""Optional PaddleOCR 3.x backend for Heshbil Reader.

PaddleOCR is deliberately imported lazily and used only inside Heshbil's OCR
child process. This keeps the normal Tesseract installation lightweight and
prevents Paddle's native runtime from loading into the Tkinter process.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import statistics
import tempfile
import time
from io import BytesIO
from pathlib import Path
from typing import Any

from ocr_engine import (OCRError, clean_ocr_text, ocr_text_score,
                        image_has_dark_background, remove_horizontal_underlines_png)

PADDLEOCR_MIN_MAJOR = 3

# Accuracy-balanced CPU profile. Full pages use a 1280px detector input;
# only incomplete pages receive two overlapping 1536px content tiles.
PADDLE_FAST_DETECT_SIDE = 1280
PADDLE_RECOVERY_DETECT_SIDE = 1536
PADDLE_FAST_MAX_PREDICTIONS = 3  # full page + two batched recovery tiles
PADDLE_RECOVERY_TILE_COUNT = 2
PADDLE_FAST_RENDER_DPI = 240
PADDLE_FAST_RENDER_MAX_EDGE = 3200

# PP-OCRv6 does not list Persian. PP-OCRv5's multilingual Arabic model
# explicitly recognizes Persian and English, so use it for fa/fas+eng.
LANGUAGE_CONFIG = {
    # Mixed-script rows need per-line direction detection: never reverse an
    # English phrase just because the document also contains Persian.
    "fas+eng": {"lang": "fa", "ocr_version": "PP-OCRv5", "rtl": "auto",
                "text_detection_model_name": "PP-OCRv5_mobile_det",
                "text_recognition_model_name": "arabic_PP-OCRv5_mobile_rec"},
    "fas": {"lang": "fa", "ocr_version": "PP-OCRv5", "rtl": True,
            "text_detection_model_name": "PP-OCRv5_mobile_det",
            "text_recognition_model_name": "arabic_PP-OCRv5_mobile_rec"},
    # PaddleOCR 3.7 defaults PP-OCRv6 to the much larger Medium tier unless
    # explicit model names are supplied. Use Small for desktop CPU English OCR.
    "eng": {"lang": "en", "ocr_version": "PP-OCRv6", "rtl": False,
            "text_detection_model_name": "PP-OCRv6_small_det",
            "text_recognition_model_name": "PP-OCRv6_small_rec"},
}


def paddle_model_kwargs(language: str) -> dict[str, str]:
    """Return explicit model identifiers to avoid PaddleOCR's Medium default."""
    cfg = LANGUAGE_CONFIG.get(language)
    if cfg is None:
        raise OCRError(f"Unsupported OCR language selection: {language}")
    if cfg.get("text_detection_model_name") and cfg.get("text_recognition_model_name"):
        # Model names override lang/ocr_version in PaddleOCR 3.x; do not pass
        # both forms, which only creates a confusing warning.
        return {
            "text_detection_model_name": cfg["text_detection_model_name"],
            "text_recognition_model_name": cfg["text_recognition_model_name"],
        }
    return {"lang": cfg["lang"], "ocr_version": cfg["ocr_version"]}


def _paddlex_model_dir_is_complete(model_dir: str | Path) -> bool:
    """Check the files PaddleX 3.x needs before trusting a cached model folder.

    PaddleX treats an existing directory as a cache hit. If a user or an
    interrupted download leaves the directory without inference.yml, PaddleX
    tries to open the missing file instead of downloading the model again.
    """
    folder = Path(model_dir)
    config = folder / "inference.yml"
    if not folder.is_dir() or not config.is_file() or config.stat().st_size == 0:
        return False
    # Paddle static models need both weights and a graph (PaddleX 3.x may use
    # inference.json for PIR or inference.pdmodel for the classic format).
    # ONNX exports use a single inference.onnx file.
    nonempty = lambda name: (folder / name).is_file() and (folder / name).stat().st_size > 0
    has_onnx = nonempty("inference.onnx")
    has_static = (nonempty("inference.pdiparams") and
                  (nonempty("inference.json") or nonempty("inference.pdmodel")))
    return has_onnx or has_static


def repair_incomplete_paddlex_cache(cache_dir: str | Path) -> list[str]:
    """Remove only incomplete OCR model folders so PaddleX downloads them again.

    A freshly extracted Heshbil folder still shares this per-user cache. This
    repair therefore runs inside the OCR worker before every pipeline
    initialization, not merely from the application installer. Complete
    models and non-OCR models are left untouched.
    """
    root = Path(cache_dir).expanduser() / "official_models"
    if not root.exists():
        return []  # Missing models are downloaded normally by PaddleX.
    removed: list[str] = []
    for folder in sorted(root.iterdir(), key=lambda item: item.name.casefold()):
        if not folder.is_dir() or folder.is_symlink():
            continue
        if "ocr" not in folder.name.casefold():
            continue
        if _paddlex_model_dir_is_complete(folder):
            continue
        try:
            shutil.rmtree(folder)
            removed.append(folder.name)
        except OSError as exc:
            raise OCRError(
                "Heshbil found an incomplete PaddleOCR model cache but could not remove it:\n"
                f"{folder}\n\nClose other Heshbil/Python processes and grant permission to this folder.\n"
                f"Details: {exc}"
            ) from exc
    if removed:
        try:
            log_path = Path(cache_dir).expanduser().parent / "paddlex_cache_repair.log"
            with log_path.open("a", encoding="utf-8") as stream:
                stream.write(time.strftime("%Y-%m-%d %H:%M:%S") +
                             " removed incomplete PaddleX OCR model folder(s): " +
                             ", ".join(removed) + "\n")
        except OSError:
            pass
    return removed


def reset_paddlex_ocr_cache(cache_dir: str | Path) -> list[str]:
    """Remove all Paddle OCR model folders, leaving PaddleX and other data intact.

    This is exposed as an explicit user action for a clean model re-download.
    It intentionally removes only directories whose names identify OCR models.
    """
    root = Path(cache_dir).expanduser() / "official_models"
    if not root.exists():
        return []
    removed: list[str] = []
    for folder in sorted(root.iterdir(), key=lambda item: item.name.casefold()):
        if not folder.is_dir() or folder.is_symlink() or "ocr" not in folder.name.casefold():
            continue
        shutil.rmtree(folder)
        removed.append(folder.name)
    if removed:
        try:
            log_path = Path(cache_dir).expanduser().parent / "paddlex_cache_repair.log"
            with log_path.open("a", encoding="utf-8") as stream:
                stream.write(time.strftime("%Y-%m-%d %H:%M:%S") +
                             " manually reset PaddleX OCR model folder(s): " +
                             ", ".join(removed) + "\n")
        except OSError:
            pass
    return removed


def _version_tuple(value: str) -> tuple[int, ...]:
    numbers = re.findall(r"\d+", str(value or ""))
    return tuple(int(part) for part in numbers[:3]) or (0,)


def paddle_runtime_settings(paddle_version: str) -> dict[str, Any]:
    """Choose a safe CPU inference mode for the installed PaddlePaddle version.

    PaddlePaddle 3.3.x/3.4.x has a confirmed oneDNN/PIR conversion bug used by
    PaddleOCR 3.x CPU text-detection models. Unknown versions are handled
    conservatively until their oneDNN compatibility is verified.
    """
    parsed = _version_tuple(paddle_version)
    known_version = bool(re.search(r"\d", str(paddle_version or "")))
    # The confirmed failing series starts at 3.3.0. Keep oneDNN disabled for
    # newer, unverified versions too; 3.2.x remains the known fast CPU baseline.
    use_mkldnn = known_version and parsed < (3, 3, 0)
    return {
        "paddlepaddle_version": str(paddle_version or "unknown"),
        "enable_mkldnn": bool(use_mkldnn),
        "run_mode": "mkldnn" if use_mkldnn else "paddle",
        "workaround": None if use_mkldnn else "Paddle CPU oneDNN disabled to avoid the PIR ArrayAttribute conversion crash",
    }


def check_paddleocr_support() -> tuple[str, str]:
    """Check optional PaddleOCR/PaddlePaddle packages without importing them."""
    from importlib.util import find_spec
    from importlib.metadata import PackageNotFoundError, version

    if find_spec("paddleocr") is None:
        raise OCRError(
            "PaddleOCR is not installed. Close Heshbil Reader and run "
            "INSTALL_PADDLEOCR.bat in the application folder."
        )
    if find_spec("paddle") is None:
        raise OCRError(
            "PaddlePaddle is missing. Close Heshbil Reader and run "
            "INSTALL_PADDLEOCR.bat to install the CPU inference runtime."
        )
    try:
        paddleocr_version = version("paddleocr")
    except PackageNotFoundError as exc:
        raise OCRError("PaddleOCR is present but its package version cannot be read.") from exc
    try:
        paddle_version = version("paddlepaddle")
    except PackageNotFoundError:
        # Some distributor builds expose the paddle module without the expected
        # distribution metadata; the worker import will provide a final check.
        paddle_version = "unknown"
    if _version_tuple(paddleocr_version)[0] < PADDLEOCR_MIN_MAJOR:
        raise OCRError(
            f"PaddleOCR {paddleocr_version} is too old. Heshbil requires PaddleOCR 3.x. "
            "Run INSTALL_PADDLEOCR.bat to install the supported version."
        )
    if paddle_version != "unknown" and _version_tuple(paddle_version)[0] < 3:
        raise OCRError(
            f"PaddlePaddle {paddle_version} is too old. PaddleOCR 3.x requires "
            "PaddlePaddle 3.x. Run INSTALL_PADDLEOCR.bat."
        )
    return paddleocr_version, paddle_version


def create_paddle_ocr(language: str, cache_dir: str | Path, cpu_threads: int = 4,
                      *, local_models: dict[str, str] | None = None, startup_step=None):
    """Build a CPU pipeline. Persistent workers supply both validated local model paths."""
    if language not in LANGUAGE_CONFIG:
        raise OCRError(f"Unsupported OCR language selection: {language}")

    cache_path = Path(cache_dir).expanduser()
    cache_path.mkdir(parents=True, exist_ok=True)
    # Repair this shared per-user cache before PaddleX scans it. In particular,
    # an existing PP-OCRv6_medium_rec directory without inference.yml is treated
    # as a cache hit by PaddleX 3.7 and causes a FileNotFoundError instead of a
    # fresh download. Complete models and non-OCR models are left untouched.
    if local_models is not None:
        for role in ("detection", "recognition"):
            folder = local_models[f"text_{role}_model_dir"]
            if not _paddlex_model_dir_is_complete(folder):
                raise OCRError(f"Incomplete local OCR model: {Path(folder).name}")
    repaired_models = [] if local_models is not None else repair_incomplete_paddlex_cache(cache_path)
    # PaddleX reads these settings before pipeline/model initialization. Keep
    # large model files inside Heshbil's data directory instead of scattering
    # them in home. Detect the Paddle version before importing its native DLLs.
    os.environ["PADDLE_PDX_CACHE_HOME"] = str(cache_path)
    preferred_source = os.environ.get("PADDLE_PDX_MODEL_SOURCE", "huggingface").strip().lower()
    if preferred_source not in {"huggingface", "modelscope", "aistudio", "bos"}:
        preferred_source = "huggingface"
    os.environ["PADDLE_PDX_MODEL_SOURCE"] = preferred_source
    # PaddleX reads this flag when imported. True skips the initial health
    # checks but still builds all official hosters, prioritizing the preferred
    # source and falling back to the others during its own download routine.
    os.environ["PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK"] = "True"
    try:
        from importlib.metadata import version as package_version
        detected_paddle_version = package_version("paddlepaddle")
    except Exception:
        detected_paddle_version = "unknown"
    runtime_settings = paddle_runtime_settings(detected_paddle_version)
    # This variable controls PaddleX's default CPU run mode. The explicit
    # enable_mkldnn argument below is also passed to PaddleOCR; using both avoids
    # the 3.3.x/3.4.x PIR + oneDNN crash before the first text-detection call.
    default_onednn = "1" if runtime_settings["enable_mkldnn"] else "0"
    os.environ["PADDLE_PDX_ENABLE_MKLDNN_BYDEFAULT"] = default_onednn
    os.environ["FLAGS_use_mkldnn"] = default_onednn
    # Paddle's C++ oneDNN capability probes can print the same INFO token once
    # per graph op. Keep those native diagnostics out of the end-user console;
    # Python-level errors still flow into Heshbil's log/diagnostic report.
    os.environ.setdefault("GLOG_minloglevel", "2")
    for key in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS"):
        os.environ[key] = str(max(1, int(cpu_threads)))

    model_init_started = time.perf_counter()
    try:
        if startup_step:
            startup_step("import paddle")
        import paddle
        if startup_step:
            startup_step("import paddleocr")
        from paddleocr import PaddleOCR
    except Exception as exc:
        raise OCRError(
            "PaddleOCR could not be imported. Run INSTALL_PADDLEOCR.bat and "
            f"check PADDLEOCR_INSTALL_LOG.txt. Details: {exc}"
        ) from exc

    cfg = LANGUAGE_CONFIG[language]
    try:
        # Explicit CPU execution avoids using or competing with the separate
        # Kokoro DirectML option. Up to four threads balance throughput and UI
        # responsiveness on typical desktop CPUs.
        if startup_step:
            startup_step("CPU configuration")
        paddle.set_device("cpu")
        if hasattr(paddle, "set_num_threads"):
            paddle.set_num_threads(max(1, int(cpu_threads)))

        def _construct_pipeline():
            model_kwargs = paddle_model_kwargs(language)
            if local_models is not None:
                model_kwargs.update(local_models)
            return PaddleOCR(
                **model_kwargs,
                device="cpu",
                # Accuracy-balanced profile: 1280px improves small-print and
                # title recall over the previous 1024px setting.
                text_det_limit_side_len=PADDLE_FAST_DETECT_SIDE,
                text_det_limit_type="max",
                # Use balanced detector thresholds instead of the unusually
                # permissive experimental values, which generated many extra boxes.
                text_det_thresh=0.22,
                # Lower box threshold favors recall for underlined/small text;
                # the result parser and geometry-aware dedup handle extra boxes.
                text_det_box_thresh=0.42,
                text_det_unclip_ratio=2.1,
                text_rec_score_thresh=0.0,
                cpu_threads=max(1, int(cpu_threads)),
                # Explicitly avoid the known PaddlePaddle 3.3.x/3.4.x oneDNN PIR
                # conversion defect; on the pinned 3.2.2 baseline this stays True.
                enable_mkldnn=runtime_settings["enable_mkldnn"],
                use_doc_orientation_classify=False,
                use_doc_unwarping=False,
                use_textline_orientation=False,
            )

        # A deleted or partially downloaded model directory is a common source
        # of FileNotFoundError for inference.yml. PaddleX 3.7 can treat an
        # existing folder as a cache hit even when the contents are incomplete.
        # Its host manager now has all official hosters enabled (flag configured
        # before import), so a failed source can fall back automatically.
        try:
            if startup_step:
                startup_step("construct local pipeline")
            pipeline = _construct_pipeline()
        except Exception as first_error:
            if local_models is not None:
                raise
            repaired_after_failure = repair_incomplete_paddlex_cache(cache_path)
            if not repaired_after_failure:
                raise
            repaired_models.extend(repaired_after_failure)
            # One retry after removing any incomplete folders left by a
            # partially failed model download. PaddleX again tries all sources.
            try:
                pipeline = _construct_pipeline()
            except Exception as retry_error:
                raise OCRError(
                    "PaddleOCR model initialization failed after removing incomplete cache folders. "
                    f"Initial error: {first_error}; retry error: {retry_error}"
                ) from retry_error

        # Used by the standalone diagnostic and included in per-page reports.
        try:
            pipeline._heshbil_runtime_config = dict(runtime_settings)
            pipeline._heshbil_model_config = paddle_model_kwargs(language)
            pipeline._heshbil_repaired_model_cache = list(dict.fromkeys(repaired_models))
            pipeline._heshbil_model_source = preferred_source
            pipeline._heshbil_model_initialization_seconds = round(
                time.perf_counter() - model_init_started, 3)
            pipeline._heshbil_cpu_threads = max(1, int(cpu_threads))
            pipeline._heshbil_performance_profile = "fast"
        except Exception:
            # A future PaddleOCR wrapper may use slots; diagnostics can still
            # run without attaching metadata to the third-party object.
            pass
    except Exception as exc:
        raise OCRError(
            "PaddleOCR could not initialize its recognition models. Heshbil repairs "
            "incomplete model folders, then PaddleX tries the preferred official model "
            "source and automatically falls back to other official sources. "
            "Check the network, proxy/firewall settings, free disk space and "
            "PADDLEOCR_INSTALL_LOG.txt. Details: "
            f"{exc}"
        ) from exc
    return pipeline


def _as_plain_mapping(value: Any) -> dict:
    """Normalize PaddleOCR 3.x result wrappers into a Python mapping."""
    if isinstance(value, dict):
        return value
    raw = getattr(value, "json", None)
    if callable(raw):
        raw = raw()
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except Exception:
            raw = None
    if isinstance(raw, dict):
        return raw
    try:
        converted = dict(value)
        return converted if isinstance(converted, dict) else {}
    except Exception:
        return {}


def _box_center(box: Any) -> tuple[float, float, float] | None:
    """Return (center_x, center_y, height) for a Paddle rec_box/rec_poly."""
    try:
        values = box.tolist() if hasattr(box, "tolist") else box
        if len(values) == 4 and all(isinstance(v, (int, float)) for v in values):
            x0, y0, x1, y1 = map(float, values)
            return (x0 + x1) / 2, (y0 + y1) / 2, max(1.0, y1 - y0)
        points = [point.tolist() if hasattr(point, "tolist") else point for point in values]
        xs = [float(point[0]) for point in points]
        ys = [float(point[1]) for point in points]
        return (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2, max(1.0, max(ys) - min(ys))
    except Exception:
        return None


def _ordered_texts(texts: list, boxes: list | None, rtl: bool | str) -> list[str]:
    """Order Paddle text boxes into visual lines, right-to-left for Persian."""
    cleaned = [clean_ocr_text(text).replace("\n", " ").strip() for text in texts]
    if not boxes or len(boxes) != len(cleaned):
        return [text for text in cleaned if text]

    items = []
    heights = []
    for text, box in zip(cleaned, boxes):
        if not text:
            continue
        center = _box_center(box)
        if center is None:
            return [value for value in cleaned if value]
        cx, cy, height = center
        heights.append(height)
        items.append((text, cx, cy, height))
    if not items:
        return []

    row_tolerance = max(8.0, (statistics.median(heights) if heights else 16.0) * 0.65)
    rows: list[dict] = []
    for item in sorted(items, key=lambda value: value[2]):
        row = next((candidate for candidate in reversed(rows)
                    if abs(candidate["cy"] - item[2]) <= row_tolerance), None)
        if row is None:
            rows.append({"cy": item[2], "items": [item]})
        else:
            row["items"].append(item)
            row["cy"] = sum(part[2] for part in row["items"]) / len(row["items"])
    ordered = []
    for row in rows:
        row_text = " ".join(item[0] for item in row["items"])
        if rtl == "auto":
            # Persian/Arabic letters are in U+0600..U+06FF and related
            # presentation ranges. English and numeric-only rows stay LTR,
            # even inside a Persian+English document.
            rtl_chars = sum(1 for char in row_text
                            if "\u0600" <= char <= "\u06ff" or
                               "\ufb50" <= char <= "\ufdff" or
                               "\ufe70" <= char <= "\ufeff")
            latin_chars = sum(1 for char in row_text if char.isascii() and char.isalpha())
            row_rtl = rtl_chars > latin_chars
        else:
            row_rtl = bool(rtl)
        line_items = sorted(row["items"], key=lambda value: value[1], reverse=row_rtl)
        line = " ".join(text for text, _x, _y, _h in line_items).strip()
        if line:
            ordered.append(line)
    return ordered


def extract_paddle_result_text(results: Any, language: str) -> str:
    """Extract Paddle results and reconstruct lines/columns in reading order.

    Paddle returns text boxes with coordinates. A simple global y-sort mixes
    left and right columns into the same sentence on newspaper/book layouts.
    We retain geometry and order complete columns before converting to text.
    """
    if language not in LANGUAGE_CONFIG:
        raise OCRError(f"Unsupported OCR language selection: {language}")
    blocks = _paddle_result_blocks(results, language)
    return _layout_paddle_blocks(blocks, language)


def _save_png(image, path) -> None:
    if hasattr(path, "write"):
        image.save(path, format="PNG", optimize=True)
    else:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        image.save(path, format="PNG", optimize=True)


def _paddle_input_variants(png_bytes: bytes):
    """Create OCR variants, automatically correcting white-on-dark page polarity.

    PDF pages can intentionally use a dark background with light text (as in
    Heshbil's current sample screenshot). The preferred polarity is always
    dark text on a light background. The original polarity is still retained as
    a final fallback for unusual photographic/graphic pages.
    """
    from PIL import Image, ImageEnhance, ImageFilter, ImageOps

    try:
        with Image.open(BytesIO(png_bytes)) as source:
            original = source.convert("RGB")
    except Exception as exc:
        raise OCRError(f"PaddleOCR received an invalid rendered page image: {exc}") from exc

    dark_background = image_has_dark_background(png_bytes)
    original_gray = ImageOps.grayscale(original)
    preferred_gray = ImageOps.invert(original_gray) if dark_background else original_gray

    output = BytesIO()
    _save_png(preferred_gray.convert("RGB"), output)
    yield ("dark_background_inverted" if dark_background else "normal_polarity"), output.getvalue()

    enhanced = ImageOps.autocontrast(preferred_gray, cutoff=0.5)
    enhanced = ImageEnhance.Contrast(enhanced).enhance(1.45)
    enhanced = enhanced.filter(ImageFilter.UnsharpMask(radius=1.2, percent=140, threshold=2))
    output = BytesIO()
    _save_png(enhanced.convert("RGB"), output)
    contrast_png = output.getvalue()
    yield "contrast", contrast_png

    # Underlines can merge into the glyph baseline and cause the detector to
    # reject an entire paragraph. Keep the untouched pass above, then add a
    # second version with long thin rules removed. PaddleOCR's optional install
    # includes OpenCV; if unavailable, this helper simply returns the input.
    underline_free_png, underline_info = remove_horizontal_underlines_png(contrast_png)
    band_source = enhanced
    if underline_info.get("segments_removed", 0) > 0:
        yield "underline_removed", underline_free_png
        try:
            with Image.open(BytesIO(underline_free_png)) as cleaned_image:
                band_source = cleaned_image.convert("L")
        except Exception:
            band_source = enhanced

    # Overlapping horizontal bands increase effective scale for sparse pages.
    # When underlines were found, create the bands from the cleaned image so
    # the paragraph can be detected even if full-page detection misses it.
    width, height = band_source.size
    band_h = max(1, int(height * 0.40))
    step = max(1, int(height * 0.32))
    starts = list(range(0, max(1, height - band_h + 1), step))
    if height > band_h and (not starts or starts[-1] != height - band_h):
        starts.append(height - band_h)
    for index, top in enumerate(starts):
        bottom = min(height, top + band_h)
        if bottom <= top:
            continue
        crop = band_source.crop((0, top, width, bottom))
        # Upscale only if a band is too short for reliable text detection.
        if min(crop.size) < 900:
            factor = min(2.0, 900.0 / max(1, min(crop.size)))
            crop = crop.resize((int(crop.width * factor), int(crop.height * factor)),
                               getattr(Image, "Resampling", Image).LANCZOS)
        output = BytesIO()
        _save_png(crop.convert("RGB"), output)
        yield f"band_{index + 1}", output.getvalue()

    # Try the source polarity at the end. This can rescue cases where median
    # brightness was misleading because the page contains a large dark photo.
    if dark_background:
        opposite = original
    else:
        opposite = ImageOps.invert(original_gray).convert("RGB")
    output = BytesIO()
    _save_png(opposite, output)
    yield "opposite_polarity", output.getvalue()


def _result_payload(result: Any) -> dict:
    mapping = _as_plain_mapping(result)
    payload = mapping.get("res", mapping) if isinstance(mapping, dict) else {}
    return payload if isinstance(payload, dict) else {}



def _box_bounds(box: Any) -> tuple[float, float, float, float] | None:
    """Return a valid x0,y0,x1,y1 box for Paddle rec_boxes/rec_polys.

    Some Paddle wrappers emit zero-filled placeholder boxes for a recognized
    text row whose polygon is available separately. A zero-area rectangle is
    not usable geometry and must not be allowed to pull that text to page (0, 0).
    """
    try:
        values = box.tolist() if hasattr(box, "tolist") else box
        if len(values) == 4 and all(isinstance(v, (int, float)) for v in values):
            x0, y0, x1, y1 = map(float, values)
            bounds = (min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))
        else:
            points = [point.tolist() if hasattr(point, "tolist") else point for point in values]
            xs = [float(point[0]) for point in points]
            ys = [float(point[1]) for point in points]
            bounds = (min(xs), min(ys), max(xs), max(ys))
        x0, y0, x1, y1 = bounds
        if not all(__import__("math").isfinite(value) for value in bounds):
            return None
        if (x1 - x0) < 1.0 or (y1 - y0) < 1.0:
            return None
        return bounds
    except Exception:
        return None


# The Arabic recognizer also emits Arabic code points for Persian kaf/yeh.
# Limit this one-to-one mapping to new Persian OCR, before building geometry.
_PERSIAN_LETTERS = str.maketrans("كي", "کی")


def _paddle_result_blocks(results: Any, language: str,
                          offset_x: float = 0.0, offset_y: float = 0.0,
                          source: str = "unknown") -> list[dict]:
    """Convert Paddle results to text blocks with page-relative geometry.

    ``source`` records whether a block came from the full-page pass or a
    recovery crop. That provenance lets the deduplicator prefer the complete
    page read when overlapping crop detections are merely noisy fragments.
    """
    pages = results if isinstance(results, (list, tuple)) else [results]
    blocks: list[dict] = []
    for page_result in pages:
        payload = _result_payload(page_result)
        texts = payload.get("rec_texts")
        raw_boxes = payload.get("rec_boxes")
        raw_polys = payload.get("rec_polys")
        raw_detected_polys = payload.get("dt_polys")
        scores = payload.get("rec_scores")

        # Preserve compatibility with older Paddle result objects that expose
        # nested line tuples instead of the PaddleOCR 3.x rec_texts arrays.
        # Do this before normalizing a missing rec_texts value to an empty list.
        if texts is None:
            legacy_lines = []
            try:
                for line in page_result:
                    for entry in line:
                        text_info = entry[1]
                        if isinstance(text_info, (tuple, list)) and text_info:
                            legacy_lines.append(str(text_info[0]))
                texts = legacy_lines
            except Exception:
                texts = []

        def _as_items(value):
            if hasattr(value, "tolist"):
                value = value.tolist()
            return list(value) if isinstance(value, (list, tuple)) else []

        if hasattr(texts, "tolist"):
            texts = texts.tolist()
        if not isinstance(texts, (list, tuple)):
            texts = []
        text_count = len(texts)
        boxes = _as_items(raw_boxes)
        polys = _as_items(raw_polys)
        detected_polys = _as_items(raw_detected_polys)
        scores = _as_items(scores)

        # PaddleOCR 3.x exposes both rec_boxes and rec_polys. Some builds or
        # result wrappers can leave rec_boxes empty/short while rec_polys is
        # complete. Only use a parallel geometry array whose length matches
        # rec_texts; never zip unrelated detector boxes to recognized text.
        if len(boxes) != text_count:
            if len(polys) == text_count:
                boxes = polys
            elif len(detected_polys) == text_count:
                boxes = detected_polys
            else:
                boxes = []
        else:
            # Fill individual invalid/placeholder rects from the matching
            # recognition polygon whenever that polygon has usable geometry.
            for geometry_index in range(text_count):
                if (_box_bounds(boxes[geometry_index]) is None and
                        geometry_index < len(polys) and
                        _box_bounds(polys[geometry_index]) is not None):
                    boxes[geometry_index] = polys[geometry_index]
        if not isinstance(texts, (list, tuple)):
            continue
        for index, raw_text in enumerate(texts):
            text = clean_ocr_text(str(raw_text or "")).replace("\n", " ").strip()
            if not text:
                continue
            if language in ("fas", "fas+eng"):
                text = text.translate(_PERSIAN_LETTERS)
            bounds = _box_bounds(boxes[index]) if index < len(boxes) else None
            confidence = None
            if index < len(scores):
                try:
                    confidence = float(scores[index])
                except (TypeError, ValueError):
                    confidence = None
            block = {"text": text, "box": None, "confidence": confidence,
                     "source": str(source or "unknown"), "sequence_index": int(index)}
            if bounds is not None:
                x0, y0, x1, y1 = bounds
                block["box"] = (x0 + offset_x, y0 + offset_y,
                                x1 + offset_x, y1 + offset_y)
            blocks.append(block)
    return blocks


def _rtl_for_text(text: str, language: str) -> bool:
    mode = LANGUAGE_CONFIG[language]["rtl"]
    if mode != "auto":
        return bool(mode)
    rtl_chars = sum(1 for char in text
                    if "\u0600" <= char <= "\u06ff" or
                       "\ufb50" <= char <= "\ufdff" or
                       "\ufe70" <= char <= "\ufeff")
    latin_chars = sum(1 for char in text if char.isascii() and char.isalpha())
    return rtl_chars > latin_chars


def _paddle_block_text_quality(text: str) -> float:
    """Conservative tie-breaker for conflicting reads of the same text box.

    This is intentionally lightweight and only breaks close ties. It avoids
    penalizing legitimate English one-letter words (A/I) and does not penalize
    Persian one-letter conjunctions.
    """
    value = str(text or "").strip()
    tokens = re.findall(r"[A-Za-z]+|[0-9]+|[^\W_]+", value, flags=re.UNICODE)
    english_tokens = re.findall(r"[A-Za-z]+", value)
    noisy_singletons = sum(1 for token in english_tokens
                           if len(token) == 1 and token.casefold() not in {"a", "i"})
    repeated_glyphs = len(re.findall(r"(.)\1{2,}", value))
    punctuation = sum(1 for char in value if not char.isalnum() and not char.isspace())
    return (len(tokens) + min(len(value), 240) * 0.008
            - noisy_singletons * 1.8 - repeated_glyphs * 1.2
            - punctuation * 0.03)


def _paddle_source_priority(source: str) -> int:
    value = str(source or "unknown").casefold()
    if value in {"full_page", "full-page", "page"}:
        return 3
    if value.startswith("content_tile") or value.startswith("band_") or "crop" in value or "tile" in value:
        return 2
    return 1


def _aligned_retry(a, b):
    """Same complete line read at two scales, even if vertical padding differs."""
    sources = (a.get("source", ""), b.get("source", ""))
    if "full_page" not in sources or not any(str(s).startswith("content_tile_") for s in sources):
        return False
    if a.get("box") is None or b.get("box") is None:
        return False
    x, y, r, d = a["box"]
    X, Y, R, D = b["box"]
    h, H = d-y, D-Y
    if (min(h, H, r-x, R-X) <= 0 or max(h, H) > 2 * min(h, H)
            or min(r, R)-max(x, X) < .9 * max(r-x, R-X)
            or min(d, D)-max(y, Y) < .85 * min(h, H)
            or abs((d+y)-(D+Y)) > .3 * max(h, H)):
        return False
    from difflib import SequenceMatcher
    first, other = (re.sub(r"\s+", "", item["text"]).casefold() for item in (a, b))
    return (min(len(first), len(other)) >= 8
            and re.findall(r"[\d\W]", first) == re.findall(r"[\d\W]", other)
            and SequenceMatcher(None, first, other, autojunk=False).ratio() >= .75)


def _prefer_paddle_block(candidate: dict, existing: dict) -> bool:
    """Choose the better read when two detections occupy the same page region."""
    new_conf = candidate.get("confidence")
    old_conf = existing.get("confidence")
    if new_conf is not None and old_conf is not None:
        try:
            delta = float(new_conf) - float(old_conf)
            # A clear model-confidence win may replace the full-page result.
            if abs(delta) >= 0.12:
                return delta > 0
        except (TypeError, ValueError):
            pass

    new_source = _paddle_source_priority(candidate.get("source"))
    old_source = _paddle_source_priority(existing.get("source"))
    if new_source != old_source:
        return new_source > old_source

    new_quality = _paddle_block_text_quality(candidate.get("text", ""))
    old_quality = _paddle_block_text_quality(existing.get("text", ""))
    if abs(new_quality - old_quality) >= 0.55:
        return new_quality > old_quality

    if new_conf is not None and old_conf is not None and float(new_conf) != float(old_conf):
        return float(new_conf) > float(old_conf)
    return len(str(candidate.get("text", ""))) > len(str(existing.get("text", "")))


def _paddle_blocks_are_duplicate(candidate: dict, existing: dict) -> bool:
    """Detect duplicate/conflicting OCR reads using text AND physical overlap.

    Recovery tiles overlap by design. The recognizer can return a partially
    corrupted variant of the same line (for example ``Person in Charge...``
    and ``T erson H Cnarge...``). A strict text-only 0.88 threshold misses these
    cases, after which the two reads are joined into one nonsensical sentence.
    We collapse only detections on the same visual line with substantial
    overlap; adjacent words and repeated words elsewhere are preserved.
    """
    from difflib import SequenceMatcher
    import unicodedata

    box, old_box = candidate.get("box"), existing.get("box")
    # Most pairs are unrelated. Reject disjoint rectangles before text matching.
    if box is not None and old_box is not None and (
            box[3] <= old_box[1] or old_box[3] <= box[1]
            or box[2] <= old_box[0] or old_box[2] <= box[0]):
        return False

    text = str(candidate.get("text") or "").strip()
    old = str(existing.get("text") or "").strip()
    key = re.sub(r"[^\w]", "", unicodedata.normalize("NFKC", text).casefold())
    old_key = re.sub(r"[^\w]", "", unicodedata.normalize("NFKC", old).casefold())
    if not key or not old_key:
        return False

    if box is None or old_box is None:
        if box is not None or old_box is not None:
            return False
        similarity = SequenceMatcher(None, key, old_key, autojunk=False).ratio()
        return (key == old_key or similarity >= 0.88 or
                ((key in old_key or old_key in key) and min(len(key), len(old_key)) >= 8))

    x0, y0, x1, y1 = box
    px0, py0, px1, py1 = old_box
    width_a, height_a = max(1.0, x1 - x0), max(1.0, y1 - y0)
    width_b, height_b = max(1.0, px1 - px0), max(1.0, py1 - py0)
    ix = max(0.0, min(x1, px1) - max(x0, px0))
    iy = max(0.0, min(y1, py1) - max(y0, py0))
    horizontal_overlap = ix / min(width_a, width_b)
    vertical_overlap = iy / min(height_a, height_b)
    similarity = SequenceMatcher(None, key, old_key, autojunk=False).ratio()
    textual_duplicate = (key == old_key or
                         (similarity >= 0.74 and min(len(key), len(old_key)) >= 18) or
                         ((key in old_key or old_key in key) and min(len(key), len(old_key)) >= 8))

    # Strongly-contained boxes on the same baseline are alternate reads of one
    # line even if the crop has mangled several characters.
    height_ratio = max(height_a, height_b) / max(1.0, min(height_a, height_b))
    contained_same_line = (vertical_overlap >= 0.68 and horizontal_overlap >= 0.72
                           and height_ratio <= 1.65)
    overlapping_same_line = (vertical_overlap >= 0.50 and horizontal_overlap >= 0.30
                             and textual_duplicate)
    return bool(contained_same_line or overlapping_same_line or _aligned_retry(candidate, existing))


def _deduplicate_paddle_blocks(blocks: list[dict]) -> list[dict]:
    """Remove overlapping crop duplicates without discarding separate content."""
    kept: list[dict] = []
    for block in blocks:
        text = str(block.get("text") or "").strip()
        if not text:
            continue
        duplicate_at = next((index for index, previous in enumerate(kept)
                             if _paddle_blocks_are_duplicate(block, previous)), None)
        if duplicate_at is None:
            kept.append(block)
        else:
            current = kept[duplicate_at]
            if _prefer_paddle_block(block, current):
                # Respect existing clear winners, including their geometry.
                kept[duplicate_at] = block
            elif (current.get("source") == "full_page"
                  and current.get("confidence") is not None
                  and (block.get("confidence") or 0) >= .97
                  and block["confidence"] - current["confidence"] >= .07
                  and len(text) > len(current["text"])
                  and _aligned_retry(block, current)):
                # A higher-resolution read restores dropped characters.
                # Keep the original line rectangle for this close decision.
                kept[duplicate_at] = dict(block, box=current["box"])
    return kept


def _group_blocks_into_lines(blocks: list[dict], language: str) -> list[dict]:
    positioned = [b for b in blocks if b.get("box") is not None]
    if not positioned:
        return [{"text": str(b.get("text") or ""), "box": None} for b in blocks]
    heights = [max(1.0, b["box"][3] - b["box"][1]) for b in positioned]
    row_tolerance = max(7.0, statistics.median(heights) * 0.62)
    rows: list[dict] = []
    for block in sorted(positioned, key=lambda b: (b["box"][1] + b["box"][3]) / 2):
        x0, y0, x1, y1 = block["box"]
        cy = (y0 + y1) / 2
        row = next((candidate for candidate in reversed(rows)
                    if abs(candidate["cy"] - cy) <= row_tolerance), None)
        if row is None:
            rows.append({"cy": cy, "items": [block]})
        else:
            row["items"].append(block)
            row["cy"] = sum((v["box"][1] + v["box"][3]) / 2
                            for v in row["items"]) / len(row["items"])
    lines = []
    for row in rows:
        row_text = " ".join(str(item["text"]) for item in row["items"])
        rtl = _rtl_for_text(row_text, language)
        ordered = sorted(row["items"], key=lambda b: (b["box"][0] + b["box"][2]) / 2,
                         reverse=rtl)
        text = " ".join(str(item["text"]).strip() for item in ordered).strip()
        x0 = min(item["box"][0] for item in ordered)
        y0 = min(item["box"][1] for item in ordered)
        x1 = max(item["box"][2] for item in ordered)
        y1 = max(item["box"][3] for item in ordered)
        if text:
            lines.append({"text": text, "box": (x0, y0, x1, y1)})
    return lines


def _is_margin_folio_line(line: dict, lines: list[dict], page_size) -> bool:
    """Identify a standalone printed page number using its actual OCR coordinates.

    This is deliberately strict: the text must be only a short numeral, lie in the
    outer 10% of the page, occupy a small box, and be vertically isolated from body
    text. Numbers inside paragraphs or numbered list markers are never candidates.
    """
    if not page_size or not line or not line.get("box"):
        return False
    import unicodedata
    try:
        page_width, page_height = float(page_size[0]), float(page_size[1])
        x0, y0, x1, y1 = (float(v) for v in line["box"])
    except Exception:
        return False
    text = unicodedata.normalize("NFKC", str(line.get("text") or "")).strip()
    if not (re.fullmatch(r"[0-9]{1,4}", text) or
            re.fullmatch(r"[ivxlcdm]{2,8}", text, flags=re.IGNORECASE)):
        return False
    width, height = max(0.0, x1 - x0), max(0.0, y1 - y0)
    at_margin = (y1 <= page_height * 0.14 or y0 >= page_height * 0.86)
    if not at_margin or width > page_width * 0.14 or height > page_height * 0.04:
        return False
    # A page folio should sit apart from the nearest body line. If it shares a
    # baseline or is close to real content, leave it alone rather than risk data loss.
    gaps = []
    for other in lines:
        if other is line or not other.get("box"):
            continue
        ox0, oy0, ox1, oy1 = (float(v) for v in other["box"])
        gaps.append(max(0.0, oy0 - y1, y0 - oy1))
    if gaps and min(gaps) < max(10.0, page_height * 0.012):
        return False
    return True


def _column_gutter_bounds(left_items: list[dict], right_items: list[dict]) -> tuple[float, float] | None:
    """Return a conservative empty-gutter interval between two OCR lanes."""
    left_edges = sorted(float(item["box"][2]) for item in left_items if item.get("box"))
    right_edges = sorted(float(item["box"][0]) for item in right_items if item.get("box"))
    if not left_edges or not right_edges:
        return None

    def percentile(values: list[float], fraction: float) -> float:
        index = min(len(values) - 1, max(0, int(round((len(values) - 1) * fraction))))
        return values[index]

    left_edge = percentile(left_edges, 0.80)
    right_edge = percentile(right_edges, 0.20)
    return (left_edge, right_edge) if right_edge > left_edge else None


def _paddle_split_is_real_columns(left_items: list[dict], right_items: list[dict],
                                  page_width: float) -> bool:
    """Accept a two-column split only when a stable gutter and parallel text lanes exist.

    This intentionally rejects splits caused by paragraph indentation, short final
    lines, centered headings, or isolated right-margin fragments. A true two-column
    page should have a persistent blank gutter and several lines in both lanes at
    overlapping vertical positions.
    """
    left = [item for item in left_items if item.get("box") is not None]
    right = [item for item in right_items if item.get("box") is not None]
    if len(left) < 3 or len(right) < 3:
        return False

    gutter_bounds = _column_gutter_bounds(left, right)
    if not gutter_bounds:
        return False
    gutter = gutter_bounds[1] - gutter_bounds[0]
    heights = [max(1.0, float(item["box"][3]) - float(item["box"][1]))
               for item in left + right]
    median_height = statistics.median(heights) if heights else 12.0
    # Use the true rendered page width where available. The 2.4% threshold still
    # supports narrow book gutters, while the line-height floor avoids word gaps.
    required_gutter = max(10.0, float(page_width) * 0.024, median_height * 1.20)
    if gutter < required_gutter:
        return False

    left_span = (min(float(b["box"][1]) for b in left), max(float(b["box"][3]) for b in left))
    right_span = (min(float(b["box"][1]) for b in right), max(float(b["box"][3]) for b in right))
    overlap_top = max(left_span[0], right_span[0])
    overlap_bottom = min(left_span[1], right_span[1])
    overlap = max(0.0, overlap_bottom - overlap_top)
    shorter_span = max(1.0, min(left_span[1] - left_span[0], right_span[1] - right_span[0]))
    if overlap / shorter_span < 0.48:
        return False

    # Require both lanes to be represented in at least three vertical bands.
    # This rejects a top-left title and lower-right note being mistaken for columns.
    if overlap_bottom <= overlap_top:
        return False
    band_count = 4
    supported_bands = 0
    for band_index in range(band_count):
        band_top = overlap_top + (overlap_bottom - overlap_top) * band_index / band_count
        band_bottom = overlap_top + (overlap_bottom - overlap_top) * (band_index + 1) / band_count
        left_present = any(
            (float(b["box"][1]) + float(b["box"][3])) / 2.0 >= band_top and
            (float(b["box"][1]) + float(b["box"][3])) / 2.0 < band_bottom
            for b in left
        )
        right_present = any(
            (float(b["box"][1]) + float(b["box"][3])) / 2.0 >= band_top and
            (float(b["box"][1]) + float(b["box"][3])) / 2.0 < band_bottom
            for b in right
        )
        if left_present and right_present:
            supported_bands += 1
    return supported_bands >= 3


def _image_confirms_column_gutter(page_image: bytes | None, gutter: tuple[float, float],
                                  y_range: tuple[float, float]) -> bool | None:
    """Check that a candidate column split is also a blank vertical strip in the page image.

    Returns None when image inspection is unavailable/ambiguous; callers can then
    rely on the conservative geometry test alone.
    """
    if not page_image:
        return None
    try:
        import numpy as np
        from PIL import Image
        with Image.open(BytesIO(page_image)) as source:
            gray = np.asarray(source.convert("L"), dtype=np.uint8)
        if gray.ndim != 2:
            return None
        height, width = gray.shape
        x0 = max(0, min(width, int(round(gutter[0]))))
        x1 = max(0, min(width, int(round(gutter[1]))))
        y0 = max(0, min(height, int(round(y_range[0]))))
        y1 = max(0, min(height, int(round(y_range[1]))))
        if x1 - x0 < max(8, int(width * 0.012)) or y1 - y0 < int(height * 0.22):
            return None
        region = gray[y0:y1, x0:x1]
        if region.size == 0:
            return None
        # Inputs passed here are normally normalized to dark text on a light page.
        # Retain support for an unexpected inverted image.
        if float(np.mean(gray)) < 127.0:
            region = 255 - region
            gray = 255 - gray
        ink = region < 185
        row_ink_rate = float(np.mean(np.any(ink, axis=1)))
        gutter_density = float(np.mean(ink))
        side_ranges = []
        band_width = max(8, x1 - x0)
        if x0 > 0:
            side_ranges.append(gray[y0:y1, max(0, x0 - band_width):x0])
        if x1 < width:
            side_ranges.append(gray[y0:y1, x1:min(width, x1 + band_width)])
        side_density = max((float(np.mean(side < 185)) for side in side_ranges if side.size), default=0.0)
        # An actual column gutter stays almost entirely blank through the body.
        return row_ink_rate <= 0.16 and gutter_density <= max(0.0008, side_density * 0.22)
    except Exception:
        return None



def _detect_wide_spread_gutter(page_image: bytes | None) -> tuple[int, int, dict] | None:
    """Find a strong, continuous blank center gutter in a landscape page image.

    This image-only detector is used before OCR boxes exist. It deliberately
    requires a wide page, a narrow blank vertical run close to the center, and
    visible text-like ink on both sides. A confirmed gutter lets recognition run
    independently on each half, avoiding fragile OCR boxes that may cross the
    gutter and otherwise force the whole spread back into global Y sorting.
    """
    if not page_image:
        return None
    try:
        import numpy as np
        from PIL import Image
        with Image.open(BytesIO(page_image)) as source:
            gray = np.asarray(source.convert("L"), dtype=np.uint8)
        if gray.ndim != 2:
            return None
        height, width = gray.shape
        if width < 900 or height < 500 or width < height * 1.20:
            return None

        y0 = max(0, int(round(height * 0.04)))
        y1 = min(height, int(round(height * 0.96)))
        if y1 - y0 < height * 0.70:
            return None
        working = gray[y0:y1]
        # prepare_paddle_fast_input normally provides dark text on a light page,
        # but retain safe handling for callers that pass an inverted image.
        if float(np.mean(gray)) < 127.0:
            working = 255 - working

        ink = working < 185
        column_density = np.mean(ink, axis=0)
        center = width // 2
        search_left = max(1, int(round(width * 0.36)))
        search_right = min(width - 1, int(round(width * 0.64)))

        # Estimate the ordinary page-text density beside the gutter. A valid
        # gutter must be much cleaner than the neighboring page areas.
        left_band = ink[:, int(width * 0.20):int(width * 0.36)]
        right_band = ink[:, int(width * 0.64):int(width * 0.80)]
        side_density = max(
            float(np.mean(left_band)) if left_band.size else 0.0,
            float(np.mean(right_band)) if right_band.size else 0.0,
        )
        if side_density < 0.002:
            return None
        blank_threshold = max(0.0008, min(0.006, side_density * 0.08))
        blank_columns = column_density <= blank_threshold

        # Enumerate blank runs inside a central search zone. Requiring a run
        # around the center tolerates a slightly off-center scan/spine without
        # confusing ordinary outer margins for a page separator.
        runs = []
        index = search_left
        while index < search_right:
            if not blank_columns[index]:
                index += 1
                continue
            start = index
            while index < search_right and blank_columns[index]:
                index += 1
            end = index  # exclusive
            run_width = end - start
            midpoint = (start + end) / 2.0
            min_width = max(20, int(round(width * 0.025)))
            max_width = int(round(width * 0.16))
            if (min_width <= run_width <= max_width and
                    abs(midpoint - center) <= width * 0.055):
                runs.append((abs(midpoint - center), -run_width, start, end))
        if not runs:
            return None
        _offset, _negative_width, gutter_start, gutter_end = min(runs)

        # The putative gutter must be almost completely blank across the body,
        # not just between a few neighboring words on one line.
        gutter_ink = ink[:, gutter_start:gutter_end]
        gutter_row_rate = float(np.mean(np.any(gutter_ink, axis=1))) if gutter_ink.size else 1.0
        gutter_density = float(np.mean(gutter_ink)) if gutter_ink.size else 1.0
        if gutter_row_rate > 0.10 or gutter_density > 0.0015:
            return None

        # Both halves need real content distributed through the page. This
        # avoids triggering on a landscape page with a single small object near
        # one side and a large blank region on the other.
        side_stats = []
        for x0, x1 in ((int(width * 0.04), gutter_start),
                       (gutter_end, int(width * 0.96))):
            side = ink[:, x0:x1]
            if side.size == 0:
                return None
            active_rows = np.any(side, axis=1)
            active_rate = float(np.mean(active_rows))
            density = float(np.mean(side))
            bands_with_ink = 0
            for band_index in range(5):
                band_top = int(round(side.shape[0] * band_index / 5.0))
                band_bottom = int(round(side.shape[0] * (band_index + 1) / 5.0))
                band = side[band_top:band_bottom]
                if band.size and float(np.mean(np.any(band, axis=1))) >= 0.06:
                    bands_with_ink += 1
            if active_rate < 0.12 or density < 0.002 or bands_with_ink < 2:
                return None
            side_stats.append({
                "active_row_rate": round(active_rate, 4),
                "ink_density": round(density, 5),
                "active_vertical_bands": int(bands_with_ink),
            })

        return int(gutter_start), int(gutter_end), {
            "width": int(width),
            "height": int(height),
            "aspect_ratio": round(width / max(1, height), 4),
            "gutter_start": int(gutter_start),
            "gutter_end": int(gutter_end),
            "gutter_width": int(gutter_end - gutter_start),
            "gutter_row_ink_rate": round(gutter_row_rate, 5),
            "gutter_ink_density": round(gutter_density, 6),
            "side_stats": side_stats,
        }
    except Exception:
        return None


def _crop_wide_spread_lanes(page_image: bytes, gutter: tuple[int, int]) -> list[tuple[str, bytes, tuple[int, int]]]:
    """Return left/right image crops that exclude the verified blank gutter."""
    from PIL import Image
    with Image.open(BytesIO(page_image)) as source:
        image = source.convert("RGB")
    width, height = image.size
    gutter_start = max(1, min(width - 2, int(gutter[0])))
    gutter_end = max(gutter_start + 1, min(width - 1, int(gutter[1])))
    crops = []
    for name, bounds in (
        ("spread_left", (0, 0, gutter_start, height)),
        ("spread_right", (gutter_end, 0, width, height)),
    ):
        crop = image.crop(bounds)
        output = BytesIO()
        crop.save(output, format="PNG", optimize=False)
        crops.append((name, output.getvalue(), crop.size))
    return crops


def _recognize_wide_spread_independently(page_image: bytes, pipeline, language: str,
                                        gutter_info: dict) -> tuple[str, dict] | None:
    """Recognize a verified landscape spread as two independent page images.

    The same Paddle pipeline, model, language, detector thresholds and
    preprocessing output are used. Only the input geometry changes: two
    independent predictions prevent detections from one physical page from
    being interleaved with detections from the opposite page.
    """
    gutter = (int(gutter_info["gutter_start"]), int(gutter_info["gutter_end"]))
    crops = _crop_wide_spread_lanes(page_image, gutter)
    # Each physical page is recognized by its own prediction call. A batched
    # call can resize or pad the two different-width crops to one shared shape,
    # which shifts the returned box coordinates away from the crop size used
    # for layout below. Two separate calls use the identical pipeline, model,
    # language and detector settings; only the batching is removed.
    result_groups = [
        _run_predict(pipeline, crop_bytes, detection_side=PADDLE_FAST_DETECT_SIDE)
        for _name, crop_bytes, _crop_size in crops
    ]
    if len(result_groups) != 2:
        return None

    lane_texts = []
    lane_diagnostics = []
    lane_geometry = {}
    for (name, crop_bytes, crop_size), results in zip(crops, result_groups):
        blocks = _paddle_result_blocks(results, language, source=name)
        layout_info = {}
        text = _layout_paddle_blocks(
            blocks, language, page_size=crop_size, page_image=crop_bytes,
            diagnostics=layout_info,
        )
        score = int(ocr_text_score(text))
        # A spread split is accepted only when both halves return plausible
        # content. Otherwise the caller falls back to the established full-page
        # path rather than silently dropping one page.
        if len(text.strip()) < 20 or score < 20 or len(blocks) < 2:
            return None
        lane_texts.append(text)
        # The right-hand crop starts after the gutter: shift its lines back into
        # full-page coordinates so they can be drawn on the page picture.
        shift = float(gutter[1]) if name == "spread_right" else 0.0
        lane_geometry[name] = [[l[0] + shift, l[1], l[2] + shift, l[3], l[4]]
                               for l in (layout_info.get("layout_lines") or [])]
        lane_diagnostics.append({
            "variant": name,
            "input_width": int(crop_size[0]),
            "input_height": int(crop_size[1]),
            "detected_regions": len(blocks),
            "characters": len(text),
            "lines": sum(bool(line.strip()) for line in text.splitlines()),
            "score": score,
            "layout_strategy": layout_info.get("layout_strategy"),
            "column_split": layout_info.get("column_split"),
            "unpositioned_blocks": layout_info.get("unpositioned_blocks"),
        })

    rtl = _rtl_for_text(" ".join(lane_texts), language)
    ordered_lanes = list(reversed(lane_texts)) if rtl else lane_texts
    merged_text = clean_ocr_text("\n\n".join(text for text in ordered_lanes if text.strip()))
    if not merged_text:
        return None

    line_count = sum(bool(line.strip()) for line in merged_text.splitlines())
    lane_order = ["spread_right", "spread_left"] if rtl else ["spread_left", "spread_right"]
    merged_geometry = [row for name in lane_order for row in lane_geometry.get(name, [])]
    full_size = [int(gutter[1]) + int(crops[1][2][0]), int(crops[0][2][1])]
    diag = {
        "layout_lines": merged_geometry,
        "layout_image_size": full_size,
        "engine": "PaddleOCR",
        "profile": "wide_spread_independent_passes",
        "language": language,
        "layout_strategy": "wide_spread_independent_passes",
        "spread_detected": True,
        "spread_gutter": gutter_info,
        "reading_direction": "right_to_left" if rtl else "left_to_right",
        "attempts": lane_diagnostics,
        "prediction_count": 2,
        "predict_call_count": 1,
        "recognized_blocks": sum(int(item["detected_regions"]) for item in lane_diagnostics),
        "characters": len(merged_text),
        "lines": line_count,
        "score": int(ocr_text_score(merged_text)),
        "recognized_text": merged_text,
        "status": "recognized",
    }
    return merged_text, diag

def _wide_landscape_spread_lanes(positioned: list[dict], page_width: float,
                                  page_height: float, page_image: bytes | None):
    """Detect a landscape scan of two facing pages using a verified center gutter.

    Unlike a conventional two-column detector, a facing-page spread does not
    require both halves to contain text at the same vertical positions: one page
    may begin with a chapter title and put its body near the bottom while the
    opposite page contains text from the top. This path is intentionally narrow:
    it is limited to wide landscape images, needs OCR text in both halves, and
    requires the page pixels to confirm a blank vertical strip at the center.
    Portrait books therefore continue through the existing two-column logic.
    """
    if not page_image or page_width < page_height * 1.20:
        return None
    if len(positioned) < 6:
        return None

    center_x = float(page_width) / 2.0
    half_gutter = max(6.0, float(page_width) * 0.012)
    gutter = (center_x - half_gutter, center_x + half_gutter)

    # Do not infer a spread from geometry alone. The narrow center strip must
    # be visibly blank through most of the page, with ink on its neighboring sides.
    image_check = _image_confirms_column_gutter(
        page_image, gutter, (float(page_height) * 0.05, float(page_height) * 0.95)
    )
    if image_check is not True:
        return None

    left_items, right_items = [], []
    for block in positioned:
        box = block.get("box")
        if not box:
            continue
        x0, _y0, x1, _y1 = (float(value) for value in box)
        if x1 <= gutter[0]:
            left_items.append(block)
        elif x0 >= gutter[1]:
            right_items.append(block)
        else:
            # A box that only grazes the centre strip is a line the detector
            # merged across the binding. Keep it on the physical page it mostly
            # belongs to instead of discarding the whole verified spread. A box
            # spanning most of the page width is a genuine full-width element
            # (title, table, figure), so the spread path stays off.
            if (x1 - x0) >= page_width * 0.60:
                return None
            overlap_left = max(0.0, min(x1, gutter[0]) - x0)
            overlap_right = max(0.0, x1 - max(x0, gutter[1]))
            if overlap_left >= overlap_right:
                left_items.append(block)
            else:
                right_items.append(block)

    if len(left_items) < 3 or len(right_items) < 3:
        return None

    left_centers = [(b["box"][0] + b["box"][2]) / 2.0 for b in left_items]
    right_centers = [(b["box"][0] + b["box"][2]) / 2.0 for b in right_items]
    # Both text groups must sit meaningfully on their respective sides; this
    # guards against a few stray detections near the center creating a false spread.
    if (statistics.median(left_centers) >= center_x - page_width * 0.10 or
            statistics.median(right_centers) <= center_x + page_width * 0.10):
        return None

    for lane in (left_items, right_items):
        top = min(float(b["box"][1]) for b in lane)
        bottom = max(float(b["box"][3]) for b in lane)
        if bottom - top < page_height * 0.12:
            return None

    return left_items, right_items, gutter, image_check


def _line_geometry(line: dict, dx: float = 0.0, dy: float = 0.0) -> list:
    """[x0, y0, x1, y1, text] for one laid-out text line, or [] when it has no box.
    Used only to remember WHERE each recognized line sits (for the reading highlight)."""
    box = line.get("box")
    text = str(line.get("text") or "")
    if not box or not text.strip():
        return []
    return [[float(box[0]) + dx, float(box[1]) + dy, float(box[2]) + dx, float(box[3]) + dy, text]]


_TITLE_END_RE = re.compile(r"[.!?\u2026:\u061f][\"'\u201d\u2019)\]]*$")


def title_line_groups(lines, page_size=None):
    """Find titles that were printed over several lines of big display type.

    `lines` are in reading order, each {"text", "box"}. Consecutive lines whose type is
    clearly larger than the body text (taller AND wider letters, so a body line made tall
    by a drop cap does not count) belong to one title until a line ends with closing
    punctuation. Returns [[line index, ...], ...] for titles of two or more lines."""
    metrics = []
    for line in lines:
        box = line.get("box") if isinstance(line, dict) else None
        text = str(line.get("text") or "").strip() if isinstance(line, dict) else ""
        try:
            height = float(box[3]) - float(box[1]) if box else 0.0
            width = float(box[2]) - float(box[0]) if box else 0.0
        except Exception:
            height = width = 0.0
        metrics.append((height, width / len(text), len(text)) if text and height > 0 and width > 0 else None)
    long_lines = [m for m in metrics if m and m[2] >= 35]
    reference = None
    if len(long_lines) >= 3:
        reference = (statistics.median(m[0] for m in long_lines),
                     statistics.median(m[1] for m in long_lines))
    try:
        page_height = float(page_size[1]) if page_size else None
    except Exception:
        page_height = None

    def is_big(m):
        if not m or m[2] > 90:
            return False
        if reference:
            return m[0] >= 1.5 * reference[0] and m[1] >= 1.35 * reference[1]
        return page_height is not None and m[0] >= 0.03 * page_height and m[1] >= 0.01 * page_height

    flags = [is_big(m) for m in metrics]
    usable = sum(1 for m in metrics if m)
    if reference and usable >= 4 and sum(flags) > 0.5 * usable:
        return []                                    # a page set in large type: nothing stands out
    if not reference and (usable > 6 or sum(flags) > 5):
        return []                                    # no body text to compare with: only a real title page qualifies
    groups, index = [], 0
    while index < len(lines):
        if not flags[index]:
            index += 1
            continue
        last = index
        while last + 1 < len(lines) and flags[last + 1]:
            text = str(lines[last].get("text") or "").strip()
            if _TITLE_END_RE.search(text):
                break                                # a closed sentence: the next big line is a new title
            a, b = metrics[last], metrics[last + 1]
            gap = float(lines[last + 1]["box"][1]) - float(lines[last]["box"][3])
            if max(a[0], b[0]) > 1.6 * min(a[0], b[0]) or gap > 1.2 * max(a[0], b[0]):
                break
            last += 1
        if last > index:
            groups.append(list(range(index, last + 1)))
        index = last + 1
    return groups


def _join_title_texts(texts):
    out = ""
    for text in (str(t).strip() for t in texts):
        if not text:
            continue
        if out.endswith("-") and text[:1].islower():
            out = out[:-1] + text
        else:
            out = f"{out} {text}".strip()
    return re.sub(r"\s+", " ", out)


def _merge_title_lines(ordered, page_size):
    """Replace each multi-line title by ONE line flagged {"title": True}."""
    groups = title_line_groups(ordered, page_size)
    if not groups:
        return ordered
    starts = {group[0]: group for group in groups}
    merged, index = [], 0
    while index < len(ordered):
        group = starts.get(index)
        if group is None:
            merged.append(ordered[index])
            index += 1
            continue
        members = [ordered[k] for k in group]
        boxes = [m["box"] for m in members]
        merged.append({"text": _join_title_texts([m["text"] for m in members]),
                       "box": (min(b[0] for b in boxes), min(b[1] for b in boxes),
                               max(b[2] for b in boxes), max(b[3] for b in boxes)),
                       "title": True})
        index = group[-1] + 1
    return merged


def _image_size_list(page_size):
    try:
        return [int(page_size[0]), int(page_size[1])]
    except Exception:
        return None


def _layout_paddle_blocks(blocks: list[dict], language: str, page_size=None,
                          page_image: bytes | None = None,
                          diagnostics: dict | None = None) -> str:
    """Restore OCR reading order while protecting genuine two-column pages.

    Positioned blocks are ordered geometrically. A few blocks with unavailable
    coordinates no longer disable sorting for the entire page; they are retained
    after the positioned text and reported in diagnostics. When no geometry exists
    at all, the engine's original order is retained because inventing coordinates
    would be less reliable.
    """
    blocks = _deduplicate_paddle_blocks(blocks)
    if not blocks:
        if diagnostics is not None:
            diagnostics.update({"layout_strategy": "empty", "column_split": False,
                                "unpositioned_blocks": 0})
        return ""

    positioned = [b for b in blocks if b.get("box") is not None]
    unpositioned = [b for b in blocks if b.get("box") is None]
    if not positioned:
        if diagnostics is not None:
            diagnostics.update({"layout_strategy": "engine_order_no_geometry",
                                "column_split": False,
                                "unpositioned_blocks": len(unpositioned)})
        return clean_ocr_text("\n".join(str(b["text"]) for b in blocks))

    xs = [coord for block in positioned for coord in (block["box"][0], block["box"][2])]
    ys = [coord for block in positioned for coord in (block["box"][1], block["box"][3])]
    bbox_width = max(xs) - min(xs)
    bbox_height = max(ys) - min(ys)
    if page_size and len(page_size) >= 2:
        try:
            page_width = max(1.0, float(page_size[0]))
            page_height = max(1.0, float(page_size[1]))
        except (TypeError, ValueError):
            page_width, page_height = max(1.0, bbox_width), max(1.0, bbox_height)
    else:
        page_width, page_height = max(1.0, bbox_width), max(1.0, bbox_height)
    if bbox_width <= 0 or bbox_height <= 0:
        return clean_ocr_text("\n".join(str(b["text"]) for b in blocks))

    # A landscape PDF page can be a scan of two facing book pages. The pages
    # often have different top margins, so the ordinary parallel-column test
    # rejects them and a global Y sort interleaves both pages. Use a separate
    # high-confidence path only when a blank center gutter is confirmed in pixels.
    spread = _wide_landscape_spread_lanes(
        positioned, page_width, page_height, page_image
    )
    if spread is not None:
        left_items, right_items, gutter, image_check = spread
        rtl = _rtl_for_text(" ".join(str(b.get("text") or "") for b in positioned), language)
        lanes = [right_items, left_items] if rtl else [left_items, right_items]
        output_lines = []
        geometry_lines = []
        for lane in lanes:
            lane_lines = _group_blocks_into_lines(lane, language)
            for line in lane_lines:
                if line.get("text"):
                    geometry_lines.extend(_line_geometry(line))
            for line in _merge_title_lines(lane_lines, page_size):
                if not line.get("text"):
                    continue
                if line.get("title"):
                    output_lines.extend(["", str(line["text"]), ""])
                elif _is_margin_folio_line(line, lane_lines, page_size):
                    output_lines.extend(["", str(line["text"]), ""])
                else:
                    output_lines.append(str(line["text"]))
        if unpositioned:
            output_lines.extend([""])
            output_lines.extend(str(b["text"]) for b in unpositioned
                                if str(b.get("text") or "").strip())
        if diagnostics is not None:
            diagnostics.update({
                "layout_lines": geometry_lines,
                "layout_image_size": _image_size_list(page_size),
                "layout_strategy": "wide_page_spread",
                "column_split": True,
                "spread_detected": True,
                "spread_gutter_px": round(gutter[1] - gutter[0], 2),
                "column_image_check": image_check,
                "unpositioned_blocks": len(unpositioned),
                "positioned_blocks": len(positioned),
            })
        return clean_ocr_text("\n".join(output_lines))

    # Running heads/footers are excluded from column-lane detection so a short
    # margin fragment cannot manufacture a second column.
    spanning = [b for b in positioned if (b["box"][2] - b["box"][0]) >= page_width * 0.72]
    body = [b for b in positioned if b not in spanning]
    margin_top = [b for b in body if b["box"][3] <= page_height * 0.075]
    margin_bottom = [b for b in body if b["box"][1] >= page_height * 0.925]
    body = [b for b in body if b not in margin_top and b not in margin_bottom]
    columns = None
    candidate_gutter = None
    column_image_check = None

    if len(body) >= 6:
        centers = sorted(
            (((b["box"][0] + b["box"][2]) / 2, b) for b in body),
            key=lambda pair: pair[0],
        )
        gaps = [(centers[i + 1][0] - centers[i][0], i) for i in range(len(centers) - 1)]
        if gaps:
            gap, split = max(gaps, key=lambda pair: pair[0])
            left_items = [b for _x, b in centers[:split + 1]]
            right_items = [b for _x, b in centers[split + 1:]]
            median_width = statistics.median(b["box"][2] - b["box"][0] for b in body)
            if (len(left_items) >= 3 and len(right_items) >= 3 and
                    gap >= max(page_width * 0.19, median_width * 0.62) and
                    _paddle_split_is_real_columns(left_items, right_items, page_width)):
                left_span = (min(b["box"][1] for b in left_items), max(b["box"][3] for b in left_items))
                right_span = (min(b["box"][1] for b in right_items), max(b["box"][3] for b in right_items))
                overlap_top = max(left_span[0], right_span[0])
                overlap_bottom = min(left_span[1], right_span[1])
                candidate_gutter = _column_gutter_bounds(left_items, right_items)
                if candidate_gutter:
                    column_image_check = _image_confirms_column_gutter(
                        page_image, candidate_gutter, (overlap_top, overlap_bottom)
                    )
                # If image pixels clearly show that the candidate is not a blank
                # gutter, reject it. Unavailable image evidence does not override
                # the already conservative geometric checks.
                if column_image_check is not False:
                    columns = (left_items, right_items)

    if columns:
        left_centers = [(b["box"][0] + b["box"][2]) / 2 for b in columns[0]]
        right_centers = [(b["box"][0] + b["box"][2]) / 2 for b in columns[1]]
        gutter_mid = (statistics.median(left_centers) + statistics.median(right_centers)) / 2
        crossing = [b for b in body
                    if b["box"][0] < gutter_mid < b["box"][2]
                    and (b["box"][2] - b["box"][0]) >=
                        statistics.median([v["box"][2] - v["box"][0] for v in body]) * 0.70]
        if crossing:
            spanning.extend(crossing)
            columns = (
                [b for b in columns[0] if b not in crossing],
                [b for b in columns[1] if b not in crossing],
            )

    if columns:
        left_lines = _group_blocks_into_lines(columns[0], language)
        right_lines = _group_blocks_into_lines(columns[1], language)
        rtl = _rtl_for_text(" ".join(b["text"] for b in positioned), language)
        column_lines = (right_lines + left_lines) if rtl else (left_lines + right_lines)
        column_top = min(line["box"][1] for line in column_lines if line.get("box"))
        column_bottom = max(line["box"][3] for line in column_lines if line.get("box"))
        top_spanning = [b for b in spanning + margin_top if b["box"][3] <= column_top + page_height * 0.04]
        bottom_spanning = [b for b in spanning + margin_bottom if b["box"][1] >= column_bottom - page_height * 0.04]
        middle_spanning = [b for b in spanning if b not in top_spanning and b not in bottom_spanning]
        top_lines = _group_blocks_into_lines(top_spanning, language)
        middle_lines = _group_blocks_into_lines(middle_spanning, language)
        bottom_lines = _group_blocks_into_lines(bottom_spanning, language)
        ordered = top_lines + column_lines + middle_lines + bottom_lines
    else:
        ordered = _group_blocks_into_lines(positioned, language)

    output_lines = []
    geometry_lines = []
    for line in ordered:
        if line.get("text"):
            geometry_lines.extend(_line_geometry(line))
    for line in _merge_title_lines(ordered, page_size):
        if not line.get("text"):
            continue
        if line.get("title"):
            output_lines.extend(["", str(line["text"]), ""])
        elif _is_margin_folio_line(line, ordered, page_size):
            output_lines.extend(["", str(line["text"]), ""])
        else:
            output_lines.append(str(line["text"]))

    # Coordinate-less OCR fragments must never cause the complete page to fall
    # back to detector order, which can put mid-page snippets before page opening.
    # Preserve them for search/export, but isolate them after the position-sorted
    # body text so they cannot corrupt the narration's starting point.
    if unpositioned:
        output_lines.extend([""])
        output_lines.extend(str(b["text"]) for b in unpositioned if str(b.get("text") or "").strip())

    if diagnostics is not None:
        diagnostics.update({
            "layout_lines": geometry_lines,
            "layout_image_size": _image_size_list(page_size),
            "layout_strategy": "two_columns" if columns else "top_to_bottom",
            "column_split": bool(columns),
            "column_gutter_px": round(candidate_gutter[1] - candidate_gutter[0], 2)
                if candidate_gutter else None,
            "column_image_check": column_image_check,
            "unpositioned_blocks": len(unpositioned),
            "positioned_blocks": len(positioned),
        })
    return clean_ocr_text("\n".join(output_lines))

def _find_ink_content_bounds(png_bytes: bytes) -> tuple[int, int, int, int] | None:
    """Trim wide blank page margins before creating targeted recovery crops."""
    try:
        import numpy as np
        from PIL import Image
        with Image.open(BytesIO(png_bytes)) as image:
            gray = np.asarray(image.convert("L"), dtype=np.uint8)
        height, width = gray.shape[:2]
        if width < 200 or height < 200:
            return None
        margin_x, margin_y = int(width * 0.025), int(height * 0.025)
        inner = gray[margin_y:height - margin_y, margin_x:width - margin_x]
        ink = inner < 220
        col_counts = ink.sum(axis=0)
        row_counts = ink.sum(axis=1)
        active_cols = np.where(col_counts >= max(3, int(height * 0.0008)))[0]
        active_rows = np.where(row_counts >= max(3, int(width * 0.0008)))[0]
        if not len(active_cols) or not len(active_rows):
            return None
        x0 = max(0, margin_x + int(active_cols[0]) - int(width * 0.025))
        x1 = min(width, margin_x + int(active_cols[-1]) + 1 + int(width * 0.025))
        y0 = max(0, margin_y + int(active_rows[0]) - int(height * 0.02))
        y1 = min(height, margin_y + int(active_rows[-1]) + 1 + int(height * 0.02))
        if x1 - x0 < width * 0.35 or y1 - y0 < height * 0.30:
            return None
        return x0, y0, x1, y1
    except Exception:
        return None


def _covered_paragraph_gap(prepared_png, blocks, layout, lines):
    """Can a gap-only retry be omitted on a clean single-column page?

    Independently count horizontal ink bands on the exact input to Paddle.
    Require one strong, similarly sized box per band, covering every non-paper
    pixel including the margins. Never infer blank space from OCR boxes alone.
    """
    if (layout.get("layout_strategy") != "top_to_bottom" or layout.get("column_split")
            or lines < 4 or lines != len(blocks)):
        return False
    try:
        import numpy as np
        from PIL import Image
        # A veto on skipping, never a recognition filter. Allow a generous
        # margin below the 0.12 confidence advantage required to replace a
        # full-page duplicate in _prefer_paddle_block.
        if any(not b.get("box") or not 0.98 <= float(b["confidence"]) <= 1
               or not b["text"].isascii() for b in blocks):
            return False
        with Image.open(BytesIO(prepared_png)) as image:
            if image.mode != "L":
                return False
            gray = np.asarray(image)
        paper = gray.max()
        if paper < 250:
            return False
        occupied = (gray != paper).any(axis=1)
        edges = np.flatnonzero(np.diff(np.r_[False, occupied, False]))
        if len(edges) != 2 * lines:
            return False
        boxes = sorted((b["box"] for b in blocks), key=lambda box: box[1])
        height = statistics.median(y1 - y0 for _, y0, _, y1 in boxes)
        left = statistics.median(box[0] for box in boxes)
        for (start, end), (x0, y0, x1, y1) in zip(edges.reshape(-1, 2), boxes):
            band = gray[start:end]
            if not (0 <= y0 <= start < end <= y1 <= gray.shape[0]
                    and 0 <= x0 < x1 <= gray.shape[1]
                    and abs(x0 - left) <= height
                    and 0.75 * height <= y1 - y0 <= 1.25 * height
                    and end - start >= 0.5 * height and band.min() < 64):
                return False
            cols = np.flatnonzero((band != paper).any(axis=0))
            if cols[0] < x0 or cols[-1] >= x1:
                return False
        return True
    except Exception:
        # Unavailable image analysis or incomplete metadata keeps original OCR.
        return False


def _make_recovery_tiles(png_bytes: bytes, max_tiles: int = PADDLE_RECOVERY_TILE_COUNT,
                         *, omit_blank: bool = False, content_bounds=None) -> list[tuple[str, bytes, int, int]]:
    """Create overlapping vertical page-content tiles for missed first/last lines."""
    from PIL import Image
    try:
        with Image.open(BytesIO(png_bytes)) as source:
            image = source.convert("RGB")
    except Exception:
        return []
    bounds = content_bounds or _find_ink_content_bounds(png_bytes) or (0, 0, image.width, image.height)
    x0, y0, x1, y1 = bounds
    width, height = x1 - x0, y1 - y0
    if height < 500 or width < 300:
        return []
    tile_height = min(height, max(int(height * 0.62), 480))
    if tile_height >= height:
        return []
    step = max(1, int(tile_height * 0.60))
    starts = [0]
    last_start = max(0, height - tile_height)
    if last_start > 0:
        starts.append(min(step, last_start))
    starts = starts[:max(1, int(max_tiles))]
    # Ensure the last page portion is present, even when rounding changed the step.
    if len(starts) < max_tiles and last_start > starts[-1]:
        starts.append(last_start)
    output = []
    for index, top in enumerate(starts):
        bottom = min(height, top + tile_height)
        crop = image.crop((x0, y0 + top, x1, y0 + bottom))
        # Inspect the complete crop including its overlap. Even one different
        # pixel (for example a faint note) retains the original prediction.
        if omit_blank and all(lo == hi and lo >= 250 for lo, hi in crop.getextrema()):
            continue
        buffer = BytesIO()
        crop.save(buffer, format="PNG", optimize=False)
        output.append((f"content_tile_{index + 1}", buffer.getvalue(), x0, y0 + top))
    return output


def _run_predict(pipeline, png_bytes: bytes, detection_side: int = PADDLE_FAST_DETECT_SIDE):
    """Run one image through Paddle with a bounded detector input size."""
    return _run_predict_many(pipeline, [png_bytes], detection_side=detection_side)[0]


def _run_predict_many(pipeline, images: list[bytes], detection_side: int = PADDLE_FAST_DETECT_SIDE) -> list[list[Any]]:
    """Predict a list of images in one Paddle pipeline call when supported.

    PaddleOCR 3.x explicitly supports list inputs and a batch_size parameter;
    using one call reduces Python pipeline overhead for recovery tiles.
    """
    if not images:
        return []
    temp_names: list[str] = []
    try:
        for data in images:
            fd, temp_name = tempfile.mkstemp(prefix="heshbil_paddle_", suffix=".png")
            temp_names.append(temp_name)
            with os.fdopen(fd, "wb") as stream:
                stream.write(bytes(data))
        kwargs = {
            "input": temp_names,
            "batch_size": max(1, min(len(temp_names), 2)),
            "text_det_limit_side_len": max(960, int(detection_side)),
            "text_det_limit_type": "max",
            "text_det_thresh": 0.22,
            "text_det_box_thresh": 0.42,
            "text_det_unclip_ratio": 2.1,
            "visualize": False,
        }
        try:
            raw = list(pipeline.predict(**kwargs))
            return [[result] for result in raw]
        except TypeError:
            # Older PaddleOCR 3.x wrappers may reject per-call overrides. Retry
            # list input with only the documented core parameters.
            try:
                raw = list(pipeline.predict(input=temp_names, batch_size=max(1, min(len(temp_names), 2))))
                return [[result] for result in raw]
            except TypeError:
                # Last-resort compatibility path for wrappers without list inputs.
                output = []
                for temp_name in temp_names:
                    try:
                        output.append(list(pipeline.predict(input=temp_name)))
                    except TypeError:
                        output.append(list(pipeline.predict(temp_name)))
                return output
    finally:
        for temp_name in temp_names:
            try:
                os.unlink(temp_name)
            except OSError:
                pass


def prepare_paddle_fast_input(png_bytes: bytes) -> tuple[bytes, dict]:
    """Normalize polarity/contrast and remove thin horizontal rules in one pass.

    This preprocessing is intentionally cheaper than running Paddle several
    times over contrast, underline-free, band-cropped and inverted variants.
    The result is sent to the detector once for the normal case.
    """
    from PIL import Image, ImageOps

    started = time.perf_counter()
    try:
        with Image.open(BytesIO(bytes(png_bytes))) as source:
            gray = ImageOps.grayscale(source)
        dark_background = image_has_dark_background(bytes(png_bytes))
        if dark_background:
            gray = ImageOps.invert(gray)
        # A small autocontrast cutoff removes scan haze without expensive
        # multi-image sharpening or upscaling.
        gray = ImageOps.autocontrast(gray, cutoff=0.35)
        output = BytesIO()
        gray.save(output, format="PNG", optimize=False)
        normalized = output.getvalue()
        cleaned, underline_info = remove_horizontal_underlines_png(normalized)
        prepared = cleaned if underline_info.get("segments_removed", 0) else normalized
        return prepared, {
            "dark_background_inverted": bool(dark_background),
            "underline_segments_removed": int(underline_info.get("segments_removed", 0) or 0),
            "preprocess_seconds": round(time.perf_counter() - started, 3),
            "preprocess_status": underline_info.get("status", "not_run"),
        }
    except Exception as exc:
        # Never block OCR because optional preprocessing failed.
        return bytes(png_bytes), {
            "dark_background_inverted": False,
            "underline_segments_removed": 0,
            "preprocess_seconds": round(time.perf_counter() - started, 3),
            "preprocess_status": f"fallback_original: {type(exc).__name__}: {exc}",
        }


def _write_failure_diagnostics(png_bytes: bytes, diagnostics: dict,
                               diagnostics_dir: str | Path | None,
                               preprocessed_png: bytes | None = None) -> None:
    if not diagnostics_dir:
        return
    root = Path(diagnostics_dir).expanduser()
    try:
        root.mkdir(parents=True, exist_ok=True)
        report_bytes = json.dumps(diagnostics, ensure_ascii=False, indent=2, default=str)
        original_bytes = bytes(png_bytes)
        normalized_bytes = bytes(preprocessed_png) if preprocessed_png else original_bytes
        # Keep both a convenient latest-failure alias and page-specific files,
        # so a batch run with several partial pages does not overwrite evidence.
        page_number = diagnostics.get("page_number")
        if page_number is not None:
            try:
                prefix = f"page_{int(page_number):04d}"
            except (TypeError, ValueError):
                prefix = "page_unknown"
            (root / f"{prefix}.json").write_text(report_bytes, encoding="utf-8")
            (root / f"{prefix}.png").write_bytes(original_bytes)
            (root / f"{prefix}_preprocessed.png").write_bytes(normalized_bytes)
        (root / "last_failed_page.json").write_text(report_bytes, encoding="utf-8")
        (root / "last_failed_page.png").write_bytes(original_bytes)
        (root / "last_failed_page_preprocessed.png").write_bytes(normalized_bytes)
    except Exception:
        # Diagnostics must never turn a failed OCR operation into a second failure.
        pass


def _append_paddle_performance(diagnostics: dict, diagnostics_dir: str | Path | None) -> None:
    """Append one compact record for every page, including successful pages."""
    if not diagnostics_dir:
        return
    try:
        root = Path(diagnostics_dir).expanduser()
        root.mkdir(parents=True, exist_ok=True)
        record = {
            "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
            "page_number": diagnostics.get("page_number"),
            "language": diagnostics.get("language"),
            "profile": diagnostics.get("profile"),
            "layout_strategy": diagnostics.get("layout_strategy"),
            "spread_detected": diagnostics.get("spread_detected", False),
            "spread_gutter": diagnostics.get("spread_gutter"),
            "reading_direction": diagnostics.get("reading_direction"),
            "model_config": diagnostics.get("model_config"),
            "paddleocr_version": diagnostics.get("paddleocr_version"),
            "paddle_runtime": diagnostics.get("paddle_runtime"),
            "model_initialization_seconds": diagnostics.get("model_initialization_seconds"),
            "preprocess_seconds": diagnostics.get("preprocess_seconds"),
            "elapsed_seconds": diagnostics.get("elapsed_seconds"),
            "prediction_count": diagnostics.get("prediction_count"),
            "attempts": diagnostics.get("attempts", []),
            "characters": diagnostics.get("characters"),
            "lines": diagnostics.get("lines"),
            "column_split": diagnostics.get("column_split"),
            "column_gutter_px": diagnostics.get("column_gutter_px"),
            "column_image_check": diagnostics.get("column_image_check"),
            "unpositioned_blocks": diagnostics.get("unpositioned_blocks"),
            "positioned_blocks": diagnostics.get("positioned_blocks"),
            "status": diagnostics.get("status"),
        }
        with (root / "paddle_performance.jsonl").open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")
    except Exception:
        pass


def recognize_image_png_detailed(png_bytes: bytes, pipeline, language: str,
                                 diagnostics_dir: str | Path | None = None,
                                 page_number: int | None = None) -> tuple[str, dict]:
    """Accuracy-oriented OCR with one full-page pass and batched spatial recovery.

    The fast profile had a serious coverage weakness: it selected whichever
    whole-page pass scored highest. When one pass found the lower paragraph and
    another found the title/first paragraph, the better-scoring pass discarded
    the missing region. This implementation retains text-box geometry, retries
    overlapping content tiles only when coverage is sparse, and merges the
    boxes in document reading order. Recovery tiles are submitted as a single
    list/batch call to PaddleOCR 3.x.
    """
    if language not in LANGUAGE_CONFIG:
        raise OCRError(f"Unsupported OCR language selection: {language}")

    started = time.perf_counter()
    prepared_png, prep_info = prepare_paddle_fast_input(bytes(png_bytes))
    try:
        from PIL import Image
        with Image.open(BytesIO(prepared_png)) as prepared_image:
            page_size = prepared_image.size
    except Exception:
        page_size = None
    attempts: list[dict] = []
    full_results = []
    all_blocks: list[dict] = []
    prediction_count = 0
    predict_call_count = 0

    # High-confidence landscape spreads are recognized as two independent
    # page crops before attempting whole-page OCR. This avoids relying on the
    # detector's occasional cross-gutter boxes to infer which physical page a
    # line belongs to. Portrait books and ambiguous landscape pages continue
    # through the established full-page/recovery path below.
    spread_gutter = _detect_wide_spread_gutter(prepared_png)
    spread_fallback_reason = None
    if spread_gutter is not None:
        try:
            spread_result = _recognize_wide_spread_independently(
                prepared_png, pipeline, language, spread_gutter[2]
            )
            if spread_result is not None:
                spread_text, spread_diag = spread_result
                elapsed = round(time.perf_counter() - started, 3)
                try:
                    from importlib.metadata import version as package_version
                    spread_diag["paddleocr_version"] = package_version("paddleocr")
                except Exception:
                    spread_diag["paddleocr_version"] = "unknown"
                runtime_config = getattr(pipeline, "_heshbil_runtime_config", {}) or {}
                spread_diag.update({
                    "paddle_runtime": runtime_config,
                    "model_config": getattr(pipeline, "_heshbil_model_config", paddle_model_kwargs(language)),
                    "model_source": getattr(pipeline, "_heshbil_model_source", None),
                    "model_initialization_seconds": getattr(pipeline, "_heshbil_model_initialization_seconds", None),
                    "cpu_threads": getattr(pipeline, "_heshbil_cpu_threads", None),
                    "input_image_width": page_size[0] if page_size else None,
                    "input_image_height": page_size[1] if page_size else None,
                    "detector_side_limit": PADDLE_FAST_DETECT_SIDE,
                    "recovery_detector_side_limit": PADDLE_RECOVERY_DETECT_SIDE,
                    "detected_background_polarity": "dark" if prep_info["dark_background_inverted"] else "light",
                    "preprocess_seconds": prep_info["preprocess_seconds"],
                    "preprocess_status": prep_info["preprocess_status"],
                    "underline_segments_removed": prep_info["underline_segments_removed"],
                    "page_number": page_number,
                    "elapsed_seconds": elapsed,
                    "unpositioned_blocks": sum(int(item.get("unpositioned_blocks") or 0) for item in spread_diag["attempts"]),
                    "column_split": True,
                })
                if diagnostics_dir:
                    _append_paddle_performance(spread_diag, diagnostics_dir)
                return spread_text, spread_diag
            spread_fallback_reason = "one_or_both_spread_halves_returned_insufficient_text"
        except Exception as exc:
            spread_fallback_reason = f"{type(exc).__name__}: {exc}"

    # First pass: full page at a moderate resolution. Keep the returned boxes;
    # they are required for coverage analysis and correct column ordering.
    if spread_gutter is not None:
        attempts.append({
            "variant": "wide_spread_split_fallback",
            "gutter": spread_gutter[2],
            "reason": spread_fallback_reason or "split_inference_unavailable",
        })

    first_started = time.perf_counter()
    try:
        full_results = _run_predict(pipeline, prepared_png, detection_side=PADDLE_FAST_DETECT_SIDE)
        predict_call_count += 1
        prediction_count += 1
        first_blocks = _paddle_result_blocks(full_results, language, source="full_page")
        all_blocks.extend(first_blocks)
        first_layout_info = {}
        first_text = _layout_paddle_blocks(
            first_blocks, language, page_size=page_size, page_image=prepared_png,
            diagnostics=first_layout_info,
        )
        attempts.append({
            "variant": "full_page",
            "detection_side_limit": PADDLE_FAST_DETECT_SIDE,
            "detected_regions": len(first_blocks),
            "characters": len(first_text),
            "lines": sum(bool(line.strip()) for line in first_text.splitlines()),
            "layout_strategy": first_layout_info.get("layout_strategy"),
            "column_split": first_layout_info.get("column_split"),
            "unpositioned_blocks": first_layout_info.get("unpositioned_blocks"),
            "seconds": round(time.perf_counter() - first_started, 3),
        })
    except Exception as exc:
        first_text = ""
        first_blocks = []
        attempts.append({"variant": "full_page", "error": f"{type(exc).__name__}: {exc}",
                         "seconds": round(time.perf_counter() - first_started, 3)})

    # Prediction objects may own the full decoded page. Only the detached
    # strings, bounds and confidence values are needed for merging.
    del full_results
    # Trigger recovery not only for short OCR output but also when the first
    # detected box starts far below the first printed content on the page.
    content_bounds = _find_ink_content_bounds(prepared_png)
    missing_top = False
    large_vertical_gaps = 0
    if first_blocks and content_bounds:
        content_top, content_bottom = content_bounds[1], content_bounds[3]
        positioned = [b["box"] for b in first_blocks if b.get("box") is not None]
        if positioned:
            first_detected_y = min(box[1] for box in positioned)
            content_height = max(1, content_bottom - content_top)
            missing_top = (first_detected_y - content_top) > content_height * 0.16
            centers_y = sorted((box[1] + box[3]) / 2 for box in positioned)
            line_heights = [max(1.0, box[3] - box[1]) for box in positioned]
            median_line_height = statistics.median(line_heights)
            gap_limit = max(median_line_height * 2.35, content_height * 0.025)
            large_vertical_gaps = sum(
                1 for previous, current in zip(centers_y, centers_y[1:])
                if current - previous > gap_limit
            )
    first_line_count = sum(bool(line.strip()) for line in first_text.splitlines())
    first_score = int(ocr_text_score(first_text))
    # Missing paragraph lines in the middle are also a recovery condition. OCR
    # that finds a title and a later paragraph can otherwise appear "complete"
    # by character count while an entire underlined section is absent.
    underline_detected = int(prep_info.get("underline_segments_removed", 0) or 0) > 0
    needs_recovery = (not first_text or first_score < 220 or first_line_count < 4
                      or missing_top or large_vertical_gaps > 0 or underline_detected)

    # Limit the fast path to the validated profile and successful primary
    # inference. Keep every risk signal except positively verified whitespace.
    adaptive = (needs_recovery and language == "eng" and spread_gutter is None
                and not missing_top and not underline_detected
                and not prep_info.get("dark_background_inverted")
                and prep_info.get("preprocess_status") == "no_horizontal_underlines_found"
                and attempts[-1].get("variant") == "full_page" and "error" not in attempts[-1])
    verified_gap = (adaptive and large_vertical_gaps > 0 and first_score >= 220
                    and first_line_count >= 4
                    and _covered_paragraph_gap(prepared_png, first_blocks, first_layout_info,
                                               first_line_count))
    if needs_recovery and not verified_gap:
        remaining_predictions = max(0, PADDLE_FAST_MAX_PREDICTIONS - prediction_count)
        tiles = _make_recovery_tiles(
            prepared_png,
            max_tiles=min(PADDLE_RECOVERY_TILE_COUNT, remaining_predictions),
            omit_blank=adaptive,
            content_bounds=content_bounds or ((0, 0, *page_size) if page_size else None),
        )
        if tiles:
            tile_results: list[dict] = []
            tile_started = time.perf_counter()
            try:
                result_groups = _run_predict_many(
                    pipeline, [tile[1] for tile in tiles],
                    detection_side=PADDLE_RECOVERY_DETECT_SIDE,
                )
                predict_call_count += 1
                prediction_count += len(tiles)
                for tile, results in zip(tiles, result_groups):
                    name, _data, offset_x, offset_y = tile
                    blocks = _paddle_result_blocks(results, language,
                                                   offset_x=offset_x, offset_y=offset_y,
                                                   source=name)
                    # Keep geometry-backed tile detections for spatial merging. A
                    # crop with no usable boxes has no reliable page-relative line
                    # positions; the full-page pass remains the safe fallback.
                    positioned_tile_blocks = [b for b in blocks if b.get("box") is not None]
                    missing_tile_boxes = len(blocks) - len(positioned_tile_blocks)
                    tile_results.extend(positioned_tile_blocks)
                    try:
                        from PIL import Image
                        with Image.open(BytesIO(_data)) as tile_image:
                            tile_size = tile_image.size
                    except Exception:
                        tile_size = None
                    tile_text = _layout_paddle_blocks(
                        blocks, language, page_size=tile_size, page_image=_data
                    )
                    attempts.append({
                        "variant": name,
                        "detection_side_limit": PADDLE_RECOVERY_DETECT_SIDE,
                        "detected_regions": len(blocks),
                        "characters": len(tile_text),
                        "lines": sum(bool(line.strip()) for line in tile_text.splitlines()),
                        "unpositioned_blocks": missing_tile_boxes,
                    })
                del result_groups
                results = None
                all_blocks.extend(tile_results)
                attempts[-1]["batch_seconds"] = round(time.perf_counter() - tile_started, 3)
            except Exception as exc:
                attempts.append({"variant": "recovery_batch", "error": f"{type(exc).__name__}: {exc}",
                                 "seconds": round(time.perf_counter() - tile_started, 3)})

    final_layout_info = {}
    merged_text = _layout_paddle_blocks(
        all_blocks, language, page_size=page_size, page_image=prepared_png,
        diagnostics=final_layout_info,
    )
    # In geometry-free compatibility output, do not join unrelated candidate
    # blocks; retain the longer complete page text instead.
    if not any(block.get("box") is not None for block in all_blocks):
        merged_text = first_text

    elapsed = round(time.perf_counter() - started, 3)
    try:
        from importlib.metadata import version as package_version
        paddleocr_version = package_version("paddleocr")
    except Exception:
        paddleocr_version = "unknown"
    try:
        from PIL import Image
        with Image.open(BytesIO(prepared_png)) as input_image:
            image_width, image_height = input_image.size
    except Exception:
        image_width = image_height = None
    line_count = sum(bool(line.strip()) for line in merged_text.splitlines())
    text_score = int(ocr_text_score(merged_text))
    runtime_config = getattr(pipeline, "_heshbil_runtime_config", {}) or {}
    diag = {
        "engine": "PaddleOCR",
        "profile": "coverage_recovery",
        "paddleocr_version": paddleocr_version,
        "paddle_runtime": runtime_config,
        "model_config": getattr(pipeline, "_heshbil_model_config", paddle_model_kwargs(language)),
        "model_source": getattr(pipeline, "_heshbil_model_source", None),
        "model_initialization_seconds": getattr(pipeline, "_heshbil_model_initialization_seconds", None),
        "cpu_threads": getattr(pipeline, "_heshbil_cpu_threads", None),
        "language": language,
        "input_image_width": image_width,
        "input_image_height": image_height,
        "detector_side_limit": PADDLE_FAST_DETECT_SIDE,
        "recovery_detector_side_limit": PADDLE_RECOVERY_DETECT_SIDE,
        "detected_background_polarity": "dark" if prep_info["dark_background_inverted"] else "light",
        "preprocess_seconds": prep_info["preprocess_seconds"],
        "preprocess_status": prep_info["preprocess_status"],
        "underline_segments_removed": prep_info["underline_segments_removed"],
        "content_bounds": content_bounds,
        "missing_top_detected": bool(missing_top),
        "large_vertical_gaps": int(large_vertical_gaps),
        "verified_paragraph_gap": verified_gap,
        "underline_detected": bool(underline_detected),
        "page_number": page_number,
        "attempts": attempts,
        "prediction_count": prediction_count,
        "predict_call_count": predict_call_count,
        "recognized_blocks": len(_deduplicate_paddle_blocks(all_blocks)),
        "layout_lines": final_layout_info.get("layout_lines"),
        "layout_image_size": final_layout_info.get("layout_image_size"),
        "layout_strategy": final_layout_info.get("layout_strategy"),
        "column_split": final_layout_info.get("column_split"),
        "column_gutter_px": final_layout_info.get("column_gutter_px"),
        "column_image_check": final_layout_info.get("column_image_check"),
        "unpositioned_blocks": final_layout_info.get("unpositioned_blocks"),
        "positioned_blocks": final_layout_info.get("positioned_blocks"),
        "characters": len(merged_text),
        "lines": line_count,
        "score": text_score,
        "recognized_text": merged_text,
        "elapsed_seconds": elapsed,
    }
    if not merged_text or text_score < 20:
        diag["status"] = "no_readable_text"
        _write_failure_diagnostics(bytes(png_bytes), diag, diagnostics_dir, prepared_png)
    elif text_score < 180 or line_count < 3:
        diag["status"] = "partial_text"
        _write_failure_diagnostics(bytes(png_bytes), diag, diagnostics_dir, prepared_png)
    else:
        diag["status"] = "recognized"
        # Save successful output too when the geometry indicates a major gap.
        if missing_top:
            _write_failure_diagnostics(bytes(png_bytes), diag, diagnostics_dir, prepared_png)
    _append_paddle_performance(diag, diagnostics_dir)
    return merged_text, diag


def recognize_image_png(png_bytes: bytes, pipeline, language: str) -> str:
    """Backward-compatible text-only wrapper used by external integrations."""
    text, _diagnostics = recognize_image_png_detailed(png_bytes, pipeline, language)
    return text
