import tkinter as tk
import multiprocessing
from concurrent.futures import ProcessPoolExecutor
from collections import OrderedDict
from difflib import SequenceMatcher
from tkinter import ttk, filedialog, messagebox
from tkinter import font as tkfont

# Safe Tk-native drag-and-drop support.  The old ctypes WNDPROC subclassing
# caused a fatal GIL crash on Windows when Explorer delivered WM_DROPFILES.
# TkinterDnD2 routes drops through Tk's ordinary event loop instead.
try:
    from tkinterdnd2 import TkinterDnD, DND_FILES
    try:
        from tkinterdnd2 import COPY as DND_COPY
    except Exception:
        DND_COPY = "copy"
    try:
        from tkinterdnd2 import CF_HDROP
    except Exception:
        CF_HDROP = None
except Exception:
    TkinterDnD = None
    DND_FILES = None
    CF_HDROP = None
    DND_COPY = "copy"
from pathlib import Path
from PIL import Image, ImageTk, ImageOps
import json, re, threading, asyncio, hashlib, os, time, shutil, uuid, bisect, codecs, subprocess, queue, sys, base64, io, math, unicodedata
import numpy as np
from narrator import (Narration, LivePlayer, SAMPLE_RATE, clamp_speed, normalize_text,
                      split_complete_sentences, has_sentence_ending)
from ocr_engine import (LANGUAGES as OCR_LANGUAGES, OCRError, ocr_text_score,
                        check_ocr_support, recognize_pdf_page, render_page_png)
import audiobook_export as ae
import export_audiobook_ui as export_ui
import pronunciation_dictionary as pronunciation
import book_annotations as annotations
from paddle_ocr_engine import (check_paddleocr_support, repair_incomplete_paddlex_cache,
                               reset_paddlex_ocr_cache, title_line_groups)

APP = "Heshbil Reader"
VERSION = "2.11.59"
DATA = Path.home() / ".heshbil_reader"
CACHE = DATA / "audio_cache"
TEXTS = DATA / "texts"
OCR_DIR = DATA / "ocr"
OCR_TESSDATA_DIR = OCR_DIR / "tessdata"
OCR_PADDLE_CACHE_DIR = OCR_DIR / "paddlex_cache"
OCR_PADDLE_DIAGNOSTICS_DIR = OCR_DIR / "paddle_diagnostics"
LIBRARY = DATA / "library.json"
LIBRARY_BAK = DATA / "library.json.bak"
PLAYLOG = DATA / "playback_log.txt"
SETTINGS = DATA / "settings.json"
for _d in (DATA, CACHE, TEXTS, OCR_DIR):
    _d.mkdir(parents=True, exist_ok=True)

# One narration voice for now. Edge TTS voices are online services; storing
# voice names does not bundle voice model files. (Voice choice comes next.)
VOICES = {"Narrator": {"en": "en-US-GuyNeural", "fa": "fa-IR-FaridNeural"}}

# Narrator characters. "edge" = Microsoft Edge voice (online). "kokoro" = free
# offline Kokoro voice (needs the model files, see below). Edit this list to
# change the choices; `voice` is the Kokoro voice id, `lang` its accent.
CHARACTERS = [
    {"key": "edge_guy", "name": "Guy", "label": "Classic · Guy (online)", "engine": "edge"},
    {"key": "heart", "name": "Heart", "label": "Heart · female, US", "engine": "kokoro", "voice": "af_heart", "lang": "en-us"},
    {"key": "bella", "name": "Bella", "label": "Bella · female, US", "engine": "kokoro", "voice": "af_bella", "lang": "en-us"},
    {"key": "nicole", "name": "Nicole", "label": "Nicole · female, US", "engine": "kokoro", "voice": "af_nicole", "lang": "en-us"},
    {"key": "liam", "name": "Liam", "label": "Liam · male, US", "engine": "kokoro", "voice": "am_liam", "lang": "en-us"},
    {"key": "michael", "name": "Michael", "label": "Michael · male, US", "engine": "kokoro", "voice": "am_michael", "lang": "en-us"},
    {"key": "onyx", "name": "Onyx", "label": "Onyx · male, US", "engine": "kokoro", "voice": "am_onyx", "lang": "en-us"},
    {"key": "puck", "name": "Puck", "label": "Puck · male, US", "engine": "kokoro", "voice": "am_puck", "lang": "en-us"},
    {"key": "fable", "name": "Fable", "label": "Fable · male, UK", "engine": "kokoro", "voice": "bm_fable", "lang": "en-gb"},
]
DEFAULT_CHARACTER = "edge_guy"
EDGE_GUY_VOICE_ID = "en-US-GuyNeural"
EDGE_GUY_CACHE_PREFIX = "classic-guy-v1-"
EDGE_GUY_CACHE_LIMIT = 500 * 1024 * 1024  # keep Classic Guy cache bounded to 500 MiB
KOKORO_BASE_URL = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/"
# file name -> smallest plausible size in bytes (to detect a broken download)
KOKORO_FILES = {"kokoro-v1.0.onnx": 200_000_000, "voices-v1.0.bin": 10_000_000}   # the standard set
# voice model quality -> (file, smallest plausible size, download size text)
KOKORO_MODELS = {"standard": ("kokoro-v1.0.onnx", 200_000_000, "about 340 MB"),
                 "light": ("kokoro-v1.0.int8.onnx", 50_000_000, "about 115 MB")}
KOKORO_VOICES_FILE = ("voices-v1.0.bin", 10_000_000)
KOKORO_QUALITY = "standard"
EDGE_GUY_AUDIO_MODE = "stream"  # "stream" = no persistent files; "cache" = save/reuse MP3s

# label -> (CPU threads, power-saving mode). 0 threads = every thread of the CPU.
ENGINE_POWER = {
    "Silent (1 CPU thread + Windows power saving)": (1, True),
    "Quiet (2 CPU threads)": (2, False),
    "Balanced (4 CPU threads)": (4, False),
    "Fast (all CPU threads)": (0, False),
}
DEFAULT_ENGINE_POWER = "Quiet (2 CPU threads)"
MIN_SPEED_PCT, MAX_SPEED_PCT = 50, 200
LINE_GAPS = {"Tight": 0, "Normal": 3, "Loose": 8}
PREFERRED_FONTS = ["Segoe UI", "Georgia", "Times New Roman", "Cambria", "Calibri",
                   "Arial", "Tahoma", "Vazirmatn", "Vazir", "IRANSans", "Sahel", "Samim"]
EXTRACT_VERSION = 7  # keep existing full-document Native cache; single-page restore uses shared spread-aware path
OCR_ALGORITHM_VERSION = 10  # Tesseract pipeline remains unchanged
PADDLE_OCR_ALGORITHM_VERSION = 15  # independent OCR passes for verified landscape spreads; older caches stay compatible
OCR_ENGINES = {"tesseract": "Tesseract", "paddle": "PaddleOCR"}
DEFAULT_OCR_ENGINE = "tesseract"  # keep the lightweight, previously working default
PDF_CACHE_SCHEMA_VERSION = 2
NATIVE_MANUAL_SOURCE_TAG = "native-manual"  # user explicitly chose embedded PDF text for this page
PAGE_EDITED_SOURCE_TAG = NATIVE_MANUAL_SOURCE_TAG + "|edited"  # user typed the text for this page
RENDER_CACHE_MAX_BYTES = 128 * 1024 * 1024  # bounded in-memory page-render cache
# PDF appearance is a display-only preference. "follow" applies the current
# application theme to the rendered page; "original" keeps the PDF's colours.
# A book-level "inherit" value delegates to the global default.
PDF_THEME_FOLLOW = "follow"
PDF_THEME_ORIGINAL = "original"
PDF_THEME_INHERIT = "inherit"
PDF_THEME_DEFAULT = PDF_THEME_FOLLOW
AUTO_OCR_START_BUFFER_SECONDS = 5.5
AUTO_OCR_CRITICAL_BUFFER_SECONDS = 1.5
AUTO_OCR_SHUTDOWN_GRACE_SECONDS = 2.5
AUTO_OCR_CPU_THREADS = 1

LIGHT = {
    "bg": "#edf1f5", "head": "#18324b", "muted": "#66788a",
    "text_bg": "#ffffff", "text_fg": "#1a1a1a", "speaker": "#52677f",
    "current_bg": "#fff2a8", "now_bg": "#fffbe6", "now_fg": "#1a1a1a",
    "list_bg": "#ffffff", "list_fg": "#1a1a1a", "list_border": "#cbd5df",
    "select_bg": "#0078d7", "select_fg": "#ffffff", "canvas": "#d9dee5",
    "find_bg": "#ffe066", "findcur_bg": "#ff9f43", "mark": "#ffd400", "markcur": "#ff7a00",
    "heading_fg": "#18324b",
}
DARK = {
    "bg": "#14181d", "panel": "#1b2027", "fg": "#e3e7ec", "head": "#9cc7f2",
    "muted": "#8d99a8", "field": "#232a33", "btn": "#2b333e", "btn_active": "#3a4553",
    "border": "#3a4452", "trough": "#10141a", "accent": "#5a9ad6",
    "text_bg": "#171c22", "text_fg": "#dfe3e8", "speaker": "#8fa4bb",
    "current_bg": "#5b4c12", "now_bg": "#2a2615", "now_fg": "#f0e6b8",
    "list_bg": "#1b2027", "list_fg": "#e3e7ec", "list_border": "#3a4452",
    "select_bg": "#3b6ea5", "select_fg": "#ffffff", "canvas": "#0d1015",
    "find_bg": "#6b5a10", "findcur_bg": "#b8741a", "mark": "#d4b400", "markcur": "#ff8c1a",
    "heading_fg": "#9cc7f2",
}

# Sepia: warm paper tones. Same keys as DARK, so every widget that follows dark mode follows sepia.
SEPIA = {
    "bg": "#e9dcc2", "panel": "#f1e5cc", "fg": "#3b2b1b", "head": "#6b3f12",
    "muted": "#8a7456", "field": "#f8efdb", "btn": "#e2d3b3", "btn_active": "#d6c49f",
    "border": "#c4b08a", "trough": "#d9c8a4", "accent": "#b5651d",
    "text_bg": "#f4e6c8", "text_fg": "#3b2b1b", "speaker": "#7a5c3a",
    "current_bg": "#ecd08a", "now_bg": "#f1e2b8", "now_fg": "#3b2b1b",
    "list_bg": "#f4e9d2", "list_fg": "#3b2b1b", "list_border": "#c4b08a",
    "select_bg": "#b5651d", "select_fg": "#ffffff", "canvas": "#d8c7a3",
    "find_bg": "#f0c76a", "findcur_bg": "#e08a2e", "mark": "#e8b33a", "markcur": "#d2691e",
    "heading_fg": "#6b3f12",
}
THEMES = ("light", "dark", "sepia")
THEME_PALETTES = {"light": LIGHT, "dark": DARK, "sepia": SEPIA}
THEME_BUTTON_LABELS = {"light": "☾ Dark mode", "dark": "◑ Sepia mode", "sepia": "☀ Light mode"}   # label = NEXT theme
THEME_NAMES = {"light": "Light", "dark": "Dark", "sepia": "Sepia"}
PDF_HIGHLIGHT_RGBA = {"light": (255, 208, 0, 110), "dark": (255, 196, 0, 100), "sepia": (255, 176, 0, 120)}


def normalize_theme(value, legacy_dark=False):
    """A saved theme name, or the old boolean "dark" setting when there is none."""
    if isinstance(value, str) and value in THEMES:
        return value
    return "dark" if legacy_dark else "light"


def next_theme(current):
    """Light -> Dark -> Sepia -> Light."""
    return THEMES[(THEMES.index(current) + 1) % len(THEMES)] if current in THEMES else "light"


# Persian (۰-۹) and Arabic-Indic (٠-٩) digits are accepted in the page box.
DIGIT_MAP = {ord(c): str(i) for i, c in enumerate("۰۱۲۳۴۵۶۷۸۹")}
DIGIT_MAP.update({ord(c): str(i) for i, c in enumerate("٠١٢٣٤٥٦٧٨٩")})


# --------------------------------------------------------------------------
# Safe file storage
# --------------------------------------------------------------------------
def atomic_write_text(path, text, backup=None):
    """Write `text` so that a crash can never leave a half-written file.
    If `backup` is given, the previous good file is copied there first
    (at most once a minute)."""
    path = Path(path)
    tmp = path.with_name(path.name + f".{os.getpid()}.tmp")
    tmp.write_text(text, encoding="utf-8")
    if backup is not None and path.exists():
        try:
            bak = Path(backup)
            if (not bak.exists()) or time.time() - bak.stat().st_mtime > 60:
                shutil.copyfile(path, bak)
        except OSError:
            pass
    os.replace(tmp, path)


def load_settings():
    try:
        data = json.loads(SETTINGS.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_settings(data):
    try:
        atomic_write_text(SETTINGS, json.dumps(data, indent=2))
    except Exception:
        pass


def normalize_pdf_theme_mode(value, fallback=PDF_THEME_INHERIT):
    """Validate a persisted global or per-book PDF appearance preference."""
    allowed = {PDF_THEME_FOLLOW, PDF_THEME_ORIGINAL, PDF_THEME_INHERIT}
    return value if isinstance(value, str) and value in allowed else fallback


def pdf_display_theme(book, default_mode=PDF_THEME_DEFAULT, app_theme="light"):
    """Resolve the visual theme for one PDF without changing its source image.

    A per-book choice wins. Otherwise the global PDF default applies. Theme
    identifiers are deliberately passed through so future themes (for example
    "sepia") can use the same preference model without changing book metadata.
    """
    default_mode = normalize_pdf_theme_mode(default_mode, PDF_THEME_DEFAULT)
    book_mode = normalize_pdf_theme_mode(
        (book or {}).get("pdf_theme_mode", PDF_THEME_INHERIT), PDF_THEME_INHERIT)
    selected_mode = default_mode if book_mode == PDF_THEME_INHERIT else book_mode
    if selected_mode == PDF_THEME_ORIGINAL or app_theme in (None, "", "light", "original"):
        return "original"
    return str(app_theme)


LIBRARY_WARNING = ""


def _read_json_list(path):
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, list):
        raise ValueError("library is not a list")
    return [b for b in data if isinstance(b, dict)]


def load_library():
    """Load the library. A damaged file is never silently replaced by an empty
    library: a copy is kept and the backup is used if it is readable."""
    global LIBRARY_WARNING
    if not LIBRARY.exists():
        return []
    try:
        return _read_json_list(LIBRARY)
    except Exception:
        pass
    stamp = time.strftime("%Y%m%d-%H%M%S")
    kept = DATA / f"library.damaged-{stamp}.json"
    try:
        shutil.copyfile(LIBRARY, kept)
    except OSError:
        pass
    try:
        books = _read_json_list(LIBRARY_BAK)
        LIBRARY_WARNING = (f"library.json was damaged. Your library was restored from the "
                           f"automatic backup. (A copy of the damaged file was kept as {kept.name}.)")
        return books
    except Exception:
        LIBRARY_WARNING = (f"library.json was damaged and no backup could be read, so the library "
                           f"starts empty. A copy of the damaged file was kept as {kept.name}.")
        return []


def save_library(books):
    try:
        atomic_write_text(LIBRARY, json.dumps(books, ensure_ascii=False, indent=1), LIBRARY_BAK)
        return True
    except Exception as exc:
        log_play(f"save_library failed: {exc}")
        return False


def new_book_id(key):
    return hashlib.sha1(str(key).lower().encode("utf-8")).hexdigest()[:16]


def text_file(book):
    return TEXTS / f"{book['id']}.txt"


def pages_cache_file(book):
    return TEXTS / f"{book['id']}.pages.json"


def originals_file(book):
    """Page texts as they were before the user's first manual edit (per book)."""
    return TEXTS / f"{book['id']}.originals.json"


def load_original_page_texts(book):
    try:
        data = json.loads(originals_file(book).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_original_page_texts(book, data):
    """True when stored. An empty record removes the file."""
    try:
        if not data:
            try:
                originals_file(book).unlink()
            except FileNotFoundError:
                pass
            return True
        atomic_write_text(originals_file(book), json.dumps(data, ensure_ascii=False))
        return True
    except OSError:
        return False


def original_text_available(book, page_number):
    """True when 'Original text' can bring something back for this page: the page is
    currently a manual edit, or a copy of its original text was saved earlier (that
    stays true after OCR / re-OCR replaced the edited text)."""
    tag = str((book.get("ocr_pages") or {}).get(str(page_number), "") or "")
    return is_edited_page_tag(tag) or str(page_number) in load_original_page_texts(book)


def ocr_words_file(book, page_number, kind="pos"):
    """kind "pos": positions from a separate pass; "layout": line boxes saved during OCR."""
    middle = "ocrwords.layout" if kind == "layout" else "ocrwords"
    return TEXTS / f"{book['id']}.{middle}.{int(page_number)}.json"


def looks_rtl(text):
    """True when the first letter of the text belongs to a right-to-left script."""
    for ch in str(text or ""):
        if "\u0590" <= ch <= "\u08ff" or "\ufb1d" <= ch <= "\ufdff" or "\ufe70" <= ch <= "\ufeff":
            return True
        if ch.isalpha():
            return False
    return False


def layout_words_from_diagnostic(diagnostic):
    """OCR line boxes (saved by the Paddle engine) -> word boxes in PDF points, or None."""
    try:
        lines = diagnostic.get("layout_lines")
        size = diagnostic.get("layout_image_size")
        points = diagnostic.get("page_points")
        if not lines or not size or not points or not size[0] or not size[1]:
            return None
        blocks = [{"box": (l[0], l[1], l[2], l[3]), "text": l[4]} for l in lines]
        words = paddle_blocks_to_words(blocks, float(points[0]) / float(size[0]),
                                       float(points[1]) / float(size[1]), looks_rtl)
        if not words:
            return None
        return {"raw": words, "sorted": sorted(words, key=lambda w: (round(w[1] / 6), w[0])),
                "page_w": float(points[0]), "page_h": float(points[1])}
    except Exception:
        return None


def layout_title_groups(layout_data):
    """Titles (several lines of big type) of a page, from its saved OCR line boxes.
    -> [[tokens of line 1, tokens of line 2, ...], ...]"""
    try:
        words = layout_data.get("raw") or []
        by_line = {}
        for w in words:
            by_line.setdefault(w[5], []).append(w)
        lines = []
        for key in sorted(by_line):
            ws = sorted(by_line[key], key=lambda w: w[7])
            lines.append({"text": " ".join(str(w[4]) for w in ws),
                          "box": (min(w[0] for w in ws), min(w[1] for w in ws),
                                  max(w[2] for w in ws), max(w[3] for w in ws))})
        groups = title_line_groups(lines, (layout_data["page_w"], layout_data["page_h"]))
        return [[reading_tokens(lines[k]["text"]) for k in group] for group in groups]
    except Exception:
        return []


def apply_title_groups(text, groups):
    """Join the text lines that make up each title into ONE line with blank lines around it.
    Lines are matched by their words, so punctuation/spacing differences do not matter; a
    title that is already one line (new OCR) or was edited by hand is left alone."""
    if not text or not groups:
        return text
    lines = str(text).replace("\r\n", "\n").replace("\r", "\n").split("\n")
    tokens = [reading_tokens(line) for line in lines]
    found = []
    for group in groups:
        size = len(group)
        for start in range(0, len(lines) - size + 1):
            if all(tokens[start + k] and tokens[start + k] == group[k] for k in range(size)):
                found.append((start, size))
                break
    for start, size in sorted(found, reverse=True):
        joined = ""
        for part in (lines[start + k].strip() for k in range(size)):
            joined = (joined[:-1] + part) if joined.endswith("-") and part[:1].islower() else f"{joined} {part}".strip()
        lines[start:start + size] = ["", joined, ""]
    return "\n".join(lines)


def remember_ocr_layout(book, page_number, signature, diagnostic):
    """Keep where OCR found each line of this page, so the highlight can use it later."""
    data = layout_words_from_diagnostic(diagnostic or {})
    if data is not None and book is not None:
        save_ocr_words(book, page_number, signature, "layout", data, kind="layout")


def load_ocr_words(book, page_number, signature, language, kind="pos"):
    try:
        data = json.loads(ocr_words_file(book, page_number, kind).read_text(encoding="utf-8"))
        if data.get("sig") == list(signature or ()) and data.get("lang") == language:
            return {"raw": [tuple(w) for w in data["raw"]], "sorted": [tuple(w) for w in data["sorted"]],
                    "page_w": data["page_w"], "page_h": data["page_h"]}
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return None


def save_ocr_words(book, page_number, signature, language, data, kind="pos"):
    try:
        payload = {"sig": list(signature or ()), "lang": language, "raw": data["raw"],
                   "sorted": data["sorted"], "page_w": data["page_w"], "page_h": data["page_h"]}
        atomic_write_text(ocr_words_file(book, page_number, kind), json.dumps(payload))
    except (OSError, ValueError, KeyError, TypeError):
        pass


def save_book_text(book, text):
    atomic_write_text(text_file(book), text)


def load_book_text(book):
    try:
        return text_file(book).read_text(encoding="utf-8")
    except OSError:
        return book.get("text", "") or ""


def delete_book_files(book):
    for f in [text_file(book), pages_cache_file(book), originals_file(book),
              *TEXTS.glob(f"{book['id']}.ocrwords.*.json")]:
        try:
            f.unlink()
        except OSError:
            pass


def migrate_library(books):
    """Older versions kept the full text of every book inside library.json,
    which made every progress save rewrite megabytes. Move it to its own file.
    Returns True if anything changed."""
    changed = False
    for b in books:
        if not b.get("id"):
            b["id"] = new_book_id(b.get("path") or b.get("title", ""))
            changed = True
        if "text" in b:
            text = b["text"] or ""
            # Repair old records that stored literal backslash-n markers
            # (only when the text has no real line breaks at all).
            if r"\n" in text and "\n" not in text:
                text = text.replace(r"\r\n", "\n").replace(r"\n", "\n")
            try:
                save_book_text(b, text)
            except OSError:
                continue  # keep the inline text rather than risk losing it
            b.pop("text", None)
            changed = True
    return changed


# --------------------------------------------------------------------------
# Reading text from files
# --------------------------------------------------------------------------
def decode_text_bytes(raw):
    """Decode a text file: UTF-8/UTF-16 (with or without BOM), else the common
    Windows code pages (Persian files are often Windows-1256)."""
    if raw.startswith(codecs.BOM_UTF8):
        return raw.decode("utf-8-sig", errors="replace")
    if raw.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return raw.decode("utf-16", errors="replace")
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        pass
    arabic = raw.decode("cp1256", errors="replace")
    non_ascii = [c for c in arabic if ord(c) > 127]
    if non_ascii and sum(1 for c in non_ascii if "\u0600" <= c <= "\u06FF") / len(non_ascii) > 0.5:
        # Windows-1256 has only the Arabic forms of these two letters.
        return arabic.replace("\u064a", "\u06cc").replace("\u0643", "\u06a9")
    return raw.decode("cp1252", errors="replace")


_BLOCK_TAGS = ["h1", "h2", "h3", "h4", "h5", "h6", "p", "li", "blockquote", "pre", "dd", "dt"]
_HEADING_TAGS = {"h1", "h2", "h3", "h4", "h5", "h6"}


def html_to_blocks(html):
    """XHTML/HTML -> list of (kind, text). kind is 'p' or 'h1'..'h6'.
    Every paragraph/heading becomes its own block (the old reader glued a whole
    chapter into one blob and put spaces before punctuation)."""
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "nav"]):
        tag.decompose()
    root = soup.body or soup
    blocks = []
    for el in root.find_all(_BLOCK_TAGS):
        if el.find(_BLOCK_TAGS) is not None:
            continue  # its inner paragraphs are handled on their own
        for br in el.find_all("br"):
            br.replace_with(" ")
        text = re.sub(r"\s+", " ", el.get_text()).strip()
        if text:
            blocks.append((el.name if el.name in _HEADING_TAGS else "p", text))
    if not blocks:  # unusual file with text outside normal tags
        for line in root.get_text("\n").splitlines():
            line = re.sub(r"\s+", " ", line).strip()
            if line:
                blocks.append(("p", line))
    return blocks


def blocks_to_book(docs):
    """docs: list (one per chapter file, in reading order) of block lists.
    Returns (text, chapter_titles). Chapter titles are h1/h2 headings, or the
    first heading of a file if it has no h1/h2."""
    paras, titles = [], []
    for blocks in docs:
        heads = [(t, int(k[1])) for k, t in blocks if k in _HEADING_TAGS]
        chosen = [t for t, lvl in heads if lvl <= 2] or [t for t, _lvl in heads[:1]]
        for t in chosen:
            t = t[:120]
            if not titles or titles[-1] != t:
                titles.append(t)
        paras.extend(t for _k, t in blocks)
    return "\n\n".join(paras), titles


def read_epub(path):
    """Returns (text, chapter_titles, meta) with chapters in true reading order."""
    from ebooklib import epub, ITEM_DOCUMENT
    book = epub.read_epub(str(path))
    nav_cls = getattr(epub, "EpubNav", ())
    items = []
    for entry in (getattr(book, "spine", None) or []):
        idref = entry[0] if isinstance(entry, (tuple, list)) else entry
        item = book.get_item_with_id(idref)
        if item is None or item.get_type() != ITEM_DOCUMENT:
            continue
        if nav_cls and isinstance(item, nav_cls):
            continue
        items.append(item)
    if not items:  # damaged spine: fall back to every document in the file
        items = [i for i in book.get_items()
                 if i.get_type() == ITEM_DOCUMENT and not (nav_cls and isinstance(i, nav_cls))]
    text, titles = blocks_to_book([html_to_blocks(i.get_content()) for i in items])

    def first_meta(name):
        try:
            values = book.get_metadata("DC", name)
            return (values[0][0] or "").strip() if values else ""
        except Exception:
            return ""
    return text, titles, {"title": first_meta("title"), "author": first_meta("creator")}


def read_docx(path):
    from docx import Document
    paras, titles = [], []
    for p in Document(str(path)).paragraphs:
        t = re.sub(r"\s+", " ", p.text).strip()
        if not t:
            continue
        paras.append(t)
        style = (p.style.name if p.style is not None and p.style.name else "").lower()
        if style.startswith(("heading 1", "heading 2", "title")):
            titles.append(t[:120])
    return "\n\n".join(paras), titles


_HEADING_RE = re.compile(
    r"^(chapter|part|book|prologue|epilogue|preface|introduction|section|"
    r"فصل|بخش|گفتار|مقدمه|پیشگفتار|سرآغاز)\b", re.I)


def detect_text_headings(text, limit=400):
    """Chapter headings in a plain TXT file (short lines such as 'Chapter 3')."""
    titles = []
    for raw in re.split(r"\n\s*\n", text.replace("\r\n", "\n").replace("\r", "\n")):
        line = raw.strip()
        if line and "\n" not in line and len(line) <= 80 and _HEADING_RE.match(line):
            titles.append(re.sub(r"[ \t]+", " ", line))
            if len(titles) >= limit:
                break
    return titles


def map_toc_to_paragraphs(titles, paragraphs):
    """[(title, paragraph_index)] - each title is found, in order, as a paragraph."""
    result, pos = [], 0
    for title in titles:
        key = title.strip()
        for i in range(pos, len(paragraphs)):
            if paragraphs[i].strip() == key:
                result.append((title, i))
                pos = i + 1
                break
    return result


def group_text_pages(paragraphs, target_chars=2500):
    """Start paragraph index of every 'page' of a text book."""
    starts, acc = [0], 0
    for i, p in enumerate(paragraphs):
        if acc >= target_chars and i > 0:
            starts.append(i)
            acc = 0
        acc += len(p)
    return starts


# --------------------------------------------------------------------------
# PDF text cache (extracting a big PDF is slow, so do it once per file)
# --------------------------------------------------------------------------
def pdf_signature(path):
    """Return a robust, inexpensive signature for a PDF text/render cache.

    Nanosecond timestamps avoid the old whole-second collision. A small
    first/last-chunk digest also catches common same-size replacements when
    timestamps are preserved by file-copy or synchronization tools.
    """
    path = Path(path)
    st = path.stat()
    digest = hashlib.sha256()
    chunk_size = 64 * 1024
    with path.open("rb") as stream:
        first = stream.read(chunk_size)
        digest.update(first)
        if st.st_size > chunk_size:
            try:
                stream.seek(max(0, st.st_size - chunk_size))
                last = stream.read(chunk_size)
                digest.update(last)
            except OSError:
                pass
    return [int(st.st_size), int(getattr(st, "st_mtime_ns", int(st.st_mtime * 1e9))),
            int(getattr(st, "st_ctime_ns", int(st.st_ctime * 1e9))),
            int(getattr(st, "st_dev", 0)), int(getattr(st, "st_ino", 0)),
            digest.hexdigest(), EXTRACT_VERSION]


def load_pdf_cache_state(book, path=None):
    """Return (page texts, note, complete), or None for an unusable cache.

    Legacy V2.9 caches were always complete; the missing flag therefore
    defaults to True. A V2.10 cache can be deliberately partial after a user
    cancels extraction, allowing the next open to resume missing pages.

    When only EXTRACT_VERSION changes, keep pages already produced by an OCR
    engine and re-extract native-text pages. This upgrades paragraph geometry
    without discarding expensive OCR work or forcing model downloads again.
    """
    try:
        data = json.loads(pages_cache_file(book).read_text(encoding="utf-8"))
        if not isinstance(data.get("pages"), list):
            return None
        pages = [(int(n), str(t)) for n, t in data["pages"]]
        if path is not None:
            current_sig = pdf_signature(path)
            stored_sig = data.get("sig")
            if stored_sig != current_sig:
                # The first six fields identify the same PDF file. The last
                # field is the text-extractor version. For an extractor-only
                # upgrade, preserve every page with OCR provenance; native
                # pages are re-extracted using the new geometry-aware path.
                same_pdf_older_extractor = (
                    isinstance(stored_sig, list) and len(stored_sig) >= 7 and
                    isinstance(current_sig, list) and len(current_sig) >= 7 and
                    stored_sig[:6] == current_sig[:6] and
                    int(stored_sig[6]) < int(current_sig[6])
                )
                if not same_pdf_older_extractor:
                    return None
                ocr_tags = dict(book.get("ocr_pages", {}) or {})
                # A ``native-kept`` suffix means the last OCR attempt retained
                # the PDF's native text. It is not OCR output, so it must be
                # re-extracted under the new native geometry rules. Preserve
                # only text actually produced by an OCR engine.
                preserved = [(n, text) for n, text in pages
                             if (str(ocr_tags.get(str(int(n)), "")).strip() and
                                 not _tag_has_native_kept(ocr_tags.get(str(int(n)), "")) and
                                 not is_manual_native_source_tag(ocr_tags.get(str(int(n)), "")))]
                # Pages marked native-kept (including new mixed native+OCR
                # results) are re-extracted as clean Native text in this cache
                # migration. Remove their old OCR-attempt marker so the source
                # indicator cannot keep reporting OCR after the text is reset.
                refreshed_native = {str(int(n)) for n, _text in pages
                                    if (_tag_has_native_kept(ocr_tags.get(str(int(n)), "")) and
                                        not is_manual_native_source_tag(ocr_tags.get(str(int(n)), "")))}
                if refreshed_native:
                    ocr_tags = dict(ocr_tags)
                    for page_key in refreshed_native:
                        ocr_tags.pop(page_key, None)
                    book["ocr_pages"] = ocr_tags
                return (preserved,
                        "upgrading native PDF text layout; existing OCR pages preserved; native-kept pages refreshed",
                        False)
        return pages, str(data.get("note", "")), bool(data.get("complete", True))
    except Exception:
        return None


def load_pdf_cache(book, path=None):
    """Backward-compatible (page texts, note) view of the PDF cache."""
    state = load_pdf_cache_state(book, path)
    return (state[0], state[1]) if state is not None else None


def save_pdf_cache(book, path, page_texts, note="", complete=True):
    try:
        payload = {"schema": PDF_CACHE_SCHEMA_VERSION, "sig": pdf_signature(path),
                   "note": note, "complete": bool(complete),
                   "pages": [[int(n), str(t)] for n, t in page_texts]}
        atomic_write_text(pages_cache_file(book), json.dumps(payload, ensure_ascii=False))
        return True
    except Exception as exc:
        log_play(f"could not save PDF text cache: {exc}")
        return False


def pdf_page_texts_fingerprint(page_texts):
    """Stable digest for the exact per-page text used by PDF narration."""
    payload = [[int(number), str(text)] for number, text in sorted(
        (page_texts or []), key=lambda item: int(item[0]))]
    return hashlib.sha256(json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
                          .encode("utf-8")).hexdigest()


def find_cached_text_hits(page_texts, query, skip_pages=None, limit=2000):
    """Find query occurrences in native/OCR cached page text.

    Whitespace is folded so a query still matches when a PDF extractor or OCR
    engine inserted line breaks between words. Returned hit snippets carry a
    page number; scanned-page hits intentionally have no geometric rectangle
    because legacy OCR cache entries do not contain word coordinates.
    """
    wanted = " ".join(str(query or "").split()).casefold()
    if not wanted:
        return []
    skipped = {int(page) for page in (skip_pages or ())}
    hits = []
    for page_number, text in sorted((page_texts or []), key=lambda item: int(item[0])):
        page_number = int(page_number)
        if page_number in skipped:
            continue
        folded = " ".join(str(text or "").split())
        folded_lower = folded.casefold()
        start = 0
        while len(hits) < max(1, int(limit)):
            pos = folded_lower.find(wanted, start)
            if pos < 0:
                break
            left = max(0, pos - 75)
            right = min(len(folded), pos + len(wanted) + 95)
            snippet = folded[left:right]
            if left:
                snippet = "…" + snippet
            if right < len(folded):
                snippet += "…"
            hits.append({"page": page_number, "rect": None, "source": "cached text",
                         "snippet": snippet})
            start = pos + max(1, len(wanted))
        if len(hits) >= max(1, int(limit)):
            break
    return hits


def merge_pdf_search_hits(native_hits, page_texts, query, limit=2000):
    """Merge precise native hits with additional cached/OCR-only occurrences.

    Cached text also contains native text, so occurrences already represented
    by native rectangles are suppressed per page. Any extra occurrences remain
    searchable; this matters when a scan has a partial hidden text layer and
    OCR supplied more complete page text.
    """
    hits = [{"page": int(page), "rect": tuple(rect), "source": "PDF", "snippet": ""}
            for page, rect in (native_hits or [])][:max(0, int(limit))]
    native_counts = {}
    for hit in hits:
        native_counts[hit["page"]] = native_counts.get(hit["page"], 0) + 1
    cached_hits = find_cached_text_hits(page_texts, query, limit=max(1, int(limit)))
    cached_counts = {}
    for hit in cached_hits:
        page = int(hit["page"])
        count = cached_counts.get(page, 0)
        if count >= native_counts.get(page, 0) and len(hits) < max(0, int(limit)):
            hits.append(hit)
        cached_counts[page] = count + 1
        if len(hits) >= max(0, int(limit)):
            break
    hits.sort(key=lambda hit: (hit["page"], hit["rect"] is None))
    return hits


class BoundedRenderCache:
    """Small byte-bounded LRU for rendered PDF page PNGs."""
    def __init__(self, max_bytes=RENDER_CACHE_MAX_BYTES):
        self.max_bytes = max(1, int(max_bytes))
        self.items = OrderedDict()
        self.size_bytes = 0

    def get(self, key):
        value = self.items.get(key)
        if value is not None:
            self.items.move_to_end(key)
        return value

    def put(self, key, value):
        value = bytes(value)
        previous = self.items.pop(key, None)
        if previous is not None:
            self.size_bytes -= len(previous)
        if len(value) > self.max_bytes:
            return
        self.items[key] = value
        self.size_bytes += len(value)
        while self.size_bytes > self.max_bytes and self.items:
            _old_key, old_value = self.items.popitem(last=False)
            self.size_bytes -= len(old_value)

    def clear(self):
        self.items.clear()
        self.size_bytes = 0


def safe_txt_export_name(title: str) -> str:
    """Return a Windows-safe default filename stem for a text export."""
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", str(title or "Heshbil book"))
    name = name.rstrip(" .")
    return (name or "Heshbil book")[:140]


def ocr_cache_tag(engine: str, language: str) -> str:
    """Versioned provenance tag so different OCR engines never share completion state."""
    if engine not in OCR_ENGINES:
        raise ValueError(f"Unknown OCR engine: {engine}")
    if language not in OCR_LANGUAGES:
        raise ValueError(f"Unknown OCR language: {language}")
    algorithm_version = (PADDLE_OCR_ALGORITHM_VERSION if engine == "paddle"
                         else OCR_ALGORITHM_VERSION)
    return f"{engine}|{language}|ocr-v{algorithm_version}"


def _legacy_compatible_ocr_tags(expected: str) -> list[str]:
    """Return previously completed Paddle versions that remain valid in cache.

    The v15 update recognizes verified landscape spreads as two independent
    page images. It must not queue every existing book for OCR again. Existing
    v14, v13 and v12 output remains usable until a user explicitly re-runs OCR.
    """
    if not expected.startswith("paddle|"):
        return []
    if expected.endswith("|ocr-v15"):
        return [expected[:-len("ocr-v15")] + "ocr-v14",
                expected[:-len("ocr-v15")] + "ocr-v13",
                expected[:-len("ocr-v15")] + "ocr-v12"]
    if expected.endswith("|ocr-v14"):
        return [expected[:-len("ocr-v14")] + "ocr-v13",
                expected[:-len("ocr-v14")] + "ocr-v12"]
    if expected.endswith("|ocr-v13"):
        return [expected[:-len("ocr-v13")] + "ocr-v12"]
    return []


def _legacy_compatible_ocr_tag(expected: str) -> str | None:
    """Compatibility wrapper returning the nearest prior Paddle version."""
    tags = _legacy_compatible_ocr_tags(expected)
    return tags[0] if tags else None


def _tag_parts(tag: str) -> set[str]:
    """Return non-empty provenance suffix/marker parts from a page tag."""
    return {part for part in str(tag or "").strip().split("|") if part}


def _tag_has_native_kept(tag: str) -> bool:
    """Whether a page's current text retains its embedded-PDF layer."""
    return "native-kept" in _tag_parts(tag)


def _ocr_tag_matches(tag: str, expected: str) -> bool:
    """Match this engine/version while tolerating non-partial provenance markers.

    `partial` is intentionally NOT accepted: partial pages must remain eligible
    for another OCR attempt. `mixed` and `native-kept` describe provenance, not
    a different OCR model/version.
    """
    parts = [part for part in str(tag or "").strip().split("|") if part]
    allowed_suffixes = {"native-kept", "mixed"}
    candidates = [str(expected or "").split("|")]
    candidates.extend(tag.split("|") for tag in _legacy_compatible_ocr_tags(expected))
    for prefix in candidates:
        if parts[:len(prefix)] == prefix:
            suffixes = parts[len(prefix):]
            return all(part in allowed_suffixes for part in suffixes)
    return False


def is_manual_native_source_tag(tag: str) -> bool:
    """True when the user explicitly chose the PDF's embedded text for a page."""
    return str(tag or "").strip().startswith(NATIVE_MANUAL_SOURCE_TAG)


def is_edited_page_tag(tag: str) -> bool:
    """True when the user typed this page text and chose to keep it."""
    return "edited" in _tag_parts(str(tag or ""))


def pdf_page_text_source_kind(tag: str) -> str:
    """Return the source that actually contributed to the active page text.

    A page marked `mixed` contains native PDF text plus newly recognized OCR
    content, so it must not be reported as Native-only. A `native-kept` page
    without `mixed` means OCR was checked but did not contribute to the saved
    text; the embedded PDF text remains active.
    """
    value = str(tag or "").strip()
    parts = _tag_parts(value)
    if is_manual_native_source_tag(value) or "native-manual" in parts:
        return "native"
    if "mixed" in parts:
        return "ocr"
    if (not value or "native-kept" in parts or
            value.endswith(("|error", "|no-text"))):
        return "native"
    return "ocr"


def pdf_page_text_source_label(tag: str) -> str:
    """Describe which text source currently feeds narration for one PDF page."""
    value = str(tag or "").strip()
    parts = _tag_parts(value)
    if pdf_page_text_source_kind(value) == "native":
        if "edited" in parts:
            return "Text edited by you"
        if "native-kept" in parts and len(value.split("|")) >= 3:
            return "Native PDF text · OCR checked"
        return "Native PDF text"
    engine = value.split("|", 1)[0]
    return f"OCR · {OCR_ENGINES.get(engine, engine.title())}"


def build_ocr_page_source_tag(expected_tag: str, is_partial: bool = False,
                              native_kept: bool = False,
                              ocr_contributed: bool = False) -> str:
    """Build a stable page-source tag after an OCR result is merged.

    `native-kept` preserves the embedded layer for cache/selection logic.
    `mixed` separately records that OCR added content to that retained layer,
    allowing the UI to report OCR as an active contributor instead of Native-only.
    """
    tag = str(expected_tag or "")
    if is_partial:
        tag += "|partial"
    if native_kept and ocr_contributed:
        tag += "|mixed"
    if native_kept:
        tag += "|native-kept"
    return tag


def pdf_page_text_source_badge(tag: str, has_text: bool = True):
    """Return (kind, user-facing status) without guessing on empty pages."""
    if not has_text:
        return "empty", "NO TEXT YET"
    kind = pdf_page_text_source_kind(tag)
    if kind == "native":
        return "native", pdf_page_text_source_label(tag).upper()
    value = str(tag or "").strip()
    engine = value.split("|", 1)[0]
    return "ocr", f"OCR · {OCR_ENGINES.get(engine, engine.title())}"


def page_has_native_text_to_confirm(page_number: int, page_texts, ocr_page_languages) -> bool:
    """True when a page has text that has not been replaced by an OCR result."""
    has_text = any(int(number) == int(page_number) and str(text).strip()
                   for number, text in (page_texts or []))
    tag = str((ocr_page_languages or {}).get(str(int(page_number)), ""))
    return has_text and (not tag or _tag_has_native_kept(tag) or
                         is_manual_native_source_tag(tag))


def should_preserve_existing_native_text(page_number: int, old_text: str, new_ocr_text: str,
                                         previous_ocr_pages) -> bool:
    """Protect genuine native text, but let a newly selected OCR engine replace old OCR."""
    if not str(old_text or "").strip() or not str(new_ocr_text or "").strip():
        return False
    tag = str((previous_ocr_pages or {}).get(str(int(page_number)), ""))
    if tag and not _tag_has_native_kept(tag) and not is_manual_native_source_tag(tag):
        return False  # The cached text came from an earlier OCR attempt, not native extraction.
    return ocr_text_score(old_text) > ocr_text_score(new_ocr_text) * 1.08


def previous_page_text_is_ocr_only(page_number: int, previous_ocr_pages) -> bool:
    """True when cached page text came from OCR rather than the PDF text layer.

    When the OCR algorithm version changes, replace prior OCR-only output with
    the fresh recognition result. Merging old and new OCR lines can preserve
    hallucinated fragments that the improved geometry-aware deduplicator fixes.
    Native-kept pages are deliberately excluded so their genuine PDF text stays.
    """
    tag = str((previous_ocr_pages or {}).get(str(int(page_number)), ""))
    return bool(tag) and not _tag_has_native_kept(tag) and not is_manual_native_source_tag(tag)


def restore_native_one_letter_confusions(native_text: str, ocr_text: str) -> str:
    """Restore high-confidence one-letter words that OCR fused or read as digits.

    This is intentionally narrow: when two page readings otherwise have the
    same token sequence, keep native ``I`` over OCR ``1``; when OCR fuses a
    native one-letter word plus the following word into one token (for example
    ``I raced`` -> ``Traced``), restore the native boundary. All other OCR
    corrections remain untouched.
    """
    native_lines = [line.strip() for line in str(native_text or "").splitlines() if line.strip()]
    ocr_lines = str(ocr_text or "").splitlines()
    if not native_lines or not ocr_lines:
        return str(ocr_text or "")

    def tokens(line):
        return re.findall(r"[A-Za-z0-9]+", line)

    def restore_line(native_line, ocr_line):
        n_tokens = tokens(native_line)
        o_tokens = tokens(ocr_line)
        if not n_tokens or not o_tokens:
            return ocr_line

        # Correct isolated capital-I vs numeral-one confusions only when every
        # other alphanumeric token in the line matches in the same position.
        if len(n_tokens) == len(o_tokens):
            mismatches = [index for index, (left, right) in enumerate(zip(n_tokens, o_tokens))
                          if left.casefold() != right.casefold()]
            if (len(mismatches) == 1 and n_tokens[mismatches[0]] == "I"
                    and o_tokens[mismatches[0]] == "1"):
                spans = list(re.finditer(r"[A-Za-z0-9]+", ocr_line))
                token_match = spans[mismatches[0]]
                return (ocr_line[:token_match.start()] + "I" +
                        ocr_line[token_match.end():])

        # Detect one native single-letter word absorbed into the next OCR word.
        if len(n_tokens) == len(o_tokens) + 1:
            for index in range(len(n_tokens) - 1):
                single = n_tokens[index]
                following = n_tokens[index + 1]
                if single not in {"I", "A", "a"} or len(following) < 3:
                    continue
                o_index = index
                if o_index >= len(o_tokens):
                    continue
                fused = o_tokens[o_index]
                if (len(fused) != len(following) + 1 or
                        not fused.casefold().endswith(following.casefold())):
                    continue
                if ([value.casefold() for value in n_tokens[:index]] !=
                        [value.casefold() for value in o_tokens[:o_index]]):
                    continue
                if ([value.casefold() for value in n_tokens[index + 2:]] !=
                        [value.casefold() for value in o_tokens[o_index + 1:]]):
                    continue
                pattern = re.compile(r"(?<!\w)" + re.escape(fused) + r"(?!\w)", re.IGNORECASE)
                return pattern.sub(single + " " + following, ocr_line, count=1)
        return ocr_line

    # Find the closest matching native line. A short local search keeps this
    # cheap even for long books and tolerates OCR line-wrap differences.
    from difflib import SequenceMatcher
    native_compact = [re.sub(r"[^\w]", "", line, flags=re.UNICODE).casefold()
                      for line in native_lines]
    repaired = []
    last_match = 0
    for line in ocr_lines:
        value = line.strip()
        compact = re.sub(r"[^\w]", "", value, flags=re.UNICODE).casefold()
        if not compact:
            repaired.append(line)
            continue
        best_index, best_ratio = None, 0.0
        start = max(0, last_match - 2)
        end = min(len(native_lines), last_match + 4)
        for index in range(start, end):
            candidate = native_compact[index]
            if not candidate:
                continue
            ratio = SequenceMatcher(None, compact, candidate, autojunk=False).ratio()
            if ratio > best_ratio:
                best_index, best_ratio = index, ratio
        if best_index is not None and best_ratio >= 0.78:
            line = restore_line(native_lines[best_index], line)
            last_match = best_index + 1
        repaired.append(line)
    return "\n".join(repaired)


def merge_page_ocr_update(page_number: int, old_text: str, new_ocr_text: str,
                          previous_ocr_pages,
                          spread_verified: bool = False,
                          force_replace: bool = False) -> tuple[str, bool]:
    """Merge a fresh OCR result safely; return (text, native_kept).

    Native PDF text is merged with new OCR when appropriate. Prior OCR-only
    output is replaced rather than line-merged, because stale false detections
    must not survive an improved OCR pass. spread_verified marks a page the
    fresh pass recognized as two facing pages, one prediction per page.
    """
    old_value = str(old_text or "").strip()
    tag = str((previous_ocr_pages or {}).get(str(int(page_number)), ""))
    if force_replace and str(new_ocr_text or "").strip():
        # The user reset this page to OCR text, so the fresh result replaces it.
        return str(new_ocr_text).strip(), False
    if is_edited_page_tag(tag):
        # The user typed this page text and chose to keep it, so OCR must not
        # change it until the page is reset or edited again.
        return old_value, True
    if spread_verified and str(new_ocr_text or "").strip():
        # For a verified facing-page spread the fresh two-page order is
        # authoritative. Cached native text for such a page can still carry the
        # old interleaved order, and merging it back would restore the defect.
        return str(new_ocr_text).strip(), False
    known_native = bool(old_value) and (not tag or _tag_has_native_kept(tag) or
                                        is_manual_native_source_tag(tag))
    if known_native:
        quality = native_text_quality_report(old_value)
        if quality.get("damage_suspected"):
            candidate = clean_ocr_margin_artifacts(new_ocr_text)
            candidate = restore_native_one_letter_confusions(old_value, candidate)
            # For a page already classified as damaged, prefer a readable fresh
            # OCR page instead of appending it to corrupt native lines. Requiring
            # a close character/word score protects against replacing a dense
            # page with a much sparser OCR hallucination.
            if candidate and ocr_text_score(candidate) >= ocr_text_score(old_value) * 0.90:
                return candidate, False
            return old_value, True
        if should_preserve_existing_native_text(page_number, old_value, new_ocr_text,
                                                previous_ocr_pages):
            return merge_distinct_ocr_lines(old_value, new_ocr_text), True
        # The new OCR may be more complete, but the untagged/native lines are
        # still valid source text. Merge them and keep their provenance marker.
        return merge_distinct_ocr_lines(new_ocr_text, old_value), True
    if previous_page_text_is_ocr_only(page_number, previous_ocr_pages):
        return str(new_ocr_text or "").strip(), False
    return merge_distinct_ocr_lines(new_ocr_text, old_value), False


def merge_distinct_ocr_lines(primary: str, secondary: str) -> str:
    """Keep the preferred OCR/native order while adding unique lines from the other source."""
    primary_lines = [line.strip() for line in str(primary or "").splitlines() if line.strip()]
    secondary_lines = [line.strip() for line in str(secondary or "").splitlines() if line.strip()]
    kept = list(primary_lines)
    normalized = [re.sub(r"[^\w]", "", line, flags=re.UNICODE).casefold() for line in kept]
    for line in secondary_lines:
        key = re.sub(r"[^\w]", "", line, flags=re.UNICODE).casefold()
        if not key:
            continue
        duplicate = any(
            key == previous or (min(len(key), len(previous)) >= 8 and
            SequenceMatcher(None, key, previous).ratio() >= 0.90)
            for previous in normalized
        )
        if not duplicate:
            kept.append(line)
            normalized.append(key)
    return "\n".join(kept)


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


def native_text_quality_report(text: str) -> dict:
    """Return conservative, explainable quality flags for a native PDF text page.

    This does not claim to spell-check arbitrary languages. It looks for high-
    confidence signs of a damaged OCR text layer: sparse text, replacement or
    control characters, punctuation-heavy garbage lines, repeated embedded
    English function-word joins (e.g. ``sortofcrime``), and suspicious mixed
    casing (e.g. ``feU`` / ``ofKennedy``). The latter signals are combined so a
    legitimate long word or a normal CamelCase name does not trigger OCR alone.
    """
    value = str(text or "").strip()
    tokens = re.findall(r"[A-Za-z]+(?:['’][A-Za-z]+)?", value)
    joined_tokens = []
    connectors = ("of", "and", "the")
    for token in tokens:
        lower = token.casefold()
        if len(lower) < 9:
            continue
        for connector in connectors:
            start = 3
            end = len(lower) - 3
            position = lower.find(connector, start, end + 1)
            if position >= 3 and len(lower) - (position + len(connector)) >= 3:
                joined_tokens.append(token)
                break

    mixed_case_tokens = [token for token in tokens
                         if len(token) >= 3 and token[0].islower()
                         and any(char.isupper() for char in token[1:])
                         and token.casefold() not in {
                             "iphone", "ipad", "ipod", "ios", "imac", "icloud",
                             "ebook", "epub", "ebay", "youtube",
                         }]
    short_mixed_case = [token for token in mixed_case_tokens if len(token) <= 4]
    garbled_lines = [line for line in value.splitlines() if _line_looks_garbled(line)]
    unusual_chars = sum(
        1 for char in value
        if char == "\ufffd" or (unicodedata.category(char).startswith("C") and not char.isspace())
    )
    word_count = len(re.findall(r"\w+", value, flags=re.UNICODE))
    readable_count = sum(1 for char in value if char.isalnum())
    sparse = bool(value) and (readable_count < 110 or word_count < 14)
    damaged_join_pattern = bool(joined_tokens) and bool(mixed_case_tokens)
    suspicious_short_token = bool(short_mixed_case) and readable_count >= 350 and word_count >= 30
    damage_suspected = bool(unusual_chars or garbled_lines or damaged_join_pattern
                             or suspicious_short_token)
    needs_ocr = bool(sparse or damage_suspected)
    reasons = []
    if sparse:
        reasons.append("sparse text")
    if unusual_chars:
        reasons.append("unusual control/replacement characters")
    if garbled_lines:
        reasons.append("garbled line")
    if damaged_join_pattern:
        reasons.append("joined-word / mixed-case pattern")
    if suspicious_short_token:
        reasons.append("suspicious mixed-case token")
    return {
        "needs_ocr": needs_ocr,
        "damage_suspected": damage_suspected,
        "reasons": reasons,
        "word_count": word_count,
        "readable_characters": readable_count,
        "joined_word_candidates": joined_tokens,
        "mixed_case_candidates": mixed_case_tokens,
        "suspicious_short_tokens": short_mixed_case,
        "garbled_lines": garbled_lines,
    }


def clean_ocr_margin_artifacts(text: str) -> str:
    """Remove obvious OCR noise around a damaged page's top margin.

    Body text is otherwise preserved. This runs only when a native page has
    already been classified as damaged and a fresh OCR candidate is considered.
    """
    lines = str(text or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    probe_indices = [index for index, line in enumerate(lines[:12]) if line.strip()]
    garbled_indices = [index for index in probe_indices if _line_looks_garbled(lines[index])]
    if not garbled_indices:
        return str(text or "").strip()

    first_garble = min(garbled_indices)
    # Identify the first substantial, ordinary prose line after the corrupted
    # header. Short symbols and isolated one-character detections before it are
    # discarded; a normal URL or running title before the garble is retained.
    body_start = None
    for index in range(first_garble + 1, min(len(lines), 16)):
        value = lines[index].strip()
        alpha_count = sum(char.isalpha() for char in value)
        if len(value) >= 18 and alpha_count >= 8 and not _line_looks_garbled(value):
            body_start = index
            break

    cleaned = []
    for index, line in enumerate(lines):
        value = line.strip()
        if index in garbled_indices:
            continue
        if body_start is not None and index < body_start:
            near_garble = index >= max(0, first_garble - 2)
            if near_garble and (not value or re.fullmatch(
                    r"[\W_]{1,4}|[A-Za-z0-9]", value, flags=re.UNICODE)):
                continue
        cleaned.append(line.rstrip())
    return "\n".join(cleaned).strip()


def page_text_looks_incomplete(text: str) -> bool:
    """Flag sparse *or demonstrably damaged* native text layers for OCR.

    A long text layer is not automatically a good one. Strong corruption signs
    also qualify, while ordinary long words and single CamelCase names do not.
    """
    return bool(native_text_quality_report(text).get("needs_ocr"))


def should_start_background_ocr(buffer_seconds: float, waiting_for_page: bool = False,
                                paused: bool = False) -> bool:
    """Start background OCR only with audio headroom, unless a missing page blocks playback."""
    if paused:
        return False
    return (float(buffer_seconds) >= AUTO_OCR_START_BUFFER_SECONDS) or bool(waiting_for_page)


def advance_background_ocr_target(current_target: int | None, completed_page: int,
                                  appended_segments: int) -> int | None:
    """Skip a completed page with no speakable segments instead of waiting on it forever."""
    page = int(completed_page)
    if current_target is not None and int(current_target) == page and int(appended_segments) <= 0:
        return page + 1
    return current_target


def auto_ocr_page_needs_processing(text: str, tag: str, attempted: bool,
                                   engine: str, language: str) -> bool:
    """Decide whether playback should OCR its single next page.

    Native text that is suspiciously sparse gets one OCR attempt. A complete
    result from the selected OCR engine is trusted; partial results get one
    retry per reading session, and prior same-engine no-text/error attempts do
    not create an endless loop.
    """
    expected = ocr_cache_tag(engine, language)
    tag = str(tag or "")
    value = str(text or "").strip()
    if is_manual_native_source_tag(tag):
        return False  # Respect the user's explicit Native choice; do not auto-run OCR again.
    if attempted:
        return False
    if "|partial" in tag:
        return True
    if tag:
        # Keep immediately previous Paddle layout results readable so this
        # patch does not silently queue the whole library for re-OCR. A page
        # gets the new layout when the user explicitly re-runs OCR; other engine
        # or language versions remain stale as before.
        return not (tag.startswith(expected) or _ocr_tag_matches(tag, expected))
    if not value:
        return True
    return page_text_looks_incomplete(value)


def select_pdf_ocr_pages(page_count: int, page_texts, previous_ocr_pages,
                         language: str, include_existing: bool = False,
                         engine: str = DEFAULT_OCR_ENGINE) -> list[int]:
    """Select missing, suspiciously partial, engine/language-stale, or all pages."""
    existing = {int(page): str(text or "") for page, text in (page_texts or [])}
    previous = dict(previous_ocr_pages or {})
    expected_tag = ocr_cache_tag(engine, language)
    selected = []
    for page_number in range(max(0, int(page_count))):
        text = existing.get(page_number, "").strip()
        page_tag = str(previous.get(str(page_number), ""))
        already_done_same_engine = _ocr_tag_matches(page_tag, expected_tag)
        manually_native = is_manual_native_source_tag(page_tag)
        never_or_sparse = ((not text) or page_text_looks_incomplete(text)) and not already_done_same_engine
        stale_engine_or_language = (str(page_number) in previous and
                                    not already_done_same_engine and not manually_native)
        if include_existing or (not manually_native and (never_or_sparse or stale_engine_or_language)):
            selected.append(page_number)
    return selected


def format_pdf_text_export(title: str, page_count: int, page_texts) -> str:
    """Build a UTF-8-friendly, page-labelled export from native and OCR text.

    Empty pages are omitted from the body but counted in the header, so a user
    can see whether OCR still needs to be run on part of the PDF.
    """
    pages = {}
    for page_number, text in page_texts or []:
        text = str(text or "").strip()
        if text:
            pages[int(page_number)] = text
    page_count = max(int(page_count or 0), max(pages, default=-1) + 1)
    lines = [
        str(title or "Untitled book").strip(),
        "Heshbil Reader — extracted PDF text",
        f"Pages with text: {len(pages)} of {page_count}",
    ]
    if page_count > len(pages):
        lines.append(f"Pages without extracted text: {page_count - len(pages)} (run OCR on these pages if they contain text)")
    for page_number in sorted(pages):
        lines.extend(["", f"========== PDF Page {page_number + 1} ==========", "", pages[page_number]])
    return "\n".join(lines).rstrip() + "\n"


# --------------------------------------------------------------------------
# Speech synthesis with a size-limited cache
# --------------------------------------------------------------------------
class SpeechSkip(Exception):
    """This text has nothing the voice can say (e.g. '* * *'); skip it."""


def has_speakable(text):
    return bool(re.search(r"[^\W_]", text or ""))


class KokoroUnavailable(RuntimeError):
    """The free offline voices are not installed (package or model files)."""


def voices_dir():
    return DATA / "voices"


def character_by_key(key):
    return next((c for c in CHARACTERS if c["key"] == key), CHARACTERS[0])


def character_by_label(label):
    return next((c for c in CHARACTERS if c["label"] == label), None)


def set_kokoro_quality(quality):
    global KOKORO_QUALITY
    KOKORO_QUALITY = quality if quality in KOKORO_MODELS else "standard"


def kokoro_required_files(quality=None):
    name, minimum, _size = KOKORO_MODELS[quality or KOKORO_QUALITY]
    return {name: minimum, KOKORO_VOICES_FILE[0]: KOKORO_VOICES_FILE[1]}


def kokoro_model_path():
    return voices_dir() / KOKORO_MODELS[KOKORO_QUALITY][0]


def kokoro_installed(quality=None):
    d = voices_dir()
    try:
        return all((d / name).is_file() and (d / name).stat().st_size >= minimum
                   for name, minimum in kokoro_required_files(quality).items())
    except OSError:
        return False


def kokoro_deps_ok():
    import importlib.util, sys

    def have(name):
        if name in sys.modules:
            return sys.modules[name] is not None
        try:
            return importlib.util.find_spec(name) is not None
        except (ImportError, ValueError):
            return False
    return all(have(m) for m in ("kokoro_onnx", "soundfile", "numpy"))


WORKER_SCRIPT = Path(__file__).resolve().with_name("kokoro_worker.py")
GPU_RUNTIME_DIR = Path(__file__).resolve().with_name("gpu_runtime")
WORKER_LOG = lambda: DATA / "kokoro_worker.log"


def kokoro_gpu_runtime_installed():
    """The optional DirectML runtime is isolated from the working CPU runtime."""
    return ((GPU_RUNTIME_DIR / "onnxruntime").is_dir()
            or (GPU_RUNTIME_DIR / "onnxruntime.py").is_file())


class KokoroProcess:
    """The free voice engine, running in its own process (see kokoro_worker.py).
    A crash there cannot close the reader; it is reported as an ordinary error and
    the process is restarted on the next request. If the engine will not start,
    other start-up modes are tried automatically and the one that works is remembered."""

    MODES = ("tuned", "light", "default")

    def __init__(self):
        self.proc = None
        self.lines = None
        self.mode = None
        self.threads = None          # None = automatic; set from the "engine power" menu
        self.eco = False             # Windows power-saving mode for the engine (Silent level)
        self.provider = "cpu"       # "cpu" or "dml" (optional DirectML GPU runtime)
        self.active_setting = None  # requested device used by the running worker
        self.active_provider = None # provider actually created by ONNX Runtime
        self.lock = threading.RLock()
        self.next_id = 1

    def alive(self):
        return self.proc is not None and self.proc.poll() is None

    def _mode_file(self):
        return DATA / ("kokoro_mode_gpu.txt" if self.provider == "dml" else "kokoro_mode.txt")

    def _mode_order(self):
        # GPU mode uses a custom session only. The library's default loader
        # would silently construct a CPU-only session, so never try it here.
        if self.provider == "dml":
            return ("tuned",)
        try:
            first = self._mode_file().read_text(encoding="utf-8").strip()
        except OSError:
            first = ""
        order = [first] if first in self.MODES else []
        return order + [m for m in self.MODES if m not in order]

    def _remember_mode(self, mode):
        try:
            self._mode_file().write_text(mode, encoding="utf-8")
        except OSError:
            pass

    def _log_size(self):
        try:
            return WORKER_LOG().stat().st_size
        except OSError:
            return 0

    def _log_since(self, offset, n=30):
        try:
            data = WORKER_LOG().read_bytes()[offset:].decode("utf-8", errors="replace")
        except OSError:
            return ""
        return "\n".join([l for l in data.splitlines() if l.strip()][-n:])

    def _reader(self, proc, lines):
        try:
            for raw in proc.stdout:
                raw = raw.strip()
                if raw.startswith("{"):
                    try:
                        lines.put(json.loads(raw))
                    except ValueError:
                        pass  # noise from a native library
        finally:
            lines.put(None)  # the process ended

    def _died(self, what, offset=0):
        try:
            code = self.proc.wait(timeout=5)
        except Exception:
            code = "?"
        self.kill()
        hint = " (Windows: stack overflow)" if code in (3221225725, -1073741571) else ""
        tail = self._log_since(offset)
        raise RuntimeError(f"{what} (exit code {code}{hint}).\n\n" + (tail + "\n\n" if tail else "")
                           + f"Full log: {WORKER_LOG()}")

    def _start(self, mode, timeout):
        d = voices_dir()
        offset = self._log_size()
        log = open(WORKER_LOG(), "a", encoding="utf-8")
        log.write(time.strftime(f"\n==== %Y-%m-%d %H:%M:%S starting voice engine, mode {mode}\n"))
        log.flush()
        # low priority (idle priority in power-saving mode) and no console window
        flags = ((0x00000040 if self.eco else 0x00004000) | 0x08000000) if os.name == "nt" else 0
        threads = (self.threads or (os.cpu_count() or 4)) if self.threads is not None else 4
        provider = self.provider if self.provider in ("cpu", "dml") else "cpu"
        self.proc = subprocess.Popen(
            [sys.executable, str(WORKER_SCRIPT), str(kokoro_model_path()),
             str(d / KOKORO_VOICES_FILE[0]), str(threads), mode, provider]
            + (["eco"] if self.eco else []),
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=log,
            text=True, encoding="utf-8", bufsize=1, creationflags=flags)
        log.close()
        self.lines = queue.Queue()
        threading.Thread(target=self._reader, args=(self.proc, self.lines), daemon=True).start()
        try:
            msg = self.lines.get(timeout=timeout)
        except queue.Empty:
            self.kill()
            raise RuntimeError(f"The voice engine did not start within {timeout} seconds "
                               f"(mode {mode}).\n\n{self._log_since(offset)}")
        if msg is None:
            self._died(f"The voice engine stopped while starting (mode {mode})", offset)
        if "fatal" in msg:
            self.kill()
            raise RuntimeError(f"The voice engine could not start (mode {mode}):\n\n"
                               + str(msg["fatal"])[-500:])
        self.mode = mode
        self.active_setting = provider
        self.active_provider = str(msg.get("provider", "CPUExecutionProvider"))
        log_play(f"Kokoro worker ready: requested={provider}; active={self.active_provider}; mode={mode}")

    def ensure_started(self, timeout=240):
        with self.lock:
            if self.alive() and self.active_setting == self.provider:
                return
            if self.alive():
                # A device selection changed since the current worker started.
                self.shutdown()
            if not kokoro_installed():
                raise KokoroUnavailable("The Kokoro voice files are not downloaded yet.")
            DATA.mkdir(parents=True, exist_ok=True)
            offset = self._log_size()
            failures = []
            for mode in self._mode_order():
                try:
                    self._start(mode, timeout)
                    self._remember_mode(mode)
                    return
                except RuntimeError as exc:
                    self.kill()
                    failures.append(str(exc).splitlines()[0])
            raise RuntimeError("The voice engine could not start in any mode.\n\n"
                               + "\n".join(failures) + "\n\n" + self._log_since(offset)
                               + f"\n\nFull log: {WORKER_LOG()}")

    def kill(self):
        proc, self.proc = self.proc, None
        self.active_setting = None
        self.active_provider = None
        if proc is None:
            return
        for action in (proc.kill, lambda: proc.wait(timeout=3)):
            try:
                action()
            except Exception:
                pass
        for pipe in (proc.stdin, proc.stdout):
            try:
                pipe.close()
            except Exception:
                pass

    def shutdown(self):
        with self.lock:
            try:
                if self.alive():
                    self.proc.stdin.write(json.dumps({"op": "quit"}) + "\n")
                    self.proc.stdin.flush()
                    self.proc.wait(timeout=3)
            except Exception:
                pass
            self.kill()

    def request(self, parts, voice, speed, lang, timeout=300):
        """Synthesize `parts` (short texts). Returns (float32 samples, sample_rate).
        The audio comes back through memory; no file is written. One request at a time."""
        with self.lock:
            self.ensure_started()
            offset = self._log_size()
            rid = self.next_id
            self.next_id += 1
            try:
                self.proc.stdin.write(json.dumps({"id": rid, "parts": parts, "voice": voice,
                                                  "speed": float(speed), "lang": lang}) + "\n")
                self.proc.stdin.flush()
            except (OSError, ValueError):
                self._died("The voice engine stopped unexpectedly", max(0, offset - 4000))
            deadline = time.monotonic() + timeout
            while True:
                try:
                    msg = self.lines.get(timeout=max(0.1, deadline - time.monotonic()))
                except queue.Empty:
                    self.kill()
                    raise RuntimeError(f"The voice engine took longer than {timeout} seconds for one "
                                       f"piece of text and was stopped.\n\nDetails: {WORKER_LOG()}")
                if msg is None:
                    self._died("The voice engine stopped unexpectedly", max(0, offset - 4000))
                if msg.get("id") != rid:
                    continue
                if msg.get("skip"):
                    raise SpeechSkip("no audio")
                if "error" in msg:
                    raise RuntimeError("The free voice could not read this text:\n" + str(msg["error"])[-400:])
                pcm = np.frombuffer(base64.b64decode(msg["pcm"]), dtype="<i2").astype(np.float32) / 32768.0
                return pcm, int(msg.get("rate", SAMPLE_RATE))

    def request_stream(self, parts, voice, speed, lang, timeout=300):
        """Yield Kokoro PCM batches as they are generated; no audio file is written."""
        with self.lock:
            self.ensure_started()
            offset = self._log_size()
            rid = self.next_id
            self.next_id += 1
            completed = False
            try:
                self.proc.stdin.write(json.dumps({"id": rid, "parts": parts, "voice": voice,
                                                  "speed": float(speed), "lang": lang,
                                                  "stream": True}) + "\n")
                self.proc.stdin.flush()
                deadline = time.monotonic() + timeout
                while True:
                    try:
                        msg = self.lines.get(timeout=max(0.1, deadline - time.monotonic()))
                    except queue.Empty:
                        self.kill()
                        raise RuntimeError(f"The Kokoro stream took longer than {timeout} seconds and was stopped. "
                                           f"\n\nDetails: {WORKER_LOG()}")
                    if msg is None:
                        self._died("The voice engine stopped unexpectedly during streaming",
                                   max(0, offset - 4000))
                    if msg.get("id") != rid:
                        continue
                    if msg.get("chunk"):
                        pcm = np.frombuffer(base64.b64decode(msg["pcm"]), dtype="<i2").astype(np.float32) / 32768.0
                        yield pcm, int(msg.get("rate", SAMPLE_RATE))
                        continue
                    if msg.get("done") or msg.get("cancelled"):
                        completed = True
                        break
                    if msg.get("skip"):
                        completed = True
                        raise SpeechSkip("no audio")
                    if "error" in msg:
                        completed = True
                        raise RuntimeError("The free voice could not stream this text:\n" + str(msg["error"])[-400:])
            except (OSError, ValueError):
                self._died("The voice engine stopped unexpectedly during streaming", max(0, offset - 4000))
            finally:
                # Closing the Python generator (e.g. when Stop is pressed) asks
                # the helper to abandon the stream after its current native batch.
                if not completed and self.alive():
                    try:
                        self.proc.stdin.write(json.dumps({"op": "cancel", "id": rid}) + "\n")
                        self.proc.stdin.flush()
                    except (OSError, ValueError, AttributeError):
                        pass


_KPROC = KokoroProcess()


def shutdown_kokoro():
    _KPROC.shutdown()


def _kokoro_request_parts(text):
    """Pass one complete narration segment to Kokoro.

    kokoro-onnx 0.6.1 already phonemizes and safely batches input at its model
    limit, preferring punctuation and then word boundaries. Pre-splitting here
    by a fixed character count was cutting normal sentences before the library
    could apply its more accurate phoneme-aware chunker.
    """
    text = re.sub(r"\s+", " ", str(text or "")).strip()
    if not has_speakable(text):
        return []
    return [text]


def kokoro_synthesize(text, voice_id, speed):
    """Speak one complete grouped segment with a free Kokoro voice.
    The engine handles its own phoneme-limit batching. Audio stays in memory."""
    _tag, voice, lang = voice_id.split(":")
    parts = _kokoro_request_parts(text)
    if not parts:
        raise SpeechSkip("nothing speakable")
    samples, rate = _KPROC.request(parts, voice, clamp_speed(speed), lang)
    if len(samples) == 0:
        raise SpeechSkip("no audio")
    return samples, rate


def kokoro_synthesize_stream(text, voice_id, speed):
    """Yield Kokoro create_stream batches for one complete grouped segment."""
    _tag, voice, lang = voice_id.split(":")
    parts = _kokoro_request_parts(text)
    if not parts:
        raise SpeechSkip("nothing speakable")
    yield from _KPROC.request_stream(parts, voice, clamp_speed(speed), lang)


def download_file(url, dest, progress=None, min_size=0):
    """Download `url` to `dest` (via a .part file, so a broken download never
    looks like a finished one). progress(done_bytes, total_bytes)."""
    import urllib.request
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "HeshbilReader"})
        with urllib.request.urlopen(req, timeout=30) as resp, open(part, "wb") as fh:
            total = int(resp.headers.get("Content-Length") or 0)
            done = 0
            while True:
                block = resp.read(1 << 20)
                if not block:
                    break
                fh.write(block)
                done += len(block)
                if progress:
                    progress(done, total)
        if (total and done != total) or done < min_size:
            raise RuntimeError(f"The download of {dest.name} was incomplete ({done:,} bytes).")
        os.replace(part, dest)
    finally:
        try:
            if part.exists():
                part.unlink()
        except OSError:
            pass


def decode_mp3(data):
    """MP3 bytes -> (float32 mono samples, sample_rate), without touching the disk."""
    first_error = None
    try:
        import soundfile as sf
        audio, rate = sf.read(io.BytesIO(data), dtype="float32", always_2d=False, format="MP3")
    except Exception as exc:
        first_error = exc
        try:  # second way: pygame's decoder
            import pygame, pygame.sndarray
            if not pygame.mixer.get_init():
                pygame.mixer.init(frequency=SAMPLE_RATE, size=-16, channels=1)
            sound = pygame.mixer.Sound(file=io.BytesIO(data))
            audio = pygame.sndarray.array(sound).astype(np.float32) / 32768.0
            rate = pygame.mixer.get_init()[0]
        except Exception as exc2:
            raise RuntimeError(f"The online voice's audio could not be decoded ({first_error}; {exc2}).")
    if audio.ndim > 1:
        audio = audio.mean(axis=1)
    return audio.astype(np.float32), int(rate)


async def _edge_bytes(text, voice_id, rate):
    import edge_tts
    data = bytearray()
    async for message in edge_tts.Communicate(text, voice_id, rate=rate).stream():
        if message.get("type") == "audio":
            data += message["data"]
    return bytes(data)


def _classic_guy_cache_path(text, voice_id, rate):
    """Stable cache key for one complete Classic Guy speech segment."""
    payload = "\n".join(("heshbil-edge-cache-v1", voice_id, rate, text))
    digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()
    return CACHE / f"{EDGE_GUY_CACHE_PREFIX}{digest}.mp3"


def _trim_classic_guy_cache(keep=None):
    """Keep this optional cache bounded; least-recently-used files go first."""
    files = []
    total = 0
    for path in CACHE.glob(f"{EDGE_GUY_CACHE_PREFIX}*.mp3"):
        try:
            stat = path.stat()
            total += stat.st_size
            files.append((stat.st_mtime, path, stat.st_size))
        except OSError:
            pass
    if total <= EDGE_GUY_CACHE_LIMIT:
        return
    for _mtime, path, size in sorted(files):
        if total <= EDGE_GUY_CACHE_LIMIT:
            break
        if keep is not None and path == keep:
            continue
        try:
            path.unlink()
            total -= size
        except OSError:
            pass


def _store_classic_guy_audio(path, data):
    """Atomically store a complete MP3 so a crash cannot leave a valid-looking cache entry."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f".tmp.{os.getpid()}.{threading.get_ident()}")
    try:
        tmp.write_bytes(data)
        os.replace(tmp, path)
    finally:
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass
    _trim_classic_guy_cache(keep=path)


def edge_synthesize(text, voice_id, speed, use_cache=False):
    """Speak with Microsoft Edge TTS.

    By default, audio is streamed from Edge into memory and is not saved. The
    optional disk cache is deliberately restricted to the explicitly selected
    English Classic Guy voice; other Edge voices (including Persian) never use it.
    """
    rate = f"{round((clamp_speed(speed) - 1) * 100):+d}%"
    cache_path = (_classic_guy_cache_path(text, voice_id, rate)
                  if use_cache and voice_id == EDGE_GUY_VOICE_ID else None)

    if cache_path is not None and cache_path.is_file():
        try:
            data = cache_path.read_bytes()
            if data:
                audio = decode_mp3(data)
                try:
                    os.utime(cache_path, None)  # refresh LRU timestamp
                except OSError:
                    pass
                return audio
        except Exception as exc:
            log_play(f"discarding unreadable Classic Guy cache entry {cache_path.name}: {exc}")
            try:
                cache_path.unlink()
            except OSError:
                pass

    last_error = None
    for attempt in range(2):
        try:
            data = asyncio.run(_edge_bytes(text, voice_id, rate))
            if not data:
                raise SpeechSkip("no audio")
            audio = decode_mp3(data)
            if cache_path is not None:
                try:
                    _store_classic_guy_audio(cache_path, data)
                except OSError as exc:
                    log_play(f"could not save optional Classic Guy audio cache: {exc}")
            return audio
        except SpeechSkip:
            raise
        except Exception as exc:
            if exc.__class__.__name__ == "NoAudioReceived":
                raise SpeechSkip(str(exc))
            last_error = exc
            if attempt == 0:
                time.sleep(1.0)
    raise RuntimeError("Text-to-speech failed. Please check your internet connection "
                       f"and try again. ({last_error})")


def synthesize_chunk(text, voice_id, speed):
    """One piece of text -> (samples, sample_rate). The engine follows from the voice id."""
    if str(voice_id).startswith("kokoro:"):
        return kokoro_synthesize(text, voice_id, speed)
    return edge_synthesize(text, voice_id, speed)


def synthesize_stream_chunk(text, voice_id, speed):
    """Yield speech batches for the optional Kokoro streaming method."""
    if not str(voice_id).startswith("kokoro:"):
        raise RuntimeError("Streaming synthesis is available only for Kokoro voices.")
    yield from kokoro_synthesize_stream(text, voice_id, speed)


def _cache_files(cache_dir):
    for pattern in ("*.mp3", "*.ogg"):
        yield from Path(cache_dir).glob(pattern)


def cache_size_bytes(cache_dir=None):
    total = 0
    for f in _cache_files(cache_dir or CACHE):
        try:
            total += f.stat().st_size
        except OSError:
            pass
    return total


def clear_cache(cache_dir=None):
    """Delete every saved narration MP3. Returns (files_removed, bytes_freed)."""
    removed = freed = 0
    now = time.time()
    for f in _cache_files(cache_dir or CACHE):
        try:
            st = f.stat()
            if ".tmp." in f.name and now - st.st_mtime < 60:
                continue  # being written right now
            f.unlink()
            removed += 1
            freed += st.st_size
        except OSError:
            pass
    return removed, freed


def visible_rect(rect, rot, vis_w, vis_h):
    """A search hit (x0,y0,x1,y1) -> position on the page as displayed.
    PyMuPDF reports hits on the unrotated page; if the hit already lies inside
    the displayed page it is used as is."""
    x0, y0, x1, y1 = (float(v) for v in rect[:4])
    if rot in (90, 270):
        conv = _unrotate_box((x0, y0, x1, y1), rot, vis_w, vis_h)
        fits = lambda r: (-2 <= r[0] and -2 <= r[1] and r[2] <= vis_w + 2 and r[3] <= vis_h + 2)
        if fits(conv) or not fits((x0, y0, x1, y1)):
            return conv
    return (x0, y0, x1, y1)


# --------------------------------------------------------------------------
# Reading highlight: find the sentence being spoken on the original PDF page.
# Pure helpers (no Tk, no PDF object) so they can be tested on their own.
# --------------------------------------------------------------------------
def reading_tokens(text):
    """Comparable word tokens: case/punctuation/diacritics/zero-width insensitive."""
    out = []
    for raw in str(text or "").split():
        word = unicodedata.normalize("NFKC", raw).casefold()
        word = word.replace("\u064a", "\u06cc").replace("\u0643", "\u06a9")  # Arabic yeh/kaf -> Persian
        word = "".join(ch for ch in word if unicodedata.category(ch)[0] in "LN")
        if word:
            out.append(word)
    return out


def build_page_token_entries(words):
    """words: PyMuPDF (x0,y0,x1,y1,text,block,line,wordno) tuples.
    Returns [(token, [word indexes])]; a word ending in a hyphen is joined with
    the next word (line-break hyphenation: 'exam-' + 'ple' -> 'example')."""
    entries, i, n = [], 0, len(words)
    while i < n:
        text = str(words[i][4])
        if text.endswith(("-", "\u00ad", "\u2010")) and i + 1 < n:
            joined = reading_tokens(text.rstrip("-\u00ad\u2010") + str(words[i + 1][4]))
            if len(joined) == 1:
                entries.append((joined[0], [i, i + 1]))
                i += 2
                continue
        for tok in reading_tokens(text):
            entries.append((tok, [i]))
        i += 1
    return entries


def find_token_run(page_tokens, sentence_tokens, hint=0):
    """Locate the spoken sentence inside the page's tokens -> (start, end) or None.
    Prefers the first match at/after `hint` (sentences are read in order, so a
    repeated sentence resolves to the right occurrence), then wraps around.
    Falls back to matching the first and last words when the cleaned speech text
    differs a little from the page (page numbers, odd spacing, ...)."""
    n, m = len(sentence_tokens), len(page_tokens)
    if not n or not m or n > m * 2 + 8:
        return None
    hint = max(0, min(int(hint or 0), m))
    order = list(range(hint, m)) + list(range(0, hint))
    for i in order:
        if i + n <= m and page_tokens[i] == sentence_tokens[0] and page_tokens[i:i + n] == sentence_tokens:
            return i, i + n
    if n < 4:
        return None
    k = 3
    head = sentence_tokens[:k]
    for i in order:
        if page_tokens[i:i + k] != head:
            continue
        lo, hi = i + max(k, int(n * 0.6)), min(m, i + int(n * 1.3) + 3)
        # end of the sentence: last 3 words, else last 2, else (long sentences only)
        # the last word closest to where the sentence should end
        for tail_len in (3, 2, 1):
            if tail_len == 1 and n < 6:
                break
            tail = sentence_tokens[-tail_len:]
            hits = [j for j in range(lo, hi) if page_tokens[j - tail_len + 1:j + 1] == tail]
            if hits:
                j = hits[0] if tail_len > 1 else min(hits, key=lambda x: abs((x + 1 - i) - n))
                return i, j + 1
    return None


def fuzzy_token_run(page_tokens, sentence_tokens, hint=0, min_ratio=0.6):
    """Last resort: align the sentence with the page even when several words differ
    (spelled-out numbers, removed footnote marks...). Needs at least 60% of the
    words to line up around one solid anchor, otherwise nothing is highlighted."""
    import difflib
    n, m = len(sentence_tokens), len(page_tokens)
    if n < 3 or not m:
        return None
    sm = difflib.SequenceMatcher(None, page_tokens, sentence_tokens, autojunk=False)
    blocks = [b for b in sm.get_matching_blocks() if b.size > 0]
    if not blocks:
        return None
    anchor = max(blocks, key=lambda b: (b.size, -abs(b.a - int(hint or 0))))
    if anchor.size < 2:
        return None
    expected = anchor.a - anchor.b
    lo, hi = expected - int(n * 0.3) - 2, expected + int(n * 1.3) + 3
    cluster = [b for b in blocks if lo <= b.a < hi]
    if sum(b.size for b in cluster) < n * min_ratio:
        return None
    first = min(cluster, key=lambda b: b.a)
    last = max(cluster, key=lambda b: b.a + b.size)
    start, end = first.a, last.a + last.size
    # A spoken edge word with no match on the page (spelled-out number, footnote
    # mark) usually sits right next to the matched run: cover one word each side.
    if first.b > 0 and start > 0:
        start -= 1
    if last.b + last.size < n and end < m:
        end += 1
    return start, end


def spread_word_order(words, page_w, page_h):
    """Word indexes in the order the app reads a two-book-pages-per-sheet scan:
    the whole LEFT page (line by line), then the whole RIGHT page. Mirrors
    spread_page_text(). Returns None when the sheet is not a spread."""
    items = [(i, float(w[0]), float(w[1]), float(w[2]), float(w[3]), str(w[4]))
             for i, w in enumerate(words) if str(w[4]).strip()]
    if not items:
        return []
    mid = page_w / 2.0
    crossing = sum(1 for it in items if it[1] < mid - 3 and it[3] > mid + 3)
    if crossing > 0.08 * len(items):
        return None
    order = []
    for half in ([it for it in items if (it[1] + it[3]) / 2 < mid],
                 [it for it in items if (it[1] + it[3]) / 2 >= mid]):
        if not half:
            continue
        heights = sorted(it[4] - it[2] for it in half)
        tolerance = 0.55 * (heights[len(heights) // 2] or 8.0)
        lines, current, mean = [], [], 0.0
        for it in sorted(half, key=lambda it: (it[2] + it[4]) / 2):
            yc = (it[2] + it[4]) / 2
            if current and abs(yc - mean) <= tolerance:
                current.append(it)
                mean = sum((x[2] + x[4]) / 2 for x in current) / len(current)
            else:
                if current:
                    lines.append((mean, current))
                current, mean = [it], yc
        if current:
            lines.append((mean, current))
        for yc, line in lines:
            line.sort(key=lambda it: it[1])
            text = " ".join(it[5] for it in line).strip()
            if re.fullmatch(r"[0-9ivxlcdmIVXLCDM]{1,4}", text) and (yc < page_h * 0.08 or yc > page_h * 0.85):
                continue  # lone page number in the margin: the app does not read it either
            order.extend(it[0] for it in line)
    return order


def highlight_rects_for_words(words, indexes, pad=1.0):
    """Boxes for the given word indexes: consecutive words on the same visual line
    share one box; a new line, or a big horizontal gap (page gutter), starts a new one."""
    runs = []
    for idx in indexes:
        w = words[idx]
        box = [float(w[0]), float(w[1]), float(w[2]), float(w[3])]
        if runs:
            r = runs[-1]
            h = max(box[3] - box[1], r[3] - r[1], 1.0)
            same_line = abs((box[1] + box[3]) / 2 - (r[1] + r[3]) / 2) <= 0.6 * h
            gap = max(0.0, max(box[0], r[0]) - min(box[2], r[2]))
            if same_line and gap <= 5 * h:
                r[0], r[1] = min(r[0], box[0]), min(r[1], box[1])
                r[2], r[3] = max(r[2], box[2]), max(r[3], box[3])
                continue
        runs.append(box)
    return [(r[0] - pad, r[1] - pad, r[2] + pad, r[3] + pad) for r in runs]


def log_play(message):
    """Append one line to playback_log.txt (so problems can be diagnosed)."""
    try:
        with open(PLAYLOG, "a", encoding="utf-8") as fh:
            fh.write(time.strftime("%Y-%m-%d %H:%M:%S ") + message + "\n")
    except Exception:
        pass


def parse_page_number(raw, total):
    """Return a 1-based page number from the page box, or None if invalid."""
    try:
        n = int(str(raw).strip().translate(DIGIT_MAP))
    except (ValueError, TypeError):
        return None
    return n if 1 <= n <= total else None


def dark_pdf_image(img):
    """Night version of a rendered PDF page.
    Brightness is inverted (white paper -> charcoal, black text -> light grey)
    and hue is rotated back so pictures keep roughly their real colours."""
    inv = ImageOps.invert(img.convert("RGB"))
    h, sat, val = inv.convert("HSV").split()
    h = h.point(lambda x: (x + 128) % 256)
    out = Image.merge("HSV", (h, sat, val)).convert("RGB")
    lo, hi = (24, 29, 36), (216, 221, 228)
    table = []
    for c in range(3):
        table += [round(lo[c] + (hi[c] - lo[c]) * i / 255) for i in range(256)]
    return out.point(table)


def sepia_pdf_image(img):
    """Return a sepia-tinted display copy; the original rendered page is untouched."""
    gray = img.convert("RGB").convert("L")
    return ImageOps.colorize(gray, black="#3b2b1b", white="#f4e6c8").convert("RGB")


def themed_pdf_image(img, theme):
    """Apply a display-only PDF theme to a rendered page image."""
    if theme == "dark":
        return dark_pdf_image(img)
    if theme == "sepia":
        return sepia_pdf_image(img)
    return img.convert("RGB")


def is_persian(text):
    return len(re.findall(r"[\u0600-\u06FF]", text)) > max(2, len(text) * .03)

def _split_long_text(text, max_chars=1800):
    """Pack whole sentences into page-sized narration units.

    `max_chars` is a soft target. A single long sentence is kept intact instead
    of being cut at a comma or arbitrary word boundary. Kokoro applies its own
    phoneme-aware model limit; Edge receives the intact sentence as one request.
    """
    text = re.sub(r"\s+", " ", text or "").strip()
    if not text:
        return []
    max_chars = max(80, int(max_chars))
    chunks, current = [], ""
    for sentence in split_complete_sentences(text):
        proposed = f"{current} {sentence}".strip()
        if current and len(proposed) > max_chars:
            chunks.append(current)
            current = sentence
        else:
            current = proposed
    if current:
        chunks.append(current)
    return chunks


def split_paragraphs(text):
    """Create useful narration units, not one unit for every extracted PDF line.

    Blank-line-delimited text is treated as paragraphs/pages. Long units are
    split near sentence boundaries to keep individual TTS requests manageable.
    """
    if not text:
        return []
    raw_units = re.split(r"\n\s*\n", text.replace("\r\n", "\n").replace("\r", "\n"))
    result = []
    for raw in raw_units:
        cleaned = re.sub(r"[ \t]+", " ", raw).strip()
        if cleaned:
            result.extend(_split_long_text(cleaned))
    return result

def _tall_share(words):
    return sum(1 for w in words if (w[3] - w[1]) > (w[2] - w[0])) / max(1, len(words))


def _document_text_is_unrotated(entries):
    """Decide ONCE for the whole book how PyMuPDF reports word positions.

    PDF pages can be stored sideways and shown rotated (a /Rotate entry). The
    library may then report positions in the UNROTATED page, where normal
    horizontal text appears as tall, narrow boxes. PyMuPDF behaves the same on
    every page, so judge it from the text-heavy rotated pages (single sparse
    pages, diagrams and short words are not reliable on their own).
    entries: list of (rotation, words)."""
    shares = sorted(_tall_share(words) for rot, words in entries
                    if rot % 360 in (90, 270) and len(words) >= 30)
    if not shares:
        return False
    return shares[len(shares) // 2] >= 0.6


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


def _pdf_words_by_line(words):
    """Index PyMuPDF word records by their native (block, line) identifiers.

    ``page.get_text('words')`` performs MuPDF's geometric word-boundary
    reconstruction. It is more reliable than concatenating ``dict`` spans,
    because a PDF can position words separately without storing literal space
    characters between differently formatted text runs.
    """
    result = {}
    for word in words or ():
        try:
            if len(word) < 8 or not str(word[4]).strip():
                continue
            key = (int(word[5]), int(word[6]))
            result.setdefault(key, []).append((int(word[7]), str(word[4]).strip()))
        except (TypeError, ValueError, IndexError):
            continue
    for key, values in result.items():
        values.sort(key=lambda item: item[0])
        result[key] = [text for _index, text in values]
    return result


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
    """Text of a 'two book pages side by side' sheet: the LEFT page is read
    completely (top to bottom), then the RIGHT page.

    `words` are (x0, y0, x1, y1, text, ...) tuples. Returns None when the sheet
    does not look like a spread (so the caller can use another method);
    otherwise a string with the two halves separated by a blank line (possibly
    empty if the sheet has no text)."""
    words = [(float(w[0]), float(w[1]), float(w[2]), float(w[3]), str(w[4]))
             for w in words if str(w[4]).strip()]
    if not words:
        return ""
    mid = page_w / 2.0
    crossing = sum(1 for w in words if w[0] < mid - 3 and w[2] > mid + 3)
    if crossing > 0.08 * len(words):
        return None  # text runs across the centre: not a spread
    halves = ([w for w in words if (w[0] + w[2]) / 2 < mid],
              [w for w in words if (w[0] + w[2]) / 2 >= mid])
    parts = []
    for half in halves:
        kept = []
        for yc, text in _words_to_lines(half):
            # Drop a lone page number printed in the top or bottom margin.
            if (re.fullmatch(r"[0-9ivxlcdmIVXLCDM]{1,4}", text.strip())
                    and (yc < page_h * 0.08 or yc > page_h * 0.85)):
                continue
            kept.append(text)
        joined = _join_lines(kept)
        if joined:
            parts.append(joined)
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
        for bbox, lines in structured_blocks:
            parts = []
            previous_line = None
            previous_was_heading = False
            for line in lines:  # retain PyMuPDF's content order within a block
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


EXTRACT_NOTE = ""


def extract_pdf_page_texts(doc, progress_callback=None, cancel_check=None, skip_pages=None):
    """Extract page text with optional progress, cancellation and cache reuse.

    PyMuPDF objects are only used by the dedicated PDF worker process in V2.10.
    The first pass gathers layout metadata needed to decide whether sideways
    pages were stored unrotated; the second pass builds each page's text.
    """
    global EXTRACT_NOTE
    page_texts = []
    unrotated_pages = spread_pages = 0
    skip = {int(n) for n in (skip_pages or ())}
    total = len(doc)
    pages = []
    cancelled_during_layout = False
    for page_number in range(total):
        if cancel_check and cancel_check():
            cancelled_during_layout = True
            break
        page = doc.load_page(page_number)
        rot = int(getattr(page, "rotation", 0) or 0) % 360
        words = page.get_text("words")
        pages.append((page_number, page, rot, words))
        if progress_callback:
            progress_callback("layout", len(pages), total, page_number)

    book_unrotated = _document_text_is_unrotated([(r, w) for _n, _p, r, w in pages])
    for done, (page_number, page, rot, words) in enumerate(pages, 1):
        if page_number in skip:
            if progress_callback:
                progress_callback("extract", done, total, page_number)
            continue
        # If cancellation happened during layout collection, salvage all pages
        # already inspected. Otherwise honor cancellation between page passes.
        if not cancelled_during_layout and cancel_check and cancel_check():
            break
        w, h = float(page.rect.width), float(page.rect.height)
        unrot = book_unrotated and rot in (90, 270)
        if unrot:
            unrotated_pages += 1
            words = [_unrotate_box(x, rot, w, h) + tuple(x[4:]) for x in words]
        text = None
        if w >= h * 1.2:
            text = spread_page_text(words, w, h)
            if text is not None:
                spread_pages += 1
        if text is None:
            text = _block_page_text(page, unrot, words)
        if text:
            page_texts.append((page_number, text))
        if progress_callback:
            progress_callback("extract", done, total, page_number)
    EXTRACT_NOTE = (f"{unrotated_pages} sideways-stored pages corrected, "
                    f"{spread_pages} two-page spreads split")
    return page_texts


def extract_pdf_hybrid(doc):
    """Same text as before (pages separated by a blank line), kept so the
    library format does not change."""
    return "\n\n".join(text for _page, text in extract_pdf_page_texts(doc))


_PDF_LINE_END_HYPHEN_RE = re.compile(
    r"(?P<left>[^\W\d_]{2,})(?P<hyphen>[-\u00ad\u2010])[ \t]*\n[ \t]*(?P<right>[^\W\d_]+)",
    flags=re.UNICODE,
)
# A line break can occur immediately after a real compound hyphen too. Keep
# common lexical compounds intact; ordinary typesetting breaks (prod-\nuct,
# fish-\ning, inter-\nnational) are joined for speech.
_PDF_KEEP_HYPHENATED_BREAKS = frozenset({
    "well-known", "long-term", "short-term", "high-quality", "low-cost",
    "part-time", "full-time", "half-time", "self-esteem", "first-class",
    "second-hand", "third-party", "up-to-date", "non-fiction",
    "anti-inflammatory", "ex-wife", "co-worker", "pre-existing", "post-war",
    "multi-purpose", "cross-platform", "over-the-counter", "mother-in",
    "father-in", "brother-in", "sister-in", "son-in", "daughter-in",
    "state-of", "of-the", "in-law", "out-of", "end-of", "face-to", "one-on", "one-way",
})


def repair_pdf_line_end_hyphenation(text):
    """Join words broken by a printed line-end hyphen for narration only.

    This runs before whitespace normalization, while OCR line breaks still
    exist. Soft hyphens are always discretionary and removed at line breaks.
    Ordinary hyphens are joined only when the continuation begins with a
    lowercase (or uncased-script) letter. Common real hyphenated compounds
    remain hyphenated. The source PDF/OCR cache is never modified.
    """
    if not text:
        return ""
    value = str(text).replace("\r\n", "\n").replace("\r", "\n")
    value = value.replace("\u2028", "\n").replace("\u2029", "\n")

    def replace(match):
        left = match.group("left")
        hyphen = match.group("hyphen")
        right = match.group("right")
        candidate = f"{left}-{right}".casefold()
        if hyphen != "\u00ad" and candidate in _PDF_KEEP_HYPHENATED_BREAKS:
            return f"{left}-{right}"
        first = right[0]
        # Arabic/Persian and many other scripts have no upper/lower case.
        is_lower_or_uncased = first.islower() or not first.isupper()
        if hyphen == "\u00ad" or is_lower_or_uncased:
            return left + right
        # A capital after the line break is likely a new word/sentence.
        return f"{left}{hyphen} {right}"

    previous = None
    while previous != value:
        previous = value
        value = _PDF_LINE_END_HYPHEN_RE.sub(replace, value)
    return value


# A small, conservative repair table for decorative drop-cap initials that OCR
# commonly confuses at the beginning of a narration unit.  This is applied to
# the speech copy only; the original OCR/native page cache remains untouched.
_DROP_CAP_FIRST_WORD_REPAIRS = {
    "lvery": "Every", "ivery": "Every",
    "lveryone": "Everyone", "iveryone": "Everyone",
    "lverything": "Everything", "iverything": "Everything",
    "lach": "Each", "iach": "Each",
    "lither": "Either", "iither": "Either",
    "lxample": "Example", "ixample": "Example",
    "lxamples": "Examples", "ixamples": "Examples",
    "lxact": "Exact", "ixact": "Exact",
    "lffect": "Effect", "iffect": "Effect",
    "lffects": "Effects", "iffects": "Effects",
    "lntire": "Entire", "intire": "Entire",
}


def _starts_with_known_drop_cap_confusion(text):
    """Whether a line begins with one of the small, high-confidence OCR confusions."""
    match = re.match(r"^\s*([A-Za-z]+)\b", str(text or ""))
    return bool(match and match.group(1).casefold() in _DROP_CAP_FIRST_WORD_REPAIRS)


def _repair_drop_cap_initial_word(text):
    """Repair a known decorative-initial OCR confusion at a narration-unit start.

    This deliberately does not spell-check arbitrary words or change text in the
    page cache.  Only exact, high-confidence first-word confusions are corrected.
    """
    value = str(text or "")
    match = re.match(r"^(\s*)([A-Za-z]+)(?=\b)", value)
    if not match:
        return value
    replacement = _DROP_CAP_FIRST_WORD_REPAIRS.get(match.group(2).casefold())
    if not replacement:
        return value
    return value[:match.start(2)] + replacement + value[match.end(2):]


def _split_leading_heading_drop_cap(line):
    """Split `Display Heading Lvery ...` when OCR flattened the visual line break.

    Only split when the prefix is independently heading-shaped and the first word
    of the remainder is one of the exact drop-cap OCR confusions above.  This avoids
    guessing boundaries in ordinary prose.
    """
    value = re.sub(r"[ \t]+", " ", str(line or "")).strip()
    matches = list(re.finditer(r"\S+", value))
    if len(matches) < 3:
        return None
    max_prefix_words = min(12, len(matches) - 1)
    for word_count in range(max_prefix_words, 1, -1):
        split_at = matches[word_count].start()
        heading = value[:split_at].strip()
        body = value[split_at:].strip()
        first = re.match(r"([A-Za-z]+)\b", body)
        if not first or first.group(1).casefold() not in _DROP_CAP_FIRST_WORD_REPAIRS:
            continue
        if len(body) < 28 or not _looks_like_heading_unit(heading):
            continue
        return heading, _repair_drop_cap_initial_word(body)
    return None


def _is_page_start_display_heading(lines, index):
    """Recognize a display heading at the top of a page/block before body prose.

    The older inline-heading detector required a preceding line, so a large title
    at the very start of a page was swallowed into the first paragraph.  A subtitle
    that is itself heading-shaped is left for the existing two-heading handling.
    """
    if index != 0 or len(lines) < 2:
        return False
    heading = re.sub(r"\s+", " ", str(lines[0] or "")).strip()
    following = re.sub(r"\s+", " ", str(lines[1] or "")).strip()
    if not heading or not following or not _looks_like_heading_unit(heading):
        return False
    if _looks_like_heading_unit(following):
        return False  # e.g. a chapter title followed by a subtitle
    first = re.match(r"([A-Za-z]+)\b", following)
    is_drop_cap_body = bool(first and first.group(1).casefold() in _DROP_CAP_FIRST_WORD_REPAIRS)
    first_word = (re.findall(r"[^\W_]+", following, flags=re.UNICODE) or [""])[0].casefold()
    body_like = (len(following) >= max(30, int(len(heading) * 0.80)) or
                 first_word in _LIST_SENTENCE_OPENERS or
                 _ends_with_terminal(following) or is_drop_cap_body)
    return body_like


def _pdf_paragraph_units(text):
    """Return narration units, splitting isolated display headings even when OCR
    preserved only single line breaks around them.

    Paddle/Tesseract sometimes preserve a large display heading as a separate
    OCR line but omit the extra blank line that the paragraph segmenter expects.
    A short, standalone heading surrounded by longer body lines is split into
    its own unit so Smart Reading can insert the configured heading silences.
    The original OCR cache is never modified.
    """
    if not text:
        return []
    # Repair line-end hyphenation before whitespace normalization.
    text = join_dangling_lines(repair_pdf_line_end_hyphenation(text))
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    raw_units = re.split(r"\n\s*\n", normalized)
    units = []
    for raw in raw_units:
        lines = []
        for raw_line in raw.split("\n"):
            line = re.sub(r"[ \t]+", " ", raw_line).strip()
            if not line:
                continue
            flattened_heading = _split_leading_heading_drop_cap(line)
            if flattened_heading:
                lines.extend(flattened_heading)
            else:
                lines.append(line)
        if not lines:
            continue
        current = []
        for index, line in enumerate(lines):
            # OCR may omit the blank line before a decorative drop-cap paragraph.
            # A known, exact first-word confusion after a completed sentence is a
            # sufficiently strong signal to begin a new narration unit.
            if (index > 0 and _starts_with_known_drop_cap_confusion(line) and
                    _ends_with_terminal(lines[index - 1])):
                if current:
                    units.append(" ".join(current).strip())
                current = [line]
                continue
            # Keep the legacy segmentation when unmarked-line pauses are disabled.
            # The richer long-heading/list detector is used by the Smart Reading path
            # when its unmarked-line setting is active.
            is_inline_heading = _is_page_start_display_heading(lines, index)
            if (not is_inline_heading and 0 < index < len(lines) - 1 and len(line) <= 30 and
                    3 <= len(re.findall(r"[^\W_]+", line, flags=re.UNICODE)) <= 5 and
                    _looks_like_heading_unit(line)):
                previous_line, next_line = lines[index - 1], lines[index + 1]
                min_neighbor = max(40, int(len(line) * 1.5))
                is_inline_heading = (
                    len(previous_line) >= min_neighbor and
                    len(next_line) >= min_neighbor and
                    not _looks_like_heading_unit(previous_line) and
                    not _looks_like_heading_unit(next_line)
                )
            if is_inline_heading:
                if current:
                    units.append(" ".join(current).strip())
                    current = []
                units.append(line)
            else:
                current.append(line)
        if current:
            units.append(" ".join(current).strip())
    return [unit for unit in units if unit]



# --------------------------------------------------------------------------
# Smart Reading: pauses after UNMARKED lines/paragraphs and after LONG paragraphs.
#
# Why this exists: a pause can only be inserted BETWEEN narration units, and units used to
# exist only where the page text had a blank line. OCR text usually has plain line breaks,
# so a page with a list ("President / Sales Manager / ..."), a title and a paragraph was ONE
# unit and the configured pause had nowhere to go. These helpers find the boundaries from the
# SHAPE of the lines: a short line that does not end with punctuation is a list item, title or
# caption, while the lines of a normal wrapped paragraph are all about as long as the page's
# typical line. Nothing is ever changed in the stored OCR text, only how it is split for speech.
# --------------------------------------------------------------------------
_UNIT_TERMINALS = ".!?;:,…؟۔،؛"
_UNIT_CLOSERS = "\"'”’»)]}›"
_DANGLING_WORDS = frozenset({
    "a", "an", "the", "of", "and", "or", "but", "to", "in", "on", "at", "for", "with", "by", "from",
    "as", "than", "that", "which", "who", "is", "are", "was", "were", "be", "if", "so", "nor", "into",
    "your", "my", "our", "their", "his", "her", "its", "this", "these", "those", "not",
})


def _ends_with_terminal(value):
    """True if the text ends with sentence/phrase punctuation (a closing quote may follow it)."""
    value = (value or "").rstrip().rstrip(_UNIT_CLOSERS + " ")
    return bool(value) and value[-1] in _UNIT_TERMINALS


def _starts_lowercase(value):
    """True if the first letter is lower-case: the text continues an earlier sentence."""
    for char in value or "":
        if char.isalpha():
            return char.islower()
        if char.isdigit():
            return False
    return False


def _strong_heading_style(value):
    letters = [char for char in (value or "") if char.isalpha()]
    return bool(letters) and sum(char.isupper() for char in letters) / len(letters) >= 0.55


def _is_short_unmarked_line(line, typical):
    """A line that is much shorter than the page's normal line and ends without punctuation."""
    value = re.sub(r"\s+", " ", line or "").strip()
    if not value or len(value) > max(48, int(typical * 0.62)):
        return False
    if _ends_with_terminal(value):
        return False
    words = re.findall(r"[^\W_]+", value, flags=re.UNICODE)
    if not words:
        return False
    if len(value) <= 6 and all(word.isdecimal() for word in words):
        return False                       # a page number, not a list item
    if words[-1].casefold() in _DANGLING_WORDS:
        return False                       # "... of the": the sentence is still open
    first = next((char for char in value if char.isalpha() or char.isdigit()), "")
    return not first.islower()             # a lower-case start continues the line above


def _old_inline_heading(lines, index):
    """Recognize a display heading embedded between ordinary text lines.

    The former 30-character cap missed the long sentence-case display headings common in
    scanned marketing books. A long heading is accepted only when it is heading-shaped,
    followed by body prose, and preceded by a compact line/list entry (or a finished line).
    """
    if not (0 < index < len(lines) - 1):
        return False
    line = re.sub(r"\s+", " ", str(lines[index] or "")).strip()
    if not (20 <= len(line) <= 150 and _looks_like_heading_unit(line)):
        return False
    if _starts_lowercase(line):
        return False
    previous_line = re.sub(r"\s+", " ", str(lines[index - 1] or "")).strip()
    next_line = re.sub(r"\s+", " ", str(lines[index + 1] or "")).strip()
    if not previous_line or not next_line:
        return False

    words = re.findall(r"[^\W_]+", line, flags=re.UNICODE)
    title_ratio = (sum(bool(word[:1].isupper()) for word in words) / len(words)) if words else 0.0
    sentence_case_display = len(line) >= 28 and len(words) >= 4 and title_ratio < 0.55
    strong_display = _strong_heading_style(line)
    if not (sentence_case_display or strong_display):
        return False

    next_first = next((word.casefold() for word in re.findall(r"[^\W_]+", next_line, flags=re.UNICODE)), "")
    next_is_body = (len(next_line) >= max(38, int(len(line) * 0.85)) or
                    next_first in _LIST_SENTENCE_OPENERS)
    previous_is_compact = (len(previous_line) <= max(60, int(len(line) * 1.35)) and
                           not _ends_with_terminal(previous_line))
    previous_is_finished = _ends_with_terminal(previous_line)
    return next_is_body and (previous_is_compact or previous_is_finished)


_LIST_MARKER_RE = re.compile(
    r"^\s*(?P<marker>(?:[☐☑☒□■▪◦●•○✓✔➢➤]+|\[[ xX✓✔]?\]|\(\s*[xX ]\s*\)|\d{1,3}[.)]|[-*+]))\s*(?P<text>.*?)\s*$"
)
_LIST_SENTENCE_OPENERS = frozenset({
    "a", "an", "and", "as", "at", "because", "but", "for", "from", "he", "here",
    "however", "i", "if", "in", "it", "on", "or", "she", "so", "that", "the",
    "there", "they", "this", "to", "we", "when", "where", "which", "while", "who",
    "you", "your",
})


def _list_line_info(line, typical, *, allow_wide=False):
    """Describe a possible list/checklist line without relying on a fixed 48-char limit.

    OCR may merge a checkbox glyph, a label and a small recognition fragment into one
    unusually long line. The previous greedy splitter rejected that one line; every later
    item then lost its required "previous item" context and was swallowed into the paragraph.
    Here we expose both a conservative short-line test and a wider in-list continuation test.
    """
    raw = re.sub(r"[ \t]+", " ", str(line or "")).strip()
    if not raw:
        return {"candidate": False, "strict": False, "explicit": False, "text": ""}
    marker_match = _LIST_MARKER_RE.match(raw)
    explicit = bool(marker_match)
    value = (marker_match.group("text") if marker_match else raw).strip()
    value = re.sub(r"\s+", " ", value)
    if not value:
        return {"candidate": False, "strict": False, "explicit": explicit, "text": ""}

    words = re.findall(r"[^\W_]+", value, flags=re.UNICODE)
    if not words:
        return {"candidate": False, "strict": False, "explicit": explicit, "text": value}
    if len(value) <= 6 and all(word.isdecimal() for word in words):
        return {"candidate": False, "strict": False, "explicit": explicit, "text": value}

    first = next((char for char in value if char.isalpha() or char.isdigit()), "")
    starts_lower = bool(first and first.islower())
    ends_terminal = _ends_with_terminal(value)
    last_word = words[-1].casefold()
    dangling = last_word in _DANGLING_WORDS
    if not explicit and (starts_lower or ends_terminal or dangling):
        return {"candidate": False, "strict": False, "explicit": False, "text": value}

    # Preserve the old conservative threshold for ordinary prose. Explicit list markers
    # override it. A wider limit is only used once a list has clearly started (or when an
    # introductory line ends in a colon), so normal wrapped paragraphs are not fragmented.
    strict_limit = max(48, int(max(1, typical) * 0.62))
    strict = explicit or (len(value) <= strict_limit and len(words) <= 14)
    broad_limit = max(84, min(132, int(max(1, typical) * 1.30)))
    first_word = words[0].casefold()
    wide = (explicit or (allow_wide and len(value) <= broad_limit and len(words) <= 16
                         and first_word not in _LIST_SENTENCE_OPENERS))
    marker = marker_match.group("marker") if marker_match else ""
    # Ordered-list numbering is meaningful narration, not decoration. Keep numeric
    # markers for speech while continuing to omit checkbox/bullet glyphs.
    numbered_marker = bool(re.fullmatch(r"\d{1,3}[.)]", marker))
    speech_text = f"{marker} {value}" if numbered_marker else value
    return {"candidate": bool(strict or wide), "strict": bool(strict),
            "explicit": bool(explicit), "text": value, "speech_text": speech_text,
            "marker": marker, "wide": bool(wide)}


def _is_display_heading_list_item(value, run_lengths, index, next_line=""):
    """Recognize a sentence-case display heading at the end of a list run.

    Job titles such as "Person in Charge of Hiring Lawyers" are longer than the other
    checklist labels but remain list entries when more checklist rows follow. A large
    sentence-case heading such as "More low cost secrets that boost sales" is normally
    the final standalone item immediately before body prose. Use that context instead of
    requiring ALL CAPS or an arbitrary 30-character maximum.
    """
    if not value or index != len(run_lengths) - 1:
        return False
    if not _looks_like_heading_unit(value):
        return False
    if _strong_heading_style(value):
        return True
    words = re.findall(r"[^\W_]+", value, flags=re.UNICODE)
    title_ratio = (sum(bool(word[:1].isupper()) for word in words) / len(words)) if words else 0.0
    # This catches display headings in sentence case, but deliberately excludes long
    # title-case labels (the common style used by job-role checklists).
    sentence_case_display = len(value) >= 28 and len(words) >= 4 and title_ratio < 0.55
    if not sentence_case_display:
        return False
    if next_line and _list_line_info(next_line, 70, allow_wide=False)["strict"]:
        return False
    if len(run_lengths) <= 1:
        return True
    lengths = sorted(int(length) for length in run_lengths[:-1])
    median = lengths[len(lengths) // 2] if lengths else 0
    return len(value) >= max(28, int(median * 1.35))


def _split_unmarked_lines(lines, typical):
    """Split lines into body paragraphs, checklist items and display headings.

    List detection is run-based rather than a greedy per-line decision. Once a list is
    identified (by a marker, an introductory colon, or a run of compact labels), one noisy
    or unusually long OCR line no longer disables splitting for every item after it.
    A single lower-case continuation line is joined to the current item instead of being
    mistaken for a new item. Returns ``[(text, kind_hint)]``.
    """
    cleaned = []
    for raw_line in lines:
        line = re.sub(r"[ \t]+", " ", str(raw_line or "")).strip()
        if not line:
            continue
        flattened_heading = _split_leading_heading_drop_cap(line)
        if flattened_heading:
            cleaned.extend(flattened_heading)
        else:
            cleaned.append(line)
    if not cleaned:
        return []

    infos = [_list_line_info(line, typical, allow_wide=False) for line in cleaned]
    explicit = [info["explicit"] for info in infos]
    strict = [info["strict"] for info in infos]

    # An unusually long label can be retained inside an already-established list run.
    # Do not use this relaxed rule to start a list in the middle of ordinary prose.
    wide_infos = [_list_line_info(line, typical, allow_wide=True) for line in cleaned]

    parts = []
    body_buffer = []
    index = 0
    count = len(cleaned)

    def flush_body():
        if body_buffer:
            parts.append(("body", " ".join(body_buffer).strip()))
            body_buffer.clear()

    while index < count:
        previous_line = cleaned[index - 1] if index > 0 else ""
        prev_finished = bool(previous_line) and _ends_with_terminal(previous_line)
        if index > 0 and _starts_with_known_drop_cap_confusion(cleaned[index]) and prev_finished:
            flush_body()
            body_buffer.append(cleaned[index])
            index += 1
            continue
        prev_colon = bool(previous_line) and previous_line.rstrip().endswith(":")
        next_is_strict = index + 1 < count and strict[index + 1]
        next_is_relaxed = index + 1 < count and wide_infos[index + 1].get("wide", False)
        current_candidate = strict[index] or wide_infos[index].get("wide", False) or explicit[index]
        starts_list = explicit[index] or (
            current_candidate and (prev_colon or (strict[index] and (prev_finished or next_is_strict))
                                   or (prev_finished and next_is_relaxed))
        )

        if not starts_list and _is_page_start_display_heading(cleaned, index):
            flush_body()
            parts.append(("heading", cleaned[index]))
            index += 1
            continue

        # A short standalone title between prose lines is also a separate unit even if
        # it is not a list. _old_inline_heading has the neighbour checks for this case.
        if not starts_list and _old_inline_heading(cleaned, index):
            flush_body()
            parts.append(("heading", cleaned[index]))
            index += 1
            continue

        if not starts_list:
            body_buffer.append(cleaned[index])
            index += 1
            continue

        flush_body()
        item_texts = []          # clean labels used for classification
        item_speech_texts = []   # spoken labels; retains ordered-list numbers
        j = index
        list_context = True
        while j < count:
            info = (infos[j] if strict[j] or explicit[j] else wide_infos[j])
            if not (info.get("strict") or info.get("explicit") or
                    (list_context and info.get("wide"))):
                break
            value = info["text"]
            speech_value = info.get("speech_text", value)
            if not value:
                break

            # Wrapped checklist labels may continue on a lower-case line. Keep that text
            # with its item; it must not terminate the list and cascade into the body.
            while (j + 1 < count and not explicit[j + 1] and
                   _starts_lowercase(cleaned[j + 1])):
                continuation = cleaned[j + 1]
                value = (value + " " + continuation).strip()
                speech_value = (speech_value + " " + continuation).strip()
                j += 1
            item_texts.append(value)
            item_speech_texts.append(speech_value)
            j += 1
            # After the first item, accept one or more wide-but-not-strict labels as part
            # of this established list. Sentence-openers are rejected by _list_line_info.
            list_context = True

        # A lone unmarked candidate is not automatically a checklist. Require an
        # introductory completed line, an explicit marker, a heading, or another item.
        if len(item_texts) == 1 and not explicit[index] and not prev_finished:
            body_buffer.append(item_texts[0])
            index = max(index + 1, j)
            continue

        lengths = [len(value) for value in item_texts]
        for item_index, value in enumerate(item_texts):
            next_line = cleaned[j] if j < count else ""
            is_heading = (
                _strong_heading_style(value)
                or _is_display_heading_list_item(value, lengths, item_index, next_line)
            )
            # Use the clean value for pause/heading classification, but send the
            # preserved numeric marker to TTS (e.g. "1. Cash flow").
            parts.append(("heading" if is_heading else "item", item_speech_texts[item_index]))
        index = max(index + 1, j)

    flush_body()

    units = []
    for kind, text in parts:
        if kind == "body":
            units.append((text, None))
        elif kind == "heading":
            units.append((text, "heading"))
        else:
            units.append((text, "unmarked"))
    return units


_DANGLING_END_WORDS = frozenset({
    "a", "an", "the", "of", "to", "in", "on", "at", "by", "for", "with", "from", "and", "or", "but",
    "as", "into", "upon", "about", "your", "my", "our", "his", "her", "its", "their", "this", "that",
    "than", "between", "through", "over", "under"})


def _is_dangling_line(line):
    """A short line that cannot be finished: it ends in 'of', 'a', 'the', 'and' ... with no
    closing punctuation, so the next line is its continuation (typically a wrapped title)."""
    stripped = str(line or "").strip()
    words = stripped.split()
    if len(words) < 2 or len(stripped) > 140 or _ends_with_terminal(stripped):
        return False
    return re.sub(r"[^A-Za-z]", "", words[-1]).lower() in _DANGLING_END_WORDS and words[-1][-1:].isalpha()


def join_dangling_lines(text):
    """Join a line that ends mid-phrase ('...Important Secrets of a') with the line after it,
    even when OCR/extraction put a blank line between them, so a wrapped title is read as ONE
    unit without a pause in the middle. The cached page text itself is never changed."""
    if not text:
        return text
    result = []
    for raw in str(text).replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        stripped = raw.strip()
        if not stripped:
            result.append(raw)
            continue
        previous = next((i for i in range(len(result) - 1, -1, -1) if result[i].strip()), None)
        if (previous is not None and _is_dangling_line(result[previous])
                and not _LIST_MARKER_RE.match(stripped)):
            del result[previous + 1:]                    # drop blank lines between the two halves
            result[previous] = result[previous].rstrip() + " " + stripped
            continue
        result.append(raw)
    return "\n".join(result)


def _pdf_narration_units(text, split_lines=False):
    """Return ``[(unit_text, kind_hint)]`` for one PDF page.

    Native extraction can place every checklist row in its own blank-line-separated text
    block (especially when rows have generous vertical spacing). OCR often puts the same
    rows in one block with ordinary newlines. Treat adjacent single-line candidate blocks
    as one page-level list run before splitting, so a list does not lose its context at each
    blank line. Multi-line prose blocks remain independent paragraphs.
    """
    if not split_lines:
        return [(unit, None) for unit in _pdf_paragraph_units(text)]
    if not text:
        return []
    text = join_dangling_lines(repair_pdf_line_end_hyphenation(text))
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    blocks = []
    for raw in re.split(r"\n\s*\n", normalized):
        lines = [re.sub(r"[ \t]+", " ", line).strip() for line in raw.split("\n") if line.strip()]
        if lines:
            blocks.append(lines)
    widths = sorted(len(line) for block in blocks for line in block if len(line) >= 30)
    typical = widths[len(widths) // 2] if len(widths) >= 3 else 70

    units = []
    index = 0
    while index < len(blocks):
        block = blocks[index]
        if len(block) == 1:
            # Gather consecutive isolated text blocks that look like compact, unmarked
            # labels. This preserves checklist context even when PyMuPDF inserted blank
            # lines between each visually separated row.
            run = []
            end = index
            while end < len(blocks) and len(blocks[end]) == 1:
                line = blocks[end][0]
                info = _list_line_info(line, typical, allow_wide=True)
                if not (info.get("strict") or info.get("explicit") or info.get("wide")):
                    break
                run.append(line)
                end += 1

            previous_ends_colon = (index > 0 and bool(blocks[index - 1]) and
                                    blocks[index - 1][-1].rstrip().endswith(":"))
            explicit_run = any(_LIST_MARKER_RE.match(line or "") for line in run)
            strict_count = sum(1 for line in run
                               if _list_line_info(line, typical, allow_wide=False).get("strict"))
            # A run made only of broad/long lines is more likely to be ordinary prose.
            # Accept wide-only groups when an intro colon or explicit list marker anchors them.
            if ((len(run) >= 3 and strict_count >= 2)
                    or (len(run) >= 2 and (previous_ends_colon or explicit_run))):
                units.extend((unit, hint) for unit, hint in _split_unmarked_lines(run, typical) if unit)
                index = end
                continue

        units.extend((unit, hint) for unit, hint in _split_unmarked_lines(block, typical) if unit)
        index += 1
    return units


def _classify_pdf_unit(unit):
    if _looks_like_heading_unit(unit):
        return "heading"
    return "paragraph" if _ends_with_terminal(unit) else "unmarked"


def _append_pdf_sentences(sentences, page_number, chunks, pages):
    """Pack complete sentences, keeping their starting PDF page."""
    if not sentences:
        return
    for chunk in _split_long_text(" ".join(sentences)):
        chunks.append(chunk)
        pages.append(page_number)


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


def _safe_pause(value, default=0.0):
    try:
        return max(0.0, min(3.0, float(value)))
    except (TypeError, ValueError):
        return float(default)


def _running_header_tokens(text: str) -> list[str]:
    """Tokenize the leading margin text for conservative running-header detection."""
    import unicodedata
    prefix = "\n".join((text or "").replace("\r", "\n").splitlines()[:2])[:220]
    prefix = unicodedata.normalize("NFKC", prefix).casefold()
    tokens = re.findall(r"[^\W_]+", prefix, flags=re.UNICODE)
    # Ignore a page number printed before the running title.
    while tokens and (tokens[0].isdecimal() or
                      re.fullmatch(r"[ivxlcdm]{1,6}", tokens[0], flags=re.I)):
        tokens.pop(0)
    return tokens[:14]


def _header_prefix_candidates(records, required):
    """Return the strongest repeated leading phrase for a set of pages."""
    page_sets = {}
    for page_number, tokens in records:
        for length in range(3, min(10, len(tokens)) + 1):
            key = tuple(tokens[:length])
            if sum(len(token) for token in key) >= 12:
                page_sets.setdefault(key, set()).add(int(page_number))
    candidates = [
        (len(key), len(page_numbers), key)
        for key, page_numbers in page_sets.items()
        if len(page_numbers) >= int(required)
    ]
    if not candidates:
        return None
    candidates.sort(key=lambda item: (item[0], item[1]), reverse=True)
    _length, _count, key = candidates[0]
    return key


def _header_matches_book_title(header_tokens, book_title):
    """Return True when a normalized running phrase is the book's title prefix."""
    if not header_tokens or not str(book_title or "").strip():
        return False
    import unicodedata
    title = unicodedata.normalize("NFKC", str(book_title)).casefold()
    title_tokens = re.findall(r"[^\W_]+", title, flags=re.UNICODE)
    if len(title_tokens) < 3:
        return False
    # Library titles often append source labels such as '(PDFDrive)'. A page
    # header matching the leading title words is still the book's running title.
    return (len(header_tokens) <= len(title_tokens) and
            tuple(title_tokens[:len(header_tokens)]) == tuple(header_tokens))


def _detect_repeated_running_headers(page_texts, book_title=""):
    """Detect ordinary and alternating odd/even running headers.

    Many printed books use two different top-margin strings on facing pages:
    the book title on one parity and the current chapter title on the other.
    The earlier single-candidate detector found only one of those strings.

    Results are ``(tokens, preserve_first_page)`` pairs. A ``None`` preserve
    page means suppress every occurrence (appropriate for the known book title).
    For a repeated non-book-title phrase, preserve its first occurrence because
    it may be the genuine chapter heading; suppress later repetitions.
    """
    import unicodedata
    records = []
    for page_number, text in (page_texts or []):
        if not str(text or "").strip():
            continue
        tokens = _running_header_tokens(str(text))
        if len(tokens) >= 3:
            records.append((int(page_number), tokens))
    if len(records) < 3:
        return []

    # Detect independently on even/odd physical PDF pages FIRST. If we check
    # the all-page candidate first, the more frequent of two alternating headers
    # wins and the other (usually the chapter title) is missed.
    # Requiring two
    # occurrences on BOTH sides prevents a two-page repeated phrase from being
    # mistaken for a running head, while recognizing an alternating pair after
    # four pages (two occurrences per header).
    by_parity = {0: [], 1: []}
    for page_number, tokens in records:
        by_parity[page_number % 2].append((page_number, tokens))
    parity_headers = {}
    for parity, group in by_parity.items():
        if len(group) < 2:
            continue
        candidate = _header_prefix_candidates(group, 2)
        if candidate:
            support_pages = [page for page, tokens in group
                             if tuple(tokens[:len(candidate)]) == tuple(candidate)]
            parity_headers[parity] = (candidate, support_pages)

    if len(parity_headers) == 2:
        left = parity_headers[0][0]
        right = parity_headers[1][0]
        if left != right:
            detected = []
            for candidate, support_pages in parity_headers.values():
                preserve_first = (None if _header_matches_book_title(candidate, book_title)
                                  else min(support_pages))
                detected.append((candidate, preserve_first))
            return detected

    # If the same phrase repeats on both parities (or no alternating pair was
    # found), use the original all-page detector. This also keeps the prior
    # behavior for book titles printed on every single page.
    global_required = max(3, int(math.ceil(len(records) * 0.22)))
    global_header = _header_prefix_candidates(records, global_required)
    if global_header:
        if not book_title or _header_matches_book_title(global_header, book_title):
            return [(global_header, None)]
        first_page = min(page for page, tokens in records
                         if tuple(tokens[:len(global_header)]) == tuple(global_header))
        return [(global_header, first_page)]

    # A phrase repeated at least three times on just one parity is also likely
    # to be a running chapter header. Preserve its first occurrence unless it
    # matches the explicit library title.
    for group in by_parity.values():
        if len(group) < 3:
            continue
        candidate = _header_prefix_candidates(group, 3)
        if candidate:
            support_pages = [page for page, tokens in group
                             if tuple(tokens[:len(candidate)]) == tuple(candidate)]
            preserve_first = (None if _header_matches_book_title(candidate, book_title)
                              else min(support_pages))
            return [(candidate, preserve_first)]
    return []

def _strip_repeated_running_header(text: str, header_tokens) -> str:
    """Remove a detected running title from the very start of one page only."""
    if not header_tokens or not text:
        return text or ""
    token_matches = list(re.finditer(r"[^\W_]+", text, flags=re.UNICODE))
    if not token_matches:
        return text
    # Detection ignores a leading printed page number; remove it along with
    # the running header so it is not spoken as an orphaned numeral.
    start_index = 0
    if (token_matches[0].group(0).isdecimal() or
            re.fullmatch(r"[ivxlcdm]{1,6}", token_matches[0].group(0), flags=re.I)):
        start_index = 1
    if len(token_matches) - start_index < len(header_tokens):
        return text
    # Tokens are Unicode-normalized/case-folded exactly as in detection.
    import unicodedata
    actual = [unicodedata.normalize("NFKC", m.group(0)).casefold()
              for m in token_matches[start_index:start_index + len(header_tokens)]]
    if tuple(actual) != tuple(header_tokens):
        return text
    end = token_matches[start_index + len(header_tokens) - 1].end()
    remainder = text[end:]
    # Remove only separator marks after the header, not the first body word.
    remainder = re.sub(r"^[\s:|—–•·]+", "", remainder, count=1)
    return remainder.lstrip()


_PAGE_FOLIO_LINE_RE = re.compile(r"^(?:[0-9]{1,4}|[ivxlcdm]{2,8})$", re.IGNORECASE)


def _is_standalone_page_folio(value):
    """True only for an isolated numeric/Roman folio token, not list markers or prose."""
    import unicodedata
    token = unicodedata.normalize("NFKC", str(value or "")).strip()
    token = token.translate(DIGIT_MAP)
    return bool(_PAGE_FOLIO_LINE_RE.fullmatch(token))


def _strip_edge_page_folio_blocks_for_speech(text):
    """Remove a clearly isolated trailing folio block (legacy OCR safeguard).

    The stronger sequence-aware detector below handles top or bottom folios that
    native PDF extraction places on a single line rather than a blank-line block.
    This fallback is retained for PaddleOCR pages whose layout engine has already
    separated a geometrically certain footer folio from the body.
    """
    value = str(text or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if not value:
        return value
    blocks = re.split(r"\n[ \t]*\n+", value)
    if len(blocks) < 2:
        return value
    tail = blocks[-1].strip()
    body = " ".join(blocks[:-1]).strip()
    if (_is_standalone_page_folio(tail) and
            sum(char.isalpha() for char in body) >= 60):
        blocks.pop()
    return "\n\n".join(block.strip() for block in blocks if block.strip()).strip()


def _folio_number_value(token):
    """Convert decimal or Roman folio labels to comparable integers."""
    import unicodedata
    value = unicodedata.normalize("NFKC", str(token or "")).strip().translate(DIGIT_MAP)
    if value.isdecimal():
        try:
            return int(value)
        except ValueError:
            return None
    roman = value.upper()
    if not re.fullmatch(r"[IVXLCDM]{1,8}", roman):
        return None
    values = {"I": 1, "V": 5, "X": 10, "L": 50, "C": 100, "D": 500, "M": 1000}
    total = 0
    previous = 0
    for char in reversed(roman):
        current = values[char]
        total += -current if current < previous else current
        previous = max(previous, current)
    return total


def _detect_sequential_page_folios(page_texts, minimum_pages=3):
    """Find standalone top/bottom numbers that form a printed folio sequence.

    A bare number is ambiguous: it may be a year, a list item, a section number,
    or a page label. We only classify it as a page folio when the same edge
    (leading/trailing) on at least three distinct PDF pages follows one consistent
    printed-number offset. This works with sparse OCR caches too, because the
    number-to-PDF-page offset remains constant when intermediate pages are absent.
    """
    candidates = []
    for page_number, text in (page_texts or []):
        value = str(text or "").replace("\r\n", "\n").replace("\r", "\n")
        lines = [line.strip() for line in value.split("\n") if line.strip()]
        if len(lines) < 2:
            continue
        for edge, token in (("leading", lines[0]), ("trailing", lines[-1])):
            if not _is_standalone_page_folio(token):
                continue
            body_lines = lines[1:] if edge == "leading" else lines[:-1]
            body = " ".join(body_lines)
            if sum(char.isalpha() for char in body) < 45:
                continue
            number = _folio_number_value(token)
            if number is not None:
                candidates.append((int(page_number), edge, number))

    # Group by physical edge and fixed offset (printed number - zero-based PDF page).
    groups = {}
    for page_number, edge, number in candidates:
        groups.setdefault((edge, number - page_number), set()).add(page_number)
    confirmed = {
        (page_number, edge)
        for page_number, edge, number in candidates
        if len(groups.get((edge, number - page_number), ())) >= int(minimum_pages)
    }
    return confirmed


def _strip_confirmed_edge_folio(text, edges):
    """Remove only the edge line(s) already confirmed as sequential page folios."""
    if not edges:
        return str(text or "").strip()
    lines = str(text or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    if "leading" in edges:
        index = next((i for i, line in enumerate(lines) if line.strip()), None)
        if index is not None and _is_standalone_page_folio(lines[index].strip()):
            lines.pop(index)
    if "trailing" in edges:
        index = next((i for i in range(len(lines) - 1, -1, -1) if lines[i].strip()), None)
        if index is not None and _is_standalone_page_folio(lines[index].strip()):
            lines.pop(index)
    # Collapse only excess blank lines created by removing the folio; preserve
    # intentional paragraph separation everywhere else.
    value = "\n".join(lines).strip()
    value = re.sub(r"\n[ \t]*\n(?:[ \t]*\n)+", "\n\n", value)
    return value


def narration_page_texts_without_running_headers(page_texts, book_title=""):
    """Return narration text with repeated book and alternating chapter headers removed.

    The original cache is never modified. When the same phrase recurs on every
    page it is stripped as before. When facing pages alternate between the book
    title and chapter title, the book title is stripped on every occurrence while
    the first chapter-title occurrence is retained as genuine chapter content;
    later copies of that chapter running head are omitted from speech.
    """
    ordered = sorted(list(page_texts or []), key=lambda item: int(item[0]))
    headers = _detect_repeated_running_headers(ordered, book_title=book_title)
    confirmed_folios = _detect_sequential_page_folios(ordered)
    folio_edges_by_page = {}
    for page_number, edge in confirmed_folios:
        folio_edges_by_page.setdefault(int(page_number), set()).add(edge)
    cleaned = []
    for page_number, text in ordered:
        value = str(text or "")
        for header_tokens, preserve_first_page in headers:
            if preserve_first_page is None or int(page_number) != int(preserve_first_page):
                value = _strip_repeated_running_header(value, header_tokens)
        # A printed folio may be the first line, the last line, or be attached to
        # a line-wrapped text block. Remove only edge numbers that form a stable
        # sequence across at least three PDF pages. The legacy OCR-footer rule is
        # retained for geometrically separated PaddleOCR footer blocks.
        value = _strip_confirmed_edge_folio(value, folio_edges_by_page.get(int(page_number), set()))
        value = _strip_edge_page_folio_blocks_for_speech(value)
        cleaned.append((int(page_number), value))
    return cleaned


def thumb_grid_layout(width, count, cell_w=150, cell_h=210, gap=12):
    """-> (columns, rows, total_height) of a thumbnail grid that fits `width` pixels."""
    columns = max(1, (int(width) - gap) // (cell_w + gap))
    rows = max(1, -(-int(count) // columns)) if count else 1
    return columns, rows, rows * (cell_h + gap) + gap


def thumb_cell_origin(index, columns, cell_w=150, cell_h=210, gap=12):
    return gap + (index % columns) * (cell_w + gap), gap + (index // columns) * (cell_h + gap)


def thumb_index_at(x, y, columns, count, cell_w=150, cell_h=210, gap=12):
    """Page index under a click, or None for the gaps between pages."""
    if x < gap or y < gap:
        return None
    col, row = int((x - gap) // (cell_w + gap)), int((y - gap) // (cell_h + gap))
    if col >= columns or (x - gap) % (cell_w + gap) > cell_w or (y - gap) % (cell_h + gap) > cell_h:
        return None
    index = row * columns + col
    return index if 0 <= index < count else None


def thumbs_in_view(y_top, y_bottom, columns, count, cell_h=210, gap=12, margin_rows=2):
    """Pages whose thumbnails should exist now (the visible rows plus a few around them)."""
    first_row = max(0, int((y_top - gap) // (cell_h + gap)) - margin_rows)
    last_row = int((y_bottom - gap) // (cell_h + gap)) + margin_rows
    return list(range(first_row * columns, min(count, (last_row + 1) * columns)))


class ThumbnailLoader:
    """Asks for page pictures a few at a time and hands the finished ones back (no Tk here)."""
    def __init__(self, submit, max_pending=4):
        self.submit, self.max_pending = submit, max_pending
        self.pending, self.done, self.failed = {}, set(), set()

    def want(self, pages):
        for page in pages:
            if page in self.done or page in self.pending or page in self.failed:
                continue
            if len(self.pending) >= self.max_pending:
                break
            try:
                self.pending[page] = self.submit(page)
            except Exception:
                self.failed.add(page)

    def poll(self):
        ready = []
        for page, future in list(self.pending.items()):
            if future.done():
                del self.pending[page]
                try:
                    ready.append((page, future.result()))
                    self.done.add(page)
                except Exception:
                    self.failed.add(page)
        return ready

    def forget(self, page):
        self.done.discard(page)

    def cancel(self):
        for future in self.pending.values():
            try:
                future.cancel()
            except Exception:
                pass
        self.pending.clear()


def build_pdf_segments(page_texts, book_title="", include_cues=False,
                       paragraph_pause=0.7, heading_pause=0.7,
                       unmarked_pause=0.0, long_pause=0.0, long_paragraph_chars=600):
    """Build page-local narration chunks and suppress repeated running titles.

    Narration remains segmented *within each physical page*, preserving the
    selected page's opening words. Before segmentation, a conservative
    cross-page pass detects recurring top-margin title text. Such headers are
    omitted from speech only; page text preview, search and exports keep the
    original extracted text. One-off chapter headings are preserved; for alternating book/chapter
    headers, the first chapter-title occurrence is kept and later copies skipped.

    Smart Reading: `unmarked_pause` is the silence after a short line/paragraph that does not
    end with punctuation (list items, titles, captions) and `long_pause` the silence after a
    paragraph of at least `long_paragraph_chars` characters. If BOTH are 0 the behaviour is
    exactly what it was before these options existed.
    """
    chunks, pages, cues = [], [], []
    paragraph_pause = _safe_pause(paragraph_pause)
    heading_pause = _safe_pause(heading_pause)
    unmarked_pause = _safe_pause(unmarked_pause)
    long_pause = _safe_pause(long_pause)
    try:
        long_chars = max(150, int(long_paragraph_chars))
    except (TypeError, ValueError):
        long_chars = 600
    narration_pages = narration_page_texts_without_running_headers(page_texts, book_title=book_title)

    if unmarked_pause <= 0 and long_pause <= 0:
        have_previous_unit = False
        previous_was_heading = False
        for page_number, text in narration_pages:
            for unit in _pdf_paragraph_units(text):
                unit = _repair_drop_cap_initial_word(unit)
                is_heading = _looks_like_heading_unit(unit)
                if is_heading:
                    pause_before = heading_pause
                    pause_after = heading_pause
                else:
                    # The preceding heading already contributes its trailing pause;
                    # do not stack a second paragraph pause immediately afterward.
                    pause_before = (paragraph_pause if have_previous_unit and not previous_was_heading else 0.0)
                    pause_after = 0.0
                sentences = split_complete_sentences(unit)
                if not sentences and normalize_text(unit):
                    sentences = [normalize_text(unit)]
                before_count = len(chunks)
                _append_pdf_sentences(sentences, int(page_number), chunks, pages)
                added = len(chunks) - before_count
                if added:
                    for part in range(added):
                        cues.append({
                            "pause_before": pause_before if part == 0 else 0.0,
                            "pause_after": pause_after if part == added - 1 else 0.0,
                            "kind": "heading" if is_heading else "paragraph",
                        })
                    have_previous_unit = True
                    previous_was_heading = is_heading
        return (chunks, pages, cues) if include_cues else (chunks, pages)

    # ---- Smart Reading with unmarked/long-paragraph pauses -----------------------------
    infos = []                      # one entry per narration unit, across all pages
    for page_number, text in narration_pages:
        for unit, hint in _pdf_narration_units(text, split_lines=(unmarked_pause > 0)):
            unit = _repair_drop_cap_initial_word(unit)
            kind = hint or _classify_pdf_unit(unit)
            sentences = split_complete_sentences(unit)
            if not sentences and normalize_text(unit):
                sentences = [normalize_text(unit)]
            before_count = len(chunks)
            _append_pdf_sentences(sentences, int(page_number), chunks, pages)
            added = len(chunks) - before_count
            if not added:
                continue
            for _part in range(added):
                cues.append({"pause_before": 0.0, "pause_after": 0.0, "kind": kind})
            last_word = (re.findall(r"[^\W_]+", unit, flags=re.UNICODE) or [""])[-1].casefold()
            infos.append({"kind": kind, "chars": len(normalize_text(unit)), "first": before_count,
                          "last": len(chunks) - 1, "starts_lower": _starts_lowercase(unit),
                          "open_end": last_word in _DANGLING_WORDS})   # "... up to": the sentence goes on
    # One silence per boundary, decided from BOTH neighbours (so pauses never stack up).
    for index, unit in enumerate(infos):
        if index == 0:
            if unit["kind"] == "heading":
                cues[unit["first"]]["pause_before"] = heading_pause
            continue
        previous = infos[index - 1]
        if previous["kind"] == "heading":
            gap = heading_pause
        elif unit["kind"] == "heading":
            # When a checklist/list item is immediately followed by a display heading,
            # honour both semantics: it is the end of the list item AND the approach to
            # a heading. Use the longer configured silence rather than silently replacing
            # the user's list-item pause with the shorter heading pause.
            gap = heading_pause
            if previous["kind"] == "unmarked":
                gap = max(gap, unmarked_pause)
            if previous["chars"] >= long_chars:
                gap = max(gap, long_pause)
        else:
            gap = paragraph_pause
            # No extra pause when the sentence simply goes on (e.g. onto the next page).
            if previous["kind"] == "unmarked" and not unit["starts_lower"] and not previous["open_end"]:
                gap = max(gap, unmarked_pause)
            if previous["chars"] >= long_chars:
                gap = max(gap, long_pause)
        cues[previous["last"]]["pause_after"] = gap
    if infos and infos[-1]["kind"] == "heading":
        cues[infos[-1]["last"]]["pause_after"] = heading_pause
    return (chunks, pages, cues) if include_cues else (chunks, pages)


# --------------------------------------------------------------------------
# Isolated PDF workers. PyMuPDF is not called from Tk or Python worker threads.
# --------------------------------------------------------------------------
_PDF_EXECUTOR = None
_PDF_EXECUTOR_LOCK = threading.Lock()


def get_pdf_executor():
    """Create the small, spawn-based pool used for independent PDF operations."""
    global _PDF_EXECUTOR
    with _PDF_EXECUTOR_LOCK:
        if _PDF_EXECUTOR is None:
            context = multiprocessing.get_context("spawn")
            _PDF_EXECUTOR = ProcessPoolExecutor(max_workers=2, mp_context=context)
        return _PDF_EXECUTOR


def shutdown_pdf_workers():
    global _PDF_EXECUTOR
    with _PDF_EXECUTOR_LOCK:
        executor, _PDF_EXECUTOR = _PDF_EXECUTOR, None
    if executor is not None:
        try:
            executor.shutdown(wait=False, cancel_futures=True)
        except Exception:
            pass


class _PageRectInfo:
    def __init__(self, width, height):
        self.width = float(width)
        self.height = float(height)


class _PageInfo:
    def __init__(self, info):
        self.rect = _PageRectInfo(info["width"], info["height"])
        self.rotation = int(info.get("rotation", 0) or 0)


class PDFDocumentInfo:
    """Pickle-free metadata proxy; the GUI never owns a fitz.Document."""
    def __init__(self, metadata):
        self.pages = list(metadata.get("pages", []))
        self.toc = list(metadata.get("toc", []))

    def __len__(self):
        return len(self.pages)

    def load_page(self, page_number):
        return _PageInfo(self.pages[int(page_number)])

    def get_toc(self):
        return self.toc

    def close(self):
        return None


def pdf_worker_warmup():
    """Does nothing but start a PDF worker process and load PyMuPDF in it, so the first
    book does not make the window freeze while the worker starts."""
    import fitz  # noqa: F401
    return True


def pdf_metadata_worker(path):
    """Read only lightweight page geometry and the outline in a child process."""
    import fitz
    with fitz.open(path) as doc:
        if doc.is_encrypted:
            raise ValueError("This PDF is password-protected. Unlock it before opening it in Heshbil Reader.")
        pages = []
        for page in doc:
            rect = page.rect
            pages.append({"width": float(rect.width), "height": float(rect.height),
                          "rotation": int(getattr(page, "rotation", 0) or 0)})
        metadata = doc.metadata or {}
        return {"pages": pages, "toc": doc.get_toc(),
                "author": str(metadata.get("author") or "").strip()}


def pdf_render_page_worker(path, page_number, scale):
    """Render one page in an isolated process and return compressed PNG bytes."""
    import fitz
    with fitz.open(path) as doc:
        page = doc.load_page(int(page_number))
        pix = page.get_pixmap(matrix=fitz.Matrix(float(scale), float(scale)), alpha=False)
        return int(pix.width), int(pix.height), pix.tobytes("png")


def pdf_native_search_worker(path, query, limit=2000):
    """Return native PDF text-layer matches; called only inside a process."""
    import fitz
    hits = []
    with fitz.open(path) as doc:
        for page_number in range(len(doc)):
            page = doc.load_page(page_number)
            for rect in page.search_for(str(query)):
                hits.append((page_number, (float(rect.x0), float(rect.y0),
                                           float(rect.x1), float(rect.y1))))
                if len(hits) >= int(limit):
                    return hits
    return hits


def parse_tesseract_tsv(tsv_text, scale_x=1.0, scale_y=1.0):
    """Tesseract TSV -> word boxes (x0,y0,x1,y1,text,block,line,word) in PDF points."""
    words = []
    for row in str(tsv_text or "").splitlines()[1:]:
        parts = row.split("\t")
        if len(parts) < 12:
            continue
        try:
            level, block, par, line, word = (int(parts[i]) for i in (0, 2, 3, 4, 5))
            left, top, width, height = (float(parts[i]) for i in (6, 7, 8, 9))
            conf = float(parts[10])
        except ValueError:
            continue
        text = "\t".join(parts[11:]).strip()
        if level != 5 or not text or conf < 0:
            continue
        words.append((left * scale_x, top * scale_y, (left + width) * scale_x, (top + height) * scale_y,
                      text, block * 1000 + par, line, word))
    return words


def paddle_blocks_to_words(blocks, scale_x, scale_y, is_rtl=lambda text: False):
    """PaddleOCR text rows -> word boxes. Paddle gives one box per text row, so the row box
    is shared out between its words by character count (right to left for RTL rows)."""
    words = []
    for index, block in enumerate(blocks or []):
        box, text = block.get("box"), str(block.get("text") or "")
        tokens = text.split()
        if not box or not tokens:
            continue
        x0, y0, x1, y1 = (float(v) for v in box)
        width = x1 - x0
        total = sum(len(t) for t in tokens) + len(tokens) - 1
        rtl, cursor = bool(is_rtl(text)), 0
        for number, token in enumerate(tokens):
            a, b = cursor / total, (cursor + len(token)) / total
            cursor += len(token) + 1
            left, right = (x1 - b * width, x1 - a * width) if rtl else (x0 + a * width, x0 + b * width)
            words.append((left * scale_x, y0 * scale_y, right * scale_x, y1 * scale_y, token, index, index, number))
    return words


def paddle_page_words(pipeline, path, page_number, language):
    """Render one page and let an existing PaddleOCR pipeline find where its text rows are."""
    import fitz
    from PIL import Image
    from paddle_ocr_engine import _run_predict, _paddle_result_blocks, _rtl_for_text
    with fitz.open(str(path)) as doc:
        index = int(page_number)
        if index < 0 or index >= len(doc):
            raise IndexError(f"PDF page {index + 1} is outside this document.")
        page = doc.load_page(index)
        page_w, page_h = float(page.rect.width), float(page.rect.height)
        png = render_page_png(page, dpi=200, max_edge=3200)
    with Image.open(io.BytesIO(png)) as image:
        px_w, px_h = image.size
    blocks = _paddle_result_blocks(_run_predict(pipeline, png), language, source="position")
    words = paddle_blocks_to_words(blocks, page_w / max(1, px_w), page_h / max(1, px_h),
                                   lambda text: _rtl_for_text(text, language))
    return {"raw": words, "sorted": sorted(words, key=lambda w: (round(w[1] / 6), w[0])),
            "page_w": page_w, "page_h": page_h}


def paddle_position_server(connection, language, cache_dir):
    """Helper process: loads PaddleOCR once, then answers (id, pdf path, page) requests.
    Isolated from the window so a native Paddle problem can never take Heshbil down."""
    try:
        from paddle_ocr_engine import create_paddle_ocr
        pipeline = create_paddle_ocr(language, cache_dir, cpu_threads=2)
        connection.send(("ready",))
        while True:
            message = connection.recv()
            if message is None:
                break
            request_id, path, page_number = message
            try:
                connection.send(("ok", request_id, paddle_page_words(pipeline, path, page_number, language)))
            except Exception as exc:
                connection.send(("error", request_id, str(exc)))
    except (EOFError, OSError, KeyboardInterrupt):
        pass
    except BaseException as exc:
        try:
            connection.send(("fatal", str(exc)))
        except Exception:
            pass


class PaddlePositionClient:
    """Window-side handle of the Paddle helper process. request() returns a Future that is
    completed by pump() (called from the window's poll loop); nothing here blocks."""
    def __init__(self, language, cache_dir, spawn=None):
        self.language, self.cache_dir = language, str(cache_dir)
        self.process = self.connection = None
        self._futures, self._next_id = {}, 1
        self._spawn = spawn or self._default_spawn

    def _default_spawn(self):
        context = multiprocessing.get_context("spawn")
        parent, child = context.Pipe()
        process = context.Process(target=paddle_position_server,
                                  args=(child, self.language, self.cache_dir), daemon=True)
        process.start()
        child.close()
        return process, parent

    def _alive(self):
        return self.process is not None and self.process.is_alive()

    def request(self, path, page_number):
        from concurrent.futures import Future
        if not self._alive():
            self._fail_all("The PaddleOCR helper stopped.")
            self.process, self.connection = self._spawn()
        future = Future()
        request_id, self._next_id = self._next_id, self._next_id + 1
        self._futures[request_id] = future
        self.connection.send((request_id, str(path), int(page_number)))
        return future

    def _fail_all(self, message):
        for future in self._futures.values():
            if not future.done():
                future.set_exception(RuntimeError(message))
        self._futures = {}

    def pump(self):
        if self.connection is None:
            return
        try:
            while self.connection.poll():
                message = self.connection.recv()
                if message[0] == "ok" and message[1] in self._futures:
                    self._futures.pop(message[1]).set_result(message[2])
                elif message[0] == "error" and message[1] in self._futures:
                    self._futures.pop(message[1]).set_exception(RuntimeError(message[2]))
                elif message[0] == "fatal":
                    self._fail_all(f"PaddleOCR could not start: {message[1]}")
        except (EOFError, OSError):
            self._fail_all("The PaddleOCR helper stopped.")
        if self._futures and not self._alive():
            self._fail_all("The PaddleOCR helper stopped.")

    def close(self):
        try:
            if self.connection is not None:
                self.connection.send(None)
        except Exception:
            pass
        try:
            if self.process is not None and self.process.is_alive():
                self.process.join(timeout=1.5)
                if self.process.is_alive():
                    self.process.terminate()
        except Exception:
            pass
        self._fail_all("The PaddleOCR helper was closed.")
        self.process = self.connection = None


def pdf_ocr_words_worker(path, page_number, language, tesseract_cmd, tessdata_dir):
    """Where does each word of a SCANNED page sit? Renders the page and asks Tesseract
    for word boxes (read-only; only used to place the highlight, not for narration text).
    Coordinates are returned for the page as displayed."""
    import fitz
    from PIL import Image
    with fitz.open(str(path)) as doc:
        index = int(page_number)
        if index < 0 or index >= len(doc):
            raise IndexError(f"PDF page {index + 1} is outside this document.")
        page = doc.load_page(index)
        page_w, page_h = float(page.rect.width), float(page.rect.height)
        png = render_page_png(page, dpi=200, max_edge=3200)
    with Image.open(io.BytesIO(png)) as image:
        px_w, px_h = image.size
    command = [str(tesseract_cmd), "stdin", "stdout", "--tessdata-dir", str(tessdata_dir),
               "-l", str(language), "--oem", "1", "--psm", "3",
               "-c", "user_defined_dpi=200", "-c", "preserve_interword_spaces=1", "tsv"]
    env = os.environ.copy()
    env["OMP_THREAD_LIMIT"] = "2"          # leave CPU for the narration
    result = subprocess.run(command, input=png, capture_output=True, timeout=120, check=False, env=env,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if result.returncode != 0:
        raise RuntimeError((result.stderr or b"").decode("utf-8", errors="replace").strip()
                           or f"Tesseract exited with code {result.returncode}.")
    words = parse_tesseract_tsv((result.stdout or b"").decode("utf-8", errors="replace"),
                                page_w / max(1, px_w), page_h / max(1, px_h))
    return {"raw": words, "sorted": sorted(words, key=lambda w: (round(w[1] / 6), w[0])),
            "page_w": page_w, "page_h": page_h}


def pdf_page_words_worker(path, page_number):
    """Word boxes of one page (x0,y0,x1,y1,text,block,line,word), in the PDF's own
    order and in top-to-bottom order. Read-only; runs in the PDF worker process."""
    import fitz
    with fitz.open(str(path)) as doc:
        index = int(page_number)
        if index < 0 or index >= len(doc):
            raise IndexError(f"PDF page {index + 1} is outside this document.")
        page = doc.load_page(index)

        def pack(words):
            return [(float(w[0]), float(w[1]), float(w[2]), float(w[3]), str(w[4]),
                     int(w[5]), int(w[6]), int(w[7])) for w in words]
        raw = page.get_text("words", sort=False)
        try:
            ordered = page.get_text("words", sort=True)
        except Exception:
            ordered = raw
        return {"raw": pack(raw), "sorted": pack(ordered)}


def pdf_native_page_text_worker(path, page_number):
    """Re-extract one page's embedded PDF text, without running OCR.

    PyMuPDF remains isolated in the process pool, matching the app's other PDF
    operations. This is used by the user's explicit "Use Native PDF text" action.
    """
    import fitz
    with fitz.open(str(path)) as doc:
        index = int(page_number)
        if index < 0 or index >= len(doc):
            raise IndexError(f"PDF page {index + 1} is outside this document.")
        page = doc.load_page(index)
        try:
            words = page.get_text("words", sort=False)
        except Exception:
            words = None
        # Do not call _block_page_text directly here: that bypasses page
        # rotation normalization and the two-facing-pages spread detector.
        return _extract_native_page_text(page, unrotated=None, page_words=words)


def _send_worker_message(connection, kind, payload):
    try:
        connection.send((kind, payload))
        return True
    except (BrokenPipeError, EOFError, OSError):
        return False


def pdf_extract_process_worker(path, existing_page_texts, connection, cancel_event):
    """Cancellable full-document text extraction with page/phase progress."""
    global EXTRACT_NOTE
    try:
        import fitz
        existing = {int(n): str(t) for n, t in (existing_page_texts or []) if str(t).strip()}
        with fitz.open(path) as doc:
            total = len(doc)
            def progress(phase, done, count, page_number):
                _send_worker_message(connection, "progress", {
                    "phase": phase, "done": int(done), "total": int(count),
                    "page": int(page_number),
                })
            extracted = extract_pdf_page_texts(
                doc, progress_callback=progress, cancel_check=cancel_event.is_set,
                skip_pages=set(existing),
            )
            cancelled = bool(cancel_event.is_set())
            merged = dict(existing)
            merged.update({int(n): str(t) for n, t in extracted if str(t).strip()})
            result = {"pages": sorted(merged.items()), "note": EXTRACT_NOTE,
                      "complete": not cancelled,
                      "cancelled": cancelled, "page_count": total}
            _send_worker_message(connection, "result", result)
    except BaseException as exc:
        _send_worker_message(connection, "error", str(exc))
    finally:
        try:
            connection.close()
        except Exception:
            pass


def pdf_ocr_process_worker(path, page_numbers, language, engine, tesseract_cmd,
                           tessdata_dir, paddle_cache_dir, connection, cancel_event):
    """Run the selected OCR backend in a child process with an isolated PDF handle."""
    recognized, page_errors, page_diagnostics = [], [], []
    completed = 0
    cancelled = False
    fatal_error = ""
    try:
        import fitz
        paddle_pipeline = None
        if engine == "paddle":
            if cancel_event.is_set():
                cancelled = True
            else:
                _send_worker_message(connection, "progress", {
                    "phase": "loading_model", "completed": 0,
                    "total": len(page_numbers), "recognized": 0, "page": 0,
                })
                from paddle_ocr_engine import create_paddle_ocr, recognize_image_png_detailed
                paddle_pipeline = create_paddle_ocr(language, paddle_cache_dir, cpu_threads=max(1, min(4, os.cpu_count() or 4)))
        elif engine != "tesseract":
            raise OCRError(f"Unknown OCR engine: {engine}")

        with fitz.open(path) as doc:
            for position, page_number in enumerate(page_numbers, 1):
                if cancel_event.is_set():
                    cancelled = True
                    break
                page_text = ""
                page_diagnostic = None
                page_error = ""
                _send_worker_message(connection, "progress", {
                    "phase": "recognizing_page", "completed": completed,
                    "total": len(page_numbers), "recognized": len(recognized),
                    "page": int(page_number),
                })
                try:
                    page = doc.load_page(int(page_number))
                    if engine == "paddle":
                        # Fast profile: 240 DPI and a 3200px edge cap reduce PNG
                        # rendering/encoding cost. Paddle's detector then downsizes
                        # to 1024px (one pass for normal pages).
                        rect = page.rect
                        scale = 240.0 / 72.0
                        longest = max(float(rect.width), float(rect.height), 1.0)
                        if longest * scale > 3200:
                            scale = 3200.0 / longest
                        pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale),
                                              colorspace=fitz.csRGB, alpha=False, annots=False)
                        page_png = pix.tobytes("png")
                        page_text, page_diagnostic = recognize_image_png_detailed(
                            page_png, paddle_pipeline, language,
                            diagnostics_dir=str(Path(paddle_cache_dir).parent / "paddle_diagnostics"),
                            page_number=int(page_number) + 1,
                        )
                        if page_diagnostic is not None:
                            page_diagnostic["page_points"] = [float(rect.width), float(rect.height)]
                            page_diagnostics.append(page_diagnostic)
                    else:
                        page_text = recognize_pdf_page(page, language, tesseract_cmd,
                                                       tessdata_dir, dpi=300)
                    if page_text and len(page_text.strip()) >= 2:
                        recognized.append((int(page_number), page_text))
                except Exception as exc:
                    page_error = str(exc)
                    page_errors.append((int(page_number), page_error))
                completed = position
                # Send each finished page immediately. If a native Paddle call
                # hangs and the parent must terminate the child, completed
                # pages have already crossed the pipe and can still be cached.
                _send_worker_message(connection, "page_result", {
                    "page": int(page_number), "text": page_text,
                    "diagnostic": page_diagnostic, "error": page_error,
                    "completed": completed, "total": len(page_numbers),
                    "recognized": len(recognized),
                })
                _send_worker_message(connection, "progress", {
                    "phase": "recognizing", "completed": completed,
                    "total": len(page_numbers), "recognized": len(recognized),
                    "page": int(page_number),
                })
            cancelled = cancelled or cancel_event.is_set()
    except BaseException as exc:
        fatal_error = str(exc)
    _send_worker_message(connection, "result", {
        "recognized": recognized, "page_errors": page_errors,
        "page_diagnostics": page_diagnostics,
        "completed": completed, "total": len(page_numbers),
        "cancelled": cancelled, "fatal_error": fatal_error,
    })
    try:
        connection.close()
    except Exception:
        pass


def _set_current_process_low_priority():
    """Keep background OCR below interactive audio work without extra dependencies."""
    try:
        os.environ.setdefault("OMP_NUM_THREADS", "1")
        os.environ.setdefault("OMP_THREAD_LIMIT", "1")
        if os.name == "nt":
            import ctypes
            # BELOW_NORMAL_PRIORITY_CLASS: lower scheduling priority than the GUI/audio process.
            ctypes.windll.kernel32.SetPriorityClass(ctypes.windll.kernel32.GetCurrentProcess(), 0x00004000)
        else:
            try:
                os.nice(10)
            except (AttributeError, OSError):
                pass
    except Exception:
        pass


def pdf_ocr_background_worker(path, engine, language, tesseract_cmd,
                              tessdata_dir, paddle_cache_dir, connection):
    """Persistent, low-priority OCR worker. Loads its engine once and accepts one page at a time."""
    doc = None
    try:
        _set_current_process_low_priority()
        import fitz
        doc = fitz.open(path)
        pipeline = None
        started = time.monotonic()
        if engine == "paddle":
            from paddle_ocr_engine import create_paddle_ocr, recognize_image_png_detailed
            pipeline = create_paddle_ocr(
                language, paddle_cache_dir, cpu_threads=AUTO_OCR_CPU_THREADS
            )
        elif engine == "tesseract":
            check_ocr_support(language, tessdata_dir, tesseract_cmd)
        else:
            raise OCRError(f"Unknown OCR engine: {engine}")
        _send_worker_message(connection, "ready", {
            "engine": engine, "language": language,
            "model_initialization_seconds": round(time.monotonic() - started, 3),
        })

        while True:
            try:
                if not connection.poll(0.25):
                    continue
                command = connection.recv()
            except (EOFError, OSError):
                break
            if not isinstance(command, dict):
                continue
            operation = command.get("op")
            if operation == "shutdown":
                break
            if operation != "ocr_page":
                continue
            page_number = int(command.get("page", -1))
            started = time.monotonic()
            text, diagnostic, error = "", None, ""
            _send_worker_message(connection, "page_started", {"page": page_number})
            try:
                if page_number < 0 or page_number >= len(doc):
                    raise OCRError(f"PDF page {page_number + 1} is outside the document.")
                page = doc.load_page(page_number)
                if engine == "paddle":
                    rect = page.rect
                    scale = 240.0 / 72.0
                    longest = max(float(rect.width), float(rect.height), 1.0)
                    if longest * scale > 3200:
                        scale = 3200.0 / longest
                    pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale),
                                          colorspace=fitz.csRGB, alpha=False, annots=False)
                    page_png = pix.tobytes("png")
                    text, diagnostic = recognize_image_png_detailed(
                        page_png, pipeline, language,
                        diagnostics_dir=str(Path(paddle_cache_dir).parent / "paddle_diagnostics"),
                        page_number=page_number + 1,
                    )
                    if diagnostic is not None:
                        diagnostic["page_points"] = [float(rect.width), float(rect.height)]
                else:
                    text = recognize_pdf_page(page, language, tesseract_cmd, tessdata_dir, dpi=300)
            except Exception as exc:
                error = str(exc)
            _send_worker_message(connection, "page_result", {
                "page": page_number, "text": text, "diagnostic": diagnostic,
                "error": error, "elapsed_seconds": round(time.monotonic() - started, 3),
            })
    except BaseException as exc:
        _send_worker_message(connection, "fatal", {"error": str(exc)})
    finally:
        try:
            if doc is not None:
                doc.close()
        except Exception:
            pass
        try:
            connection.close()
        except Exception:
            pass


def start_persistent_ocr_worker(path, engine, language, tesseract_cmd,
                                tessdata_dir, paddle_cache_dir):
    """Start one spawn-safe OCR process and keep its model alive for the reading session."""
    context = multiprocessing.get_context("spawn")
    parent, child = context.Pipe(duplex=True)
    process = context.Process(
        target=pdf_ocr_background_worker,
        args=(str(path), str(engine), str(language), str(tesseract_cmd or ""),
              str(tessdata_dir), str(paddle_cache_dir), child),
        name="Heshbil-Background-OCR", daemon=True,
    )
    process.start()
    child.close()
    task = {
        "process": process, "connection": parent, "engine": engine,
        "language": language, "ready": False, "busy_page": None,
        "last_message": time.monotonic(), "shutdown_requested_at": None,
        "terminate_sent_at": None, "fatal_error": None,
    }
    return task


def set_process_priority(process, idle=False):
    """Adjust a live OCR process between BELOW_NORMAL and IDLE priority on Windows."""
    try:
        if os.name == "nt" and process is not None and process.pid:
            import ctypes
            handle = ctypes.windll.kernel32.OpenProcess(0x0200 | 0x0400, False, int(process.pid))
            if handle:
                try:
                    priority = 0x00000040 if idle else 0x00004000  # IDLE / BELOW_NORMAL
                    ctypes.windll.kernel32.SetPriorityClass(handle, priority)
                finally:
                    ctypes.windll.kernel32.CloseHandle(handle)
    except Exception:
        pass


OCR_CANCEL_GRACE_SECONDS = 2.5
OCR_TERMINATE_GRACE_SECONDS = 1.0


def ocr_worker_cancel_action(task, now=None):
    """Return terminate/kill when an OCR worker ignores a graceful cancel request."""
    requested_at = task.get("cancel_requested_at")
    if requested_at is None:
        return None
    now = time.monotonic() if now is None else float(now)
    if not task.get("terminate_sent"):
        return "terminate" if now - float(requested_at) >= OCR_CANCEL_GRACE_SECONDS else None
    if not task.get("kill_sent"):
        sent_at = float(task.get("terminate_sent_at", now))
        return "kill" if now - sent_at >= OCR_TERMINATE_GRACE_SECONDS else None
    return None


def start_cancellable_process(target, args=(), name="Heshbil-PDF-task"):
    """Launch a spawn-safe child process with an event and one-way result pipe."""
    context = multiprocessing.get_context("spawn")
    receive, send = context.Pipe(duplex=False)
    cancel_event = context.Event()
    process = context.Process(target=target, args=tuple(args) + (send, cancel_event),
                              name=name, daemon=True)
    process.start()
    send.close()
    return {"process": process, "connection": receive, "cancel_event": cancel_event,
            "result": None, "error": None}


def display_text(para):
    """Hard-wrapped TXT paragraphs (many short lines) are shown as flowing text;
    short-line text such as poetry keeps its line breaks."""
    lines = [ln for ln in para.split("\n") if ln.strip()]
    if len(lines) > 1 and sum(len(ln) for ln in lines) / len(lines) >= 40:
        return re.sub(r"\s*\n\s*", " ", para)
    return para


DROP_BOOK_EXTENSIONS = (".pdf", ".epub", ".txt", ".docx")
DROP_MAX_FILES = 500


def collect_dropped_book_paths(raw_paths, limit=DROP_MAX_FILES):
    """Turn whatever Explorer dropped into a de-duplicated list of book files.

    Accepts files and folders (folders are searched recursively).  Returns
    (book_paths, ignored_count, truncated).  Nothing is read or modified.
    """
    found, seen, ignored, truncated = [], set(), 0, False

    def add(path_text):
        nonlocal truncated, ignored
        name = os.path.basename(path_text)
        if name.startswith("~$") or Path(path_text).suffix.lower() not in DROP_BOOK_EXTENSIONS:
            ignored += 1
            return
        key = os.path.normcase(os.path.abspath(path_text))
        if key in seen:
            return
        if len(found) >= limit:
            truncated = True
            return
        seen.add(key)
        found.append(path_text)

    for raw in raw_paths or ():
        try:
            text = str(raw).strip().strip('"')
            if not text:
                continue
            path = Path(text).expanduser()
            if path.is_dir():
                for folder, dirs, files in os.walk(str(path)):
                    dirs[:] = sorted(d for d in dirs if not d.startswith("."))
                    for name in sorted(files, key=str.casefold):
                        if not name.startswith("."):
                            add(os.path.join(folder, name))
            elif path.is_file():
                add(str(path))
            else:
                ignored += 1
        except (OSError, TypeError, ValueError):
            ignored += 1
    return found, ignored, truncated


class TkinterFileDropTarget:
    """Native Windows Explorer file drops through TkDND/OLE.

    Use the documented generic <<Drop>> event, while accepting both the
    portable DND_FILES type and Windows' native CF_HDROP file-list format.
    No ctypes window-procedure callbacks are used.
    """

    def __init__(self, root, callback):
        self.root = root
        self.callback = callback
        self._registered = {}
        self._map_binding_id = None
        self.errors = []
        self._reader = getattr(callback, "__self__", None)
        self.ready_status = "Drag & Drop ready — release book files or folders to add them to My Library."
        self._drop_types = tuple(
            value for value in dict.fromkeys((DND_FILES, CF_HDROP)) if value
        )

    def install(self):
        if sys.platform != "win32":
            return 0
        if TkinterDnD is None or not self._drop_types:
            raise RuntimeError(
                "TkinterDnD support is not installed in this Python environment. "
                "Run INSTALL_DRAG_DROP.bat from the Heshbil folder."
            )
        if not hasattr(self.root, "drop_target_register"):
            raise RuntimeError(
                "The main Tk window was not created with TkinterDnD.Tk(). "
                "Close Heshbil and start it using the updated app.py."
            )

        self._register_tree(self.root)
        if self.root not in self._registered:
            detail = self.errors[0] if self.errors else "unknown TkDND registration error"
            raise RuntimeError(f"Windows could not register Heshbil as a drop target: {detail}")

        # Watch for dialogs and preview windows created after startup.
        try:
            self._map_binding_id = self.root.bind_all("<Map>", self._on_map, add="+")
        except Exception as exc:
            self.errors.append(f"Map watcher: {exc}")

        return len(self._registered)

    def _on_map(self, event):
        try:
            self.root.after_idle(self._register_tree, event.widget)
        except Exception:
            pass

    def _set_drag_status(self, message):
        try:
            if self._reader is not None and getattr(self._reader, "status", None) is not None:
                self._reader.status.config(text=message)
        except Exception:
            pass

    def _register_tree(self, widget):
        """Register each live Tk widget; keep per-widget errors for diagnosis."""
        if widget not in self._registered:
            try:
                # CF_HDROP is the native Windows Explorer file-list format.
                # DND_FILES remains included for tkdnd's portable abstraction.
                widget.drop_target_register(*self._drop_types)
                widget.dnd_bind("<<DropEnter>>", self._on_drop_enter)
                widget.dnd_bind("<<DropPosition>>", self._on_drop_position)
                widget.dnd_bind("<<DropLeave>>", self._on_drop_leave)
                # <<Drop>> is the documented event for any accepted data type.
                widget.dnd_bind("<<Drop>>", self._on_drop)
                self._registered[widget] = True
            except Exception as exc:
                try:
                    widget_name = str(widget)
                except Exception:
                    widget_name = type(widget).__name__
                self.errors.append(f"{widget_name}: {exc}")

        try:
            children = widget.winfo_children()
        except Exception:
            children = ()
        for child in children:
            self._register_tree(child)

    def _on_drop_enter(self, event):
        self._set_drag_status("Release to add these books to My Library.")
        return DND_COPY

    def _on_drop_position(self, event):
        return DND_COPY

    def _on_drop_leave(self, event):
        self._set_drag_status(self.ready_status)

    def _on_drop(self, event):
        """Parse Tcl's file list and queue the normal import on Tk's event loop."""
        paths = []
        raw_data = getattr(event, "data", "")
        try:
            if isinstance(raw_data, (tuple, list)):
                paths = [str(item) for item in raw_data]
            elif raw_data:
                paths = [str(item) for item in self.root.tk.splitlist(raw_data)]
        except Exception as exc:
            self.errors.append(f"Drop payload parse: {exc}")
            if isinstance(raw_data, str) and raw_data.strip():
                paths = [raw_data.strip().strip("{}").strip('"')]

        if paths:
            self._set_drag_status(f"Received {len(paths)} dropped item(s) — checking books…")
            try:
                self.root.after_idle(self.callback, paths)
            except Exception as exc:
                self.errors.append(f"Queue import: {exc}")
        else:
            self._set_drag_status("Windows delivered an empty file list. Try a PDF from a normal folder.")
        return DND_COPY

    def close(self):
        for widget in reversed(list(self._registered)):
            try:
                widget.drop_target_unregister()
            except Exception:
                pass
        self._registered.clear()


class Reader:
    def __init__(self, root):
        self.root = root
        root.title(f"Heshbil Reader V{VERSION} — Desktop")
        root.geometry("1200x850"); root.minsize(850, 600)
        self.settings = load_settings()
        self.theme = normalize_theme(self.settings.get("theme"), bool(self.settings.get("dark", False)))
        self.pdf_theme_default = normalize_pdf_theme_mode(
            self.settings.get("pdf_theme_default", PDF_THEME_DEFAULT), PDF_THEME_DEFAULT)
        self.style = ttk.Style(root); self.base_theme = self.style.theme_use()
        root.configure(bg=LIGHT["bg"])
        self.books = load_library()
        if migrate_library(self.books):
            save_library(self.books)
        self.shown = []; self.book = None
        # view settings (remembered between runs)
        self.text_size = self._clamp_int(self.settings.get("text_size", 12), 8, 40, 12)
        self.text_font = str(self.settings.get("text_font", "Segoe UI"))
        self.line_gap = self.settings.get("line_gap", "Normal")
        if self.line_gap not in LINE_GAPS:
            self.line_gap = "Normal"
        try:
            self.pdf_zoom = max(0.4, min(3.0, float(self.settings.get("pdf_zoom", 1.0))))
        except (TypeError, ValueError):
            self.pdf_zoom = 1.0
        self.voice_key = self.settings.get("voice", DEFAULT_CHARACTER)
        if self.voice_key not in {c["key"] for c in CHARACTERS}:
            self.voice_key = DEFAULT_CHARACTER
        # Reading highlight on the PDF (optional; remembered between sessions)
        self.read_highlight_on = bool(self.settings.get("read_highlight", True))
        self._read_hl = None          # {"page": int, "rects": [(x0,y0,x1,y1)] in displayed-page points}
        self._hl_last_piece = None    # (paragraph, start, length) of the sentence being spoken
        self._hl_shown_piece = None   # the sentence that is highlighted on screen right now
        self._hl_drawn_sig = None     # exactly what is drawn (page, boxes, zoom, theme)
        self._hl_cache = {}           # (pdf signature, page) -> word index
        self._hl_pending = {}         # (pdf signature, page) -> future reading that page's words
        self._hl_ocr_gave_up = set()  # pages where no OCR word positions can be had
        self._hl_tess = None          # Tesseract command for OCR word positions (None = not checked yet)
        self._hl_paddle_ok = None     # PaddleOCR installed? (None = not checked yet)
        self._hl_paddle = None        # helper-process client (started on first use)
        self._hl_paddle_asked = False
        self._export_active = False   # an audiobook export is running (live narration is blocked meanwhile)
        self._export_window = None
        self._user_scroll_at = float("-inf")    # last time the USER scrolled the PDF (never)
        self._hl_scrolled_key = None  # highlight we already scrolled to
        self._hl_last_auto_scroll = float("-inf")
        self._hl_poll_job = None
        self._hl_hint = {}            # page -> where the last sentence ended
        self._hl_photos = []          # keep PhotoImage references alive
        self._hl_notice_pages = set()
        self.edge_audio_mode = self.settings.get("edge_audio_mode", "stream")
        if self.edge_audio_mode not in ("stream", "cache"):
            self.edge_audio_mode = "stream"
        self.kokoro_busy = False; self.kokoro_broken = False; self._kokoro_warned = False
        self.show_library = bool(self.settings.get("show_library", True))
        self.show_controls = bool(self.settings.get("show_controls", True))
        self.show_now = bool(self.settings.get("show_now", False))  # the yellow box is hidden by default
        self.focus_mode = False
        self.speed_pct = self._clamp_int(self.settings.get("speed_pct", 100), MIN_SPEED_PCT, MAX_SPEED_PCT, 100)
        # Smart Reading pauses apply to PDF narration only in this first step.
        # Timing lives in the user's normal settings file; no OCR reprocessing
        # or model changes are needed when these values are adjusted.
        self.smart_pauses_enabled = bool(self.settings.get("smart_pauses_enabled", True))
        self.paragraph_pause_seconds = _safe_pause(
            self.settings.get("paragraph_pause_seconds", 0.7), default=0.7)
        self.heading_pause_seconds = _safe_pause(
            self.settings.get("heading_pause_seconds", 0.7), default=0.7)
        # Pause after short lines without ending punctuation (lists, titles, captions) and an
        # extra pause after long paragraphs. 0 turns the feature off (old behaviour).
        self.unmarked_pause_seconds = _safe_pause(
            self.settings.get("unmarked_pause_seconds", 0.6), default=0.6)
        self.long_pause_seconds = _safe_pause(
            self.settings.get("long_pause_seconds", 0.8), default=0.8)
        self.long_paragraph_chars = self._clamp_int(
            self.settings.get("long_paragraph_chars", 600), 150, 5000, 600)
        self.engine_power = self.settings.get("engine_power", DEFAULT_ENGINE_POWER)
        if self.engine_power not in ENGINE_POWER:
            self.engine_power = DEFAULT_ENGINE_POWER
        _KPROC.threads, _KPROC.eco = ENGINE_POWER[self.engine_power]
        self.voice_model = self.settings.get("voice_model", "standard")
        if self.voice_model not in KOKORO_MODELS:
            self.voice_model = "standard"
        self.kokoro_method = self.settings.get("kokoro_method", "engine")
        if self.kokoro_method not in ("engine", "stream"):
            self.kokoro_method = "engine"
        self.kokoro_device = self.settings.get("kokoro_device", "cpu")
        if self.kokoro_device not in ("cpu", "dml"):
            self.kokoro_device = "cpu"
        self.ocr_language = self.settings.get("ocr_language", "fas+eng")
        if self.ocr_language not in OCR_LANGUAGES:
            self.ocr_language = "fas+eng"
        self.ocr_engine = self.settings.get("ocr_engine", DEFAULT_OCR_ENGINE)
        if self.ocr_engine not in OCR_ENGINES:
            self.ocr_engine = DEFAULT_OCR_ENGINE
        self.ocr_tesseract_cmd = str(self.settings.get("tesseract_cmd", "") or "")
        self.ocr_busy = False
        self.ocr_cancel_event = None
        self.ocr_process_task = None
        self.ocr_poll_job = None
        self.ocr_context = None
        self.ocr_token = 0
        self.ocr_cancel_requested_at = None
        self.ocr_dialog = None
        self.ocr_progress_label = None
        self.ocr_progress_bar = None
        # Playback-triggered, one-page-ahead OCR state. The worker persists for
        # a reading session so Paddle models are initialized only once.
        self.auto_ocr_task = None
        self.auto_ocr_label = None
        self.auto_ocr_engine = self.ocr_engine
        self.auto_ocr_language = self.ocr_language
        self.auto_ocr_pdf_path = None
        self.auto_ocr_book_id = None
        self.auto_ocr_active_page = None
        self.auto_ocr_next_page = None
        self.auto_ocr_last_current_page = None
        self.auto_ocr_attempted_pages = set()
        self._force_ocr_replace_pages = set()  # pages the user reset to OCR text
        self.auto_ocr_prefetched_pages = set()
        self.auto_ocr_shutdown_requested_at = None
        self.pdf_live_session = False
        self.pdf_live_global_indices = []
        self.auto_ocr_page_indices = {}
        if self.kokoro_device == "dml" and not kokoro_gpu_runtime_installed():
            # A removed/missing optional runtime must never block the known-good CPU path.
            self.kokoro_device = "cpu"
            self.settings["kokoro_device"] = "cpu"
            save_settings(self.settings)
        _KPROC.provider = self.kokoro_device
        set_kokoro_quality(self.voice_model)
        # PDF view state. `pdf` is metadata only; a fitz.Document is never
        # held by the GUI or shared with any Python thread.
        self.pdf = None; self.pdf_path = None; self.pdf_page = 0; self.pdf_photo = None
        self.pdf_signature = None
        self.pdf_page_texts = {}
        self._pdf_narration_cache_fingerprint = None
        self._pdf_narration_cue_signature = None
        self.pdf_cache_complete = True
        self.pdf_extract_busy = False
        self.pdf_extract_task = None
        self.pdf_extract_token = 0
        self.pdf_extract_poll_job = None
        self._render_key = None; self._render_job = None
        self._render_future = None; self._render_poll_job = None; self._render_token = 0
        self._render_pending_key = None; self._render_context = None
        self._render_cache = BoundedRenderCache()
        self.pdf_origin = (10, 12); self.pdf_scale = 1.0
        # text view state
        self.full_text = ""; self.paragraphs = []; self.text_page_starts = [0]; self.page_index = 0
        self.toc = []  # (title, "page"|"para", target, level)
        self._scroll_job = None; self.loading_text = False
        # playback state
        self.segment_index = 0; self.playing = False; self.paused = False
        self.session = None; self.preview = False; self.played_para = None
        self._pending_error = None; self._speed_job = None; self._box_para = None; self._box_key = None
        self.segment_pages = None; self.segment_cues = []; self.last_synced_page = None
        self.sleep_deadline = None; self.sleep_expired = False; self._poll_ticks = 0
        # find state
        self.find_hits = []; self.find_pos = -1; self.find_query = ""
        self.find_token = 0; self.find_marks = {}
        self._find_future = None; self._find_poll_job = None
        try:
            if PLAYLOG.exists() and PLAYLOG.stat().st_size > 300000:
                PLAYLOG.unlink()
        except Exception:
            pass
        self.file_drop_target = None
        self.build_ui(); self.apply_theme(); self.apply_text_style(); self.apply_layout(); self.refresh_library()
        self.bind_keys()
        root.after(100, self.poll_audio)
        self._warmup_future = None
        self._warmup_started = time.monotonic()
        try:
            self._warmup_future = get_pdf_executor().submit(pdf_worker_warmup)
        except Exception as exc:
            log_play(f"PDF worker warm-up could not start: {exc}")
        root.after(300, self._reopen_last_when_ready)
        root.after(800, self._topmost_check)
        root.bind("<FocusOut>", self._topmost_check, add="+")
        # Register native Windows Explorer drag-and-drop after Tk has created
        # all library/viewer child windows. This uses the Windows shell API and
        # does not add a Python package or external runtime dependency.
        if sys.platform == "win32":
            root.after(600, self._enable_windows_file_drop)
        if LIBRARY_WARNING:
            root.after(600, lambda: messagebox.showwarning(APP, LIBRARY_WARNING))

    @staticmethod
    def _clamp_int(value, lo, hi, default):
        try:
            return max(lo, min(hi, int(value)))
        except (TypeError, ValueError):
            return default

    # ------------------------------------------------------------------ UI
    def build_ui(self):
        self.root.columnconfigure(0, weight=1); self.root.rowconfigure(2, weight=1)
        header = self.header_frame = ttk.Frame(self.root, padding=(14, 9, 14, 6)); header.grid(row=0, column=0, sticky="ew")
        header.columnconfigure(1, weight=1)
        ttk.Label(header, text="Heshbil Reader", font=("Segoe UI", 21, "bold"),
                  style="Head.TLabel").grid(row=0, column=0, sticky="w")
        ttk.Label(header, text="YOUR PERSONAL AUDIOBOOK LIBRARY",
                  style="Muted.TLabel").grid(row=0, column=1, sticky="w", padx=16)
        self.theme_btn = ttk.Button(header, text="☾ Dark mode", command=self.toggle_dark)
        self.theme_btn.grid(row=0, column=2, padx=(0, 6))
        # A compact, explicit toggle lives beside the app theme control so the
        # PDF appearance setting is easy to find and is not mistaken for a checkbox.
        self.pdf_theme_btn = ttk.Button(
            header, text="PDF: —", command=self.on_pdf_theme_button)
        self.pdf_theme_btn.grid(row=0, column=3, padx=(0, 6))
        self.tools_menu = tk.Menu(self.root, tearoff=0, postcommand=self._refresh_tools_menu)
        self.tools_btn = ttk.Menubutton(header, text="⚙ Tools", menu=self.tools_menu)
        self.tools_btn.grid(row=0, column=4, padx=(0, 6))
        ttk.Button(header, text="− Remove book", command=self.remove_book).grid(row=0, column=5, padx=(0, 6))
        ttk.Button(header, text="+ Add book", command=self.add_book).grid(row=0, column=6)

        ctl = self.ctl_frame = ttk.LabelFrame(self.root, text="PLAYBACK & PAGE CONTROLS", padding=8)
        ctl.grid(row=1, column=0, sticky="ew", padx=14, pady=(0, 8))
        r1 = ttk.Frame(ctl); r1.pack(fill="x")
        self.prev_btn = ttk.Button(r1, text="◀ Previous page", command=self.previous_page, state="disabled"); self.prev_btn.pack(side="left", padx=3)
        ttk.Label(r1, text="Page", font=("Segoe UI", 10, "bold")).pack(side="left", padx=(8, 4))
        self.page_var = tk.StringVar(value="—")
        self.page_entry = ttk.Entry(r1, textvariable=self.page_var, width=6, justify="center", font=("Segoe UI", 10, "bold"))
        self.page_entry.pack(side="left")
        self.page_entry.bind("<Return>", lambda e: self.go_to_typed_page())
        self.page_entry.bind("<KP_Enter>", lambda e: self.go_to_typed_page())
        self.page_entry.bind("<FocusIn>", lambda e: self.page_entry.after_idle(lambda: self.page_entry.select_range(0, tk.END)))
        self.page_entry.bind("<Escape>", lambda e: (self.update_page_label(), self.root.focus_set()))
        self.page_total_label = ttk.Label(r1, text="of —", font=("Segoe UI", 10, "bold")); self.page_total_label.pack(side="left", padx=(5, 4))
        ttk.Button(r1, text="Go", width=4, command=self.go_to_typed_page).pack(side="left", padx=(0, 6))
        ttk.Button(r1, text="▦ All pages", command=self.show_page_chooser).pack(side="left", padx=(0, 6))
        self.next_btn = ttk.Button(r1, text="Next page ▶", command=self.next_page, state="disabled"); self.next_btn.pack(side="left", padx=3)
        ttk.Separator(r1, orient="vertical").pack(side="left", fill="y", padx=8)
        ttk.Button(r1, text="↶ Back 7 sec", command=lambda: self.seek(-7)).pack(side="left", padx=3)
        ttk.Button(r1, text="Forward 7 sec ↷", command=lambda: self.seek(7)).pack(side="left", padx=3)
        r1b = ttk.Frame(ctl); r1b.pack(fill="x", pady=(7, 0))
        self.play_btn = ttk.Button(r1b, text="▶ Play from this page", command=self.play_from_here); self.play_btn.pack(side="left", padx=3)
        self.start_btn = ttk.Button(r1b, text="⏮ From beginning", command=self.play_from_start); self.start_btn.pack(side="left", padx=3)
        self.pause_btn = ttk.Button(r1b, text="Ⅱ Pause", command=self.toggle_pause_resume); self.pause_btn.pack(side="left", padx=3)
        self.resume_btn = ttk.Button(r1b, text="↪ Resume saved", command=self.resume_saved); self.resume_btn.pack(side="left", padx=3)
        ttk.Button(r1b, text="■ Stop", command=self.stop).pack(side="left", padx=3)
        ttk.Separator(r1b, orient="vertical").pack(side="left", fill="y", padx=8)
        ttk.Label(r1b, text="Voice").pack(side="left", padx=(0, 4))
        self.voice_var = tk.StringVar(value=character_by_key(self.voice_key)["label"])
        self.voice_combo = ttk.Combobox(r1b, textvariable=self.voice_var, values=[c["label"] for c in CHARACTERS],
                                        width=24, state="readonly")
        self.voice_combo.pack(side="left")
        self.voice_combo.bind("<<ComboboxSelected>>", self.on_voice_selected)
        ttk.Button(r1b, text="▶ Preview", command=self.preview_voice).pack(side="left", padx=(4, 0))
        self.hl_var = tk.BooleanVar(value=self.read_highlight_on)
        ttk.Checkbutton(r1b, text="Highlight on PDF", variable=self.hl_var,
                        command=self.toggle_reading_highlight).pack(side="left", padx=(10, 0))
        r2 = ttk.Frame(ctl); r2.pack(fill="x", pady=(7, 0))
        ttk.Label(r2, text="Speed").pack(side="left")
        self.speed_scale = tk.DoubleVar(value=self.speed_pct)
        ttk.Scale(r2, from_=MIN_SPEED_PCT, to=MAX_SPEED_PCT, variable=self.speed_scale,
                  command=self.on_speed_slide, length=150).pack(side="left", padx=(6, 4))
        self.speed_text = tk.StringVar(value=str(self.speed_pct))
        self.speed_entry = ttk.Entry(r2, textvariable=self.speed_text, width=5, justify="center")
        self.speed_entry.pack(side="left")
        self.speed_entry.bind("<Return>", lambda e: self.on_speed_entry(focus_away=True))
        self.speed_entry.bind("<KP_Enter>", lambda e: self.on_speed_entry(focus_away=True))
        self.speed_entry.bind("<FocusOut>", lambda e: self.on_speed_entry())
        ttk.Label(r2, text="%").pack(side="left", padx=(2, 4))
        ttk.Button(r2, text="100%", width=5, command=lambda: self.set_speed_pct(100)).pack(side="left", padx=(0, 16))
        ttk.Label(r2, text="Volume").pack(side="left")
        self.volume = tk.DoubleVar(value=.8)
        ttk.Scale(r2, from_=0, to=1, variable=self.volume, command=self.set_volume, length=150).pack(side="left", padx=6)
        self.vol_label = ttk.Label(r2, text="80%"); self.vol_label.pack(side="left")
        ttk.Label(r2, text="Sleep timer").pack(side="left", padx=(18, 0))
        self.sleep_var = tk.StringVar(value="Off")
        self.sleep_combo = ttk.Combobox(r2, textvariable=self.sleep_var, values=SLEEP_CHOICES, width=7, state="readonly")
        self.sleep_combo.pack(side="left", padx=(5, 4))
        self.sleep_combo.bind("<<ComboboxSelected>>", self.on_sleep_selected)
        self.sleep_label = ttk.Label(r2, text="", style="Muted.TLabel"); self.sleep_label.pack(side="left")
        self.status = ttk.Label(r2, text="Ready — add a book to begin.", style="Muted.TLabel"); self.status.pack(side="right")
        self.pdf_extract_cancel_btn = ttk.Button(r2, text="Cancel text prep", command=self.cancel_pdf_extraction)
        self.pdf_extract_cancel_btn.pack(side="right", padx=(0, 8)); self.pdf_extract_cancel_btn.pack_forget()
        self.live_label = ttk.Label(r2, text="", style="Muted.TLabel"); self.live_label.pack(side="right", padx=(0, 12))
        self.auto_ocr_label = ttk.Label(r2, text="", style="Muted.TLabel")
        self.auto_ocr_label.pack(side="right", padx=(0, 10))
        r3 = ttk.LabelFrame(ctl, text="NOW READING (what the narrator is saying)", padding=6)
        self.now_frame = r3  # shown/hidden by apply_layout()
        now_head_row = ttk.Frame(r3)
        now_head_row.pack(fill="x")
        self.now_head = ttk.Label(now_head_row, text="Nothing playing yet.", font=("Segoe UI", 10, "bold"), style="Head.TLabel")
        self.now_head.pack(side="left", anchor="w", fill="x", expand=True)
        # A compact, plain-text status for the source currently feeding
        # narration on the visible PDF page. No badge frame or colour block.
        self.page_source_label = ttk.Label(
            now_head_row, text="No text available", font=("Segoe UI", 8),
            style="Muted.TLabel", anchor="e"
        )
        self.page_source_label.pack(side="right", padx=(8, 0), anchor="e")
        self.now_text = tk.Text(r3, height=3, wrap="word", font=("Segoe UI", 11), bg=LIGHT["now_bg"], relief="flat")
        self.now_text.pack(fill="x", pady=(3, 0))
        self.now_text.configure(state="disabled")
        r3_actions = ttk.Frame(r3)
        r3_actions.pack(fill="x", pady=(4, 0))
        ttk.Button(r3_actions, text="OCR / re-OCR this page", command=self.ocr_current_pdf_page).pack(side="right", padx=(6, 0))
        ttk.Button(r3_actions, text="Undo OCR · Use Native PDF text",
                   command=self.use_native_pdf_text_for_current_page).pack(side="right", padx=(6, 0))
        ttk.Button(r3_actions, text="Check this page's text", command=self.check_page_text).pack(side="right")

        body = ttk.Frame(self.root, padding=(14, 0, 14, 12))
        body.grid(row=2, column=0, sticky="nsew"); body.columnconfigure(1, weight=1); body.rowconfigure(1, weight=1)
        self.lib_label = ttk.Label(body, text="MY LIBRARY", font=("Segoe UI", 10, "bold"))
        self.lib_label.grid(row=0, column=0, sticky="w", pady=(0, 5))
        left = self.left_frame = ttk.Frame(body, width=220); left.grid(row=1, column=0, sticky="ns"); left.grid_propagate(False)
        self.filter_var = tk.StringVar()
        filter_row = ttk.Frame(left); filter_row.pack(fill="x", pady=(0, 4))
        ttk.Label(filter_row, text="Filter", style="Muted.TLabel").pack(side="left", padx=(0, 6))
        self.filter_entry = ttk.Entry(filter_row, textvariable=self.filter_var)
        self.filter_entry.pack(side="left", fill="x", expand=True)
        self.filter_var.trace_add("write", lambda *a: self.refresh_library())
        self.listbox = tk.Listbox(left, font=("Segoe UI", 10), relief="flat", highlightthickness=1, highlightbackground=LIGHT["list_border"], exportselection=False)
        ttk.Label(
            left, text="EPUB · PDF · TXT · DOCX\nTip: drag PDF, EPUB, TXT or DOCX files (or a folder) here to add",
            style="Muted.TLabel", justify="left", wraplength=210
        ).pack(side="bottom", anchor="w", pady=6)
        self.listbox.pack(fill="both", expand=True)
        # A book opens only on a real click (decided when the mouse button is RELEASED over
        # the same row it was pressed on) or on Enter. Hovering or dragging never opens one.
        self._lib_pressed = None
        self.listbox.bind("<Button-1>", self._lib_press)
        self.listbox.bind("<ButtonRelease-1>", self._lib_release)
        self.listbox.bind("<B1-Motion>", lambda e: "break")
        self.listbox.bind("<Return>", self._lib_key_open)
        self.listbox.bind("<KP_Enter>", self._lib_key_open)
        self.listbox.bind("<Button-3>", self.library_menu)      # right-click a book
        self.listbox.bind("<Delete>", lambda e: self.remove_book())

        right = ttk.Frame(body); right.grid(row=1, column=1, sticky="nsew", padx=(14, 0))
        right.columnconfigure(0, weight=1); right.rowconfigure(5, weight=1)
        self.book_title = ttk.Label(right, text="Choose a book from your library", font=("Segoe UI", 18, "bold"), style="Head.TLabel")
        self.book_title.grid(row=0, column=0, sticky="w")
        self.meta = ttk.Label(right, text="PDFs are displayed as original pages, including pictures and layout.", style="Muted.TLabel")
        self.meta.grid(row=1, column=0, sticky="w", pady=(3, 7))

        # Two compact toolbar rows prevent the view controls from running off-screen.
        vb = self.viewbar_frame = ttk.Frame(right); vb.grid(row=2, column=0, sticky="ew", pady=(0, 4))
        vb_primary = ttk.Frame(vb); vb_primary.pack(fill="x")
        vb_secondary = ttk.Frame(vb); vb_secondary.pack(fill="x", pady=(3, 0))
        self.toc_btn = ttk.Button(vb_primary, text="☰ Contents", command=self.show_contents); self.toc_btn.pack(side="left", padx=(0, 4))
        self.find_btn = ttk.Button(vb_primary, text="Find  (Ctrl+F)", command=self.open_find); self.find_btn.pack(side="left", padx=4)
        self.annotations_btn = ttk.Button(vb_primary, text="★ Bookmarks & Highlights  ▾", command=self.toggle_annotation_panel)
        self.annotations_btn.pack(side="left", padx=4)
        ttk.Separator(vb_primary, orient="vertical").pack(side="left", fill="y", padx=8)
        ttk.Label(vb_primary, text="Size").pack(side="left", padx=(0, 4))
        ttk.Button(vb_primary, text="−", width=3, command=lambda: self._zoom(-1)).pack(side="left")
        ttk.Button(vb_primary, text="+", width=3, command=lambda: self._zoom(+1)).pack(side="left", padx=2)
        ttk.Button(vb_primary, text="Reset", width=6, command=lambda: self._zoom(0)).pack(side="left", padx=(2, 10))
        ttk.Label(vb_secondary, text="Font").pack(side="left", padx=(0, 4))
        installed = set(tkfont.families(self.root))
        fonts = [f for f in PREFERRED_FONTS if f in installed] or ["Segoe UI"]
        if self.text_font not in fonts:
            fonts.append(self.text_font)
        self.font_var = tk.StringVar(value=self.text_font)
        self.font_combo = ttk.Combobox(vb_secondary, textvariable=self.font_var, values=fonts, width=14, state="readonly")
        self.font_combo.pack(side="left", padx=(0, 10)); self.font_combo.bind("<<ComboboxSelected>>", self.on_font_selected)
        ttk.Label(vb_secondary, text="Line spacing").pack(side="left", padx=(0, 4))
        self.gap_var = tk.StringVar(value=self.line_gap)
        self.gap_combo = ttk.Combobox(vb_secondary, textvariable=self.gap_var, values=list(LINE_GAPS), width=8, state="readonly")
        self.gap_combo.pack(side="left"); self.gap_combo.bind("<<ComboboxSelected>>", self.on_font_selected)
        self.combos = [self.sleep_combo, self.font_combo, self.gap_combo, self.voice_combo]
        # Show/hide panels live on their own row and remain reachable on narrow windows.
        self.lib_var = tk.BooleanVar(value=self.show_library)
        self.ctl_var = tk.BooleanVar(value=self.show_controls)
        self.now_var = tk.BooleanVar(value=self.show_now)
        ttk.Button(vb_secondary, text="⛶ Focus (F11)", command=self.toggle_focus).pack(side="right", padx=(4, 0))
        for text, var, key in (("Now reading box", self.now_var, "show_now"),
                               ("Controls", self.ctl_var, "show_controls"),
                               ("Library", self.lib_var, "show_library")):
            ttk.Checkbutton(vb_secondary, text=text, variable=var, style="Toolbutton",
                            command=lambda k=key, v=var: self.toggle_panel(k, v)).pack(side="right", padx=2)
        self.exit_focus_btn = ttk.Button(self.root, text="✕ Exit focus (Esc)", command=self.toggle_focus)

        # Collapsible annotation tool panel, directly under its toolbar button.
        self.annotation_panel = ttk.LabelFrame(right, text="Bookmarks & Highlights", padding=(8, 6))
        self.annotation_panel.grid(row=3, column=0, sticky="ew", pady=(0, 6))
        self.annotation_panel.grid_remove()
        self._annotation_selected_color = "Yellow"
        self._show_saved_highlights = bool(self.settings.get("show_saved_highlights", True))
        self._build_annotation_panel()

        self.find_frame = ttk.Frame(right)
        self.find_frame.grid(row=4, column=0, sticky="ew", pady=(0, 6)); self.find_frame.grid_remove()
        ttk.Label(self.find_frame, text="Find:").pack(side="left", padx=(0, 4))
        self.find_var = tk.StringVar()
        self.find_entry = ttk.Entry(self.find_frame, textvariable=self.find_var, width=32)
        self.find_entry.pack(side="left")
        self.find_entry.bind("<Return>", lambda e: self.find_next(+1))
        self.find_entry.bind("<Shift-Return>", lambda e: self.find_next(-1))
        self.find_entry.bind("<Escape>", lambda e: self.close_find())
        ttk.Button(self.find_frame, text="◀", width=3, command=lambda: self.find_next(-1)).pack(side="left", padx=(6, 2))
        ttk.Button(self.find_frame, text="▶", width=3, command=lambda: self.find_next(+1)).pack(side="left", padx=2)
        self.find_count = ttk.Label(self.find_frame, text="", style="Muted.TLabel"); self.find_count.pack(side="left", padx=8)
        ttk.Button(self.find_frame, text="✕", width=3, command=self.close_find).pack(side="right")

        self.viewer = ttk.Frame(right); self.viewer.grid(row=5, column=0, sticky="nsew")
        self.viewer.columnconfigure(0, weight=1); self.viewer.rowconfigure(0, weight=1)
        self.text = tk.Text(self.viewer, wrap="word", font=("Segoe UI", 12), padx=18, pady=16, relief="flat", bg=LIGHT["text_bg"])
        self.text_scroll = ttk.Scrollbar(self.viewer, command=self.text.yview)
        self.text.configure(yscrollcommand=self._text_yscroll)
        self.text.bind("<Control-MouseWheel>", self._ctrl_wheel)
        self.pdf_canvas = tk.Canvas(self.viewer, bg=LIGHT["canvas"], highlightthickness=0)
        self.pdf_scroll = ttk.Scrollbar(self.viewer, orient="vertical", command=self.pdf_canvas.yview)
        self.pdf_hscroll = ttk.Scrollbar(self.viewer, orient="horizontal", command=self.pdf_canvas.xview)
        self.pdf_canvas.configure(yscrollcommand=self.pdf_scroll.set, xscrollcommand=self.pdf_hscroll.set)
        self.pdf_canvas.bind("<MouseWheel>", self.pdf_mousewheel)
        for _seq in ("<ButtonPress-1>", "<B1-Motion>", "<MouseWheel>"):      # dragging the scrollbar
            self.pdf_scroll.bind(_seq, self._note_user_scroll, add="+")
        self.pdf_canvas.bind("<Control-MouseWheel>", self._ctrl_wheel)
        self.pdf_canvas.bind("<Shift-MouseWheel>", lambda e: self.pdf_canvas.xview_scroll(int(-1 * (e.delta / 120)), "units"))
        self.pdf_canvas.bind("<Configure>", lambda e: self.request_render())
        self.pdf_canvas.bind("<ButtonPress-1>", self._pdf_pan_start)
        self.pdf_canvas.bind("<B1-Motion>", self._pdf_pan_motion)
        self.pdf_canvas.bind("<ButtonRelease-1>", self._pdf_pan_end)
        self._pdf_pan_origin = None
        self._annotation_mode = False
        self._annotation_drag_start = None
        self._annotation_preview = None
        self.set_view_controls()

    def bind_keys(self):
        r = self.root
        r.bind_all("<Control-f>", lambda e: (self.open_find(), "break")[1])
        r.bind_all("<Control-o>", lambda e: (self.add_book(), "break")[1])
        for seq in ("<Control-plus>", "<Control-equal>", "<Control-KP_Add>"):
            r.bind_all(seq, lambda e: (self._zoom(+1), "break")[1])
        for seq in ("<Control-minus>", "<Control-KP_Subtract>"):
            r.bind_all(seq, lambda e: (self._zoom(-1), "break")[1])
        # Plain + / - are also zoom keys. bind_all keeps them available in
        # Focus mode; editable fields retain normal text entry behaviour.
        for seq in ("<plus>", "<KP_Add>"):
            r.bind_all(seq, lambda e: self._zoom_key(e, +1), add="+")
        for seq in ("<minus>", "<KP_Subtract>"):
            r.bind_all(seq, lambda e: self._zoom_key(e, -1), add="+")
        r.bind_all("<Control-0>", lambda e: (self._zoom(0), "break")[1])
        r.bind_all("<Left>", lambda e: self._key(self.previous_page))
        r.bind_all("<Right>", lambda e: self._key(self.next_page))
        # Route Space before widget/class bindings. A button that retained focus
        # after a mouse click must neither activate itself nor start narration.
        r.bind_class("HeshbilKeyRouter", "<space>", self._route_space)
        r.bind_class("TButton", "<space>", self._route_space)
        r.bind_class("Button", "<space>", self._route_space)
        r.bind_class("TCheckbutton", "<space>", self._route_space)
        r.bind_class("Checkbutton", "<space>", self._route_space)
        r.bind_class("TRadiobutton", "<space>", self._route_space)
        r.bind_class("Radiobutton", "<space>", self._route_space)
        self._install_key_router(self.root)
        r.bind_all("<space>", self._route_space, add="+")
        r.bind_all("<F11>", lambda e: (self.toggle_focus(), "break")[1])
        r.bind_all("<Escape>", self._escape)

    def _install_key_router(self, parent):
        """Place a private key-routing bindtag before widget/class bindings."""
        try:
            tags = parent.bindtags()
            if "HeshbilKeyRouter" not in tags:
                parent.bindtags(("HeshbilKeyRouter",) + tuple(tags))
            for child in parent.winfo_children():
                self._install_key_router(child)
        except tk.TclError:
            pass

    def _route_space(self, event=None):
        """Space types normally in editors and only controls narration in the reader."""
        try:
            widget = self.root.focus_get()
            cls = widget.winfo_class() if widget is not None else ""
        except Exception:
            widget, cls = None, ""
        # The main reader Text widget is disabled for editing, but remains the
        # reading surface: Space there should control narration. Other Text/Entry
        # widgets (including Edit Text) must receive a literal space.
        if widget is getattr(self, "text", None) or widget is getattr(self, "pdf_canvas", None):
            if self.book:
                self.space_key()
            return "break"
        if self._typing():
            return None
        try:
            grab = self.root.grab_current()
            if grab is not None and grab.winfo_toplevel() is not self.root:
                return "break"
        except Exception:
            pass
        # Any other focused control (especially a button left focused after a
        # mouse click) is prevented from activating; Space belongs to playback.
        if not self.book:
            return "break"
        self.space_key()
        return "break"

    def _zoom_key(self, event, step):
        """Handle plain + / - without consuming characters typed into edit fields."""
        try:
            widget = self.root.focus_get()
            widget_class = widget.winfo_class() if widget is not None else ""
        except Exception:
            widget_class = ""
        if widget_class in {"Entry", "TEntry", "TCombobox", "Spinbox", "TSpinbox"}:
            return None
        self._zoom(step)
        return "break"

    def _escape(self, event=None):
        if self._annotation_mode:
            return self._cancel_annotation_mode()
        if self.find_frame.winfo_ismapped():
            self.close_find()
        elif self.focus_mode:
            self.toggle_focus()

    # --------------------------------------------------------------- layout
    def toggle_panel(self, key, var):
        setattr(self, key, bool(var.get()))
        self.settings[key] = getattr(self, key); save_settings(self.settings)
        self.apply_layout()

    def toggle_focus(self):
        self.focus_mode = not self.focus_mode
        self.apply_layout()

    def apply_layout(self):
        """Show or hide panels. Focus mode hides everything except the book."""
        f = self.focus_mode

        def show(widget, on):
            widget.grid() if on else widget.grid_remove()
        show(self.header_frame, not f)
        show(self.ctl_frame, self.show_controls and not f)
        show(self.lib_label, self.show_library and not f)
        show(self.left_frame, self.show_library and not f)
        show(self.book_title, not f); show(self.meta, not f); show(self.viewbar_frame, not f)
        if self.show_now:
            self.now_frame.pack(fill="x", pady=(8, 0))
        else:
            self.now_frame.pack_forget()
        if f:
            self.exit_focus_btn.place(relx=1.0, x=-24, y=8, anchor="ne"); self.exit_focus_btn.lift()
        else:
            self.exit_focus_btn.place_forget()
        try:
            self.root.attributes("-fullscreen", f)
        except tk.TclError:
            pass
        if self.pdf is not None:
            self.request_render(150)  # the page area changed size

    def _typing(self):
        """True when a key should be left to an editable/input widget.

        In particular, Text widgets are used by the PDF Edit Text dialog. A
        bind_all Space handler must not consume their space character or start
        narration while the user is inserting spaces between words.
        """
        try:
            w = self.root.focus_get()
        except Exception:
            w = None
        if w is None:
            return False
        if isinstance(w, (tk.Entry, ttk.Entry, ttk.Combobox, tk.Listbox, tk.Text, ttk.Treeview)):
            return True
        try:
            return w.winfo_class() in {"Entry", "TEntry", "TCombobox", "Spinbox", "TSpinbox", "Text", "Treeview"}
        except Exception:
            return False

    def _key(self, action):
        if self._typing() or not self.book:
            return None
        action()
        return "break"

    def space_key(self):
        if self.playing:
            self.toggle_pause_resume()
        else:
            self.play_from_here()

    def _style_menu(self, menu):
        P = self.palette()
        try:
            menu.configure(bg=P.get("field", "#ffffff"), fg=P.get("fg", "#1a1a1a"),
                           activebackground=P["select_bg"], activeforeground=P["select_fg"])
        except tk.TclError:
            pass

    def apply_theme(self):
        """Colour every widget for light or dark mode."""
        P = self.palette()
        st = self.style
        custom = self.theme != "light"                  # dark and sepia use the same custom styling
        st.theme_use("clam" if custom else self.base_theme)
        self.root.configure(bg=P["bg"])
        st.configure("Head.TLabel", foreground=P["head"])
        st.configure("Muted.TLabel", foreground=P["muted"])
        if custom:
            st.configure(".", background=P["panel"], foreground=P["fg"], fieldbackground=P["field"],
                         bordercolor=P["border"], lightcolor=P["panel"], darkcolor=P["panel"],
                         troughcolor=P["trough"], focuscolor=P["panel"], insertcolor=P["fg"])
            st.configure("TLabelframe", background=P["panel"], bordercolor=P["border"])
            st.configure("TLabelframe.Label", background=P["panel"], foreground=P["fg"])
            st.configure("TButton", background=P["btn"], foreground=P["fg"], bordercolor=P["border"],
                         lightcolor=P["btn"], darkcolor=P["btn"], focuscolor=P["btn"])
            st.map("TButton", background=[("pressed", P["accent"]), ("active", P["btn_active"])],
                   foreground=[("disabled", P["muted"])])
            st.configure("TMenubutton", background=P["btn"], foreground=P["fg"], bordercolor=P["border"],
                         arrowcolor=P["fg"], lightcolor=P["btn"], darkcolor=P["btn"])
            st.map("TMenubutton", background=[("active", P["btn_active"])])
            st.configure("TEntry", fieldbackground=P["field"], foreground=P["fg"], insertcolor=P["fg"],
                         bordercolor=P["border"], lightcolor=P["field"], darkcolor=P["field"])
            st.configure("TCombobox", fieldbackground=P["field"], background=P["btn"], foreground=P["fg"],
                         arrowcolor=P["fg"], bordercolor=P["border"], lightcolor=P["btn"], darkcolor=P["btn"])
            st.map("TCombobox", fieldbackground=[("readonly", P["field"])],
                   foreground=[("readonly", P["fg"])], selectbackground=[("readonly", P["field"])],
                   selectforeground=[("readonly", P["fg"])])
            st.configure("TScale", background=P["btn"], troughcolor=P["trough"], bordercolor=P["border"],
                         lightcolor=P["btn"], darkcolor=P["btn"])
            st.configure("TScrollbar", background=P["btn"], troughcolor=P["trough"], arrowcolor=P["fg"],
                         bordercolor=P["panel"], lightcolor=P["btn"], darkcolor=P["btn"])
            st.map("TScrollbar", background=[("active", P["btn_active"])])
            st.configure("TSeparator", background=P["border"])
            st.configure("Toolbutton", background=P["btn"], foreground=P["fg"], bordercolor=P["border"],
                         lightcolor=P["btn"], darkcolor=P["btn"], focuscolor=P["btn"], padding=(8, 3))
            st.map("Toolbutton", background=[("selected", P["accent"]), ("active", P["btn_active"])],
                   foreground=[("selected", "#ffffff")])
        list_bg, list_fg = P["list_bg"], P["list_fg"]
        self.listbox.configure(bg=list_bg, fg=list_fg, selectbackground=P["select_bg"],
                               selectforeground=P["select_fg"], highlightbackground=P["list_border"])
        self.text.configure(bg=P["text_bg"], fg=P["text_fg"], insertbackground=P["text_fg"])
        self.text.tag_configure("speaker", foreground=P["speaker"])
        self.text.tag_configure("current", background=P["current_bg"])
        self.text.tag_configure("find", background=P["find_bg"])
        self.text.tag_configure("findcur", background=P["findcur_bg"])
        self.text.tag_configure("heading", foreground=P["heading_fg"])
        self.now_text.configure(bg=P["now_bg"], fg=P["now_fg"])
        self.now_text.tag_configure("now", background=P["find_bg"])
        self.pdf_canvas.configure(bg=P["canvas"])
        self._style_menu(self.tools_menu)
        for combo in self.combos:
            try:  # drop-down list of the box (may already exist)
                popdown = self.root.tk.call("ttk::combobox::PopdownWindow", str(combo))
                self.root.tk.call(f"{popdown}.f.l", "configure", "-background", P.get("field", list_bg),
                                  "-foreground", P.get("fg", list_fg), "-selectbackground", P["select_bg"],
                                  "-selectforeground", P["select_fg"])
            except Exception:
                pass
        self.theme_btn.config(text=THEME_BUTTON_LABELS.get(self.theme, "☾ Dark mode"))
        self.sync_pdf_theme_button()
        self.update_page_source_badge()

    @property
    def dark(self):
        """Kept for older code: True only in Dark mode."""
        return getattr(self, "theme", "light") == "dark"

    @dark.setter
    def dark(self, value):
        self.theme = "dark" if value else "light"

    def palette(self):
        return THEME_PALETTES.get(getattr(self, "theme", "light"), LIGHT)

    def set_theme(self, theme):
        theme = normalize_theme(theme)
        self.theme = theme
        self.settings["theme"] = theme
        self.settings["dark"] = theme == "dark"            # older versions read this key
        save_settings(self.settings)
        try:
            self._theme_var.set(theme)
        except Exception:
            pass
        self.apply_theme()
        if self.pdf is not None:
            self.render_pdf_page()
        self.status.config(text=f"{THEME_NAMES[theme]} mode on.")

    def toggle_dark(self):
        """The header button: Light -> Dark -> Sepia -> Light."""
        self.set_theme(next_theme(self.theme))

    def current_pdf_theme_mode(self):
        """Return the selected setting, even when Light mode looks like original."""
        book_mode = normalize_pdf_theme_mode(
            (self.book or {}).get("pdf_theme_mode", PDF_THEME_INHERIT), PDF_THEME_INHERIT)
        return self.pdf_theme_default if book_mode == PDF_THEME_INHERIT else book_mode

    def current_pdf_display_theme(self):
        """Return the effective display theme for the currently open PDF."""
        return pdf_display_theme(self.book, self.pdf_theme_default, self.theme)

    def set_pdf_theme_default(self, mode):
        """Set the global default used by PDFs without a per-book override."""
        mode = normalize_pdf_theme_mode(mode, PDF_THEME_DEFAULT)
        if mode == PDF_THEME_INHERIT:
            mode = PDF_THEME_DEFAULT
        self.pdf_theme_default = mode
        self.settings["pdf_theme_default"] = mode
        save_settings(self.settings)
        if self.pdf is not None and normalize_pdf_theme_mode(
                (self.book or {}).get("pdf_theme_mode"), PDF_THEME_INHERIT) == PDF_THEME_INHERIT:
            self.render_pdf_page()
        description = "follow the app theme" if mode == PDF_THEME_FOLLOW else "keep original colours"
        self.status.config(text=f"Default PDF appearance: {description}.")

    def set_current_pdf_theme_mode(self, mode):
        """Set or clear the open PDF's override and persist it in library.json."""
        if self.pdf is None or not self.book or self.book.get("format") != ".pdf":
            self.status.config(text="Open a PDF to set its individual appearance.")
            return
        mode = normalize_pdf_theme_mode(mode, PDF_THEME_INHERIT)
        previous_mode = self.book.get("pdf_theme_mode")
        self.book["pdf_theme_mode"] = mode
        if not save_library(self.books):
            if previous_mode is None:
                self.book.pop("pdf_theme_mode", None)
            else:
                self.book["pdf_theme_mode"] = previous_mode
            self.status.config(text="Could not save this PDF's appearance setting.")
            return
        self.render_pdf_page()
        if mode == PDF_THEME_INHERIT:
            description = "using the global default"
        elif mode == PDF_THEME_FOLLOW:
            description = "following the app theme"
        else:
            description = "keeping its original colours"
        self.status.config(text=f"This PDF is now {description}.")

    def on_pdf_theme_button(self):
        """Toggle the current PDF between app-theme and original colours."""
        if self.pdf is None or not self.book or str(self.book.get("format")) != ".pdf":
            self.status.config(text="Open a PDF to change its colours.")
            return
        current_mode = self.current_pdf_theme_mode()
        next_mode = (PDF_THEME_ORIGINAL if current_mode == PDF_THEME_FOLLOW
                     else PDF_THEME_FOLLOW)
        self.set_current_pdf_theme_mode(next_mode)
        self.sync_pdf_theme_button()

    def sync_pdf_theme_button(self):
        """Show the active PDF appearance and disable the button without a PDF."""
        try:
            has_pdf = (self.pdf is not None and bool(self.book)
                       and str(self.book.get("format")) == ".pdf")
            if not has_pdf:
                self.pdf_theme_btn.config(text="PDF: —")
                self.pdf_theme_btn.state(["disabled"])
                return
            follows = self.current_pdf_theme_mode() == PDF_THEME_FOLLOW
            self.pdf_theme_btn.config(
                text="PDF: App theme" if follows else "PDF: Original")
            self.pdf_theme_btn.state(["!disabled"])
        except (AttributeError, tk.TclError):
            pass

    # ------------------------------------------------- text view style/zoom
    def apply_text_style(self, keep_position=False):
        top = None
        if keep_position and self.pdf is None and self.paragraphs:
            top = self.top_paragraph()
        fam, size = self.text_font, self.text_size
        gap = LINE_GAPS.get(self.line_gap, 3)
        self.text.configure(font=(fam, size), spacing2=gap)
        self.text.tag_configure("paragraph", spacing3=max(4, int(size * 0.8)))
        self.text.tag_configure("heading", font=(fam, size + 4, "bold"),
                                spacing1=int(size * 1.2), spacing3=int(size * 0.7))
        self.text.tag_configure("rtl", justify="right")
        P = self.palette()
        self.text.tag_configure("current", background=P["current_bg"])
        self.text.tag_configure("find", background=P["find_bg"])
        self.text.tag_configure("findcur", background=P["findcur_bg"])
        self.text.tag_raise("current"); self.text.tag_raise("find"); self.text.tag_raise("findcur")
        if top is not None:
            self.root.update_idletasks()
            self.text.yview(f"para_{top}")

    def on_font_selected(self, event=None):
        self.text_font = self.font_var.get() or "Segoe UI"
        self.line_gap = self.gap_var.get() if self.gap_var.get() in LINE_GAPS else "Normal"
        self.settings.update(text_font=self.text_font, line_gap=self.line_gap)
        save_settings(self.settings)
        self.apply_text_style(keep_position=True)

    def set_view_controls(self):
        """Font and line spacing only apply to text books, not to PDF pages."""
        state = "disabled" if self.pdf is not None else "readonly"
        for combo in (self.font_combo, self.gap_combo):
            combo.config(state=state)

    def _zoom(self, step):
        if not self.book:
            return
        if self.pdf is not None:
            z = 1.0 if step == 0 else self.pdf_zoom * (1.15 if step > 0 else 1 / 1.15)
            self.pdf_zoom = round(max(0.4, min(3.0, z)), 3)
            self.settings["pdf_zoom"] = self.pdf_zoom; save_settings(self.settings)
            self.status.config(text=f"PDF zoom {int(self.pdf_zoom * 100)}% (100% = fit to width).")
            self.request_render(0)
        else:
            self.text_size = 12 if step == 0 else max(8, min(40, self.text_size + step))
            self.settings["text_size"] = self.text_size; save_settings(self.settings)
            self.status.config(text=f"Text size {self.text_size}.")
            self.apply_text_style(keep_position=True)

    def _ctrl_wheel(self, event):
        self._zoom(+1 if event.delta > 0 else -1)
        return "break"

    # ------------------------------------------------------------- library
    def book_label(self, book):
        pct = int(book.get("progress", 0) or 0)
        return "  " + book.get("title", "Untitled") + (f"   · {pct}%" if pct > 0 else "")

    def refresh_library(self):
        q = self.filter_var.get().strip().lower()
        self.shown = [b for b in self.books
                      if not q or q in b.get("title", "").lower() or q in b.get("author", "").lower()]
        self.listbox.delete(0, tk.END)
        for b in self.shown:
            self.listbox.insert(tk.END, self.book_label(b))
        if self.book is not None:
            for i, b in enumerate(self.shown):
                if b is self.book:
                    self.listbox.selection_set(i); self.listbox.see(i)
                    break

    def update_row(self, book):
        for i, b in enumerate(self.shown):
            if b is book:
                self.listbox.delete(i); self.listbox.insert(i, self.book_label(book))
                if self.book is book:
                    self.listbox.selection_set(i)
                break

    def update_progress(self):
        if not self.book:
            return
        if self.pdf is not None:
            total, cur = len(self.pdf), self.pdf_page + 1
        else:
            total, cur = max(1, len(self.text_page_starts)), self.page_index + 1
        pct = int(100 * (cur - 1) / max(1, total - 1)) if total > 1 else 0
        if pct != int(self.book.get("progress", 0) or 0):
            self.book["progress"] = pct
            self.update_row(self.book)

    def _topmost_check(self, event=None):
        """Heshbil must never sit on top of your other programs. This runs only when the window
        loses focus (and once at startup) - there is NO timer, so it costs nothing while idle.
        If the always-on-top flag is ever set, switch it off and say so."""
        if event is not None and getattr(event, "widget", self.root) is not self.root:
            return                                       # focus moved between widgets inside the window
        try:
            if clear_always_on_top(self.root):
                log_play("window had the always-on-top flag; it was switched off")
                self.status.config(text="Heshbil was set to stay on top of other programs; that is switched off now.")
        except Exception as exc:
            log_play(f"always-on-top check failed: {exc}")

    def _reopen_last_when_ready(self):
        """Re-open the last book only after the PDF engine has started (up to 40 s), so the
        window is painted and responsive instead of frozen while the engine loads."""
        last = self.settings.get("last_book")
        book = next((b for b in self.books if b.get("id") == last), None)
        waiting = (book is not None and str(book.get("format", Path(book.get("path", "")).suffix)).lower() == ".pdf"
                   and self._warmup_future is not None and not self._warmup_future.done()
                   and time.monotonic() - self._warmup_started < 40)
        if waiting:
            self.status.config(text="Starting the PDF engine … (the first start can take a few seconds)")
            self.root.after(150, self._reopen_last_when_ready)
            return
        self.reopen_last()

    def reopen_last(self):
        last = self.settings.get("last_book")
        if not last or self.book is not None:
            return
        for b in self.books:
            if b.get("id") == last:
                self.open_book(b); self.refresh_library()
                return

    def library_menu(self, event):
        """Right-click on a book in My Library: Open / Remove."""
        i = self.listbox.nearest(event.y)
        bbox = self.listbox.bbox(i) if isinstance(i, int) and 0 <= i < len(self.shown) else None
        if bbox is None or not (bbox[1] <= event.y <= bbox[1] + bbox[3]):
            return "break"                       # clicked on the empty area below the books
        book = self.shown[i]
        menu = tk.Menu(self.root, tearoff=0); self._style_menu(menu)
        menu.add_command(label="Open", command=lambda: self.open_library_book(book))
        menu.add_command(label="Remove from library …", command=lambda: self.remove_book(book))
        self.listbox.selection_clear(0, tk.END); self.listbox.selection_set(i)   # shows which book the menu is for
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()
            self.listbox.selection_clear(0, tk.END)          # back to highlighting the open book
            for j, b in enumerate(self.shown):
                if b is self.book:
                    self.listbox.selection_set(j)
        return "break"

    def open_library_book(self, book):
        if book is not self.book:
            self.open_book(book)
        self.refresh_library()

    def remove_book(self, book=None):
        if book is None:
            sel = self.listbox.curselection()
            if not sel:
                messagebox.showinfo(APP, "Select a book in your library first.")
                return
            book = self.shown[sel[0]]
        answer = messagebox.askyesno(
            "Remove book",
            f'Remove "{book.get("title", "this book")}" from your Heshbil Reader library?\n\n'
            "The original file on your computer will NOT be deleted.")
        if not answer:
            return
        if self.book is book:
            self.stop(); self.close_pdf(); self.close_find()
            self.book = None; self.full_text = ""; self.paragraphs = []; self.toc = []
            self.segment_pages = None
            self.book_title.config(text="Choose a book from your library")
            self.meta.config(text="PDFs are displayed as original pages, including pictures and layout.")
            self.clear_viewer(); self.set_view_controls()
            self.page_var.set("—"); self.page_total_label.config(text="of —")
            self.prev_btn.config(state="disabled"); self.next_btn.config(state="disabled")
        self.books = [b for b in self.books if b is not book]
        delete_book_files(book)
        save_library(self.books)
        self.refresh_library()
        self.status.config(text="Book removed from library. Original file was kept.")

    def _enable_windows_file_drop(self):
        """Enable and visibly verify native Windows Explorer file-drop targets."""
        if sys.platform != "win32" or self.file_drop_target is not None:
            return
        try:
            target = TkinterFileDropTarget(self.root, self.handle_dropped_files)
            registered = target.install()
            if registered:
                self.file_drop_target = target
                dnd_version = getattr(self.root, "TkdndVersion", "unknown")
                self.status.config(
                    text=f"Drag & Drop READY · TkDND {dnd_version} · {registered} drop targets"
                )
                self.root.title(f"Heshbil Reader V{VERSION} — Desktop [Drag & Drop READY]")
            else:
                target.close()
                raise RuntimeError("No Heshbil widgets could be registered as drop targets.")
        except Exception as exc:
            self.status.config(text=f"Drag & Drop NOT READY: {str(exc)[:150]}")
            self.root.title(f"Heshbil Reader V{VERSION} — Desktop [Drag & Drop NOT READY]")

    def _book_path_known(self, path):
        """True when this exact file is already in the library."""
        key = os.path.normcase(os.path.abspath(str(path)))
        for book in self.books:
            old = book.get("path")
            if old and os.path.normcase(os.path.abspath(str(old))) == key:
                return True
        return False

    def handle_dropped_files(self, paths):
        """Add books (PDF, EPUB, TXT, DOCX; files or folders) dropped from Explorer."""
        found, ignored, truncated = collect_dropped_book_paths(paths)
        if not found:
            self.status.config(
                text="Drop PDF, EPUB, TXT or DOCX files (or a folder of them) to add them to your library.")
            return
        new_paths = [p for p in found if not self._book_path_known(p)]
        already = len(found) - len(new_paths)
        if not new_paths:
            self.status.config(
                text=f"{already} book(s) already in your library - nothing added, existing OCR and progress kept.")
            return
        self._import_book_paths(new_paths, dropped=True, skipped=ignored,
                                already=already, truncated=truncated)

    def _import_book_paths(self, paths, dropped=False, skipped=0, already=0, truncated=False):
        """Shared import workflow for the Add button and Explorer file drops.

        Books are imported one per Tk tick so the window keeps responding while a
        large batch is added; a second drop during a batch is queued, not lost.
        """
        job = {"paths": list(paths), "index": 0, "added": [], "errors": [],
               "dropped": dropped, "skipped": skipped, "already": already,
               "truncated": truncated}
        if not hasattr(self, "_import_jobs"):
            self._import_jobs = []
            self._import_running = False
        self._import_jobs.append(job)
        if not self._import_running:
            self._import_running = True
            self.root.after(1, self._import_step)

    def _import_step(self):
        jobs = self._import_jobs
        try:
            if not jobs:
                self._import_running = False
                return
            job = jobs[0]
            if job["index"] >= len(job["paths"]):
                jobs.pop(0)
                self._finish_import_job(job)
            else:
                path = job["paths"][job["index"]]
                job["index"] += 1
                try:
                    self.status.config(
                        text=f"Importing {job['index']}/{len(job['paths'])}: {Path(path).name} …")
                    if job["dropped"] and self._book_path_known(path):
                        job["already"] += 1  # added by an earlier queued drop
                    else:
                        job["added"].append(self.import_book(path))
                except Exception as exc:
                    job["errors"].append(f"{Path(path).name}: {exc}")
        except Exception as exc:  # never let one bad step stop the whole queue
            try:
                self.status.config(text=f"Import problem: {str(exc)[:150]}")
            except Exception:
                pass
        finally:
            if jobs:
                self.root.after(1, self._import_step)
            else:
                self._import_running = False

    def _finish_import_job(self, job):
        added, errors = job["added"], job["errors"]
        save_library(self.books)
        if self.filter_var.get():
            self.filter_var.set("")
        # One new book opens as before; a multi-book drop must not interrupt
        # whatever is currently open or being narrated.
        if added and (not job["dropped"] or len(added) == 1):
            self.open_book(added[-1])
        self.refresh_library()

        parts = [f"Added {len(added)} book(s)." if added else "No files were added."]
        if job["already"]:
            parts.append(f"{job['already']} already in your library were left untouched.")
        if job["skipped"]:
            parts.append(f"Ignored {job['skipped']} unsupported or unavailable file(s).")
        if job["truncated"]:
            parts.append(f"Only the first {DROP_MAX_FILES} files were used.")
        self.status.config(text=" ".join(parts))
        if errors:
            messagebox.showerror("Import failed", "\n".join(errors))

    def import_book(self, path):
        """Read a file and add/update its library entry. Returns the entry."""
        p = Path(path); ext = p.suffix.lower()
        item = {"title": p.stem, "path": str(p), "format": ext, "id": new_book_id(p)}
        text = ""
        if ext == ".pdf":
            metadata = get_pdf_executor().submit(pdf_metadata_worker, str(p)).result(timeout=90)
            item["page_count"] = len(metadata.get("pages", []))
            if not item["page_count"]:
                raise ValueError("This PDF has no pages.")
            if metadata.get("author"):
                item["author"] = metadata["author"]
            # Full-page text extraction is deferred to the cancellable process
            # worker when the reader opens this PDF.
        elif ext == ".txt":
            text = decode_text_bytes(p.read_bytes())
            item["toc"] = detect_text_headings(text)
        elif ext == ".docx":
            text, item["toc"] = read_docx(p)
        elif ext == ".epub":
            text, item["toc"], meta = read_epub(p)
            if meta.get("title"):
                item["title"] = meta["title"]
            if meta.get("author"):
                item["author"] = meta["author"]
        else:
            raise ValueError("Supported formats: PDF, EPUB, TXT and DOCX.")
        if ext != ".pdf":
            if not text.strip():
                raise ValueError("No readable text was found in this file.")
            save_book_text(item, text)
        # Re-adding an existing book keeps its reading progress.
        for i, old in enumerate(self.books):
            if old.get("path") == str(p):
                for key in ("page", "audio_segment", "scroll_para", "progress", "segment_count",
                            "pdf_theme_mode"):
                    if key in old and ext == old.get("format"):
                        item[key] = old[key]
                if ext == ".pdf":
                    try:
                        pages_cache_file(item).unlink()  # force a fresh extraction
                    except OSError:
                        pass
                self.books[i] = item
                return item
        self.books.append(item)
        return item

    def add_book(self):
        paths = filedialog.askopenfilenames(title="Add books", filetypes=[
            ("Books and documents", "*.epub *.pdf *.txt *.docx"), ("All files", "*.*")])
        if not paths:
            return
        if isinstance(paths, str):
            paths = [paths]
        self._import_book_paths(list(paths), dropped=False)

    # ---------------------------------------------------------- opening a book
    def clear_viewer(self):
        for w in (self.text, self.text_scroll, self.pdf_canvas, self.pdf_scroll, self.pdf_hscroll):
            w.grid_forget()
        self.pdf_canvas.delete("all")

    def _lib_row_at(self, event):
        """Row index under the mouse, or None for empty space below the last book."""
        if not self.shown:
            return None
        i = self.listbox.nearest(event.y)
        bbox = self.listbox.bbox(i) if isinstance(i, int) and 0 <= i < len(self.shown) else None
        if bbox is None or not (bbox[1] <= event.y <= bbox[1] + bbox[3]):
            return None
        return i

    def _lib_show_open_book_selected(self):
        self.listbox.selection_clear(0, tk.END)
        if self.book is not None:
            for j, b in enumerate(self.shown):
                if b is self.book:
                    self.listbox.selection_set(j)
                    break

    def _lib_press(self, event):
        self.listbox.focus_set()
        self._lib_pressed = self._lib_row_at(event)
        if self._lib_pressed is not None:
            self.listbox.selection_clear(0, tk.END)
            self.listbox.selection_set(self._lib_pressed)
        return "break"

    def _lib_release(self, event):
        pressed, self._lib_pressed = self._lib_pressed, None
        if pressed is None:
            return "break"
        if self._lib_row_at(event) != pressed:        # dragged to another row: not a click
            self._lib_show_open_book_selected()
            return "break"
        # open after this click is completely finished, so a slow load cannot swallow it
        self.root.after(10, lambda i=pressed: self._open_library_row(i))
        return "break"

    def _lib_key_open(self, event=None):
        sel = self.listbox.curselection()
        if sel:
            self._open_library_row(sel[0])
        return "break"

    def _open_library_row(self, index):
        if not (0 <= index < len(self.shown)):
            return
        book = self.shown[index]
        if book is self.book and (self.pdf is not None or self.paragraphs):
            return  # clicking the open book must not stop narration or reload it
        self.open_book(book)

    def select_book(self, event=None):
        sel = self.listbox.curselection()
        if sel:
            self._open_library_row(sel[0])

    def open_book(self, book):
        if getattr(self, "_opening_book", False):
            return                      # a book is already loading: never start a second load on top of it
        self._opening_book = True
        try:
            self._open_book_now(book)
        finally:
            self._opening_book = False

    def _open_book_now(self, book):
        self.stop(); self.close_pdf(); self.close_find()
        self.book = book; self.toc = []; self.segment_pages = None; self.last_synced_page = None
        self._render_key = None
        self.settings["last_book"] = book.get("id"); save_settings(self.settings)
        path = book.get("path", "")
        fmt = book.get("format", Path(path).suffix.lower())
        if fmt == ".pdf" and path and Path(path).exists():
            if self._open_pdf_book(book, path):
                self._after_open()
                return
        self._open_text_book(book)
        self._after_open()

    def _after_open(self):
        self.set_view_controls()
        self._refresh_tools_menu()
        self.toc_btn.config(state="normal" if self.toc else "disabled")
        self.update_progress()
        self.root.focus_set()

    def _open_pdf_book(self, book, path):
        try:
            self.status.config(text="Opening PDF …")
            self.root.update_idletasks()
            # Metadata and page geometry are read in an isolated process.
            metadata = get_pdf_executor().submit(pdf_metadata_worker, str(path)).result(timeout=90)
            doc_info = PDFDocumentInfo(metadata)
            if len(doc_info) == 0:
                raise ValueError("This PDF has no pages.")
            self.pdf = doc_info
            self.pdf_path = str(path)
            self.pdf_signature = pdf_signature(path)
            self.pdf_page = max(0, min(int(book.get("page", 0)), len(doc_info) - 1))
            cached = load_pdf_cache_state(book, path)
            if cached is None:
                page_texts, note, complete = [], "", False
            else:
                page_texts, note, complete = cached
            self.pdf_page_texts = {int(number): str(text) for number, text in page_texts if str(text).strip()}
            self.pdf_cache_complete = bool(complete)
            self.paragraphs, self.segment_pages, self.segment_cues = self.build_pdf_narration_segments(
                sorted(self.pdf_page_texts.items()), book_title=book.get("title", ""))
            self.full_text = "\n\n".join(text for _page, text in sorted(self.pdf_page_texts.items()))
            self._pdf_narration_cache_fingerprint = pdf_page_texts_fingerprint(
                sorted(self.pdf_page_texts.items()))
            self._pdf_narration_cue_signature = self.pdf_narration_cue_signature()
            # If extraction changed the number of parts, an old saved audio
            # position no longer points at the same text: reset it once.
            if book.get("segment_count") not in (None, len(self.paragraphs)):
                book["audio_segment"] = 0
            book["segment_count"] = len(self.paragraphs)
            self.segment_index = min(int(book.get("audio_segment", 0)), max(0, len(self.paragraphs) - 1))
            self.book_title.config(text=book["title"])
            text_pages = sorted(set(self.segment_pages))
            first_txt = (text_pages[0] + 1) if text_pages else None
            author = f" · {book['author']}" if book.get("author") else ""
            self.meta.config(text=f"Original PDF{author} · {len(doc_info)} pages · readable text on {len(text_pages)} pages"
                                  + (f" (first: page {first_txt})" if first_txt else ""))
            log_play(f"extraction cache: {note or 'not yet prepared'}")
            log_play(f"opened {book.get('title')!r}: {len(doc_info)} pages, text on {len(text_pages)}, {len(self.paragraphs)} parts")
            toc = []
            for entry in doc_info.get_toc():
                try:
                    lvl, title, pg = entry[:3]
                    if 1 <= int(pg) <= len(doc_info) and str(title).strip():
                        toc.append((str(title).strip(), "page", int(pg) - 1, max(1, int(lvl))))
                except Exception:
                    continue
            self.toc = toc
            save_library(self.books)
            self.show_pdf_view()
            self.render_pdf_page()
            self.update_page_label()
            self.pdf_canvas.focus_set()
            if not self.pdf_cache_complete:
                self.status.config(text="Preparing searchable text and narration in the background…")
                self._start_pdf_extraction(book, self.pdf_path, self.pdf_signature,
                                           sorted(self.pdf_page_texts.items()))
            elif text_pages and len(text_pages) < len(doc_info):
                missing_pages = len(doc_info) - len(text_pages)
                self.status.config(text=(f"Original PDF page view. Text found on {len(text_pages)} pages; "
                                         f"{missing_pages} pages may need OCR (Tools → Scanned PDF OCR)."))
            elif text_pages:
                self.status.config(text="Original PDF page view. Search and narration use cached PDF/OCR text.")
            else:
                self.status.config(text="No readable text layer found. Use Tools → Scanned PDF OCR to recognize this scan.")
            return True
        except Exception as exc:
            self.close_pdf()
            messagebox.showerror("PDF display error", str(exc))
            return False

    def _start_pdf_extraction(self, book, path, signature, existing_page_texts):
        if self.pdf_extract_task is not None:
            try:
                self.pdf_extract_task["cancel_event"].set()
            except Exception:
                pass
        self.pdf_extract_token += 1
        token = self.pdf_extract_token
        self.pdf_extract_busy = True
        try:
            self.pdf_extract_task = start_cancellable_process(
                pdf_extract_process_worker,
                args=(str(path), list(existing_page_texts)),
                name="Heshbil-PDF-Text-Extraction",
            )
        except Exception as exc:
            self.pdf_extract_busy = False
            self.pdf_extract_task = None
            self.status.config(text=f"Could not start PDF text extraction: {exc}")
            return
        try:
            self.pdf_extract_cancel_btn.config(text="Cancel text prep", state="normal")
            self.pdf_extract_cancel_btn.pack(side="right", padx=(0, 8))
        except Exception:
            pass
        self.status.config(text=f"Preparing searchable text · 0/{len(self.pdf)} pages…")
        self._poll_pdf_extraction(token, str(book.get("id", "")), str(path), signature)

    def cancel_pdf_extraction(self):
        task = self.pdf_extract_task
        if task is None or not self.pdf_extract_busy:
            return
        try:
            task["cancel_event"].set()
            self.pdf_extract_cancel_btn.config(text="Cancelling…", state="disabled")
            self.status.config(text="Stopping PDF text preparation after the current page…")
        except Exception:
            pass

    def _poll_pdf_extraction(self, token, book_id, path, signature):
        if token != self.pdf_extract_token or self.pdf_extract_task is None:
            return
        task = self.pdf_extract_task
        result = None
        error = None
        try:
            while task["connection"].poll():
                kind, payload = task["connection"].recv()
                if kind == "progress":
                    phase = "Reading page layout" if payload.get("phase") == "layout" else "Extracting text"
                    done, total = payload.get("done", 0), payload.get("total", 0)
                    self.status.config(text=f"{phase} · {done}/{total} pages (page {payload.get('page', 0) + 1})…")
                elif kind == "result":
                    task["result"] = payload
                elif kind == "error":
                    task["error"] = str(payload)
        except (EOFError, OSError) as exc:
            task["error"] = str(exc)
        process = task["process"]
        if process.is_alive():
            self.pdf_extract_poll_job = self.root.after(
                80, lambda: self._poll_pdf_extraction(token, book_id, path, signature))
            return
        process.join(timeout=0.1)
        try:
            task["connection"].close()
        except Exception:
            pass
        result = task.get("result")
        error = task.get("error")
        self.pdf_extract_task = None
        self.pdf_extract_busy = False
        if result is not None:
            self._finish_pdf_extraction(token, book_id, path, signature, result)
        elif error:
            self._finish_pdf_extraction_error(token, error)
        else:
            self._finish_pdf_extraction_error(token, f"PDF worker stopped unexpectedly (exit code {process.exitcode}).")

    def _finish_pdf_extraction_error(self, token, error):
        if token != self.pdf_extract_token:
            return
        try:
            self.pdf_extract_cancel_btn.pack_forget()
            self.pdf_extract_cancel_btn.config(text="Cancel text prep", state="normal")
        except Exception:
            pass
        self.status.config(text=f"PDF text preparation failed: {str(error)[:240]}")
        log_play(f"PDF extraction worker failed: {error}")

    def _finish_pdf_extraction(self, token, book_id, path, signature, result):
        if token != self.pdf_extract_token:
            return
        try:
            self.pdf_extract_cancel_btn.pack_forget()
            self.pdf_extract_cancel_btn.config(text="Cancel text prep", state="normal")
        except Exception:
            pass
        try:
            if not Path(path).is_file() or pdf_signature(path) != signature:
                raise OCRError("The PDF changed while text preparation was running; results were not cached.")
        except Exception as exc:
            self.status.config(text=f"PDF text preparation was not saved: {exc}")
            return
        book_record = next((b for b in self.books if str(b.get("id", "")) == str(book_id)), None)
        if book_record is None:
            self.status.config(text="PDF text preparation finished, but the book is no longer in the library.")
            return
        page_texts = sorted((int(n), str(t)) for n, t in result.get("pages", []) if str(t).strip())
        complete = bool(result.get("complete", False))
        note = str(result.get("note", ""))
        save_pdf_cache(book_record, path, page_texts, note, complete=complete)
        if self.book is book_record and self.pdf is not None and str(self.pdf_path) == str(path):
            self.pdf_page_texts = {int(n): str(t) for n, t in page_texts}
            self.pdf_cache_complete = complete
            old_count = len(self.paragraphs)
            self.paragraphs, self.segment_pages, self.segment_cues = self.build_pdf_narration_segments(
                page_texts, book_title=book_record.get("title", ""))
            self.full_text = "\n\n".join(text for _page, text in page_texts)
            self._pdf_narration_cache_fingerprint = pdf_page_texts_fingerprint(page_texts)
            self._pdf_narration_cue_signature = self.pdf_narration_cue_signature()
            if book_record.get("segment_count") not in (None, len(self.paragraphs)) and old_count != len(self.paragraphs):
                book_record["audio_segment"] = 0
                self.segment_index = 0
            book_record["segment_count"] = len(self.paragraphs)
            save_library(self.books)
            text_pages = sorted(set(self.segment_pages))
            author = f" · {book_record['author']}" if book_record.get("author") else ""
            self.meta.config(text=f"Original PDF{author} · {len(self.pdf)} pages · readable text on {len(text_pages)} pages")
            self.update_page_source_badge()
        if result.get("cancelled"):
            self.status.config(text=(f"Text preparation cancelled. Saved {len(page_texts)} page(s); "
                                     "reopen this PDF to resume. Search includes the saved pages."))
        elif complete:
            text_pages = len({int(n) for n, text in page_texts if str(text).strip()})
            self.status.config(text=f"Searchable text ready · extracted text on {text_pages}/{result.get('page_count', len(self.pdf) if self.pdf else 0)} pages.")
        else:
            self.status.config(text="Some PDF pages could not be prepared; cached pages remain searchable.")

    def _open_text_book(self, book):
        path = book.get("path", "")
        text = load_book_text(book)
        self.segment_pages = None
        self.segment_cues = []
        if not text.strip() and book.get("format") == ".pdf":
            cached = load_pdf_cache(book, None)  # the PDF file is gone; use saved text
            if cached:
                text = "\n\n".join(t for _p, t in cached[0])
        if not text.strip():
            messagebox.showwarning(APP, "The original file can't be found and no saved text exists for this book.\n"
                                        "Remove it from the library and add it again.")
        self.full_text = text
        self.paragraphs = split_paragraphs(text)
        self.segment_pages = None
        self._pdf_narration_cache_fingerprint = None
        self._pdf_narration_cue_signature = None
        book["segment_count"] = len(self.paragraphs)
        self.segment_index = min(int(book.get("audio_segment", 0)), max(0, len(self.paragraphs) - 1))
        self.toc = [(t, "para", i, 1) for t, i in map_toc_to_paragraphs(book.get("toc", []), self.paragraphs)]
        self.book_title.config(text=book["title"])
        note = ""
        if book.get("format") == ".pdf":
            note = " · original PDF file not found, showing saved text"
        author = f"{book['author']} · " if book.get("author") else ""
        self.meta.config(text=f"{author}{len(text):,} characters · {len(self.paragraphs)} paragraphs · Text view{note}")
        self.render_text_book()
        self.status.config(text="Text book loaded.")

    def render_text_book(self):
        self.show_text_view()
        self.loading_text = True
        headings = {i for _t, k, i, _l in self.toc if k == "para"}
        self.text.configure(state="normal"); self.text.delete("1.0", tk.END)
        for i, para in enumerate(self.paragraphs):
            self.text.mark_set(f"para_{i}", "end-1c"); self.text.mark_gravity(f"para_{i}", "left")
            tags = ["paragraph"]
            if i in headings:
                tags.append("heading")
            if is_persian(para):
                tags.append("rtl")
            self.text.insert(tk.END, display_text(para) + "\n", tuple(tags))
        self.text.configure(state="disabled", exportselection=False)
        self.apply_text_style()
        self.text_page_starts = group_text_pages(self.paragraphs)
        k = max(0, min(int(self.book.get("scroll_para", 0)), max(0, len(self.paragraphs) - 1)))
        self.page_index = max(0, bisect.bisect_right(self.text_page_starts, k) - 1)
        self.loading_text = False
        self.root.update_idletasks()
        if k > 0:
            self.text.yview(f"para_{k}")
        else:
            self.text.yview_moveto(0)
        self.update_page_label()
        self._apply_text_annotations()
        self.text.focus_set()

    def show_pdf_view(self):
        self.clear_viewer()
        self.viewer.rowconfigure(1, weight=0)
        self.pdf_canvas.grid(row=0, column=0, sticky="nsew")
        self.pdf_scroll.grid(row=0, column=1, sticky="ns")
        self.pdf_hscroll.grid(row=1, column=0, sticky="ew")

    def show_text_view(self):
        self.clear_viewer()
        self.text.grid(row=0, column=0, sticky="nsew"); self.text_scroll.grid(row=0, column=1, sticky="ns")

    # ------------------------------------------------------------ PDF pages
    def _note_user_scroll(self, event=None):
        self._user_scroll_at = time.monotonic()

    def pdf_mousewheel(self, event):
        self._note_user_scroll()
        self.pdf_canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")

    def _pdf_pan_start(self, event):
        """Start PDF panning, or begin a stored-coordinate highlight selection."""
        if self.pdf is None:
            return
        if self._annotation_mode == "pdf_highlight":
            x, y = self.pdf_canvas.canvasx(event.x), self.pdf_canvas.canvasy(event.y)
            self._annotation_drag_start = (x, y)
            if self._annotation_preview is not None:
                self.pdf_canvas.delete(self._annotation_preview)
            self._annotation_preview = self.pdf_canvas.create_rectangle(
                x, y, x, y, outline="#ffd400", width=2, dash=(4, 2), tags="annotation_preview")
            return "break"
        self.pdf_canvas.focus_set()
        self.pdf_canvas.scan_mark(event.x, event.y)
        self._pdf_pan_origin = (int(event.x), int(event.y))
        self.pdf_canvas.configure(cursor="fleur")
        return "break"

    def _pdf_pan_motion(self, event):
        if self._annotation_mode == "pdf_highlight" and self._annotation_drag_start is not None:
            x, y = self.pdf_canvas.canvasx(event.x), self.pdf_canvas.canvasy(event.y)
            x0, y0 = self._annotation_drag_start
            if self._annotation_preview is not None:
                self.pdf_canvas.coords(self._annotation_preview, x0, y0, x, y)
            return "break"
        if self._pdf_pan_origin is None:
            return
        self.pdf_canvas.scan_dragto(event.x, event.y, gain=1)
        if (abs(int(event.x) - self._pdf_pan_origin[0]) > 2 or
                abs(int(event.y) - self._pdf_pan_origin[1]) > 2):
            self._note_user_scroll()
        return "break"

    def _pdf_pan_end(self, _event=None):
        if self._annotation_mode == "pdf_highlight" and self._annotation_drag_start is not None:
            self._finish_pdf_annotation_selection()
            return "break"
        if self._pdf_pan_origin is not None:
            self._pdf_pan_origin = None
            try:
                self.pdf_canvas.configure(cursor="")
            except tk.TclError:
                pass
        return "break"

    def request_render(self, delay=120):
        """Draw the page once, shortly after the last resize/zoom event."""
        if self.pdf is None:
            return
        if self._render_job is not None:
            try:
                self.root.after_cancel(self._render_job)
            except Exception:
                pass
        self._render_job = self.root.after(delay, self._run_render)

    def _run_render(self):
        self._render_job = None
        self.render_pdf_page()

    def render_pdf_page(self, force=False):
        """Request a cached/background render; never call PyMuPDF on the GUI thread."""
        self.sync_pdf_theme_button()
        if self.pdf is None or not self.pdf_path:
            return
        try:
            canvas_w = self.pdf_canvas.winfo_width()
            if canvas_w < 50:
                return  # window not laid out yet; <Configure> will call us again
            page = self.pdf.load_page(self.pdf_page)
            available = max(350, canvas_w - 28)
            base = min(2.0, available / max(1.0, page.rect.width))
            scale = max(0.2, min(4.0, base * self.pdf_zoom))
            display_theme = self.current_pdf_display_theme()
            view_key = (self.pdf_page, available, round(scale, 3), self.theme, display_theme)
            if view_key == self._render_key and not force:
                return
            cache_key = (tuple(self.pdf_signature or ()), self.pdf_page, available, round(scale, 3))
            pending_key = (cache_key, view_key)
            page_changed = self._render_key is None or self._render_key[0] != self.pdf_page
            yfrac = self.pdf_canvas.yview()[0]
            cached_png = self._render_cache.get(cache_key)
            if cached_png is not None:
                self._render_token += 1
                self._display_pdf_render(cached_png, view_key, page_changed, yfrac, available, scale)
                return
            if self._render_future is not None:
                if self._render_pending_key == pending_key and not force:
                    return
                try:
                    self._render_future.cancel()
                except Exception:
                    pass
            self._render_token += 1
            token = self._render_token
            self._render_pending_key = pending_key
            self._render_context = (view_key, page_changed, yfrac, available, scale, cache_key)
            self._render_future = get_pdf_executor().submit(
                pdf_render_page_worker, self.pdf_path, self.pdf_page, scale)
            self._poll_render_future(token)
        except Exception as exc:
            self.status.config(text=f"Could not render PDF page: {exc}")

    def _poll_render_future(self, token):
        if token != self._render_token or self._render_future is None:
            return
        future = self._render_future
        if not future.done():
            self._render_poll_job = self.root.after(45, lambda: self._poll_render_future(token))
            return
        self._render_future = None
        self._render_pending_key = None
        try:
            _width, _height, png_bytes = future.result()
            context = self._render_context
            if context is None:
                return
            view_key, page_changed, yfrac, available, scale, cache_key = context
            self._render_cache.put(cache_key, png_bytes)
            self._display_pdf_render(png_bytes, view_key, page_changed, yfrac, available, scale)
        except Exception as exc:
            self.status.config(text=f"Could not render PDF page: {exc}")

    def _display_pdf_render(self, png_bytes, view_key, page_changed, yfrac, available, scale):
        from PIL import Image
        try:
            pre_y = float(self.pdf_canvas.yview()[0])      # where the user is NOW
        except Exception:
            pre_y = yfrac
        user_recent = time.monotonic() - self._user_scroll_at < 15.0
        with Image.open(io.BytesIO(png_bytes)) as source:
            image = source.convert("RGB")
        display_theme = view_key[4] if len(view_key) > 4 else (self.theme if self.theme != "light" else "original")
        image = themed_pdf_image(image, display_theme)
        self.pdf_photo = ImageTk.PhotoImage(image)
        pix_w, pix_h = image.size
        ox = max(10, (available - pix_w) // 2) if pix_w + 20 <= available else 10
        self.pdf_canvas.delete("all")
        self.pdf_canvas.create_image(ox, 12, anchor="nw", image=self.pdf_photo)
        self.pdf_canvas.configure(scrollregion=(0, 0, max(available, pix_w + 20), pix_h + 24))
        self.pdf_canvas.yview_moveto(0 if page_changed else (pre_y if user_recent else yfrac))
        if page_changed:
            self.pdf_canvas.xview_moveto(0)
        self._render_key = view_key
        self.pdf_origin = (ox, 12)
        self.pdf_scale = scale
        self.draw_find_marks()
        self.draw_reading_highlight(scroll=page_changed)
        self.draw_saved_pdf_annotations()

    def close_pdf(self):
        self._annotation_mode = False
        self._annotation_drag_start = None
        self._annotation_preview = None
        for _future in list(getattr(self, "_hl_pending", {}).values()):
            try:
                _future.cancel()
            except Exception:
                pass
        self._hl_close_paddle()
        self._hl_pending = {}; self._hl_ocr_gave_up = set(); self._hl_scrolled_key = None
        self._read_hl = None; self._hl_cache = {}; self._hl_hint = {}; self._hl_notice_pages = set()
        # Invalidate late worker replies whenever the document changes.
        self._render_token += 1
        if self._render_future is not None:
            try:
                self._render_future.cancel()
            except Exception:
                pass
        self._render_future = None
        self._render_pending_key = None
        self._render_context = None
        if self.pdf_extract_task is not None:
            task = self.pdf_extract_task
            try:
                task["cancel_event"].set()
                process = task["process"]
                process.join(timeout=0.15)
                if process.is_alive():
                    process.terminate()
                    process.join(timeout=0.5)
                task["connection"].close()
            except Exception:
                pass
            self.pdf_extract_task = None
        self.pdf_extract_token += 1
        self.pdf_extract_busy = False
        if getattr(self, "pdf_extract_cancel_btn", None) is not None:
            try:
                self.pdf_extract_cancel_btn.pack_forget()
                self.pdf_extract_cancel_btn.config(text="Cancel text prep", state="normal")
            except tk.TclError:
                pass
        if self.pdf is not None:
            try:
                self.pdf.close()  # metadata proxy; no native PDF handle exists here
            except Exception:
                pass
        self.pdf = None
        self.pdf_path = None
        self.pdf_signature = None
        self.pdf_page_texts = {}
        self._pdf_narration_cache_fingerprint = None
        self._pdf_narration_cue_signature = None
        self.pdf_cache_complete = True
        self.pdf_photo = None
        self._render_key = None
        self._render_cache.clear()

    # ------------------------------------------------------------ paging
    def update_page_source_badge(self):
        """Show a compact plain-text status for the current PDF page source."""
        label_widget = getattr(self, "page_source_label", None)
        if label_widget is None:
            return
        try:
            if self.pdf is None or not self.book:
                label_widget.pack_forget()
                return
            if not label_widget.winfo_manager():
                label_widget.pack(side="right", padx=(8, 0), anchor="e")

            page_number = int(self.pdf_page)
            page_text = str((self.pdf_page_texts or {}).get(page_number, "") or "").strip()
            if not page_text:
                # Narration segments are the same cached page text, but may be
                # populated while the cache synchronization callback is settling.
                page_text = "\n".join(
                    str(self.paragraphs[index])
                    for index, segment_page in enumerate(self.segment_pages or [])
                    if int(segment_page) == page_number and index < len(self.paragraphs)
                ).strip()

            if page_text:
                source_tag = str((self.book.get("ocr_pages", {}) or {}).get(str(page_number), ""))
                source_label = pdf_page_text_source_label(source_tag)
                status = f"Using {source_label}"
            elif bool(getattr(self, "pdf_extract_busy", False)):
                status = "Preparing text…"
            else:
                status = "No text available"

            label_widget.configure(text=status)
        except (tk.TclError, AttributeError, TypeError, ValueError):
            # This status is informational; a theme/teardown race must not
            # interfere with PDF navigation or narration.
            return

    def update_page_label(self):
        if self.pdf is not None:
            total = len(self.pdf); current = self.pdf_page + 1
        else:
            total = max(1, len(self.text_page_starts)); current = self.page_index + 1
        self.page_var.set(str(current))
        self.page_total_label.config(text=f"of {total}")
        self.prev_btn.config(state="normal" if current > 1 else "disabled")
        self.next_btn.config(state="normal" if current < total else "disabled")
        self.update_page_source_badge()

    # ------------------------------------------------------------ export audiobook
    def save_export_prefs(self, values):
        """Remember the Export Audiobook choices. Stored under their OWN settings key."""
        ae.save_export_settings(self.settings, values)
        save_settings(self.settings)

    def _cancel_export(self):
        window = getattr(self, "_export_window", None)
        if window is not None:
            try:
                window.shutdown()
            except Exception as exc:
                log_play(f"export shutdown: {exc}")

    def build_export_context(self):
        """What the Export Audiobook window needs from the open book. Nothing is modified, and
        none of the live Smart Reading settings is read: the export has its own."""
        is_pdf = self.pdf is not None
        title = str(self.book.get("title") or "Audiobook")
        kokoro_ok = self.kokoro_ready()
        voices = [ae.VoiceChoice(c["key"], c["label"], c["engine"], (c["engine"] != "kokoro") or kokoro_ok,
                                 "" if (c["engine"] != "kokoro") or kokoro_ok else "Voice files not installed")
                  for c in CHARACTERS]
        persian_label = "the Persian voice (Classic \u00b7 Farid)"

        def build_segments(items, smart):
            on = bool(smart["enabled"])
            return build_pdf_segments(
                items, book_title=(title if is_pdf else ""), include_cues=True,
                paragraph_pause=smart["paragraph_pause"] if on else 0.0,
                heading_pause=smart["heading_pause"] if on else 0.0,
                unmarked_pause=smart["unmarked_pause"] if on else 0.0,
                long_pause=smart["long_pause"] if on else 0.0,
                long_paragraph_chars=int(smart["long_paragraph_chars"]))

        def make_engine(voice_key):
            ch = character_by_key(voice_key)
            if ch["engine"] == "kokoro" and not self.kokoro_ready():
                raise ae.ExportError(f"The voice '{ch['label']}' is not set up on this computer, so it cannot be used "
                                     "for the audiobook. Choose another voice, or finish setting up the free voices first.")
            persian_id = VOICES["Narrator"]["fa"]
            if ch["engine"] == "kokoro":
                english_id = f"kokoro:{ch['voice']}:{ch['lang']}"
                english_text = f"English text: {ch['label']} (offline)."
            else:
                english_id = VOICES["Narrator"]["en"]
                english_text = f"English text: {ch['label']} (needs internet)."
            _KPROC.provider = getattr(self, "kokoro_device", "cpu")

            def voice_for(para):                      # the same routing live reading uses
                return persian_id if is_persian(para) else english_id
            dictionary_entries = pronunciation.clean_entries(
                (self.book or {}).get("pronunciation_dictionary", []))

            def export_synth(text, voice_id, speed):
                spoken = pronunciation.apply_pronunciations(text, dictionary_entries, voice_id)
                return synthesize_chunk(spoken, voice_id, speed)

            def export_stream(text, voice_id, speed):
                spoken = pronunciation.apply_pronunciations(text, dictionary_entries, voice_id)
                yield from synthesize_stream_chunk(spoken, voice_id, speed)

            stream = export_stream if (ch["engine"] == "kokoro" and self.kokoro_method == "stream") else None
            return ae.Engine(voice_for, export_synth, stream,
                             f"{english_text}\nPersian text always uses {persian_label} (needs internet); "
                             "personal pronunciation rules are applied before speech generation.")

        def text_ready():
            if is_pdf and not self.pdf_cache_complete:
                return False, ("The book's text is still being prepared in the background. Wait until it has finished "
                               "(watch the status line), then export.")
            if getattr(self, "ocr_busy", False):
                return False, "An OCR run is in progress. Wait until it has finished so that those pages are included."
            return True, ""

        return ae.ExportContext(
            kind="pdf" if is_pdf else "text", title=title,
            total_pages=len(self.pdf) if is_pdf else max(1, len(self.text_page_starts)),
            toc=list(self.toc or []), voices=voices, default_voice=self.voice_key,
            build_segments=build_segments, make_engine=make_engine, is_rtl_paragraph=is_persian,
            persian_voice_label=persian_label,
            page_texts=dict(self.pdf_page_texts) if is_pdf else {},
            paragraphs=[] if is_pdf else list(self.paragraphs or split_paragraphs(self.full_text)),
            page_starts=[] if is_pdf else list(self.text_page_starts),
            retitle=self._retitled_page_texts if is_pdf else None, text_ready=text_ready)

    def show_export_audiobook(self):
        window = getattr(self, "_export_window", None)
        try:
            if window is not None and window.win.winfo_exists():
                window.win.lift()
                window.win.focus_force()
                return
        except tk.TclError:
            pass
        if not self.book or (self.pdf is None and not (self.paragraphs or self.full_text)):
            messagebox.showinfo(APP, "Open a book first, then choose Tools > Export audiobook.")
            return
        if self.playing or self.paused:
            messagebox.showinfo(APP, "Press Stop first, then open Export audiobook.\n\nExporting uses the same voices, "
                                     "so it cannot run while the book is being read aloud.")
            return
        try:
            context = self.build_export_context()
        except Exception as exc:
            messagebox.showerror("Export Audiobook", f"The book could not be prepared for export:\n{exc}")
            return
        self._export_window = export_ui.ExportAudiobookWindow(
            self, context, on_closed=lambda: setattr(self, "_export_window", None))

    def show_page_chooser(self):
        """A window with every page of the PDF as a small picture; click one to go there."""
        if self.pdf is None or not self.pdf_path:
            messagebox.showinfo(APP, "Open a PDF book first. This view shows all of its pages.")
            return
        existing = getattr(self, "_chooser_window", None)
        try:
            if existing is not None and existing.winfo_exists():
                existing.lift(); existing.focus_force()
                return
        except tk.TclError:
            pass
        from PIL import Image as PILImage
        palette = self.palette()
        CELL_W, CELL_H, GAP = 150, 210, 12
        total_pages = len(self.pdf)
        win = tk.Toplevel(self.root)
        self._chooser_window = win
        win.title(f"All pages of {self.book.get('title', 'this book')} - click a page")
        win.configure(bg=palette["bg"])
        screen_w, screen_h = win.winfo_screenwidth(), win.winfo_screenheight()
        win.geometry(f"{min(1250, int(screen_w * 0.8))}x{min(900, int(screen_h * 0.85))}+60+40")
        win.minsize(420, 360)
        header = ttk.Frame(win, padding=(12, 8))
        header.pack(fill="x")
        info = ttk.Label(header, text=f"{total_pages} pages. Click a page to go there. You are on page {self.pdf_page + 1}.")
        info.pack(side="left")
        ttk.Button(header, text="Close", command=win.destroy).pack(side="right")
        body = ttk.Frame(win)
        body.pack(fill="both", expand=True)
        canvas = tk.Canvas(body, bg=palette["canvas"], highlightthickness=0)
        bar = ttk.Scrollbar(body, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)
        pdf_path = self.pdf_path
        ink = palette.get("fg", "#111111")
        st = {"cols": 1, "photos": {}, "alive": True, "job": None, "width": 0, "first": True}

        def scale_for(page):
            rect = self.pdf.load_page(page).rect
            return max(0.05, min((CELL_W - 8) / max(1.0, float(rect.width)), (CELL_H - 30) / max(1.0, float(rect.height))))

        loader = ThumbnailLoader(lambda page: get_pdf_executor().submit(
            pdf_render_page_worker, pdf_path, int(page), scale_for(page)))

        def draw_frames():
            canvas.delete("all")
            st["photos"] = {}
            loader.done.clear()
            st["cols"], _rows, total_h = thumb_grid_layout(canvas.winfo_width(), total_pages, CELL_W, CELL_H, GAP)
            canvas.configure(scrollregion=(0, 0, max(1, canvas.winfo_width()), total_h))
            for page in range(total_pages):
                x, y = thumb_cell_origin(page, st["cols"], CELL_W, CELL_H, GAP)
                current = page == self.pdf_page
                canvas.create_rectangle(x, y, x + CELL_W, y + CELL_H, outline=("#e0a800" if current else palette.get("border", "#888888")),
                                        width=(3 if current else 1), fill=palette.get("field", "#ffffff"), tags=("cell", f"c{page}"))
                canvas.create_text(x + CELL_W // 2, y + CELL_H - 12, text=str(page + 1), fill=ink,
                                   font=("Segoe UI", 9, "bold" if current else "normal"), tags=("num", f"n{page}"))

        def refresh():
            if not st["alive"]:
                return
            try:
                top, bottom = canvas.canvasy(0), canvas.canvasy(canvas.winfo_height())
                wanted = thumbs_in_view(top, bottom, st["cols"], total_pages, CELL_H, GAP)
                # nearest the middle of the view first
                middle = (top + bottom) / 2
                wanted.sort(key=lambda p: abs(thumb_cell_origin(p, st["cols"], CELL_W, CELL_H, GAP)[1] - middle))
                loader.want(wanted)
                for page, payload in loader.poll():
                    width_px, height_px, png = payload
                    photo = ImageTk.PhotoImage(PILImage.open(io.BytesIO(png)))
                    st["photos"][page] = photo
                    x, y = thumb_cell_origin(page, st["cols"], CELL_W, CELL_H, GAP)
                    canvas.create_image(x + (CELL_W - photo.width()) // 2, y + 4, anchor="nw", image=photo, tags=("thumb", f"t{page}"))
                # keep memory bounded: drop pictures far from the view
                if len(st["photos"]) > 240:
                    keep = set(wanted)
                    for page in [p for p in st["photos"] if p not in keep][:len(st["photos"]) - 240]:
                        canvas.delete(f"t{page}")
                        st["photos"].pop(page, None)
                        loader.forget(page)
            except tk.TclError:
                return
            st["job"] = win.after(80, refresh)

        def on_configure(event):
            if event.width == st["width"]:
                return
            st["width"] = event.width
            # keep the same page at the top after the grid is re-laid out; the very first
            # layout starts on the page you are reading
            if st["first"]:
                anchor_page, st["first"] = self.pdf_page, False
                anchor_offset = 60
            else:
                top = canvas.canvasy(0)
                anchor_page = min(total_pages - 1, max(0, int((top - GAP) // (CELL_H + GAP))) * st["cols"])
                anchor_offset = 0
            draw_frames()
            _x, anchor_y = thumb_cell_origin(anchor_page, st["cols"], CELL_W, CELL_H, GAP)
            _c, _r, total_h = thumb_grid_layout(canvas.winfo_width(), total_pages, CELL_W, CELL_H, GAP)
            canvas.yview_moveto(max(0.0, min(1.0, (anchor_y - anchor_offset) / max(1, total_h))))

        def on_click(event):
            index = thumb_index_at(canvas.canvasx(event.x), canvas.canvasy(event.y), st["cols"], total_pages, CELL_W, CELL_H, GAP)
            if index is not None:
                close()
                self.goto_page(index)

        def close():
            st["alive"] = False
            loader.cancel()
            try:
                win.destroy()
            except tk.TclError:
                pass

        canvas.bind("<Configure>", on_configure)
        canvas.bind("<Button-1>", on_click)
        canvas.bind("<MouseWheel>", lambda e: canvas.yview_scroll(int(-1 * (e.delta / 120)) * 3, "units"))
        win.bind("<Escape>", lambda e: close())
        win.protocol("WM_DELETE_WINDOW", close)
        refresh()

    def go_to_typed_page(self):
        """Jump to the page number typed in the page box."""
        if not self.book:
            self.status.config(text="Open a book first, then type a page number.")
            return
        total = len(self.pdf) if self.pdf is not None else max(1, len(self.text_page_starts))
        n = parse_page_number(self.page_var.get(), total)
        if n is None:
            self.status.config(text=f"Please type a page number from 1 to {total}.")
            self.update_page_label()
            return
        self.root.focus_set()
        self.goto_page(n - 1)

    def goto_page(self, n):
        if self.pdf is not None:
            self.pdf_page = max(0, min(n, len(self.pdf) - 1))
            if self.book:
                self.book["page"] = self.pdf_page
                save_library(self.books)
            self.render_pdf_page(); self.update_page_label(); self.update_progress()
        else:
            starts = self.text_page_starts
            self.page_index = max(0, min(n, len(starts) - 1))
            self.scroll_to_para(starts[self.page_index])
            self.update_page_label()

    def scroll_to_para(self, i):
        if not self.paragraphs:
            return
        i = max(0, min(int(i), len(self.paragraphs) - 1))
        self.text.yview(f"para_{i}")
        self.root.after(30, self._on_text_scrolled)

    def previous_page(self):
        self.goto_page((self.pdf_page if self.pdf is not None else self.page_index) - 1)

    def next_page(self):
        self.goto_page((self.pdf_page if self.pdf is not None else self.page_index) + 1)

    def top_paragraph(self):
        """Index of the first paragraph at/below the top of the text view (binary search)."""
        n = len(self.paragraphs)
        if n == 0:
            return 0
        try:
            top = self.text.index("@0,0")
            lo, hi = 0, n
            while lo < hi:
                mid = (lo + hi) // 2
                if self.text.compare(f"para_{mid}", ">=", top):
                    hi = mid
                else:
                    lo = mid + 1
            return min(lo, n - 1)
        except tk.TclError:
            return 0

    def _text_yscroll(self, first, last):
        self.text_scroll.set(first, last)
        if self._scroll_job is None and self.pdf is None and self.book is not None and not self.loading_text:
            self._scroll_job = self.root.after(250, self._on_text_scrolled)

    def _on_text_scrolled(self):
        self._scroll_job = None
        if self.pdf is not None or not self.book or not self.paragraphs or self.loading_text:
            return
        k = self.top_paragraph()
        idx = max(0, bisect.bisect_right(self.text_page_starts, k) - 1)
        changed = idx != self.page_index
        self.page_index = idx
        if changed:
            self.update_page_label(); self.update_progress()
        if abs(k - int(self.book.get("scroll_para", 0))) >= 3:
            self.book["scroll_para"] = k
            save_library(self.books)

    def persist_view(self):
        """Save the exact reading position (called when the app closes)."""
        try:
            if self.book is not None and self.pdf is None and self.paragraphs:
                self.book["scroll_para"] = self.top_paragraph()
            save_library(self.books)
        except Exception:
            pass

    # -------------------------------------------------------- contents (TOC)
    def show_contents(self):
        if not self.book or not self.toc:
            messagebox.showinfo(APP, "No table of contents was found in this book.")
            return
        P = self.palette()
        win = tk.Toplevel(self.root)
        win.title("Contents"); win.geometry("440x540"); win.configure(bg=P["bg"]); win.transient(self.root)
        win.columnconfigure(0, weight=1); win.rowconfigure(0, weight=1)
        lb = tk.Listbox(win, font=("Segoe UI", 10), relief="flat", activestyle="none",
                        bg=P["list_bg"], fg=P["list_fg"], selectbackground=P["select_bg"],
                        selectforeground=P["select_fg"], highlightthickness=0)
        sb = ttk.Scrollbar(win, command=lb.yview); lb.configure(yscrollcommand=sb.set)
        lb.grid(row=0, column=0, sticky="nsew", padx=(8, 0), pady=8); sb.grid(row=0, column=1, sticky="ns", pady=8, padx=(0, 4))
        for title, _k, _t, level in self.toc:
            lb.insert(tk.END, "     " * max(0, min(level, 4) - 1) + "  " + title)
        cur_pos = self.pdf_page if self.pdf is not None else self.top_paragraph()
        current = 0
        for i, (_t, _k, target, _l) in enumerate(self.toc):
            if target <= cur_pos:
                current = i
        lb.selection_set(current); lb.see(current); lb.activate(current)

        def go(event=None):
            sel = lb.curselection()
            if sel:
                self.jump_to_toc(self.toc[sel[0]])
                win.destroy()
        lb.bind("<Double-Button-1>", go); lb.bind("<Return>", go)
        win.bind("<Escape>", lambda e: win.destroy())
        lb.focus_set()

    def jump_to_toc(self, entry):
        _title, kind, target, _lvl = entry
        if kind == "page" and self.pdf is not None:
            self.goto_page(target)
        elif kind == "para":
            self.scroll_to_para(target)
        self.status.config(text=f"Jumped to: {entry[0][:60]}")

    # ----------------------------------------------------------------- find
    def open_find(self):
        # Find is a toggle: clicking Find again or pressing Ctrl+F a second time
        # closes it, including while Focus mode is active.
        if self.find_frame.winfo_ismapped():
            self.close_find()
            return
        if not self.book:
            self.status.config(text="Open a book first, then use Find.")
            return
        self.find_frame.grid()
        self.find_entry.focus_set(); self.find_entry.select_range(0, tk.END)

    def close_find(self):
        self.find_token += 1  # invalidates a search still running
        if self._find_future is not None:
            try:
                self._find_future.cancel()
            except Exception:
                pass
        self._find_future = None
        self.find_frame.grid_remove()
        self.clear_find_marks()
        self.find_hits = []; self.find_pos = -1; self.find_query = ""; self.find_marks = {}
        self.find_count.config(text="")
        if self.book is not None:
            self.root.focus_set()

    def clear_find_marks(self):
        try:
            self.text.tag_remove("find", "1.0", tk.END); self.text.tag_remove("findcur", "1.0", tk.END)
            self.pdf_canvas.delete("findmark")
        except tk.TclError:
            pass

    def find_next(self, direction):
        query = self.find_var.get().strip()
        if not query or not self.book:
            return
        if query != self.find_query:
            self.run_find(query)
            return
        if not self.find_hits:
            return
        self.find_pos = (self.find_pos + direction) % len(self.find_hits)
        self.show_find_hit()

    def run_find(self, query):
        self.find_token += 1
        self.find_query = query
        self.find_hits = []
        self.find_pos = -1
        self.find_marks = {}
        self.clear_find_marks()
        if self.pdf is not None:
            self.find_count.config(text="Searching native and OCR text…")
            token, path, start_page = self.find_token, self.pdf_path, self.pdf_page
            try:
                if self._find_future is not None:
                    self._find_future.cancel()
                self._find_future = get_pdf_executor().submit(
                    pdf_native_search_worker, path, query, 2000)
                self._poll_pdf_find(token, query, start_page)
            except Exception as exc:
                self.find_count.config(text="Search could not start")
                self.status.config(text=f"PDF search failed: {exc}")
            return
        count = tk.IntVar(); pos = "1.0"
        while len(self.find_hits) < 5000:
            idx = self.text.search(query, pos, tk.END, nocase=True, count=count)
            if not idx:
                break
            length = max(1, count.get())
            self.text.tag_add("find", idx, f"{idx}+{length}c")
            self.find_hits.append((idx, length))
            pos = f"{idx}+{length}c"
        self._finish_find(start_index=None)

    def _poll_pdf_find(self, token, query, start_page):
        if token != self.find_token or self._find_future is None:
            return
        future = self._find_future
        if not future.done():
            self._find_poll_job = self.root.after(55, lambda: self._poll_pdf_find(token, query, start_page))
            return
        self._find_future = None
        try:
            native_hits = future.result()
        except Exception as exc:
            native_hits = []
            log_play(f"native PDF find failed: {exc}")
            self.status.config(text=f"Native PDF search failed; checking cached text: {exc}")
        hits = merge_pdf_search_hits(
            native_hits, sorted(self.pdf_page_texts.items()), query, limit=2000)
        self._pdf_find_done(token, hits, start_page)

    def _pdf_find_done(self, token, hits, start_page):
        if token != self.find_token:
            return
        self.find_hits = hits
        self.find_marks = {}
        for gi, hit in enumerate(hits):
            self.find_marks.setdefault(int(hit["page"]), []).append(
                (gi, hit.get("rect"), hit.get("source", "PDF"), hit.get("snippet", "")))
        self._finish_find(start_index=next((i for i, hit in enumerate(hits)
                                             if int(hit["page"]) >= start_page), 0))
        if not self.pdf_cache_complete:
            self.status.config(text="Search includes current cached text; PDF text preparation is still running.")
        elif any(hit.get("rect") is None for hit in hits):
            self.status.config(text="Search includes OCR/cached text matches. OCR matches are page-level because older OCR caches do not include word coordinates.")

    def _finish_find(self, start_index):
        if not self.find_hits:
            self.find_count.config(text="No matches")
            self.find_pos = -1
            return
        if start_index is None:  # text book: first match at/after the top of the view
            top = self.text.index("@0,0")
            start_index = next((i for i, (idx, _l) in enumerate(self.find_hits)
                                if self.text.compare(idx, ">=", top)), 0)
        self.find_pos = start_index
        self.show_find_hit()

    def show_find_hit(self):
        n = len(self.find_hits)
        if not n or self.find_pos < 0:
            return
        self.find_count.config(text=f"{self.find_pos + 1} of {n}" + ("+" if n >= 2000 else ""))
        if self.pdf is not None:
            hit = self.find_hits[self.find_pos]
            page = int(hit["page"])
            if page != self.pdf_page:
                self.goto_page(page)
            self.render_pdf_page()
            self.draw_find_marks(scroll_to_current=True)
            if hit.get("rect") is None:
                self.status.config(text=f"Text match on PDF page {page + 1}: {hit.get('snippet', '')}")
        else:
            idx, length = self.find_hits[self.find_pos]
            self.text.tag_remove("findcur", "1.0", tk.END)
            self.text.tag_add("findcur", idx, f"{idx}+{length}c")
            self.text.see(idx)
            self.root.after(30, self._on_text_scrolled)

    # ------------------------------------------------- reading highlight
    def toggle_reading_highlight(self):
        self.read_highlight_on = bool(self.hl_var.get())
        self.settings["read_highlight"] = self.read_highlight_on
        save_settings(self.settings)
        if not self.read_highlight_on:
            self.clear_reading_highlight()
            self._hl_close_paddle()
            self.status.config(text="Reading highlight is off.")
            return
        if self.pdf is None:
            self.status.config(text="Reading highlight is on. It works on PDF books.")
        elif self.playing and self._hl_last_piece:
            self.status.config(text="Reading highlight is on.")
            self.update_reading_highlight(*self._hl_last_piece)
        else:
            self.status.config(text="Reading highlight is on. It follows the narrator while reading a PDF.")

    def test_reading_highlight(self):
        """Tools menu: check the highlight on the page on screen, no audio needed."""
        if self.pdf is None or not self.book or self.segment_pages is None:
            messagebox.showinfo(APP, "Open a PDF book first.")
            return
        if not self.read_highlight_on:
            self.hl_var.set(True)
            self.toggle_reading_highlight()
        page = self.pdf_page
        parts = [normalize_text(p) for i, p in enumerate(self.paragraphs)
                 if i < len(self.segment_pages) and int(self.segment_pages[i]) == page]
        if not parts:
            messagebox.showinfo("Reading highlight test",
                                f"PDF page {page + 1} has no readable text in Heshbil (picture or scanned page).\n"
                                "Run OCR on it first; scanned text cannot be highlighted.")
            return
        self._hl_hint = {}
        first, matched = None, 0
        try:
            for text in parts:
                rects = self.locate_spoken_sentence(page, text, wait=True)
                if rects:
                    matched += 1
                    first = first or rects
        except Exception as exc:
            messagebox.showerror("Reading highlight test", f"The test failed: {exc}")
            return
        if first:
            self._read_hl = {"page": page, "rects": first}
            self.draw_reading_highlight(scroll=True)
            if not self.playing:
                self.root.after(8000, lambda: None if self.playing else self.clear_reading_highlight())
        messagebox.showinfo(
            "Reading highlight test",
            f"PDF page {page + 1}: {matched} of {len(parts)} text parts were found on the page."
            + ("\nThe first one is highlighted in yellow for a few seconds." if first else
               "\nNone could be matched, so nothing can be highlighted on this page.\n"
               + self._highlight_diagnostics(page, parts[0])))

    def _highlight_diagnostics(self, page, first_part):
        try:
            info = self._page_word_index(page, wait=True)
            page_words = [str(w[4]) for w in (info["variants"][0]["words"] if info["variants"] else [])][:10]
            problem = f"\nReading the page failed: {info['error']}" if info.get("error") else ""
            return (problem + f"\nDetails for support: the PDF reader sees {info['word_count']} words on this page "
                    f"(page {info['vw']:.0f}x{info['vh']:.0f}, rotation {info['rot']}).\n"
                    f"Page words start: {' '.join(page_words)!r}\n"
                    f"Spoken text starts: {' '.join(first_part.split()[:10])!r}")
        except Exception as exc:
            return f"\nDetails: {exc}"

    def clear_reading_highlight(self):
        self._read_hl = None
        self._hl_shown_piece = None
        self._hl_drawn_sig = None
        try:
            self.pdf_canvas.delete("readhl")
        except tk.TclError:
            pass
        self._hl_photos = []

    def _hl_key(self, page_number):
        return (tuple(self.pdf_signature or ()), int(page_number))

    def _hl_build_info(self, page_number, data, displayed=False):
        """Turn the worker's word lists into the orderings we match against.
        displayed=True: the boxes already are in on-screen coordinates (OCR words)."""
        page = self.pdf.load_page(int(page_number))
        rot = 0 if displayed else int(getattr(page, "rotation", 0) or 0) % 360
        vw, vh = float(page.rect.width), float(page.rect.height)
        raw = list((data or {}).get("raw") or [])
        ordered = list((data or {}).get("sorted") or [])
        variants, seen = [], set()

        def add_variant(words):
            signature = tuple(str(w[4]) for w in words)
            if not words or signature in seen:
                return
            seen.add(signature)
            entries = build_page_token_entries(words)
            variants.append({"words": words, "entries": entries, "tokens": [e[0] for e in entries]})

        # 1) the order the narration text was built in (two-page spreads: left page, then right)
        try:
            if raw and vw >= vh * 1.2:
                ordering = raw
                if rot in (90, 270) and _page_uses_unrotated_word_coordinates(rot, raw, None):
                    ordering = [_unrotate_box(w, rot, vw, vh) + tuple(w[4:]) for w in raw]
                order = spread_word_order(ordering, vw, vh)
                if order:
                    add_variant([raw[i] for i in order])
        except Exception as exc:
            log_play(f"reading highlight: spread ordering failed: {exc}")
        # 2) the PDF's own word order, 3) top-to-bottom reading order
        add_variant(raw)
        add_variant(ordered)
        return {"variants": variants, "rot": rot, "vw": vw, "vh": vh, "word_count": len(raw)}

    def _hl_store(self, key, info):
        if len(self._hl_cache) >= 24:
            self._hl_cache.pop(next(iter(self._hl_cache)))
        self._hl_cache[key] = info

    def _hl_request_words(self, page_number):
        """Ask the PDF worker for one page's words (never blocks the window)."""
        if self.pdf is None or not self.pdf_path or not (0 <= int(page_number) < len(self.pdf)):
            return
        key = self._hl_key(page_number)
        if key in self._hl_cache or key in self._hl_pending:
            return
        try:
            self._hl_pending[key] = get_pdf_executor().submit(
                pdf_page_words_worker, self.pdf_path, int(page_number))
        except Exception as exc:
            log_play(f"reading highlight: could not start word reading: {exc}")
            return
        if self._hl_poll_job is None:
            self._hl_poll_job = self.root.after(40, self._hl_poll)

    def _hl_poll(self):
        self._hl_poll_job = None
        if self._hl_paddle is not None:
            self._hl_paddle.pump()
        arrived = []
        for key, future in list(self._hl_pending.items()):
            if not future.done():
                continue
            self._hl_pending.pop(key, None)
            is_ocr = len(key) == 3
            try:
                data = future.result()
                info = self._hl_build_info(key[1], data, displayed=is_ocr)
                if is_ocr:
                    save_ocr_words(self.book, key[1], self.pdf_signature,
                                   getattr(future, "_hl_lang_key", self.ocr_language), data)
            except Exception as exc:
                log_play(f"reading highlight: could not read {'OCR ' if is_ocr else ''}words of page {key[1] + 1}: {exc}")
                info = {"variants": [], "rot": 0, "vw": 0.0, "vh": 0.0, "word_count": 0, "error": str(exc)}
            self._hl_store(key, info)
            arrived.append(key[1])
        if self._hl_pending:
            self._hl_poll_job = self.root.after(40, self._hl_poll)
        if arrived and self.playing and self.read_highlight_on:
            if self._hl_last_piece:
                self.update_reading_highlight(*self._hl_last_piece)    # words arrived: draw now
            self._hl_request_words(max(arrived) + 1)                   # have the next page ready
            self._hl_prefetch_ocr_words(max(arrived) + 1)

    def _page_word_index(self, page_number, wait=False):
        """Word index of a page, or None while the worker is still reading it.
        wait=True blocks (only for the Tools-menu test)."""
        key = self._hl_key(page_number)
        hit = self._hl_cache.get(key)
        if hit is not None or not wait:
            if hit is None:
                self._hl_request_words(page_number)
            return hit
        data = get_pdf_executor().submit(pdf_page_words_worker, self.pdf_path, int(page_number)).result(timeout=60)
        info = self._hl_build_info(page_number, data)
        self._hl_store(key, info)
        return info

    def _match_in_info(self, info, page_number, wanted, family):
        # Exact (and first/last-word) matches in ANY ordering win over loose fuzzy ones.
        for strict in (True, False):
            for vi, variant in enumerate(info["variants"]):
                hkey = (family, page_number, vi)
                hint = self._hl_hint.get(hkey, 0)
                if strict:
                    found = find_token_run(variant["tokens"], wanted, hint)
                    if found is None and hint:
                        found = find_token_run(variant["tokens"], wanted, 0)
                else:
                    found = fuzzy_token_run(variant["tokens"], wanted, hint)
                if found is None:
                    continue
                start, end = found
                self._hl_hint[hkey] = end
                indexes = []
                for _tok, idxs in variant["entries"][start:end]:
                    indexes.extend(idxs)
                rects = highlight_rects_for_words(variant["words"], indexes)
                return [visible_rect(r, info["rot"], info["vw"], info["vh"]) for r in rects]
        return None

    def locate_spoken_sentence(self, page_number, sentence, wait=False):
        """-> rectangles (displayed-page points) of the spoken sentence, or None.
        Looks at the PDF's own text layer first, then at OCR word positions."""
        wanted = reading_tokens(sentence)
        if not wanted:
            return None
        info = self._page_word_index(page_number, wait=wait)
        if info is None:
            return None
        rects = self._match_in_info(info, page_number, wanted, "native")
        if rects:
            return rects
        saved = self._hl_saved_layout_info(page_number)          # boxes recorded during OCR: exact
        if saved["variants"]:
            rects = self._match_in_info(saved, page_number, wanted, "layout")
            if rects:
                return rects
        ocr = self._hl_cache.get(self._hl_key(page_number) + ("ocr",))
        if ocr is None and wait:
            ocr = self._hl_ocr_words_blocking(page_number)
        if ocr:
            return self._match_in_info(ocr, page_number, wanted, "ocr")
        return None

    def _hl_saved_layout_info(self, page_number):
        """OCR line boxes saved while the page was OCR'd (empty when there are none)."""
        key = self._hl_key(page_number) + ("layout",)
        info = self._hl_cache.get(key)
        if info is None:
            data = load_ocr_words(self.book, page_number, self.pdf_signature, "layout", kind="layout") \
                if self.book is not None else None
            info = (self._hl_build_info(page_number, data, displayed=True) if data
                    else {"variants": [], "rot": 0, "vw": 0.0, "vh": 0.0, "word_count": 0})
            self._hl_store(key, info)
        return info

    # ---- OCR word positions (scanned pages) ----
    def _hl_tesseract_command(self):
        if self._hl_tess is None:
            try:
                cmd, _available = check_ocr_support(self.ocr_language, OCR_TESSDATA_DIR, self.ocr_tesseract_cmd)
                self._hl_tess = str(cmd)
            except Exception as exc:
                self._hl_tess = ""
                log_play(f"reading highlight: Tesseract not available for word positions: {exc}")
        return self._hl_tess or None

    def _hl_paddle_ready(self):
        if self._hl_paddle_ok is None:
            try:
                check_paddleocr_support()
                self._hl_paddle_ok = True
            except Exception as exc:
                self._hl_paddle_ok = False
                log_play(f"reading highlight: PaddleOCR not available for word positions: {exc}")
        return self._hl_paddle_ok

    def _hl_position_source(self, page_number):
        """Which OCR engine finds the word positions: the one that read this page, else
        the selected one, else whichever is installed. -> ("tesseract", cmd) / ("paddle", None) / None"""
        tag = str((self.book.get("ocr_pages") or {}).get(str(page_number), "") or "")
        head = tag.split("|", 1)[0]
        preferred = head if head in OCR_ENGINES else self.ocr_engine
        for engine in [preferred] + [e for e in ("paddle", "tesseract") if e != preferred]:
            if engine == "tesseract":
                cmd = self._hl_tesseract_command()
                if cmd:
                    return ("tesseract", cmd)
            elif engine == "paddle" and self._hl_paddle_ready():
                return ("paddle", None)
        return None

    def _hl_paddle_client(self):
        if self._hl_paddle is None:
            self._hl_paddle = PaddlePositionClient(self.ocr_language, OCR_PADDLE_CACHE_DIR)
        return self._hl_paddle

    def _hl_close_paddle(self):
        client, self._hl_paddle = getattr(self, "_hl_paddle", None), None
        if client is not None:
            try:
                client.close()
            except Exception:
                pass

    def _hl_submit_positions(self, engine, cmd, page_number):
        lang_key = f"{engine}:{self.ocr_language}"
        if engine == "paddle":
            future = self._hl_paddle_client().request(self.pdf_path, int(page_number))
        else:
            future = get_pdf_executor().submit(pdf_ocr_words_worker, self.pdf_path, int(page_number),
                                               self.ocr_language, cmd, str(OCR_TESSDATA_DIR))
        future._hl_lang_key = lang_key
        return future

    def _hl_ocr_words_blocking(self, page_number):
        source = self._hl_position_source(page_number)
        if source is None:
            return None
        engine, cmd = source
        lang_key = f"{engine}:{self.ocr_language}"
        key = self._hl_key(page_number) + ("ocr",)
        data = load_ocr_words(self.book, page_number, self.pdf_signature, lang_key)
        if data is None:
            self.status.config(text=f"Reading page {int(page_number) + 1} with "
                                    f"{OCR_ENGINES.get(engine, engine)} to place the highlight "
                                    f"({'first use can take a minute' if engine == 'paddle' else 'a few seconds'}) …")
            try:
                self.root.update_idletasks()
            except Exception:
                pass
            future = self._hl_submit_positions(engine, cmd, page_number)
            deadline = time.monotonic() + 240
            while not future.done():
                if self._hl_paddle is not None:
                    self._hl_paddle.pump()
                if time.monotonic() > deadline:
                    raise TimeoutError("OCR took too long to place the highlight.")
                time.sleep(0.05)
            data = future.result()
            save_ocr_words(self.book, page_number, self.pdf_signature, lang_key, data)
        info = self._hl_build_info(page_number, data, displayed=True)
        self._hl_store(key, info)
        return info

    def _hl_try_ocr_words(self, page_number):
        """True while OCR word positions for this page are on their way (so: wait quietly)."""
        key = self._hl_key(page_number) + ("ocr",)
        if key in self._hl_cache:
            return False                              # have them already and the sentence is still not there
        if key in self._hl_pending:
            return True
        if page_number in self._hl_ocr_gave_up:
            return False
        if getattr(self, "ocr_busy", False):
            return True                               # an OCR run is using the CPU: try again next sentence
        source = self._hl_position_source(page_number)
        if source is None:
            self._hl_ocr_gave_up.add(page_number)
            self._hl_notice_pages.add(page_number)    # keep this hint; don't overwrite it with the generic note
            self.status.config(text="Highlight on scanned pages needs an OCR engine "
                                    "(Tesseract or PaddleOCR - see Tools > Scanned PDF OCR).")
            return False
        engine, cmd = source
        self._hl_ocr_gave_up.add(page_number)         # ask only once per page and session
        lang_key = f"{engine}:{self.ocr_language}"
        data = load_ocr_words(self.book, page_number, self.pdf_signature, lang_key)
        if data is not None:
            self._hl_store(key, self._hl_build_info(page_number, data, displayed=True))
            if self._hl_last_piece:
                self.root.after(1, lambda: self.update_reading_highlight(*self._hl_last_piece))
            return True
        try:
            self._hl_pending[key] = self._hl_submit_positions(engine, cmd, page_number)
        except Exception as exc:
            log_play(f"reading highlight: could not start OCR word positions: {exc}")
            return False
        first_paddle = engine == "paddle" and not getattr(self, "_hl_paddle_asked", False)
        if engine == "paddle":
            self._hl_paddle_asked = True
        self.status.config(text=f"Preparing the highlight for scanned page {int(page_number) + 1} … "
                                + ("(PaddleOCR is loading - the first page takes a little longer)"
                                   if first_paddle else "(first time only, a few seconds)"))
        if self._hl_poll_job is None:
            self._hl_poll_job = self.root.after(40, self._hl_poll)
        return True

    def _hl_prefetch_ocr_words(self, page_number):
        """Get the NEXT page's OCR word positions ready while this one is being read."""
        try:
            page_number = int(page_number)
            if self.pdf is None or not (0 <= page_number < len(self.pdf)) or self.book is None:
                return
            tag = (self.book.get("ocr_pages") or {}).get(str(page_number), "")
            if tag and pdf_page_text_source_label(tag).startswith("OCR") \
                    and not self._hl_saved_layout_info(page_number)["variants"]:
                self._hl_try_ocr_words(page_number)
        except Exception as exc:
            log_play(f"reading highlight: OCR prefetch skipped: {exc}")

    def update_reading_highlight(self, para, start, length):
        """Called once per spoken sentence: highlight it on the original PDF page."""
        self._hl_last_piece = (para, start, length)
        if self._read_hl is not None and self._hl_shown_piece == (para, start, length):
            return                                     # this very sentence is already on screen: leave it alone
        if not self.read_highlight_on or self.pdf is None or not self.segment_pages \
                or not (0 <= para < len(self.segment_pages)) or not (0 <= para < len(self.paragraphs)):
            self.clear_reading_highlight()
            return
        try:
            page = int(self.segment_pages[para])
            text = normalize_text(self.paragraphs[para])
            sentence = text[start:start + length] if length > 0 else text
            if self._page_word_index(page) is None:      # still being read by the PDF worker
                self.clear_reading_highlight()
                return
            rects = self.locate_spoken_sentence(page, sentence)
            if not rects and self._hl_try_ocr_words(page):    # OCR positions are being prepared
                self.clear_reading_highlight()
                return
        except Exception as exc:
            log_play(f"reading highlight failed: {exc}")
            self.clear_reading_highlight()
            return
        if not rects:
            self.clear_reading_highlight()
            log_play(f"reading highlight: no match on PDF page {page + 1}: {sentence[:70]!r}")
            if page not in self._hl_notice_pages:
                self._hl_notice_pages.add(page)
                self.status.config(text=f"Highlight: can't place some of the text on PDF page {page + 1}.")
            return
        self._read_hl = {"page": page, "rects": rects}
        self._hl_shown_piece = (para, start, length)
        self.draw_reading_highlight(scroll=True)

    def _hl_auto_scroll_allowed(self, key):
        """The highlight may move the page into view, but never against the user:
        not while they scroll (and 8 s after), once per sentence, at most once a second."""
        now = time.monotonic()
        if now - self._user_scroll_at < 8.0:
            return False
        if key == self._hl_scrolled_key:
            return False
        return now - self._hl_last_auto_scroll >= 1.0

    def draw_reading_highlight(self, scroll=False):
        """Translucent yellow boxes on top of the page picture (the PDF file is not touched)."""
        try:
            hl = self._read_hl
            wanted = None
            if hl and self.read_highlight_on and self.pdf is not None and hl["page"] == self.pdf_page:
                wanted = (hl["page"], tuple(tuple(round(float(v), 2) for v in r) for r in hl["rects"]),
                          round(float(self.pdf_scale or 1.0), 4), tuple(self.pdf_origin),
                          getattr(self, "theme", None) or ("dark" if self.dark else "light"))
                if wanted == self._hl_drawn_sig and self.pdf_canvas.find_withtag("readhl"):
                    return                             # already on screen exactly like this: do not redraw (it flickered)
            self.pdf_canvas.delete("readhl")
            self._hl_photos = []
            self._hl_drawn_sig = None
            if wanted is None:
                return
            ox, oy = self.pdf_origin
            scale = float(self.pdf_scale or 1.0)
            color = PDF_HIGHLIGHT_RGBA.get(getattr(self, "theme", None) or ("dark" if self.dark else "light"),
                                           PDF_HIGHLIGHT_RGBA["light"])
            made = {}
            top = bottom = None
            for x0, y0, x1, y1 in hl["rects"]:
                w, h = max(2, int((x1 - x0) * scale)), max(2, int((y1 - y0) * scale))
                photo = made.get((w, h))
                if photo is None:
                    photo = made[(w, h)] = ImageTk.PhotoImage(Image.new("RGBA", (w, h), color))
                    self._hl_photos.append(photo)
                cx, cy = int(ox + x0 * scale), int(oy + y0 * scale)
                self.pdf_canvas.create_image(cx, cy, anchor="nw", image=photo, tags="readhl")
                top = cy if top is None else min(top, cy)
                bottom = cy + h if bottom is None else max(bottom, cy + h)
            self._hl_drawn_sig = wanted
            key = (hl["page"], round(hl["rects"][0][0]), round(hl["rects"][0][1]))
            if scroll and top is not None and self._hl_auto_scroll_allowed(key):
                region = self.pdf_canvas.cget("scrollregion").split()
                total = float(region[3]) if len(region) == 4 else 0.0
                view_h = max(1, self.pdf_canvas.winfo_height())
                if total > view_h + 2:
                    view_top = self.pdf_canvas.yview()[0] * total
                    if top < view_top + 24 or bottom > view_top + view_h - 24:
                        self.pdf_canvas.yview_moveto(max(0.0, min(1.0, (top - view_h * 0.3) / total)))
                        self._hl_scrolled_key = key
                        self._hl_last_auto_scroll = time.monotonic()
        except tk.TclError:
            pass
        except Exception as exc:
            log_play(f"draw_reading_highlight failed: {exc}")
        # User annotations stay visually above the transient narrator highlight.
        self.draw_saved_pdf_annotations()

    def draw_find_marks(self, scroll_to_current=False):
        """Draw native-word boxes and an explicit page-level OCR text marker."""
        self.pdf_canvas.delete("findmark")
        if self.pdf is None or not self.find_marks:
            return
        entries = self.find_marks.get(self.pdf_page)
        if not entries:
            return
        P = self.palette()
        try:
            page = self.pdf.load_page(self.pdf_page)
            rot = int(getattr(page, "rotation", 0) or 0) % 360
            vw, vh = float(page.rect.width), float(page.rect.height)
            ox, oy = self.pdf_origin
            scale = self.pdf_scale
            current_y = None
            page_level_hits = []
            for gi, rect, source, snippet in entries:
                is_cur = (gi == self.find_pos)
                if rect is None:
                    page_level_hits.append((gi, is_cur, snippet, source))
                    continue
                x0, y0, x1, y1 = visible_rect(rect, rot, vw, vh)
                self.pdf_canvas.create_rectangle(
                    ox + x0 * scale - 1, oy + y0 * scale - 1,
                    ox + x1 * scale + 1, oy + y1 * scale + 1,
                    fill=P["markcur"] if is_cur else P["mark"], stipple="gray50",
                    outline=P["markcur"] if is_cur else "", width=2 if is_cur else 1,
                    tags="findmark")
                if is_cur:
                    current_y = oy + y0 * scale
            if page_level_hits:
                # We do not invent word coordinates: legacy OCR stores page
                # text only. Mark the page and show the exact matched snippet.
                current = next((item for item in page_level_hits if item[1]), page_level_hits[0])
                _gi, _is_cur, snippet, source = current
                self.pdf_canvas.create_rectangle(
                    ox + 2, oy + 2, ox + vw * scale - 2, oy + vh * scale - 2,
                    fill="", outline=P["markcur"], width=3, dash=(6, 3), tags="findmark")
                banner = f"{source.upper()} MATCH: {snippet[:180]}"
                self.pdf_canvas.create_rectangle(
                    ox + 6, oy + 6, ox + max(260, min(vw * scale - 6, 620)), oy + 42,
                    fill=P["findcur_bg"], outline=P["markcur"], tags="findmark")
                self.pdf_canvas.create_text(
                    ox + 14, oy + 24, anchor="w", width=max(220, min(vw * scale - 28, 590)),
                    text=banner, fill="#1a1a1a", font=("Segoe UI", 9, "bold"), tags="findmark")
                if current_y is None:
                    current_y = oy + 4
            if scroll_to_current and current_y is not None:
                region = self.pdf_canvas.cget("scrollregion").split()
                total = float(region[3]) if len(region) == 4 else 0
                if total > 0:
                    self.pdf_canvas.yview_moveto(max(0.0, (current_y - 120) / total))
        except Exception as exc:
            log_play(f"draw_find_marks failed: {exc}")

    # ---------------------------------------------------------- tools menu
    def open_data_folder(self):
        try:
            os.startfile(str(DATA))  # Windows only
        except Exception as exc:
            self.status.config(text=f"Could not open the folder: {exc}")

    # ------------------------------------------------------------- sleep timer
    def on_sleep_selected(self, event=None):
        choice = self.sleep_var.get()
        self.sleep_expired = False
        if choice == "Off":
            self.sleep_deadline = None
        else:
            self.sleep_deadline = time.monotonic() + int(choice.split()[0]) * 60
        self.update_sleep_label()
        self.root.focus_set()

    def clear_sleep(self):
        self.sleep_deadline = None; self.sleep_expired = False
        try:
            self.sleep_var.set("Off"); self.sleep_label.config(text="")
        except Exception:
            pass

    def update_sleep_label(self):
        if self.sleep_deadline is None:
            self.sleep_label.config(text="")
        elif self.sleep_expired:
            self.sleep_label.config(text="stopping after this paragraph")
        else:
            left = max(0, int((self.sleep_deadline - time.monotonic()) / 60) + 1)
            self.sleep_label.config(text=f"{left} min left")

    # ------------------------------------------------------------- narration
    def voice_for(self, para):
        return "Narrator"

    def character(self):
        return character_by_key(self.voice_key)

    def kokoro_ready(self):
        return kokoro_installed() and kokoro_deps_ok()

    def voice_id_for(self, para):
        """Persian always uses the Edge Persian voice (Kokoro is English only).
        English uses the chosen character, or Edge if the free voices are not set up."""
        if is_persian(para):
            return VOICES[self.voice_for(para)]["fa"]
        ch = self.character()
        if ch["engine"] == "kokoro" and self.kokoro_ready() and not self.kokoro_broken:
            return f"kokoro:{ch['voice']}:{ch['lang']}"
        return VOICES[self.voice_for(para)]["en"]

    def on_voice_selected(self, event=None):
        ch = character_by_label(self.voice_var.get())
        if ch is None:
            return
        self.voice_key = ch["key"]
        self.kokoro_broken = False; self._kokoro_warned = False  # selecting a free voice again = try again
        self.settings["voice"] = ch["key"]; save_settings(self.settings)
        self.root.focus_set()
        if ch["engine"] == "kokoro":
            if self.ensure_kokoro():
                self.status.config(text=f"Voice: {ch['name']}. It takes effect from the next paragraph.")
        else:
            self.status.config(text=f"Voice: {ch['name']} (online). It takes effect from the next paragraph.")

    def ensure_kokoro(self):
        """True if the free voices are ready. Otherwise explain / offer the download."""
        if self.kokoro_ready():
            threading.Thread(target=self._warm_up, daemon=True).start()
            return True
        if not kokoro_deps_ok():
            messagebox.showinfo(APP, "The free voices need two extra Python packages.\n\n"
                                     "Close the app, then double-click SETUP_FIRST_TIME.bat in the app folder "
                                     "and wait until it says it is finished. Then start the app again.\n\n"
                                     "Until then the Classic voice is used.")
            return False
        if self.kokoro_busy:
            self.status.config(text="The voice files are still downloading …")
            return False
        approx_mb = {"kokoro-v1.0.onnx": 310, "kokoro-v1.0.int8.onnx": 88, "voices-v1.0.bin": 28}
        d = voices_dir()
        need_mb = sum(approx_mb.get(n, 100) for n, m in kokoro_required_files().items()
                      if not ((d / n).is_file() and (d / n).stat().st_size >= m))
        if not messagebox.askyesno(APP, f"The free voice needs a one-time download of about {need_mb} MB\n"
                                        f"(saved in {voices_dir()}).\n\nDownload now?\n\n"
                                        "Until it finishes, the Classic voice is used."):
            return False
        self.kokoro_busy = True
        threading.Thread(target=self._download_kokoro, daemon=True).start()
        return False

    def _warm_up(self):
        try:
            _KPROC.ensure_started()  # load the model in the background so the first paragraph is not slow
        except Exception as exc:
            log_play(f"voice engine warm-up failed: {exc}")

    def _post(self, fn):
        try:
            self.root.after(0, fn)
        except (tk.TclError, RuntimeError):
            pass

    def _download_kokoro(self):
        try:
            d = voices_dir(); d.mkdir(parents=True, exist_ok=True)
            files = kokoro_required_files()
            names = [n for n, m in files.items()
                     if not ((d / n).is_file() and (d / n).stat().st_size >= m)]
            for name in names:
                last = [0.0]

                def progress(done, total, name=name, last=last):
                    if time.monotonic() - last[0] > 0.5:
                        last[0] = time.monotonic()
                        pct = f" ({int(100 * done / total)}%)" if total else ""
                        self._post(lambda: self.status.config(
                            text=f"Downloading {name}: {done / 1048576:.0f} MB{pct} …"))
                download_file(KOKORO_BASE_URL + name, d / name, progress, files[name])
            self._post(lambda: self.status.config(text="Free voices are ready. Pick a character and press Play."))
            threading.Thread(target=self._warm_up, daemon=True).start()
        except Exception as exc:
            msg = str(exc)
            self._post(lambda: messagebox.showerror(
                "Download failed",
                f"{msg}\n\nYou can download the two files by hand and put them in:\n{voices_dir()}\n\n"
                + "\n".join(KOKORO_BASE_URL + n for n in kokoro_required_files())))
        finally:
            self._post(lambda: setattr(self, "kokoro_busy", False))

    def sync_pdf_narration_from_cache(self):
        """Refresh narration segments from the exact cached page text.

        The text-inspection dialog used to read the disk cache directly while
        playback used ``self.paragraphs`` built earlier. If the cache had been
        updated or segmentation was stale, the preview and narrator could show
        different text. This method makes the cache authoritative before both
        inspection and a new page-playback session.
        """
        if self.pdf is None or not self.book or not self.pdf_path:
            return dict(self.pdf_page_texts or {})
        # Never replace the paragraph list underneath an active Narration session.
        if self.playing:
            return dict(self.pdf_page_texts or {})
        cached = load_pdf_cache_state(self.book, self.pdf_path)
        if cached is None:
            return dict(self.pdf_page_texts or {})
        page_texts, _note, complete = cached
        page_texts = sorted((int(n), str(t)) for n, t in page_texts if str(t).strip())
        fingerprint = pdf_page_texts_fingerprint(page_texts)
        previous_fingerprint = getattr(self, "_pdf_narration_cache_fingerprint", None)
        cue_signature = self.pdf_narration_cue_signature()
        previous_cue_signature = getattr(self, "_pdf_narration_cue_signature", None)
        text_changed = fingerprint != previous_fingerprint
        cues_changed = cue_signature != previous_cue_signature
        if text_changed or cues_changed:
            old_index = int(getattr(self, "segment_index", 0) or 0)
            old_page = None
            old_text = None
            old_pages = getattr(self, "segment_pages", None) or []
            old_paragraphs = getattr(self, "paragraphs", None) or []
            if 0 <= old_index < len(old_pages):
                old_page = int(old_pages[old_index])
            if 0 <= old_index < len(old_paragraphs):
                old_text = str(old_paragraphs[old_index])

            self.pdf_page_texts = {int(n): str(t) for n, t in page_texts}
            self.paragraphs, self.segment_pages, self.segment_cues = self.build_pdf_narration_segments(
                page_texts, book_title=self.book.get("title", ""))
            self.full_text = "\n\n".join(text for _page, text in page_texts)
            self.pdf_cache_complete = bool(complete)
            self._pdf_narration_cache_fingerprint = fingerprint
            self._pdf_narration_cue_signature = cue_signature
            self.book["segment_count"] = len(self.paragraphs)

            if text_changed and previous_fingerprint is not None:
                # A truly changed text cache invalidates the numeric saved offset.
                self.book["audio_segment"] = 0
                self.segment_index = 0
            elif cues_changed and old_page is not None:
                # Timing/segmentation settings changed: preserve the current
                # reading location by matching the old segment on its PDF page.
                match = None
                if old_text:
                    match = next((i for i, (value, page) in enumerate(
                        zip(self.paragraphs, self.segment_pages or [])
                    ) if int(page) == old_page and value == old_text), None)
                if match is None:
                    match = next((i for i, page in enumerate(self.segment_pages or [])
                                  if int(page) == old_page), 0 if self.paragraphs else 0)
                self.segment_index = min(max(0, int(match or 0)), max(0, len(self.paragraphs) - 1))
                self.book["audio_segment"] = self.segment_index
            else:
                saved = int(self.book.get("audio_segment", 0))
                self.segment_index = min(max(0, saved), max(0, len(self.paragraphs) - 1))
            try:
                save_library(self.books)
            except Exception:
                pass
            log_play(
                f"synced PDF narration: {len(page_texts)} page(s), {len(self.paragraphs)} segment(s), "
                f"text_changed={text_changed}, cue_settings_changed={cues_changed}, "
                f"pauses={cue_signature}"
            )
            self.update_page_source_badge()
        return dict(self.pdf_page_texts or {})

    def pdf_narration_cue_signature(self):
        """Settings that affect generated PDF narration cues/segment boundaries."""
        return (
            bool(getattr(self, "smart_pauses_enabled", True)),
            round(_safe_pause(getattr(self, "paragraph_pause_seconds", 0.7), 0.7), 1),
            round(_safe_pause(getattr(self, "heading_pause_seconds", 0.7), 0.7), 1),
            round(_safe_pause(getattr(self, "unmarked_pause_seconds", 0.6), 0.6), 1),
            round(_safe_pause(getattr(self, "long_pause_seconds", 0.8), 0.8), 1),
            int(getattr(self, "long_paragraph_chars", 600) or 600),
        )

    def build_pdf_narration_segments(self, page_texts, book_title=""):
        """Build PDF speech segments and timing cues from the current settings."""
        enabled = bool(getattr(self, "smart_pauses_enabled", True))
        paragraph_value = _safe_pause(getattr(self, "paragraph_pause_seconds", 0.7), 0.7)
        heading_value = _safe_pause(getattr(self, "heading_pause_seconds", 0.7), 0.7)
        unmarked_value = _safe_pause(getattr(self, "unmarked_pause_seconds", 0.6), 0.6)
        long_value = _safe_pause(getattr(self, "long_pause_seconds", 0.8), 0.8)
        page_texts = self._retitled_page_texts(page_texts)
        return build_pdf_segments(
            page_texts, book_title=book_title, include_cues=True,
            paragraph_pause=(paragraph_value if enabled else 0.0),
            heading_pause=(heading_value if enabled else 0.0),
            unmarked_pause=(unmarked_value if enabled else 0.0),
            long_pause=(long_value if enabled else 0.0),
            long_paragraph_chars=int(getattr(self, "long_paragraph_chars", 600) or 600),
        )

    def _retitled_page_texts(self, page_texts):
        """OCR'd pages that have saved line boxes: read a title printed over several lines of
        big type as ONE sentence, and keep it apart from the body text that follows."""
        book = getattr(self, "book", None)
        if not book or not page_texts:
            return page_texts
        tags = book.get("ocr_pages") or {}
        cache = self.__dict__.setdefault("_title_group_cache", {})
        signature = tuple(getattr(self, "pdf_signature", None) or ())
        result = []
        for number, text in page_texts:
            tag = tags.get(str(number))
            if tag and pdf_page_text_source_label(str(tag)).startswith("OCR"):
                try:
                    stamp = ocr_words_file(book, number, "layout").stat().st_mtime_ns
                except OSError:
                    stamp = None                       # no saved line boxes for this page
                key = (str(book.get("id", "")), int(number), signature, stamp)
                if stamp is not None and key not in cache:
                    data = load_ocr_words(book, number, signature, "layout", kind="layout")
                    cache[key] = layout_title_groups(data) if data else []
                    if len(cache) > 2000:
                        cache.pop(next(iter(cache)))
                if stamp is not None and cache.get(key):
                    text = apply_title_groups(text, cache[key])
            result.append((number, text))
        return result

    def first_segment_for_pdf_page(self, page):
        """First narration chunk on `page`, or on the next page that has text."""
        for i, seg_page in enumerate(self.segment_pages or []):
            if seg_page >= page:
                return i
        return None

    def first_segment_in_view(self):
        """Text books: first paragraph at or below the top of the visible area."""
        return self.top_paragraph() if self.paragraphs else None

    def play_from_here(self):
        """Play the exact cached text starting at the top of the visible PDF page."""
        if not self.book:
            messagebox.showinfo(APP, "Please add or select a book first.")
            return
        if self.pdf is not None:
            # The cache text preview and narration must use one source of truth.
            # Stop an old session before rebuilding its paragraph sequence.
            if self.playing:
                self.stop()
            self.sync_pdf_narration_from_cache()
        if self.pdf is not None and self.segment_pages:
            index = self.first_segment_for_pdf_page(self.pdf_page)
            if index is None:
                self.set_now_reading(f"PDF page {self.pdf_page + 1}: no readable text on this page or after it.",
                                     "Use From beginning, or this PDF may be scanned pictures that need OCR.")
                self.status.config(text="No readable text on this page or after it.")
                return
            if self.segment_pages[index] != self.pdf_page:
                msg = (f"Page {self.pdf_page + 1} has no readable text, so narration starts on "
                       f"page {self.segment_pages[index] + 1}.")
                log_play(msg)
                messagebox.showinfo(APP, msg)
        elif self.pdf is None:
            index = self.first_segment_in_view()
            if index is None:
                index = 0
        else:
            self.set_now_reading(f"PDF page {self.pdf_page + 1}: no readable text is cached.",
                                 "Run OCR on this page before starting narration.")
            self.status.config(text="No readable text is cached for this PDF. Run OCR first.")
            return
        self._begin_playback(index)

    def play_from_start(self):
        """Start at the very first narration unit (explicit choice only)."""
        if not self.book:
            messagebox.showinfo(APP, "Please add or select a book first.")
            return
        self._begin_playback(0)

    def resume_saved(self):
        if not self.book:
            messagebox.showinfo(APP, "Please add or select a book first.")
            return
        if self.playing:
            self.status.config(text="Stop or pause playback before resuming saved progress.")
            return
        if not self.paragraphs:
            self.paragraphs = split_paragraphs(self.full_text)
        saved_index = max(0, min(int(self.book.get("audio_segment", 0)), max(0, len(self.paragraphs) - 1)))
        if saved_index == 0:
            self.status.config(text="There is no later saved narration position; use Play from this page.")
            return
        self._begin_playback(saved_index)

    def show_now_piece(self, para, start, length):
        """Yellow box: the paragraph being read, with the sentence being spoken highlighted
        and scrolled to the top of the box. (It used to show only the first 700 characters
        of the paragraph, so later sentences never appeared.)"""
        text = normalize_text(self.paragraphs[para])
        try:
            if para != self._box_para:
                self._box_para = para
                seg_page = (self.segment_pages[para] + 1) if (self.segment_pages and para < len(self.segment_pages)) else None
                where = f"PDF page {seg_page}" if seg_page else "text book"
                if seg_page and self.book and self.pdf is not None:
                    source_tag = str((self.book.get("ocr_pages", {}) or {}).get(str(seg_page - 1), ""))
                    where += f" · {pdf_page_text_source_label(source_tag)}"
                self.now_head.config(text=f"Part {para + 1} of {len(self.paragraphs)} · {where}")
                self.now_text.configure(state="normal")
                self.now_text.delete("1.0", tk.END)
                self.now_text.insert("1.0", text)
                self.now_text.configure(state="disabled")
            self.now_text.tag_remove("now", "1.0", tk.END)
            if length > 0:
                a, b = f"1.0+{start}c", f"1.0+{start + length}c"
                self.now_text.tag_add("now", a, b)
                self.now_text.yview(a)
        except tk.TclError:
            pass

    def set_now_reading(self, head, body):
        self._box_para = None
        try:
            self.now_head.config(text=head)
            self.now_text.configure(state="normal")
            self.now_text.delete("1.0", tk.END)
            self.now_text.insert("1.0", body)
            self.now_text.configure(state="disabled")
        except tk.TclError:
            pass

    def set_ocr_engine(self, engine):
        if engine not in OCR_ENGINES:
            return
        self.ocr_engine = engine
        self.settings["ocr_engine"] = engine
        save_settings(self.settings)
        self.status.config(text=f"OCR engine set to {OCR_ENGINES[engine]}. This applies to the next OCR operation.")
        self.root.focus_set()

    def set_ocr_language(self, language):
        if language not in OCR_LANGUAGES:
            return
        self.ocr_language = language
        self.settings["ocr_language"] = language
        save_settings(self.settings)
        label = OCR_LANGUAGES[language]
        self.status.config(text=f"OCR language set to {label}. This applies to the next OCR operation.")
        self.root.focus_set()

    def choose_tesseract_executable(self):
        """Allow a portable/custom Tesseract installation on other computers."""
        path = filedialog.askopenfilename(
            title="Select tesseract.exe",
            filetypes=[("Tesseract executable", "tesseract.exe"), ("Programs", "*.exe"), ("All files", "*.*")],
        )
        if path:
            self.ocr_tesseract_cmd = str(path)
            self.settings["tesseract_cmd"] = self.ocr_tesseract_cmd
            save_settings(self.settings)
            self.status.config(text="Tesseract program location saved. OCR will use it next time.")

    def reset_paddle_ocr_model_cache(self):
        """Remove downloaded Paddle OCR models so PaddleX can fetch clean copies."""
        confirmed = messagebox.askyesno(
            APP,
            "Reset downloaded PaddleOCR models?\n\n"
            "This removes only Paddle OCR model weights under your Heshbil data folder. "
            "It does not remove PDFs, reading progress, Tesseract models or audio.\n\n"
            "The next PaddleOCR run will download the selected models again and needs internet access."
        )
        if not confirmed:
            return
        try:
            removed = reset_paddlex_ocr_cache(OCR_PADDLE_CACHE_DIR)
            if removed:
                messagebox.showinfo(
                    APP,
                    "PaddleOCR model cache reset.\n\nRemoved: " + ", ".join(removed) +
                    "\n\nRun OCR again to download fresh model files."
                )
            else:
                # Still run the incomplete-cache repair: the model folder may
                # exist but be empty or missing inference.yml/weights.
                repaired = repair_incomplete_paddlex_cache(OCR_PADDLE_CACHE_DIR)
                messagebox.showinfo(
                    APP,
                    "No complete Paddle OCR model folders were found to reset." +
                    ("\n\nRemoved incomplete folders: " + ", ".join(repaired) if repaired else "") +
                    "\n\nThe next OCR run will download missing models."
                )
            self.status.config(text="PaddleOCR model cache reset; models will download on the next OCR run.")
        except Exception as exc:
            messagebox.showerror(APP, f"Could not reset the PaddleOCR model cache:\n{exc}")

    def open_paddle_ocr_diagnostics(self):
        """Open the local folder containing the last failed Paddle page and diagnostics."""
        OCR_PADDLE_DIAGNOSTICS_DIR.mkdir(parents=True, exist_ok=True)
        try:
            if os.name == "nt":
                os.startfile(str(OCR_PADDLE_DIAGNOSTICS_DIR))
            else:
                import webbrowser
                webbrowser.open(OCR_PADDLE_DIAGNOSTICS_DIR.as_uri())
        except Exception as exc:
            messagebox.showerror(APP, f"Could not open the diagnostics folder:\n{exc}")

    def show_ocr_install_instructions(self):
        """Check or launch the installer for the selected optional OCR backend."""
        if self.ocr_engine == "paddle":
            try:
                paddleocr_version, paddle_version = check_paddleocr_support()
                messagebox.showinfo(
                    APP,
                    "PaddleOCR packages are installed.\n\n"
                    f"PaddleOCR: {paddleocr_version}\nPaddlePaddle: {paddle_version}\n"
                    f"Language: {OCR_LANGUAGES[self.ocr_language]}\n"
                    f"Models/cache: {OCR_PADDLE_CACHE_DIR}\n\n"
                    "This package check does not run OCR inference. Model initialization and image recognition "
                    "are tested when you run OCR. For an isolated image test, use TEST_PADDLEOCR_RUNTIME.bat "
                    "and drag a PNG/JPG onto it."
                )
                return
            except OCRError as exc:
                details = str(exc)
            installer = Path(__file__).with_name("INSTALL_PADDLEOCR.bat")
            if os.name == "nt" and installer.is_file():
                messagebox.showinfo(
                    "PaddleOCR is not ready",
                    details + "\n\nClose Heshbil Reader, then double-click "
                    "INSTALL_PADDLEOCR.bat in the application folder. Restart Heshbil "
                    "after the installer reports success. Model weights download on first OCR use.",
                )
            else:
                messagebox.showinfo(
                    "PaddleOCR is not ready",
                    details + "\n\nInstall PaddleOCR using INSTALL_PADDLEOCR.bat on "
                    "Windows after first-time setup.",
                )
            return

        try:
            check_ocr_support(self.ocr_language, OCR_TESSDATA_DIR, self.ocr_tesseract_cmd)
            messagebox.showinfo(APP, "Tesseract OCR is ready.\n\n"
                                f"Language: {OCR_LANGUAGES[self.ocr_language]}\n"
                                f"Tesseract models: {OCR_TESSDATA_DIR}")
            return
        except OCRError as exc:
            details = str(exc)
        installer = Path(__file__).with_name("INSTALL_OCR.bat")
        if os.name == "nt" and installer.is_file():
            if messagebox.askyesno("Install Tesseract OCR", details + "\n\n"
                                   "Run the Tesseract installer now? It installs Tesseract and downloads "
                                   "the Persian and English OCR models. The PDF itself stays on this computer."):
                try:
                    os.startfile(str(installer))
                except Exception as exc:
                    messagebox.showerror("Could not start OCR installer", str(exc))
        else:
            messagebox.showinfo("Tesseract OCR is not ready", details + "\n\n"
                                "Install Tesseract 5 and the fas + eng language data, then restart Heshbil Reader.")

    def use_native_pdf_text_for_current_page(self):
        """Restore the current page's embedded PDF text as the narration source.

        This reverses an OCR replacement for this page only. It never alters the
        PDF, rendered page image, OCR models, or other pages. The explicit choice
        is saved so adaptive/background OCR will not replace it again silently.
        """
        if self.pdf is None or not self.book or not self.pdf_path:
            messagebox.showinfo(APP, "Open a PDF first.")
            return
        if self.pdf_extract_busy or self.ocr_busy:
            messagebox.showinfo(APP, "Wait for the current PDF text/OCR operation to finish first.")
            return
        if self.playing or self.paused:
            messagebox.showinfo(APP, "Stop narration before changing this page's text source. Your reading position will be kept.")
            return
        page_number = int(self.pdf_page)
        tags = dict(self.book.get("ocr_pages", {}) or {})
        current_tag = str(tags.get(str(page_number), ""))
        current_source = pdf_page_text_source_label(current_tag)
        if current_source.startswith("OCR"):
            confirmed = messagebox.askyesno(
                "Restore Native PDF text",
                f"PDF page {page_number + 1} is currently using {current_source}.\n\n"
                "This will re-extract the text embedded in the original PDF and use it for narration on this page.\n\n"
                "The PDF file and its page image will not be changed. If the embedded text contains mistakes, those mistakes may appear again.\n\n"
                "Restore Native PDF text for this page?"
            )
            if not confirmed:
                return

        self.status.config(text=f"Restoring Native PDF text for page {page_number + 1}…")
        try:
            self.root.update_idletasks()
            native_text = get_pdf_executor().submit(
                pdf_native_page_text_worker, str(self.pdf_path), page_number
            ).result(timeout=60)
        except Exception as exc:
            messagebox.showerror("Native PDF extraction failed", str(exc))
            self.status.config(text="Could not restore Native PDF text.")
            return

        native_text = str(native_text or "").strip()
        if not native_text:
            messagebox.showinfo(
                "No embedded text on this page",
                f"PDF page {page_number + 1} has no selectable embedded text.\n\n"
                "Native PDF extraction cannot read a page that contains only an image. Use OCR for that page instead."
            )
            self.status.config(text=f"Page {page_number + 1} has no embedded Native PDF text; OCR is required for this image-only page.")
            return

        old_page_text = self.pdf_page_texts.get(page_number)
        old_tag_value = tags.get(str(page_number))
        self.pdf_page_texts[page_number] = native_text
        tags[str(page_number)] = NATIVE_MANUAL_SOURCE_TAG
        self.book["ocr_pages"] = tags
        if not save_library(self.books):
            if old_page_text is None:
                self.pdf_page_texts.pop(page_number, None)
            else:
                self.pdf_page_texts[page_number] = old_page_text
            if old_tag_value is None:
                tags.pop(str(page_number), None)
            else:
                tags[str(page_number)] = old_tag_value
            self.book["ocr_pages"] = tags
            messagebox.showerror("Could not save Native PDF text", "Heshbil could not save the page-source choice. No cache change was made.")
            self.status.config(text="Could not save the Native PDF text choice.")
            return
        page_items = sorted((int(n), str(t)) for n, t in self.pdf_page_texts.items() if str(t).strip())
        try:
            cache_saved = save_pdf_cache(
                self.book, self.pdf_path, page_items,
                "native PDF extraction; user selected Native text for this page",
                complete=bool(self.pdf_cache_complete),
            )
            if not cache_saved:
                if old_page_text is None:
                    self.pdf_page_texts.pop(page_number, None)
                else:
                    self.pdf_page_texts[page_number] = old_page_text
                if old_tag_value is None:
                    tags.pop(str(page_number), None)
                else:
                    tags[str(page_number)] = old_tag_value
                self.book["ocr_pages"] = tags
                save_library(self.books)
                messagebox.showerror("Could not save Native PDF text", "Heshbil could not save the extracted page text to its cache.")
                self.status.config(text="Could not cache Native PDF text; the previous page text was restored.")
                return
            self.paragraphs, self.segment_pages, self.segment_cues = self.build_pdf_narration_segments(
                page_items, book_title=self.book.get("title", "")
            )
            self.full_text = "\n\n".join(text for _number, text in page_items)
            self._pdf_narration_cache_fingerprint = pdf_page_texts_fingerprint(page_items)
            self._pdf_narration_cue_signature = self.pdf_narration_cue_signature()
            page_segments = [i for i, value in enumerate(self.segment_pages or [])
                             if int(value) == page_number]
            target_index = page_segments[0] if page_segments else self.first_segment_for_pdf_page(page_number)
            if target_index is None:
                target_index = 0
            self.segment_index = min(max(0, int(target_index)), max(0, len(self.paragraphs) - 1))
            self.book["audio_segment"] = self.segment_index
            self.book["page"] = page_number
            self.book["segment_count"] = len(self.paragraphs)
            self.last_synced_page = page_number
            save_library(self.books)
            self.update_page_label()
            self.update_progress()
            line_count = sum(1 for line in native_text.splitlines() if line.strip())
            self.set_now_reading(
                f"PDF page {page_number + 1} · Native PDF text selected · {len(native_text):,} characters · {line_count:,} lines",
                native_text[:700],
            )
            self.status.config(text=f"Page {page_number + 1}: narrator will now use Native PDF text. OCR was undone for this page only.")
            log_play(f"user restored native PDF text on page {page_number + 1}: {len(native_text)} chars")
        except Exception as exc:
            messagebox.showerror("Could not save Native PDF text", str(exc))
            self.status.config(text="Native text was extracted but could not be saved; check the library storage folder.")

    def page_text_for_editor(self, page_number: int) -> str:
        """Return the saved text of one PDF page for the editor window."""
        text = str((self.pdf_page_texts or {}).get(int(page_number), "") or "")
        if text.strip():
            return text
        chunks = [self.paragraphs[i] for i, pg in enumerate(self.segment_pages or [])
                  if int(pg) == int(page_number)]
        return "\n\n".join(chunks)

    def reset_page_to_ocr_text(self, page_number: int) -> bool:
        """Let OCR replace a page the user had typed, then read that page again."""
        if not self.book or self.pdf is None:
            return False
        page_number = int(page_number)
        tags = dict(self.book.get("ocr_pages", {}) or {})
        if not is_edited_page_tag(tags.get(str(page_number), "")):
            return False
        tags.pop(str(page_number), None)
        self.book["ocr_pages"] = tags
        self._force_ocr_replace_pages = {page_number}
        save_library(self.books)
        self.goto_page(page_number)
        self.ocr_current_pdf_page()
        return True

    def restore_original_page_text(self, page_number: int) -> bool:
        """Bring back the page text as it was before the user's manual edits."""
        if self.pdf is None or not self.book or not self.pdf_path:
            messagebox.showinfo(APP, "Open a PDF first.")
            return False
        if self.playing or self.paused:
            messagebox.showinfo(APP, "Stop narration before changing this page text. Your reading position will be kept.")
            return False
        page_number = int(page_number)
        record = load_original_page_texts(self.book).get(str(page_number))
        if isinstance(record, dict):
            original_text = str(record.get("text", "") or "")
            original_tag = str(record.get("tag", "") or "")
        else:
            # Edited before copies were kept: fall back to the text embedded in the PDF.
            if getattr(self, "pdf_extract_busy", False) or getattr(self, "ocr_busy", False):
                messagebox.showinfo(APP, "Wait for the current PDF text/OCR operation to finish first.")
                return False
            self.status.config(text=f"Reading the original PDF text of page {page_number + 1}…")
            try:
                native = get_pdf_executor().submit(
                    pdf_native_page_text_worker, str(self.pdf_path), page_number).result(timeout=60)
            except Exception as exc:
                messagebox.showerror("Could not read the original text", str(exc))
                return False
            native = str(native or "").strip()
            if not native:
                messagebox.showinfo(
                    "Original text not available",
                    "No copy of the original text was kept for this page, and the PDF has no embedded "
                    "text on it (it is a picture).\n\nUse 'Reset to OCR text' to read the page with OCR again.")
                return False
            original_text, original_tag = native, NATIVE_MANUAL_SOURCE_TAG
        tags = dict(self.book.get("ocr_pages", {}) or {})
        old_page_text = self.pdf_page_texts.get(page_number)
        old_tag_value = tags.get(str(page_number))

        def rollback():
            if old_page_text is None:
                self.pdf_page_texts.pop(page_number, None)
            else:
                self.pdf_page_texts[page_number] = old_page_text
            if old_tag_value is None:
                tags.pop(str(page_number), None)
            else:
                tags[str(page_number)] = old_tag_value
            self.book["ocr_pages"] = tags

        if original_text.strip():
            self.pdf_page_texts[page_number] = original_text
        else:
            self.pdf_page_texts.pop(page_number, None)
        if original_tag:
            tags[str(page_number)] = original_tag
        else:
            tags.pop(str(page_number), None)
        self.book["ocr_pages"] = tags
        page_items = sorted((int(n), str(t)) for n, t in self.pdf_page_texts.items() if str(t).strip())
        if not page_items or not save_library(self.books):
            rollback()
            save_library(self.books)
            messagebox.showerror("Could not restore the text", "Heshbil could not save the page text. No change was made.")
            return False
        try:
            cache_saved = save_pdf_cache(self.book, self.pdf_path, page_items,
                                         "page text restored to the original",
                                         complete=bool(self.pdf_cache_complete))
        except Exception as exc:
            rollback(); save_library(self.books)
            messagebox.showerror("Could not restore the text", str(exc))
            return False
        if not cache_saved:
            rollback(); save_library(self.books)
            messagebox.showerror("Could not restore the text", "Heshbil could not write the page text to its cache.")
            return False
        self.paragraphs, self.segment_pages, self.segment_cues = self.build_pdf_narration_segments(
            page_items, book_title=self.book.get("title", ""))
        self.full_text = "\n\n".join(text for _number, text in page_items)
        self._pdf_narration_cache_fingerprint = pdf_page_texts_fingerprint(page_items)
        self._pdf_narration_cue_signature = self.pdf_narration_cue_signature()
        page_segments = [i for i, value in enumerate(self.segment_pages or []) if int(value) == page_number]
        target_index = page_segments[0] if page_segments else self.first_segment_for_pdf_page(page_number)
        self.segment_index = min(max(0, int(target_index or 0)), max(0, len(self.paragraphs) - 1))
        self.book["audio_segment"] = self.segment_index
        self.book["segment_count"] = len(self.paragraphs)
        save_library(self.books)
        self.update_page_label()
        self.update_progress()
        self.set_now_reading(f"PDF page {page_number + 1} · Original text restored · {len(original_text):,} characters",
                             original_text[:700])
        self.status.config(text=f"Page {page_number + 1}: the original text is back and narration will use it.")
        log_play(f"original text restored on page {page_number + 1}")
        return True

    def apply_edited_page_text(self, page_number: int, new_text: str) -> bool:
        """Save text the user typed for one page so the correction stays.

        Only this page cached text and source tag change. The PDF, its page
        image, OCR models and every other page stay untouched, and the manual
        tag stops automatic and background OCR from overwriting the correction.
        """
        if self.pdf is None or not self.book or not self.pdf_path:
            messagebox.showinfo(APP, "Open a PDF first.")
            return False
        if self.playing or self.paused:
            messagebox.showinfo(APP, "Stop narration before editing this page text. Your reading position will be kept.")
            return False
        new_text = str(new_text or "").strip()
        if not new_text:
            messagebox.showinfo("Nothing to save", "The edited text is empty. Type the page text, then press Save.")
            return False
        page_number = int(page_number)
        tags = dict(self.book.get("ocr_pages", {}) or {})
        old_page_text = self.pdf_page_texts.get(page_number)
        old_tag_value = tags.get(str(page_number))

        def restore_previous():
            if old_page_text is None:
                self.pdf_page_texts.pop(page_number, None)
            else:
                self.pdf_page_texts[page_number] = old_page_text
            if old_tag_value is None:
                tags.pop(str(page_number), None)
            else:
                tags[str(page_number)] = old_tag_value
            self.book["ocr_pages"] = tags

        # Remember the text as it was before the FIRST manual edit of this page, so
        # "Original text" can bring it back even after several edits and saves.
        originals = load_original_page_texts(self.book)
        if str(page_number) not in originals and not is_edited_page_tag(old_tag_value or ""):
            originals[str(page_number)] = {"text": str(old_page_text or ""), "tag": str(old_tag_value or "")}
            if not save_original_page_texts(self.book, originals):
                messagebox.showerror("Could not save edited text",
                                     "Heshbil could not keep a copy of the original page text. No change was made.")
                return False
        self.pdf_page_texts[page_number] = new_text
        tags[str(page_number)] = PAGE_EDITED_SOURCE_TAG
        self.book["ocr_pages"] = tags
        if not save_library(self.books):
            restore_previous()
            messagebox.showerror("Could not save edited text", "Heshbil could not save the page text. No change was made.")
            return False
        page_items = sorted((int(n), str(t)) for n, t in self.pdf_page_texts.items() if str(t).strip())
        try:
            cache_saved = save_pdf_cache(
                self.book, self.pdf_path, page_items,
                "page text edited by the user",
                complete=bool(self.pdf_cache_complete),
            )
        except Exception as exc:
            restore_previous()
            save_library(self.books)
            messagebox.showerror("Could not save edited text", str(exc))
            return False
        if not cache_saved:
            restore_previous()
            save_library(self.books)
            messagebox.showerror("Could not save edited text", "Heshbil could not write the page text to its cache.")
            return False
        self.paragraphs, self.segment_pages, self.segment_cues = self.build_pdf_narration_segments(
            page_items, book_title=self.book.get("title", "")
        )
        self.full_text = "\n\n".join(text for _number, text in page_items)
        self._pdf_narration_cache_fingerprint = pdf_page_texts_fingerprint(page_items)
        self._pdf_narration_cue_signature = self.pdf_narration_cue_signature()
        page_segments = [i for i, value in enumerate(self.segment_pages or [])
                         if int(value) == page_number]
        target_index = page_segments[0] if page_segments else self.first_segment_for_pdf_page(page_number)
        self.segment_index = min(max(0, int(target_index or 0)), max(0, len(self.paragraphs) - 1))
        self.book["audio_segment"] = self.segment_index
        self.book["segment_count"] = len(self.paragraphs)
        save_library(self.books)
        self.update_page_label()
        self.update_progress()
        line_count = sum(1 for line in new_text.splitlines() if line.strip())
        self.set_now_reading(
            f"PDF page {page_number + 1} · Text edited by you · {len(new_text):,} characters · {line_count:,} lines",
            new_text[:700],
        )
        self.status.config(text=f"Page {page_number + 1}: your edited text is saved and narration will use it.")
        log_play(f"user edited text on page {page_number + 1}: {len(new_text)} chars")
        return True

    def ocr_current_pdf_page(self):
        self.start_pdf_ocr(current_only=True)

    def ocr_all_missing_pdf_pages(self):
        self.start_pdf_ocr(current_only=False)

    def ocr_all_pdf_pages(self):
        """Explicitly OCR every PDF page, including pages with native text."""
        self.start_pdf_ocr(current_only=False, include_existing=True)

    def start_pdf_ocr(self, current_only=False, include_existing=False):
        """Run local OCR in a cancellable child process, isolated from Tk/PyMuPDF."""
        if self.pdf is None or not self.book or not self.pdf_path:
            messagebox.showinfo(APP, "Open a PDF first, then choose an OCR command.")
            return
        if self.pdf_extract_busy or not self.pdf_cache_complete:
            messagebox.showinfo(APP, "PDF text preparation is still running. Wait for it to finish before starting OCR.")
            return
        if self.playing or self.paused:
            messagebox.showinfo(APP, "Please stop narration before starting OCR. Your reading position will be kept.")
            return
        if self.ocr_busy:
            self.status.config(text="OCR is already running. You can cancel it in the OCR progress window.")
            return
        self._stop_auto_ocr_worker(force=True)
        tesseract_cmd = self.ocr_tesseract_cmd
        if self.ocr_engine == "paddle":
            try:
                check_paddleocr_support()
            except OCRError as exc:
                messagebox.showwarning("PaddleOCR is not ready", str(exc) + "\n\n"
                                       "Use Tools → Scanned PDF OCR → Install / check OCR support.")
                return
        else:
            try:
                tesseract_cmd, _available = check_ocr_support(
                    self.ocr_language, OCR_TESSDATA_DIR, self.ocr_tesseract_cmd)
            except OCRError as exc:
                messagebox.showwarning("Tesseract OCR is not ready", str(exc) + "\n\n"
                                       "Use Tools → Scanned PDF OCR → Install / check OCR support.")
                return

        existing_page_texts = sorted(self.pdf_page_texts.items())
        previous_ocr_pages = dict(self.book.get("ocr_pages", {}) or {})
        note = "native PDF extraction"
        existing = {int(page): str(text) for page, text in existing_page_texts if str(text).strip()}
        if current_only:
            if page_has_native_text_to_confirm(self.pdf_page, existing_page_texts, previous_ocr_pages):
                replace_native = messagebox.askyesno(
                    "PDF page already has text",
                    f"PDF page {self.pdf_page + 1} already contains selectable text.\n\n"
                    "Sometimes that text layer is incomplete, corrupted, or does not match the scanned page.\n\n"
                    "Do you want Heshbil to OCR the visible page image and replace its extracted text?\n"
                    "The existing text will be kept if OCR returns no readable result."
                )
                if not replace_native:
                    return
            page_numbers = [self.pdf_page]
        else:
            page_numbers = select_pdf_ocr_pages(
                len(self.pdf), existing_page_texts, previous_ocr_pages,
                self.ocr_language, include_existing=include_existing,
                engine=self.ocr_engine,
            )
        if not page_numbers:
            messagebox.showinfo(APP, "Every PDF page already has sufficient extracted or cached text for the selected OCR engine and language.")
            return
        if not current_only:
            if include_existing:
                prompt = (f"OCR every page in this {len(self.pdf)}-page PDF, including pages that already have text?\n\n"
                          f"Engine: {OCR_ENGINES[self.ocr_engine]}\n"
                          f"Language: {OCR_LANGUAGES[self.ocr_language]}\n\n"
                          "The selected engine's result replaces previous OCR text, while better native PDF text is preserved.\n\n"
                          "OCR runs locally using the fast Paddle profile (normally one prediction per page) and up to four CPU threads."
                          + (" Paddle model files download on first use." if self.ocr_engine == "paddle" else ""))
                title = "OCR all PDF pages"
            else:
                prompt = (f"Heshbil selected {len(page_numbers)} PDF page(s) with no text or a possibly incomplete text layer.\n\n"
                          f"Engine: {OCR_ENGINES[self.ocr_engine]}\n"
                          f"Language: {OCR_LANGUAGES[self.ocr_language]}\n\n"
                          "OCR runs locally using the fast Paddle profile (normally one prediction per page) and up to four CPU threads. "
                          "Completed pages are saved so they won't need OCR again. Better existing native text is preserved."
                          + (" Paddle model files download on first use." if self.ocr_engine == "paddle" else ""))
                title = "OCR scanned or partial-text pages"
            if not messagebox.askyesno(title, prompt):
                return

        self.ocr_busy = True
        self.ocr_cancel_requested_at = None
        self.ocr_token += 1
        token = self.ocr_token
        self.ocr_dialog = tk.Toplevel(self.root)
        dialog = self.ocr_dialog
        dialog.title("Recognizing scanned PDF pages")
        dialog.transient(self.root)
        dialog.resizable(False, False)
        frame = ttk.Frame(dialog, padding=14)
        frame.pack(fill="both", expand=True)
        self.ocr_progress_label = ttk.Label(frame, text=f"Preparing page 1 of {len(page_numbers)}…")
        self.ocr_progress_label.pack(anchor="w", pady=(0, 8))
        self.ocr_progress_bar = ttk.Progressbar(frame, mode="determinate", maximum=len(page_numbers), length=380)
        self.ocr_progress_bar.pack(fill="x", pady=(0, 10))
        self.ocr_cancel_button = ttk.Button(frame, text="Cancel OCR", command=self.cancel_pdf_ocr)
        self.ocr_cancel_button.pack(anchor="e")
        dialog.protocol("WM_DELETE_WINDOW", self.cancel_pdf_ocr)
        dialog.update_idletasks()
        try:
            x = self.root.winfo_rootx() + max(0, (self.root.winfo_width() - dialog.winfo_width()) // 2)
            y = self.root.winfo_rooty() + max(0, (self.root.winfo_height() - dialog.winfo_height()) // 2)
            dialog.geometry(f"+{x}+{y}")
        except Exception:
            pass
        self.status.config(text=f"{OCR_ENGINES[self.ocr_engine]} started for {len(page_numbers)} page(s)…")
        self.ocr_context = (str(self.book.get("id", "")), str(self.pdf_path),
                            list(self.pdf_signature), existing_page_texts,
                            previous_ocr_pages, note, self.ocr_language, self.ocr_engine)
        try:
            self.ocr_process_task = start_cancellable_process(
                pdf_ocr_process_worker,
                args=(str(self.pdf_path), list(page_numbers), self.ocr_language,
                      self.ocr_engine, str(tesseract_cmd), str(OCR_TESSDATA_DIR),
                      str(OCR_PADDLE_CACHE_DIR)),
                name="Heshbil-PDF-OCR",
            )
            self.ocr_cancel_event = self.ocr_process_task["cancel_event"]
            self.ocr_process_task["partial"] = {
                "recognized": [], "page_errors": [], "page_diagnostics": [],
                "completed": 0, "total": len(page_numbers),
            }
            self.ocr_process_task["started_at"] = time.monotonic()
            self.ocr_process_task["last_progress"] = time.monotonic()
            self._poll_ocr_process(token)
        except Exception as exc:
            self.ocr_busy = False
            self.ocr_process_task = None
            self.ocr_context = None
            self.ocr_cancel_requested_at = None
            try:
                dialog.destroy()
            except Exception:
                pass
            self.ocr_dialog = None
            messagebox.showerror("OCR could not start", str(exc))

    def cancel_pdf_ocr(self):
        """Request a graceful stop; forcibly stop an unresponsive OCR worker shortly after."""
        task = self.ocr_process_task
        if task is None:
            return
        if self.ocr_cancel_requested_at is None:
            self.ocr_cancel_requested_at = time.monotonic()
            task["cancel_requested_at"] = self.ocr_cancel_requested_at
            if self.ocr_cancel_event is not None:
                self.ocr_cancel_event.set()
        try:
            if getattr(self, "ocr_cancel_button", None):
                self.ocr_cancel_button.config(text="Stopping OCR worker…", state="disabled")
            if self.ocr_progress_label:
                self.ocr_progress_label.config(
                    text="Stopping OCR safely. If Paddle is stuck in native inference, Heshbil will force-stop it."
                )
        except tk.TclError:
            pass

    def _poll_ocr_process(self, token):
        if token != self.ocr_token or self.ocr_process_task is None:
            return
        task = self.ocr_process_task
        try:
            while task["connection"].poll():
                kind, payload = task["connection"].recv()
                if kind == "progress":
                    task["last_progress"] = time.monotonic()
                    self._update_ocr_progress(token, payload.get("completed", 0),
                                              payload.get("total", 0), payload.get("recognized", 0),
                                              payload.get("page", 0), payload.get("phase", "recognizing"))
                elif kind == "page_result":
                    partial = task.setdefault("partial", {
                        "recognized": [], "page_errors": [], "page_diagnostics": [],
                        "completed": 0, "total": payload.get("total", 0),
                    })
                    if str(payload.get("text", "")).strip():
                        partial["recognized"].append((int(payload["page"]), str(payload["text"])))
                    if payload.get("diagnostic"):
                        partial["page_diagnostics"].append(payload["diagnostic"])
                    if payload.get("error"):
                        partial["page_errors"].append((int(payload["page"]), str(payload["error"])))
                    partial["completed"] = int(payload.get("completed", partial["completed"]))
                    partial["total"] = int(payload.get("total", partial["total"]))
                elif kind == "result":
                    task["result"] = payload
                elif kind == "error":
                    task["error"] = str(payload)
        except (EOFError, OSError) as exc:
            task["error"] = str(exc)

        process = task["process"]
        cancel_at = task.get("cancel_requested_at")
        now = time.monotonic()
        # Give the worker 2.5 seconds to observe the multiprocessing event and
        # exit normally. Paddle's C++ inference calls cannot be interrupted by
        # Python flags, so terminate that isolated child if it remains blocked.
        action = ocr_worker_cancel_action(task, now)
        if process.is_alive() and action == "terminate":
            try:
                process.terminate()
            except Exception:
                pass
            task["terminate_sent"] = True
            task["terminate_sent_at"] = now
        elif process.is_alive() and action == "kill":
            if hasattr(process, "kill"):
                try:
                    process.kill()
                except Exception:
                    pass
            task["kill_sent"] = True

        if process.is_alive():
            self.ocr_poll_job = self.root.after(80, lambda: self._poll_ocr_process(token))
            return

        process.join(timeout=0.2)
        try:
            task["connection"].close()
        except Exception:
            pass
        result = task.get("result")
        error = task.get("error")
        was_cancelled = cancel_at is not None or bool(self.ocr_cancel_event and self.ocr_cancel_event.is_set())
        if result is None and was_cancelled:
            partial = task.get("partial", {})
            result = {
                "recognized": partial.get("recognized", []),
                "page_errors": partial.get("page_errors", []),
                "page_diagnostics": partial.get("page_diagnostics", []),
                "completed": partial.get("completed", 0),
                "total": partial.get("total", 0),
                "cancelled": True, "fatal_error": "",
            }
        if result is None:
            partial = task.get("partial", {})
            result = {
                "recognized": partial.get("recognized", []),
                "page_errors": partial.get("page_errors", []),
                "page_diagnostics": partial.get("page_diagnostics", []),
                "completed": partial.get("completed", 0),
                "total": partial.get("total", 0), "cancelled": False,
                "fatal_error": error or f"OCR worker stopped unexpectedly (exit code {process.exitcode}).",
            }
        self.ocr_process_task = None
        self.ocr_cancel_event = None
        self.ocr_cancel_requested_at = None
        context, self.ocr_context = self.ocr_context, None
        if context is None:
            return
        self._finish_pdf_ocr(token, *context, result.get("recognized", []),
                             result.get("page_errors", []), result.get("page_diagnostics", []),
                             result.get("completed", 0), result.get("total", 0),
                             result.get("cancelled", False), result.get("fatal_error", ""))

    def _update_ocr_progress(self, token, completed, total, recognized_count, page_number,
                             phase="recognizing"):
        if token != self.ocr_token or not self.ocr_dialog:
            return
        try:
            self.ocr_progress_bar.configure(value=completed)
            if phase == "loading_model":
                self.ocr_progress_label.config(
                    text="Loading PaddleOCR models… first use may download files; this can take a few minutes."
                )
                return
            if phase == "recognizing_page":
                self.ocr_progress_label.config(
                    text=f"Recognizing PDF page {page_number + 1}… you can cancel safely."
                )
                return
            self.ocr_progress_label.config(
                text=f"Processed {completed}/{total} · recognized text on {recognized_count} page(s) · "
                     f"PDF page {page_number + 1}")
        except tk.TclError:
            pass

    def _finish_pdf_ocr(self, token, book_id, path, signature, existing_page_texts,
                        previous_ocr_pages, note, language, engine, recognized, page_errors,
                        page_diagnostics, completed, total, cancelled, fatal_error):
        if token != self.ocr_token:
            return
        self.ocr_busy = False
        self.ocr_cancel_event = None
        dialog, self.ocr_dialog = self.ocr_dialog, None
        self.ocr_progress_label = self.ocr_progress_bar = None
        self.ocr_cancel_button = None
        if dialog is not None:
            try:
                dialog.destroy()
            except tk.TclError:
                pass

        if fatal_error:
            messagebox.showerror("OCR failed", fatal_error)
            self.status.config(text="OCR failed. No new OCR text was saved.")
            return
        try:
            if not Path(path).is_file() or pdf_signature(path) != signature:
                raise OCRError("The PDF changed or was moved while OCR was running. Results were not cached.")
        except Exception as exc:
            messagebox.showwarning("OCR results not saved", str(exc))
            self.status.config(text="OCR finished, but the PDF changed; results were not cached.")
            return

        verified_spread_pages = {
            int(item.get("page_number")) - 1: (
                str(item.get("layout_strategy") or "") == "wide_spread_independent_passes")
            for item in (page_diagnostics or [])
            if item.get("page_number") is not None
        }
        box_book = next((b for b in (self.books or []) if str(b.get("id", "")) == str(book_id)), None)
        for item in page_diagnostics or []:
            if item.get("page_number") is not None:
                remember_ocr_layout(box_book, int(item["page_number"]) - 1, signature, item)
        merged = {int(page): str(text) for page, text in existing_page_texts if str(text).strip()}
        replaced_pages = 0
        kept_better_native = 0
        kept_native_pages = set()
        mixed_pages = set()
        for page, text in recognized:
            if str(text).strip():
                page_number = int(page)
                old_text = merged.get(page_number, "")
                # Preserve richer native PDF text. When another OCR backend is
                # selected, however, allow its result to replace the previous
                # backend's cached OCR text so users can compare engines.
                merged_text, native_kept = merge_page_ocr_update(
                    page_number, old_text, text, previous_ocr_pages,
                    spread_verified=verified_spread_pages.get(page_number, False),
                    force_replace=page_number in self._force_ocr_replace_pages,
                )
                merged[page_number] = merged_text
                if native_kept:
                    kept_better_native += 1
                    kept_native_pages.add(page_number)
                    if str(merged_text).strip() != str(old_text).strip():
                        mixed_pages.add(page_number)
                else:
                    replaced_pages += 1
        merged_pages = sorted(merged.items())
        book_record = next((b for b in self.books if str(b.get("id", "")) == str(book_id)), None)
        if book_record is None:
            self.status.config(text="OCR finished, but the book is no longer in the library; results were not cached.")
            return
        recognized_pages = len(recognized)
        recognized_chars = sum(len(str(text)) for _page, text in recognized)
        recognized_lines = sum(sum(1 for line in str(text).splitlines() if line.strip())
                               for _page, text in recognized)
        ocr_page_languages = dict(previous_ocr_pages or {})
        expected_tag = ocr_cache_tag(engine, language)
        # A page that yields text but is explicitly classified as partial must
        # remain eligible for the next "missing or partial" OCR pass. Otherwise
        # one missed underlined paragraph would be permanently marked complete,
        # and narration could repeatedly skip it. A native-kept suffix remains
        # last so the original native layer is still recognized as protected.
        diagnostics_by_page = {
            int(item.get("page_number")) - 1: item
            for item in (page_diagnostics or [])
            if item.get("page_number") is not None
        }
        partial_cached_pages = 0
        for page, _text in recognized:
            page_number = int(page)
            diagnostic = diagnostics_by_page.get(page_number, {})
            is_partial = diagnostic.get("status") == "partial_text"
            ocr_page_languages[str(page_number)] = build_ocr_page_source_tag(
                expected_tag,
                is_partial=is_partial,
                native_kept=page_number in kept_native_pages,
                ocr_contributed=page_number in mixed_pages,
            )
            if is_partial:
                partial_cached_pages += 1
        book_record["ocr_pages"] = ocr_page_languages
        cache_note = (note or "native PDF extraction") + (
            f"; OCR {engine}/{language}: {recognized_pages} page(s) recognized, "
            f"{replaced_pages} page(s) updated")
        cache_complete = bool(self.pdf_cache_complete) if self.book is book_record else True
        save_pdf_cache(book_record, path, merged_pages, cache_note, complete=cache_complete)

        if self.book is book_record and self.pdf is not None and str(self.pdf_path) == str(path):
            self.pdf_page_texts = {int(n): str(t) for n, t in merged_pages}
            self.update_page_source_badge()
            old_count = len(self.paragraphs)
            self.paragraphs, self.segment_pages, self.segment_cues = self.build_pdf_narration_segments(
                merged_pages, book_title=book_record.get("title", ""))
            self.full_text = "\n\n".join(text for _page, text in merged_pages)
            self._pdf_narration_cache_fingerprint = pdf_page_texts_fingerprint(merged_pages)
            self._pdf_narration_cue_signature = self.pdf_narration_cue_signature()
            if len(self.paragraphs) != old_count:
                book_record["audio_segment"] = 0
                self.segment_index = 0
            book_record["segment_count"] = len(self.paragraphs)
            save_library(self.books)
            text_pages = sorted(set(self.segment_pages))
            author = f" · {book_record['author']}" if book_record.get("author") else ""
            self.meta.config(text=f"Original PDF{author} · {len(self.pdf)} pages · readable text on {len(text_pages)} pages")
            self._box_para = None
            if recognized_pages:
                self.set_now_reading(
                    "OCR completed",
                    f"Recognized text on {recognized_pages} page(s): approximately "
                    f"{recognized_chars:,} characters across {recognized_lines:,} lines. "
                    "The full page text is cached. Use Check this page's text to review it."
                )
            else:
                self.set_now_reading("OCR completed", "No readable text was recognized. Try a clearer scan or check the OCR language.")
        else:
            save_library(self.books)

        summary = f"{OCR_ENGINES.get(engine, engine)} OCR processed {completed}/{total} page(s); recognized {recognized_pages}."
        if engine == "paddle" and page_diagnostics:
            timed = [item for item in page_diagnostics if isinstance(item.get("elapsed_seconds"), (int, float))]
            if timed:
                avg_seconds = sum(float(item["elapsed_seconds"]) for item in timed) / len(timed)
                avg_predictions = sum(int(item.get("prediction_count", 0)) for item in timed) / len(timed)
                init_seconds = next((float(item.get("model_initialization_seconds"))
                                     for item in timed
                                     if isinstance(item.get("model_initialization_seconds"), (int, float))), None)
                summary += f" Average page OCR: {avg_seconds:.1f}s ({avg_predictions:.1f} prediction(s)/page)."
                if init_seconds is not None:
                    summary += f" Model startup: {init_seconds:.1f}s."
        if recognized_pages:
            summary += f" {recognized_chars:,} characters / {recognized_lines:,} lines recognized."
        if kept_better_native:
            summary += f" Kept better existing text on {kept_better_native} page(s)."
        if page_errors:
            summary += f" {len(page_errors)} page(s) had errors."
        partial_pages = [item for item in (page_diagnostics or [])
                         if item.get("status") in ("partial_text", "no_readable_text")]
        if engine == "paddle" and partial_pages:
            summary += (f" {len(partial_pages)} page(s) had partial/no OCR; "
                        f"see diagnostics: {OCR_PADDLE_DIAGNOSTICS_DIR}")
        if partial_cached_pages:
            summary += f" {partial_cached_pages} partial page(s) remain eligible for another OCR pass."
        if cancelled:
            summary += " Cancelled; completed page results were kept."
        if recognized_pages:
            summary += " Results are cached locally."
        if engine == "paddle" and partial_pages:
            summary += " Partial results are still searchable, but inspect the diagnostic report before relying on page completeness."
        if page_errors:
            summary += " First error: " + page_errors[0][1][:300]
        self.status.config(text=summary)
        if engine == "paddle" and page_errors:
            diagnostic_hint = f"\n\nDiagnostic folder: {OCR_PADDLE_DIAGNOSTICS_DIR}"
            messagebox.showwarning(
                "PaddleOCR page errors",
                f"PaddleOCR encountered errors on {len(page_errors)} page(s).\n\n"
                f"First error (PDF page {int(page_errors[0][0]) + 1}):\n{page_errors[0][1][:1200]}"
                + diagnostic_hint,
            )
        if not recognized_pages and not page_errors and not cancelled:
            details = ""
            if engine == "paddle":
                attempted = sum(len(item.get("attempts", [])) for item in page_diagnostics)
                detections = sum(sum(int(a.get("detected_regions", 0)) for a in item.get("attempts", []))
                                 for item in page_diagnostics)
                prediction_errors = [
                    str(attempt.get("error"))
                    for page_diag in page_diagnostics
                    for attempt in page_diag.get("attempts", [])
                    if attempt.get("error")
                ]
                details = (f"\n\nPaddle diagnostics: {attempted} image passes, "
                           f"{detections} detected text regions.\n"
                           f"Diagnostic files: {OCR_PADDLE_DIAGNOSTICS_DIR}")
                if prediction_errors:
                    details += "\nFirst Paddle error: " + prediction_errors[0][:700]
            messagebox.showinfo(
                "OCR complete",
                f"{OCR_ENGINES.get(engine, engine)} did not find readable text on these pages.\n\n"
                "Try the other OCR language setting or use a higher-quality scan."
                + details,
            )

    def export_book_text_to_txt(self):
        """Export the current book's native and cached OCR text as a UTF-8 TXT."""
        if not self.book:
            messagebox.showinfo(APP, "Open a book first, then choose Export book text to TXT.")
            return

        title = str(self.book.get("title") or "Heshbil book")
        book_format = str(self.book.get("format") or Path(self.book.get("path", "")).suffix).lower()
        if book_format == ".pdf":
            path = str(self.pdf_path or self.book.get("path") or "")
            path_exists = bool(path and Path(path).is_file())
            if self.pdf is not None and str(self.pdf_path) == path:
                page_texts = sorted(self.pdf_page_texts.items())
                page_count = len(self.pdf)
                cache_complete = self.pdf_cache_complete
            else:
                cached_state = load_pdf_cache_state(self.book, path if path_exists else None)
                if cached_state is None:
                    messagebox.showwarning(
                        "No extracted text yet",
                        "Open this PDF and let background text preparation finish, or run OCR on its scanned pages, before exporting."
                    )
                    return
                page_texts, _note, cache_complete = cached_state
                page_count = int(self.book.get("page_count") or
                                 (max((int(n) for n, _text in page_texts), default=-1) + 1))
            if not path_exists and not page_texts:
                messagebox.showwarning(
                    "PDF is unavailable",
                    "The original PDF is missing and no saved extracted-text cache is available."
                )
                return
            if not page_texts:
                messagebox.showwarning(
                    "No extracted text yet",
                    "This PDF has no cached readable text. Run OCR on its scanned pages first, then export again."
                )
                return
            export_text = format_pdf_text_export(title, page_count, page_texts)
            text_page_count = len({int(n) for n, text in page_texts if str(text).strip()})
            missing_count = max(0, page_count - text_page_count)
            if not cache_complete:
                missing_count = max(missing_count, page_count - text_page_count)
        else:
            source_text = str(self.full_text or load_book_text(self.book) or "").strip()
            if not source_text:
                messagebox.showwarning("No text to export", "This book does not currently contain extractable text.")
                return
            export_text = source_text + "\n"
            missing_count = 0
            page_count = 0

        initial_name = safe_txt_export_name(title) + ".txt"
        destination = filedialog.asksaveasfilename(
            parent=self.root, title="Save book text as TXT", initialfile=initial_name,
            defaultextension=".txt", filetypes=[("Text files", "*.txt"), ("All files", "*.*")]
        )
        if not destination:
            return
        try:
            # UTF-8 with BOM makes Persian/Arabic text display correctly in Windows Notepad.
            Path(destination).write_text(export_text, encoding="utf-8-sig", newline="\n")
        except OSError as exc:
            messagebox.showerror("Text export failed", f"Could not save the TXT file: {exc}")
            return

        details = f"Saved extracted book text to:\n{destination}"
        if book_format == ".pdf" and missing_count:
            details += (f"\n\nNote: {missing_count} of {page_count} PDF pages did not have extracted text. "
                        "Those pages are omitted; run OCR on the remaining pages and export again to include them.")
        messagebox.showinfo("Text export complete", details)
        self.status.config(text=f"Book text exported: {destination}")

    def check_page_text(self):
        """Show what the app can read from the page currently on screen."""
        if not self.book:
            self.set_now_reading("No book selected.", "")
            return
        if self.pdf is None or self.segment_pages is None:
            self.set_now_reading("Text book", "This book is not a PDF; narration starts at the first visible paragraph.")
            return
        page = self.pdf_page
        page_text = ""
        if not self.playing:
            self.sync_pdf_narration_from_cache()
        page_text = str((self.pdf_page_texts or {}).get(page, ""))
        if not page_text:
            chunks = [self.paragraphs[i] for i, pg in enumerate(self.segment_pages or []) if pg == page]
            page_text = "\n\n".join(chunks)
        if page_text.strip():
            char_count = len(page_text)
            line_count = sum(1 for line in page_text.splitlines() if line.strip())
            source_tag = str((self.book.get("ocr_pages", {}) or {}).get(str(int(page)), ""))
            source_label = pdf_page_text_source_label(source_tag)
            self.set_now_reading(
                f"PDF page {page + 1} · {source_label} · {char_count:,} characters · {line_count:,} text lines. Full page text opened.",
                page_text[:700])
            self.show_pdf_page_text_preview(page + 1, page_text)
        else:
            nxt = self.first_segment_for_pdf_page(page)
            if nxt is None:
                where = "No later page has readable text either."
            else:
                where = (f"Play would skip ahead to PDF page {self.segment_pages[nxt] + 1}, "
                         f"the next page with readable text.")
            self.set_now_reading(
                f"PDF page {page + 1}: NO readable text on this page (picture or scanned image).",
                where + " Use the OCR this page button or Tools → Scanned PDF OCR.")

    def show_pdf_page_text_preview(self, page_number: int, text: str):
        """Open the page text with the real page picture beside it.

        The window can step to the previous or next page, so several pages can
        be corrected in a row, and an edited page can be kept or reset to OCR.
        """
        if self.pdf is None or not self.pdf_path:
            messagebox.showinfo(APP, "Open a PDF first.")
            return
        palette = self.palette()
        field_bg = palette.get("field", palette.get("text_bg", "#ffffff"))
        fg = palette.get("fg", palette.get("text_fg", "#111111"))
        win = tk.Toplevel(self.root)
        # Use almost all available screen space (and maximize on Windows).
        # The old fixed 1180x740 window left too little room for reading the
        # original PDF page on smaller displays.
        screen_w = win.winfo_screenwidth()
        screen_h = win.winfo_screenheight()
        target_w = min(1800, max(640, int(screen_w * 0.94)))
        target_h = min(1200, max(480, int(screen_h * 0.90)))
        pos_x = max(0, (screen_w - target_w) // 2)
        pos_y = max(0, (screen_h - target_h) // 2)
        win.geometry(f"{target_w}x{target_h}+{pos_x}+{pos_y}")
        win.minsize(min(900, target_w), min(600, target_h))
        win.transient(self.root)
        if sys.platform == "win32":
            try:
                win.state("zoomed")
            except tk.TclError:
                pass
        win.configure(bg=palette["bg"])
        # Give the PDF picture about two-thirds of the width by default.
        win.columnconfigure(0, weight=2)
        win.columnconfigure(1, weight=1)
        win.rowconfigure(1, weight=1)
        state = {"page": max(0, int(page_number) - 1), "photo": None, "page_image": None,
                 "token": 0, "text": "", "alive": True, "page_only": False,
                 "render_scale": 1.0, "page_rect": None,
                 "magnifier_active": False, "zoom_index": 0,
                 "magnifier_window": None, "magnifier_canvas": None,
                 "magnifier_zoom_label": None, "magnifier_zoom_button": None,
                 "magnifier_photo": None, "magnifier_render_token": 0,
                 "magnifier_canvas_image": None, "last_click": None}

        header = ttk.Frame(win, padding=(12, 10, 12, 6))
        header.grid(row=0, column=0, columnspan=2, sticky="ew")
        label = ttk.Label(header, text="", style="Muted.TLabel")
        label.pack(side="left")

        picture_frame = ttk.Frame(win, padding=(12, 0, 6, 8))
        picture_frame.grid(row=1, column=0, sticky="nsew")
        picture_frame.columnconfigure(0, weight=1)
        picture_frame.rowconfigure(0, weight=1)
        picture_canvas = tk.Canvas(picture_frame, bg=field_bg, highlightthickness=0)
        picture_scroll = ttk.Scrollbar(picture_frame, orient="vertical",
                                       command=picture_canvas.yview)
        picture_canvas.configure(yscrollcommand=picture_scroll.set)
        picture_canvas.grid(row=0, column=0, sticky="nsew")
        picture_scroll.grid(row=0, column=1, sticky="ns")

        body = ttk.Frame(win, padding=(6, 0, 12, 8))
        body.grid(row=1, column=1, sticky="nsew")
        body.columnconfigure(0, weight=1)
        body.rowconfigure(0, weight=1)
        viewer = tk.Text(body, wrap="word", undo=True, font=("Segoe UI", 12),
                         bg=field_bg, fg=fg, insertbackground=fg, padx=10, pady=8)
        scrollbar = ttk.Scrollbar(body, orient="vertical", command=viewer.yview)
        viewer.configure(yscrollcommand=scrollbar.set)
        viewer.grid(row=0, column=0, sticky="nsew")
        scrollbar.grid(row=0, column=1, sticky="ns")

        actions = ttk.Frame(win, padding=(12, 0, 12, 4))
        actions.grid(row=2, column=0, columnspan=2, sticky="ew")
        actions2 = ttk.Frame(win, padding=(12, 0, 12, 10))
        actions2.grid(row=3, column=0, columnspan=2, sticky="ew")

        def page_tag(index):
            return str((self.book.get("ocr_pages", {}) or {}).get(str(int(index)), ""))

        def set_viewer_text(value, editable=False):
            viewer.configure(state="normal")
            viewer.delete("1.0", "end")
            viewer.insert("1.0", value)
            viewer.configure(state="normal" if editable else "disabled")

        def draw_page():
            state["token"] = state["token"] + 1
            token = state["token"]
            state["page_image"] = None
            state["last_click"] = None
            picture_canvas.delete("all")
            picture_canvas.create_text(10, 10, anchor="nw",
                                       text="Loading page picture…", fill=fg)
            try:
                rect = self.pdf.load_page(state["page"]).rect
                width_px = max(320, picture_canvas.winfo_width())
                scale = max(0.5, min(2.5, (width_px - 16) / max(1.0, rect.width)))
                state["render_scale"] = scale
                state["page_rect"] = (float(rect.width), float(rect.height))
                future = get_pdf_executor().submit(
                    pdf_render_page_worker, str(self.pdf_path), state["page"], scale)
            except Exception as exc:
                picture_canvas.delete("all")
                picture_canvas.create_text(10, 10, anchor="nw",
                                           text=f"Could not draw the page: {exc}", fill=fg)
                return

            def poll():
                if not state["alive"] or token != state["token"]:
                    return
                if not future.done():
                    win.after(60, poll)
                    return
                try:
                    _width, _height, png_bytes = future.result()
                    from PIL import Image
                    with Image.open(io.BytesIO(png_bytes)) as source:
                        image = source.convert("RGB")
                    image = themed_pdf_image(image, self.current_pdf_display_theme())
                    state["page_image"] = image.copy()
                    state["photo"] = ImageTk.PhotoImage(image)
                except Exception as exc:
                    picture_canvas.delete("all")
                    picture_canvas.create_text(10, 10, anchor="nw",
                                               text=f"Could not draw the page: {exc}", fill=fg)
                    return
                picture_canvas.delete("all")
                picture_canvas.create_image(0, 0, anchor="nw", image=state["photo"])
                picture_canvas.configure(
                    scrollregion=(0, 0, state["photo"].width(), state["photo"].height()))
                picture_canvas.yview_moveto(0)

            win.after(60, poll)

        def sync_buttons():
            edited = is_edited_page_tag(page_tag(state["page"]))
            lock_var.set(edited)
            lock_box.state(["!disabled"] if edited else ["disabled"])
            reset_button.state(["!disabled"] if edited else ["disabled"])
            original_button.state(["!disabled"] if original_text_available(self.book, state["page"]) else ["disabled"])
            back_button.state(["disabled"] if state["page"] <= 0 else ["!disabled"])
            last = len(self.pdf) - 1
            next_button.state(["disabled"] if state["page"] >= last else ["!disabled"])
            win.title(f"PDF page {state['page'] + 1} — text and page picture")

        def show_page(index):
            close_magnifier_popup()
            state["last_click"] = None
            state["page"] = max(0, min(int(index), len(self.pdf) - 1))
            state["text"] = self.page_text_for_editor(state["page"])
            set_viewer_text(state["text"])
            label.config(text=f"PDF page {state['page'] + 1} · {len(state['text']):,} characters")
            save_button.pack_forget()
            cancel_button.pack_forget()
            edit_button.pack(side="right", padx=(6, 0), before=original_button)
            edit_button.state(["!disabled"])
            sync_buttons()
            draw_page()

        def toggle_page_only():
            """Temporarily use the entire preview window for the PDF picture."""
            close_magnifier_popup()
            state["page_only"] = not state["page_only"]
            if state["page_only"]:
                body.grid_remove()
                picture_frame.grid_configure(columnspan=2)
                page_view_button.config(text="Show text")
            else:
                picture_frame.grid_configure(columnspan=1)
                body.grid()
                page_view_button.config(text="Enlarge page")
            # Re-render at the new canvas width so the page uses all available
            # space instead of retaining the dimensions from the previous view.
            win.after(180, draw_page)

        page_view_button = ttk.Button(header, text="Enlarge page", command=toggle_page_only)
        page_view_button.pack(side="right")

        # Click-to-zoom magnifier. It deliberately reacts to a click (not
        # pointer movement), so reading the page does not constantly move the
        # zoomed area. The percentage button cycles through four clear levels.
        zoom_levels = (150, 200, 250, 300)
        magnifier_hint = ttk.Label(header, text="", style="Muted.TLabel")

        def close_magnifier_popup():
            # Invalidate any high-resolution render that is still in progress.
            state["magnifier_render_token"] += 1
            popup = state.get("magnifier_window")
            state["magnifier_window"] = None
            state["magnifier_canvas"] = None
            state["magnifier_zoom_label"] = None
            state["magnifier_zoom_button"] = None
            state["magnifier_photo"] = None
            state["magnifier_canvas_image"] = None
            if popup is not None:
                try:
                    if popup.winfo_exists():
                        popup.destroy()
                except tk.TclError:
                    pass

        def update_magnifier_controls():
            active = bool(state["magnifier_active"])
            magnifier_button.config(text="Magnifier: ON" if active else "Magnifier: Off")
            picture_canvas.configure(cursor="crosshair" if active else "")
            magnifier_hint.config(
                text=("Click the page to open the high-resolution view · Esc to exit"
                      if active else "Turn on Magnifier, then click a spot on the page"))

        def toggle_magnifier():
            state["magnifier_active"] = not state["magnifier_active"]
            if not state["magnifier_active"]:
                close_magnifier_popup()
            update_magnifier_controls()

        def magnifier_zoom_factor():
            return zoom_levels[state["zoom_index"]] / 100.0

        def ensure_magnifier_popup():
            popup = state.get("magnifier_window")
            if popup is not None:
                try:
                    if popup.winfo_exists():
                        return popup
                except tk.TclError:
                    pass

            popup = tk.Toplevel(win)
            state["magnifier_window"] = popup
            popup.title("High-resolution PDF page view")
            popup.transient(win)
            popup.resizable(True, True)
            popup.configure(bg=palette["bg"])
            popup.columnconfigure(0, weight=1)
            popup.rowconfigure(1, weight=1)

            popup_header = ttk.Frame(popup, padding=(10, 8, 10, 4))
            popup_header.grid(row=0, column=0, sticky="ew")
            popup_header.columnconfigure(0, weight=1)
            zoom_label = ttk.Label(popup_header, text="", style="Muted.TLabel")
            zoom_label.grid(row=0, column=0, sticky="w")
            popup_zoom_button = ttk.Button(
                popup_header, text=f"{zoom_levels[state['zoom_index']]}%",
                width=7, command=cycle_magnifier_zoom)
            popup_zoom_button.grid(row=0, column=1, padx=(8, 6), sticky="e")
            ttk.Button(popup_header, text="Close view",
                       command=close_magnifier_popup).grid(row=0, column=2, sticky="e")

            view_frame = ttk.Frame(popup, padding=(10, 4, 10, 4))
            view_frame.grid(row=1, column=0, sticky="nsew")
            view_frame.columnconfigure(0, weight=1)
            view_frame.rowconfigure(0, weight=1)
            page_canvas = tk.Canvas(
                view_frame, bg=field_bg, highlightthickness=0,
                cursor="fleur", takefocus=True)
            vertical_scroll = ttk.Scrollbar(
                view_frame, orient="vertical", command=page_canvas.yview)
            horizontal_scroll = ttk.Scrollbar(
                view_frame, orient="horizontal", command=page_canvas.xview)
            page_canvas.configure(
                xscrollcommand=horizontal_scroll.set,
                yscrollcommand=vertical_scroll.set)
            page_canvas.grid(row=0, column=0, sticky="nsew")
            vertical_scroll.grid(row=0, column=1, sticky="ns")
            horizontal_scroll.grid(row=1, column=0, sticky="ew")

            hint = ttk.Label(
                popup, text="Scroll with the wheel · Shift + wheel moves sideways · Drag the page to pan · The window can be moved/resized",
                style="Muted.TLabel", padding=(10, 4, 10, 9))
            hint.grid(row=2, column=0, sticky="w")

            state["magnifier_canvas"] = page_canvas
            state["magnifier_zoom_label"] = zoom_label
            state["magnifier_zoom_button"] = popup_zoom_button

            def scroll_with_wheel(event):
                direction = -1 if event.delta > 0 else 1
                units = max(1, abs(int(event.delta / 120)) * 3)
                if event.state & 0x0001:  # Shift: horizontal scrolling
                    page_canvas.xview_scroll(direction * units, "units")
                else:
                    page_canvas.yview_scroll(direction * units, "units")
                return "break"

            def scroll_linux_up(_event):
                page_canvas.yview_scroll(-3, "units")
                return "break"

            def scroll_linux_down(_event):
                page_canvas.yview_scroll(3, "units")
                return "break"

            def scroll_linux_left(_event):
                page_canvas.xview_scroll(-3, "units")
                return "break"

            def scroll_linux_right(_event):
                page_canvas.xview_scroll(3, "units")
                return "break"

            def begin_pan(event):
                page_canvas.scan_mark(event.x, event.y)
                page_canvas.configure(cursor="fleur")

            def move_pan(event):
                page_canvas.scan_dragto(event.x, event.y, gain=1)

            def end_pan(_event):
                page_canvas.configure(cursor="fleur")

            page_canvas.bind("<MouseWheel>", scroll_with_wheel)
            page_canvas.bind("<Shift-MouseWheel>", scroll_with_wheel)
            page_canvas.bind("<Button-4>", scroll_linux_up)
            page_canvas.bind("<Button-5>", scroll_linux_down)
            page_canvas.bind("<Shift-Button-4>", scroll_linux_left)
            page_canvas.bind("<Shift-Button-5>", scroll_linux_right)
            page_canvas.bind("<ButtonPress-1>", begin_pan)
            page_canvas.bind("<B1-Motion>", move_pan)
            page_canvas.bind("<ButtonRelease-1>", end_pan)

            screen_w = popup.winfo_screenwidth()
            screen_h = popup.winfo_screenheight()
            popup_w = min(1120, max(620, int(screen_w * 0.78)))
            popup_h = min(820, max(440, int(screen_h * 0.78)))
            px = min(max(0, win.winfo_rootx() + win.winfo_width() - popup_w - 28),
                     max(0, screen_w - popup_w))
            py = min(max(0, win.winfo_rooty() + 72), max(0, screen_h - popup_h))
            popup.geometry(f"{popup_w}x{popup_h}+{px}+{py}")
            popup.minsize(520, 360)
            popup.protocol("WM_DELETE_WINDOW", close_magnifier_popup)
            popup.bind("<Escape>", exit_magnifier)
            return popup

        def render_magnified_page_at_zoom(pdf_x, pdf_y):
            """Render the original PDF page at the selected scale, not the preview bitmap.

            The whole page is kept in a scrollable canvas. The clicked PDF point is
            centered initially; thereafter users can explore with scrollbars, wheel,
            Shift+wheel, or click-and-drag without returning to the small preview.
            """
            if not state["alive"]:
                return
            state["last_click"] = (float(pdf_x), float(pdf_y))
            popup = ensure_magnifier_popup()
            canvas = state.get("magnifier_canvas")
            if canvas is None:
                return

            state["magnifier_render_token"] += 1
            render_token = state["magnifier_render_token"]
            zoom_percent = zoom_levels[state["zoom_index"]]
            zoom_scale = magnifier_zoom_factor()
            state["magnifier_zoom_label"].config(
                text=f"Rendering original PDF page at {zoom_percent}% · page {state['page'] + 1}…")
            if state.get("magnifier_zoom_button") is not None:
                state["magnifier_zoom_button"].config(text=f"{zoom_percent}%")
            canvas.delete("all")
            canvas.configure(scrollregion=(0, 0, 1, 1))
            canvas.create_text(16, 16, anchor="nw", text="Rendering high-resolution page…",
                               fill=fg)

            try:
                future = get_pdf_executor().submit(
                    pdf_render_page_worker, str(self.pdf_path), state["page"], zoom_scale)
            except Exception as exc:
                canvas.delete("all")
                canvas.create_text(16, 16, anchor="nw",
                                   text=f"Could not render the PDF page: {exc}", fill=fg)
                return

            def poll_render():
                if (not state["alive"] or render_token != state["magnifier_render_token"]
                        or state.get("magnifier_window") is not popup):
                    return
                if not future.done():
                    win.after(60, poll_render)
                    return
                try:
                    _width, _height, png_bytes = future.result()
                    from PIL import Image
                    with Image.open(io.BytesIO(png_bytes)) as source:
                        high_resolution_page = source.convert("RGB")
                    high_resolution_page = themed_pdf_image(
                        high_resolution_page, self.current_pdf_display_theme())
                    photo = ImageTk.PhotoImage(high_resolution_page)
                except Exception as exc:
                    canvas.delete("all")
                    canvas.create_text(16, 16, anchor="nw",
                                       text=f"Could not render the PDF page: {exc}", fill=fg)
                    return

                canvas.delete("all")
                image_id = canvas.create_image(0, 0, anchor="nw", image=photo)
                canvas.configure(scrollregion=(0, 0, photo.width(), photo.height()))
                state["magnifier_photo"] = photo
                state["magnifier_canvas_image"] = image_id
                state["magnifier_zoom_label"].config(
                    text=(f"Full PDF page · {zoom_percent}% · "
                          f"{photo.width():,} × {photo.height():,} px · page {state['page'] + 1}"))
                popup.title(f"PDF page {state['page'] + 1} — {zoom_percent}% high resolution")

                def center_clicked_area():
                    if (not state["alive"] or render_token != state["magnifier_render_token"]
                            or not canvas.winfo_exists()):
                        return
                    canvas.update_idletasks()
                    viewport_w = max(1, canvas.winfo_width())
                    viewport_h = max(1, canvas.winfo_height())
                    max_left = max(0, photo.width() - viewport_w)
                    max_top = max(0, photo.height() - viewport_h)
                    target_x = float(pdf_x) * zoom_scale
                    target_y = float(pdf_y) * zoom_scale
                    left = max(0.0, min(float(max_left), target_x - viewport_w / 2))
                    top = max(0.0, min(float(max_top), target_y - viewport_h / 2))
                    canvas.xview_moveto(left / max(1, photo.width()))
                    canvas.yview_moveto(top / max(1, photo.height()))

                popup.after_idle(center_clicked_area)
                try:
                    popup.deiconify()
                    popup.lift()
                except tk.TclError:
                    pass

            win.after(60, poll_render)

        def on_page_click(event):
            if not state["magnifier_active"]:
                return
            # Convert from the preview bitmap back into PDF points. The popup
            # will re-render from the PDF itself at its higher selected scale.
            canvas_x = picture_canvas.canvasx(event.x)
            canvas_y = picture_canvas.canvasy(event.y)
            preview_scale = max(0.01, float(state.get("render_scale") or 1.0))
            pdf_x = canvas_x / preview_scale
            pdf_y = canvas_y / preview_scale
            render_magnified_page_at_zoom(pdf_x, pdf_y)

        def cycle_magnifier_zoom():
            state["zoom_index"] = (state["zoom_index"] + 1) % len(zoom_levels)
            zoom_percent = zoom_levels[state["zoom_index"]]
            zoom_level_button.config(text=f"{zoom_percent}%")
            if state.get("magnifier_zoom_button") is not None:
                try:
                    state["magnifier_zoom_button"].config(text=f"{zoom_percent}%")
                except tk.TclError:
                    pass
            if state["magnifier_active"] and state["last_click"] is not None:
                render_magnified_page_at_zoom(*state["last_click"])

        def exit_magnifier(_event=None):
            if state["magnifier_active"]:
                state["magnifier_active"] = False
                close_magnifier_popup()
                update_magnifier_controls()
                return "break"

        zoom_level_button = ttk.Button(
            header, text="150%", width=6, command=cycle_magnifier_zoom)
        zoom_level_button.pack(side="right", padx=(6, 0), before=page_view_button)
        magnifier_button = ttk.Button(header, text="Magnifier: Off",
                                      command=toggle_magnifier)
        magnifier_button.pack(side="right", padx=(6, 0), before=zoom_level_button)
        magnifier_hint.pack(side="left", padx=(12, 0))
        update_magnifier_controls()
        picture_canvas.bind("<Button-1>", on_page_click, add="+")
        win.bind("<Escape>", exit_magnifier)

        def copy_text():
            try:
                self.root.clipboard_clear()
                self.root.clipboard_append(viewer.get("1.0", "end-1c"))
                self.status.config(text=f"Copied PDF page {state['page'] + 1} text to clipboard.")
            except Exception as exc:
                messagebox.showerror("Copy failed", str(exc))

        def start_edit():
            set_viewer_text(viewer.get("1.0", "end-1c"), editable=True)
            viewer.focus_set()
            viewer.mark_set("insert", "1.0")
            edit_button.pack_forget()
            save_button.pack(side="right", padx=(6, 0), before=original_button)
            cancel_button.pack(side="right", padx=(6, 0), before=original_button)
            original_button.state(["disabled"])
            label.config(text=f"PDF page {state['page'] + 1} · Editing · type the correct text, then press Save")

        def cancel_edit():
            show_page(state["page"])

        def save_edit():
            if self.apply_edited_page_text(state["page"], viewer.get("1.0", "end-1c")):
                show_page(state["page"])

        def on_lock_toggle():
            if lock_var.get():
                return
            tags = dict(self.book.get("ocr_pages", {}) or {})
            tags.pop(str(state["page"]), None)
            self.book["ocr_pages"] = tags
            save_library(self.books)
            self.status.config(text=f"Page {state['page'] + 1}: OCR can replace this text again.")
            sync_buttons()

        def reset_to_ocr():
            if not messagebox.askyesno(
                    "Reset this page to OCR text",
                    f"PDF page {state['page'] + 1} will be read by OCR again and the text you typed on this page will be replaced.\n\n"
                    "The PDF file and the other pages are not changed.\n\nReset this page?"):
                sync_buttons()
                return
            state["alive"] = False
            close_magnifier_popup()
            win.destroy()
            self.reset_page_to_ocr_text(state["page"])

        def close_window():
            state["alive"] = False
            close_magnifier_popup()
            win.destroy()

        def restore_original():
            if not messagebox.askyesno(
                    "Bring back the original text",
                    f"PDF page {state['page'] + 1} will go back to its original text, as it was before you "
                    "edited it (if no copy was kept, the text embedded in the PDF is used). "
                    "The text you typed on this page will be replaced.\n\n"
                    "The PDF file and the other pages are not changed.\n\nBring back the original text?"):
                return
            if self.restore_original_page_text(state["page"]):
                show_page(state["page"])
            else:
                sync_buttons()

        # Row 1 = the buttons people use most. The right-hand group is packed FIRST,
        # so a narrow window (or a large Windows text-scale setting) can no longer
        # push Edit text / Copy all text out of view.
        ttk.Button(actions, text="Close", command=close_window).pack(side="right")
        copy_button = ttk.Button(actions, text="Copy all text", command=copy_text)
        copy_button.pack(side="right", padx=(6, 0))
        original_button = ttk.Button(actions, text="Original text", command=restore_original)
        original_button.pack(side="right", padx=(6, 0))
        edit_button = ttk.Button(actions, text="Edit text", command=start_edit)
        edit_button.pack(side="right", padx=(6, 0))
        save_button = ttk.Button(actions, text="Save", command=save_edit)
        cancel_button = ttk.Button(actions, text="Cancel", command=cancel_edit)
        back_button = ttk.Button(actions, text="◀ Back",
                                 command=lambda: show_page(state["page"] - 1))
        back_button.pack(side="left", padx=(0, 6))
        next_button = ttk.Button(actions, text="Next ▶",
                                 command=lambda: show_page(state["page"] + 1))
        next_button.pack(side="left")
        # Row 2 = what happens to an edited page.
        lock_var = tk.BooleanVar(value=False)
        lock_box = ttk.Checkbutton(actions2, text="Keep my edit (OCR will not change it)",
                                   variable=lock_var, command=on_lock_toggle)
        lock_box.pack(side="left", padx=(0, 10))
        reset_button = ttk.Button(actions2, text="Reset to OCR text", command=reset_to_ocr)
        reset_button.pack(side="left")

        win.protocol("WM_DELETE_WINDOW", close_window)
        show_page(state["page"])
        win.after(200, lambda: (sync_buttons(), draw_page()))

    def show_segment_location(self, index):
        """Keep the screen on what is being read (page turns / yellow paragraph)."""
        try:
            if self.pdf is not None and self.segment_pages and index < len(self.segment_pages):
                page = self.segment_pages[index]
                if page != self.last_synced_page:
                    self.last_synced_page = page
                    if page != self.pdf_page:
                        self.goto_page(page)
            elif self.pdf is None and self.paragraphs:
                self.text.configure(state="normal")
                self.text.tag_remove("current", "1.0", tk.END)
                start = f"para_{index}"
                end = f"para_{index + 1}" if index + 1 < len(self.paragraphs) else tk.END
                self.text.tag_add("current", start, end)
                self.text.see(start)
                self.text.configure(state="disabled")
        except tk.TclError:
            pass
    # ------------------------------------------------------------ tools menu
    def _refresh_tools_menu(self):
        m = self.tools_menu
        m.delete(0, tk.END)
        m.add_command(label="Smart Reading pauses…", command=self.show_smart_reading_settings)
        m.add_command(label="Export audiobook…", command=self.show_export_audiobook)
        m.add_command(label="Bookmarks & Highlights…", command=self.show_annotations,
                       state="normal" if self.book else "disabled")
        entry_count = len(pronunciation.clean_entries((self.book or {}).get("pronunciation_dictionary", [])))
        m.add_command(
            label=f"Personal Pronunciation Dictionary… ({entry_count})",
            command=self.show_pronunciation_dictionary,
            state="normal" if self.book else "disabled")
        m.add_checkbutton(label="Highlight the sentence being read on the PDF",
                          variable=self.hl_var, command=self.toggle_reading_highlight)
        m.add_command(label="Test the reading highlight on this page", command=self.test_reading_highlight)
        m.add_separator()
        theme_menu = tk.Menu(m, tearoff=0); self._style_menu(theme_menu)
        self._theme_var = tk.StringVar(value=self.theme)
        for _name in THEMES:
            theme_menu.add_radiobutton(label=f"{THEME_NAMES[_name]} mode", value=_name, variable=self._theme_var,
                                       command=lambda n=_name: self.set_theme(n))
        m.add_cascade(label="Theme", menu=theme_menu)
        pdf_appearance_menu = tk.Menu(m, tearoff=0); self._style_menu(pdf_appearance_menu)
        default_pdf_menu = tk.Menu(pdf_appearance_menu, tearoff=0); self._style_menu(default_pdf_menu)
        self._pdf_theme_default_var = tk.StringVar(value=self.pdf_theme_default)
        default_pdf_menu.add_radiobutton(
            label="Follow app theme (Light / Dark / Sepia)",
            value=PDF_THEME_FOLLOW, variable=self._pdf_theme_default_var,
            command=lambda: self.set_pdf_theme_default(PDF_THEME_FOLLOW))
        default_pdf_menu.add_radiobutton(
            label="Keep original PDF colours",
            value=PDF_THEME_ORIGINAL, variable=self._pdf_theme_default_var,
            command=lambda: self.set_pdf_theme_default(PDF_THEME_ORIGINAL))
        pdf_appearance_menu.add_cascade(
            label="Default for PDFs (unless overridden)", menu=default_pdf_menu)

        current_pdf_menu = tk.Menu(pdf_appearance_menu, tearoff=0); self._style_menu(current_pdf_menu)
        current_mode = normalize_pdf_theme_mode(
            (self.book or {}).get("pdf_theme_mode", PDF_THEME_INHERIT), PDF_THEME_INHERIT)
        self._pdf_theme_book_var = tk.StringVar(value=current_mode)
        current_pdf_menu.add_radiobutton(
            label="Use global default",
            value=PDF_THEME_INHERIT, variable=self._pdf_theme_book_var,
            command=lambda: self.set_current_pdf_theme_mode(PDF_THEME_INHERIT))
        current_pdf_menu.add_radiobutton(
            label="Follow app theme",
            value=PDF_THEME_FOLLOW, variable=self._pdf_theme_book_var,
            command=lambda: self.set_current_pdf_theme_mode(PDF_THEME_FOLLOW))
        current_pdf_menu.add_radiobutton(
            label="Keep original PDF colours",
            value=PDF_THEME_ORIGINAL, variable=self._pdf_theme_book_var,
            command=lambda: self.set_current_pdf_theme_mode(PDF_THEME_ORIGINAL))
        has_open_pdf = self.pdf is not None and self.book is not None and self.book.get("format") == ".pdf"
        pdf_appearance_menu.add_cascade(
            label="Override for current PDF" if has_open_pdf else "Override for current PDF (open a PDF first)",
            menu=current_pdf_menu, state="normal" if has_open_pdf else "disabled")
        pdf_appearance_menu.add_separator()
        pdf_appearance_menu.add_command(
            label="Display-only: PDF files and OCR text are never changed", state="disabled")
        m.add_cascade(label="PDF appearance", menu=pdf_appearance_menu)
        m.add_separator()
        sub = tk.Menu(m, tearoff=0); self._style_menu(sub)
        self._power_var = tk.StringVar(value=self.engine_power)
        for label in ENGINE_POWER:
            sub.add_radiobutton(label=label, value=label, variable=self._power_var,
                                command=lambda l=label: self.set_engine_power(l))
        m.add_cascade(label="Free voice engine power (speed vs. fan noise)", menu=sub)
        method_menu = tk.Menu(m, tearoff=0); self._style_menu(method_menu)
        self._kokoro_method_var = tk.StringVar(value=self.kokoro_method)
        method_menu.add_radiobutton(label="Standard engine (current method)", value="engine",
                                    variable=self._kokoro_method_var,
                                    command=lambda: self.set_kokoro_method("engine"))
        method_menu.add_radiobutton(label="Kokoro streaming (create_stream)", value="stream",
                                    variable=self._kokoro_method_var,
                                    command=lambda: self.set_kokoro_method("stream"))
        m.add_cascade(label="Kokoro generation method", menu=method_menu)
        device_menu = tk.Menu(m, tearoff=0); self._style_menu(device_menu)
        self._kokoro_device_var = tk.StringVar(value=self.kokoro_device)
        device_menu.add_radiobutton(label="CPU only (default)", value="cpu",
                                    variable=self._kokoro_device_var,
                                    command=lambda: self.set_kokoro_device("cpu"))
        gpu_label = ("GPU balanced (DirectML; auto-select GPU)" if kokoro_gpu_runtime_installed()
                     else "GPU balanced (DirectML; install support first)")
        device_menu.add_radiobutton(label=gpu_label, value="dml",
                                    variable=self._kokoro_device_var,
                                    command=lambda: self.set_kokoro_device("dml"))
        if not kokoro_gpu_runtime_installed():
            device_menu.add_separator()
            device_menu.add_command(label="How to install GPU support…",
                                    command=self.show_gpu_install_instructions)
        m.add_cascade(label="Kokoro processing device", menu=device_menu)
        ocr_menu = tk.Menu(m, tearoff=0); self._style_menu(ocr_menu)
        ocr_menu.add_command(label="OCR current PDF page…", command=self.ocr_current_pdf_page)
        ocr_menu.add_command(label="OCR pages without text or with partial text…", command=self.ocr_all_missing_pdf_pages)
        ocr_menu.add_command(label="OCR every page (including pages with text)…", command=self.ocr_all_pdf_pages)
        ocr_menu.add_separator()
        ocr_menu.add_command(label="Export book text to TXT…", command=self.export_book_text_to_txt)
        ocr_menu.add_separator()
        ocr_engine_menu = tk.Menu(ocr_menu, tearoff=0); self._style_menu(ocr_engine_menu)
        self._ocr_engine_var = tk.StringVar(value=self.ocr_engine)
        for code, label in OCR_ENGINES.items():
            ocr_engine_menu.add_radiobutton(
                label=label + (" (optional install)" if code == "paddle" else " (default)"),
                value=code, variable=self._ocr_engine_var,
                command=lambda c=code: self.set_ocr_engine(c))
        ocr_menu.add_cascade(label="OCR engine", menu=ocr_engine_menu)
        ocr_lang_menu = tk.Menu(ocr_menu, tearoff=0); self._style_menu(ocr_lang_menu)
        self._ocr_language_var = tk.StringVar(value=self.ocr_language)
        for code, label in OCR_LANGUAGES.items():
            ocr_lang_menu.add_radiobutton(label=label, value=code,
                                         variable=self._ocr_language_var,
                                         command=lambda c=code: self.set_ocr_language(c))
        ocr_menu.add_cascade(label="OCR language", menu=ocr_lang_menu)
        ocr_menu.add_separator()
        ocr_menu.add_command(label="Choose Tesseract program…", command=self.choose_tesseract_executable)
        ocr_menu.add_command(label="Install / check selected OCR engine…", command=self.show_ocr_install_instructions)
        ocr_menu.add_command(label="Reset PaddleOCR model cache (re-download)…",
                             command=self.reset_paddle_ocr_model_cache)
        ocr_menu.add_command(label="Open PaddleOCR diagnostics folder…", command=self.open_paddle_ocr_diagnostics)
        m.add_cascade(label="Scanned PDF OCR (Tesseract / PaddleOCR)", menu=ocr_menu)
        edge_menu = tk.Menu(m, tearoff=0); self._style_menu(edge_menu)
        self._edge_audio_var = tk.StringVar(value=self.edge_audio_mode)
        edge_menu.add_radiobutton(label="Online playback (no saved files)", value="stream",
                                  variable=self._edge_audio_var,
                                  command=lambda: self.set_edge_audio_mode("stream"))
        edge_menu.add_radiobutton(label="Save and reuse MP3 files (cache)", value="cache",
                                  variable=self._edge_audio_var,
                                  command=lambda: self.set_edge_audio_mode("cache"))
        m.add_cascade(label="Classic Guy audio storage (only when Classic Guy is selected)", menu=edge_menu)
        model_menu = tk.Menu(m, tearoff=0); self._style_menu(model_menu)
        self._model_var = tk.StringVar(value=self.voice_model)
        for key, label in (("standard", "Standard (best quality)"),
                           ("light", "Light (smaller, less CPU, slightly lower quality)")):
            model_menu.add_radiobutton(label=label, value=key, variable=self._model_var,
                                       command=lambda k=key: self.set_voice_model(k))
        m.add_cascade(label="Free voice model", menu=model_menu)
        old_mb = cache_size_bytes() / (1024 * 1024)
        if old_mb >= 1:
            m.add_separator()
            m.add_command(label=f"Delete saved narration audio ({old_mb:.0f} MB) …",
                          command=self.clear_audio_cache)
        m.add_separator()
        m.add_command(label="Open data folder", command=self.open_data_folder)

    # ------------------------------------------------------- bookmarks & highlights
    def _build_annotation_panel(self):
        panel = self.annotation_panel
        top = ttk.Frame(panel); top.pack(fill="x")
        ttk.Button(top, text="＋ Bookmark this page", command=self._add_bookmark).pack(side="left", padx=(0, 6))
        ttk.Button(top, text="✎ Draw Highlight", command=self._start_highlight_from_panel).pack(side="left", padx=6)
        self.annotation_visibility_btn = ttk.Button(top, text="Hide Highlights" if self._show_saved_highlights else "Show Highlights",
                                                    command=self.toggle_saved_highlights)
        self.annotation_visibility_btn.pack(side="left", padx=6)
        ttk.Button(top, text="Manage saved marks…", command=self.show_annotations).pack(side="right")
        color_row = ttk.Frame(panel); color_row.pack(fill="x", pady=(7, 0))
        ttk.Label(color_row, text="Highlight colour:").pack(side="left", padx=(0, 8))
        self.annotation_color_var = tk.StringVar(value=self._annotation_selected_color)
        for name, hex_color in annotations.COLORS.items():
            rb = ttk.Radiobutton(color_row, text=name, value=name, variable=self.annotation_color_var,
                                 command=lambda n=name: setattr(self, "_annotation_selected_color", n))
            rb.pack(side="left", padx=3)

    def toggle_annotation_panel(self):
        if self.annotation_panel.winfo_ismapped():
            self.annotation_panel.grid_remove()
            self.annotations_btn.configure(text="★ Bookmarks & Highlights  ▾")
        else:
            self.annotation_panel.grid()
            self.annotations_btn.configure(text="★ Bookmarks & Highlights  ▴")

    def _start_highlight_from_panel(self):
        if self.pdf is not None:
            self._begin_pdf_highlight()
        else:
            self._add_text_highlight()

    def toggle_saved_highlights(self):
        self._show_saved_highlights = not self._show_saved_highlights
        self.settings["show_saved_highlights"] = self._show_saved_highlights
        save_settings(self.settings)
        self.annotation_visibility_btn.configure(text="Hide Highlights" if self._show_saved_highlights else "Show Highlights")
        if self.pdf is not None:
            if self._show_saved_highlights:
                self.draw_saved_pdf_annotations()
            else:
                self.pdf_canvas.delete("saved_annotation")
        self.status.config(text="Saved highlights are visible." if self._show_saved_highlights else "Saved highlights are hidden (not deleted).")

    def _book_annotations(self):
        if not self.book:
            return []
        cleaned = annotations.clean_annotations(self.book.get("annotations", []))
        self.book["annotations"] = cleaned
        return cleaned

    def _persist_annotations(self, candidate):
        if not self.book:
            return False
        old = self.book.get("annotations")
        self.book["annotations"] = annotations.clean_annotations(candidate)
        if not save_library(self.books):
            if old is None:
                self.book.pop("annotations", None)
            else:
                self.book["annotations"] = old
            messagebox.showerror("Could not save", "Heshbil could not save this bookmark or highlight. Your previous annotations have been kept.")
            return False
        return True

    def _annotation_details(self, kind, default_title="", default_note="", default_color="Yellow"):
        result = {"value": None}
        win = tk.Toplevel(self.root)
        win.title("Bookmark details" if kind == "bookmark" else "Highlight details")
        win.transient(self.root)
        win.resizable(False, False)
        win.configure(bg=self.palette().get("bg", LIGHT["bg"]))
        body = ttk.Frame(win, padding=14); body.pack(fill="both", expand=True)
        ttk.Label(body, text="Name" if kind == "bookmark" else "Highlight label").grid(row=0, column=0, sticky="w", pady=4)
        title_var = tk.StringVar(value=default_title)
        title_entry = ttk.Entry(body, textvariable=title_var, width=48)
        title_entry.grid(row=0, column=1, sticky="ew", pady=4)
        ttk.Label(body, text="Note (optional)").grid(row=1, column=0, sticky="nw", pady=4)
        note_box = tk.Text(body, width=48, height=4, wrap="word")
        note_box.grid(row=1, column=1, sticky="ew", pady=4)
        note_box.insert("1.0", default_note)
        ttk.Label(body, text="Color").grid(row=2, column=0, sticky="w", pady=4)
        color_var = tk.StringVar(value=default_color if default_color in annotations.COLORS else "Yellow")
        color_box = ttk.Combobox(body, textvariable=color_var, values=tuple(annotations.COLORS), state="readonly", width=16)
        color_box.grid(row=2, column=1, sticky="w", pady=4)
        body.columnconfigure(1, weight=1)
        buttons = ttk.Frame(body); buttons.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(10, 0))
        def accept():
            title = title_var.get().strip()
            if not title:
                title = "Bookmark" if kind == "bookmark" else "Highlight"
            result["value"] = {"title": title[:160], "note": note_box.get("1.0", "end-1c")[:annotations.MAX_NOTE],
                               "color_name": color_var.get() if color_var.get() in annotations.COLORS else "Yellow"}
            win.destroy()
        ttk.Button(buttons, text="Save", command=accept).pack(side="right", padx=(6, 0))
        ttk.Button(buttons, text="Cancel", command=win.destroy).pack(side="right")
        win.protocol("WM_DELETE_WINDOW", win.destroy)
        win.grab_set(); title_entry.focus_set(); win.wait_window()
        return result["value"]

    def _add_bookmark(self):
        if not self.book:
            return
        if self.pdf is not None:
            page = int(self.pdf_page)
            try:
                sx, sy = self.pdf_canvas.xview()[0], self.pdf_canvas.yview()[0]
                view_x = self.pdf_canvas.canvasx(0)
                view_y = self.pdf_canvas.canvasy(0)
                ox, oy = self.pdf_origin
                page_x = max(0.0, (view_x - ox) / max(0.01, self.pdf_scale))
                page_y = max(0.0, (view_y - oy) / max(0.01, self.pdf_scale))
            except Exception:
                sx = sy = page_x = page_y = 0.0
            default_title = f"Page {page + 1}"
            item = {"kind": "bookmark", "page": page, "scroll_x": sx, "scroll_y": sy,
                    "page_x": page_x, "page_y": page_y, "char_offset": 0}
        else:
            page = int(self.page_index)
            try:
                top = self.text.index("@0,0")
                offset = int(self.text.count("1.0", top, "chars")[0])
                anchor_text = self.text.get(f"1.0+{offset}c", f"1.0+{offset + 120}c")
            except Exception:
                offset = 0; anchor_text = ""
            default_title = f"Position {page + 1}"
            item = {"kind": "bookmark", "page": page, "scroll_x": 0.0, "scroll_y": 0.0,
                    "page_x": 0.0, "page_y": 0.0, "anchor_text": anchor_text,
                    "char_offset": offset}
        details = self._annotation_details("bookmark", default_title)
        if not details:
            return
        item.update(details); item["id"] = annotations.new_id()
        item["created"] = time.time()
        candidate = self._book_annotations() + [item]
        if len(candidate) > annotations.MAX_ANNOTATIONS:
            messagebox.showinfo("Annotation limit", f"A book can contain up to {annotations.MAX_ANNOTATIONS} bookmarks and highlights.")
            return
        if self._persist_annotations(candidate):
            self.status.config(text=f"Bookmark saved · {details['title']}")

    def _add_text_highlight(self):
        if not self.book or self.pdf is not None:
            return False
        try:
            start, end = self.text.index("sel.first"), self.text.index("sel.last")
            raw_selection = self.text.get(start, end)
            selected_text = raw_selection.strip()
            start_offset = int(self.text.count("1.0", start, "chars")[0])
            end_offset = int(self.text.count("1.0", end, "chars")[0])
            leading = len(raw_selection) - len(raw_selection.lstrip())
            trailing_end = len(raw_selection.rstrip())
            start_offset += leading
            end_offset = min(end_offset, start_offset - leading + trailing_end)
        except (tk.TclError, TypeError, IndexError):
            messagebox.showinfo("Select text first", "Select a passage in the book, then choose Add Highlight.")
            return False
        if not selected_text or end_offset <= start_offset:
            messagebox.showinfo("Select text first", "Select a passage in the book, then choose Add Highlight.")
            return False
        details = self._annotation_details("highlight", selected_text[:80], default_color=self._annotation_selected_color)
        if not details:
            return False
        item = {"id": annotations.new_id(), "kind": "highlight", "page": int(self.page_index),
                "title": details["title"], "note": details["note"], "color_name": details["color_name"],
                "text": selected_text[:annotations.MAX_TEXT], "start_offset": start_offset,
                "end_offset": end_offset, "rects": [], "created": time.time()}
        candidate = self._book_annotations() + [item]
        if len(candidate) > annotations.MAX_ANNOTATIONS:
            messagebox.showinfo("Annotation limit", f"A book can contain up to {annotations.MAX_ANNOTATIONS} bookmarks and highlights.")
            return False
        if self._persist_annotations(candidate):
            self._apply_text_annotations()
            self.status.config(text=f"Highlight saved · {details['title']}")
            return True
        return False

    def _begin_pdf_highlight(self, on_done=None):
        if self.pdf is None:
            messagebox.showinfo("PDF highlight", "For a text-view book, select the words and use Add Highlight.")
            return
        if self._annotation_mode:
            return
        self._annotation_mode = "pdf_highlight"
        self._annotation_drag_start = None
        self._annotation_preview = None
        self._annotation_done_callback = on_done
        self.pdf_canvas.focus_set()
        self.pdf_canvas.configure(cursor="crosshair")
        self.status.config(text="Highlight mode: drag a rectangle over the passage on the PDF page. Press Esc to cancel.")

    def _finish_pdf_annotation_selection(self):
        start = self._annotation_drag_start
        self._annotation_drag_start = None
        try:
            if self._annotation_preview is not None:
                self.pdf_canvas.delete(self._annotation_preview)
        except Exception:
            pass
        self._annotation_preview = None
        self._annotation_mode = False
        try:
            self.pdf_canvas.configure(cursor="")
        except Exception:
            pass

        def finish_callback():
            callback = getattr(self, "_annotation_done_callback", None)
            self._annotation_done_callback = None
            if callback:
                try:
                    callback()
                except Exception:
                    pass

        if not start or self.pdf is None or self.pdf_scale <= 0:
            finish_callback()
            return
        # Canvas coordinates are converted back to PDF page points. Stored geometry
        # is independent of the current render scale, viewport, and theme.
        try:
            pointer_x = self.pdf_canvas.winfo_pointerx() - self.pdf_canvas.winfo_rootx()
            pointer_y = self.pdf_canvas.winfo_pointery() - self.pdf_canvas.winfo_rooty()
            x1 = self.pdf_canvas.canvasx(pointer_x)
            y1 = self.pdf_canvas.canvasy(pointer_y)
            x0, y0 = start
            left, right = sorted((x0, x1)); top, bottom = sorted((y0, y1))
            ox, oy = self.pdf_origin
            rect = self.pdf.load_page(self.pdf_page).rect
            px0 = max(0.0, min(float(rect.width), (left - ox) / self.pdf_scale))
            px1 = max(0.0, min(float(rect.width), (right - ox) / self.pdf_scale))
            py0 = max(0.0, min(float(rect.height), (top - oy) / self.pdf_scale))
            py1 = max(0.0, min(float(rect.height), (bottom - oy) / self.pdf_scale))
        except Exception as exc:
            self.status.config(text=f"Could not place highlight: {exc}")
            finish_callback()
            return
        if px1 - px0 < 2 or py1 - py0 < 2:
            self.status.config(text="Highlight selection was too small. Drag across a larger passage.")
            finish_callback()
            return
        details = self._annotation_details("highlight", f"Page {self.pdf_page + 1} highlight", default_color=self._annotation_selected_color)
        if details:
            item = {"id": annotations.new_id(), "kind": "highlight", "page": int(self.pdf_page),
                    "title": details["title"], "note": details["note"], "color_name": details["color_name"],
                    "text": "", "start_offset": 0, "end_offset": 0,
                    "rects": [[px0, py0, px1, py1]], "created": time.time()}
            candidate = self._book_annotations() + [item]
            if len(candidate) <= annotations.MAX_ANNOTATIONS and self._persist_annotations(candidate):
                self.draw_saved_pdf_annotations()
                self.status.config(text=f"Highlight saved · {details['title']}")
            elif len(candidate) > annotations.MAX_ANNOTATIONS:
                messagebox.showinfo("Annotation limit", f"A book can contain up to {annotations.MAX_ANNOTATIONS} bookmarks and highlights.")
        finish_callback()

    def _cancel_annotation_mode(self):
        if self._annotation_mode:
            self._annotation_mode = False
            self._annotation_drag_start = None
            if self._annotation_preview is not None:
                self.pdf_canvas.delete(self._annotation_preview)
                self._annotation_preview = None
            try:
                self.pdf_canvas.configure(cursor="")
            except Exception:
                pass
            self.status.config(text="Highlight selection cancelled.")
            callback = getattr(self, "_annotation_done_callback", None)
            self._annotation_done_callback = None
            if callback:
                callback()
            return "break"
        return None

    def draw_saved_pdf_annotations(self):
        if self.pdf is None or not self.book:
            return
        self.pdf_canvas.delete("saved_annotation")
        if not getattr(self, "_show_saved_highlights", True):
            return
        ox, oy = self.pdf_origin
        scale = self.pdf_scale
        for item in self._book_annotations():
            if item["kind"] != "highlight" or item["page"] != self.pdf_page:
                continue
            color = annotations.COLORS.get(item["color_name"], annotations.COLORS["Yellow"])
            for rect in item.get("rects", []):
                x0, y0, x1, y1 = rect
                self.pdf_canvas.create_rectangle(
                    ox + x0 * scale, oy + y0 * scale, ox + x1 * scale, oy + y1 * scale,
                    fill=color, stipple="gray50", outline=color, width=2,
                    tags=("saved_annotation", f"annotation_{item['id']}"))

    def _resolved_text_offsets(self, item, content=None):
        """Keep text marks attached to their saved passage if nearby text was edited."""
        if content is None:
            content = self.text.get("1.0", "end-1c")
        start = max(0, min(int(item.get("start_offset", item.get("char_offset", 0))), len(content)))
        end = max(start, min(int(item.get("end_offset", start)), len(content)))
        anchor = str(item.get("text", "") or item.get("anchor_text", ""))
        if anchor and content[start:end] != anchor:
            candidates = []
            search_from = max(0, start - 1500)
            while True:
                found = content.find(anchor, search_from)
                if found < 0 or found > start + 1500:
                    break
                candidates.append(found)
                search_from = found + 1
            if candidates:
                start = min(candidates, key=lambda value: abs(value - start))
                end = start + len(anchor)
        if item["kind"] == "bookmark":
            return start, start
        return start, max(start, min(int(item.get("end_offset", end)), len(content))) if not anchor else end

    def _apply_text_annotations(self):
        if self.pdf is not None or not self.book:
            return
        for tag in self.text.tag_names():
            if str(tag).startswith("saved_hl_"):
                self.text.tag_remove(tag, "1.0", tk.END)
        content = self.text.get("1.0", "end-1c")
        for item in self._book_annotations():
            if item["kind"] != "highlight" or item.get("end_offset", 0) <= item.get("start_offset", 0):
                continue
            start, end = self._resolved_text_offsets(item, content)
            end = max(start, min(end, len(content)))
            if end <= start:
                continue
            tag = f"saved_hl_{item['id']}"
            color = annotations.COLORS.get(item["color_name"], annotations.COLORS["Yellow"])
            self.text.tag_configure(tag, background=color, foreground="#202020")
            self.text.tag_add(tag, f"1.0+{start}c", f"1.0+{end}c")

    def _jump_to_annotation(self, item):
        if self.pdf is not None:
            page = max(0, min(item["page"], len(self.pdf) - 1))
            self.goto_page(page)
            def restore(attempt=0):
                if self.pdf is None or self.pdf_page != page:
                    return
                if not self._render_key or self._render_key[0] != page:
                    if attempt < 30:
                        self.root.after(100, lambda: restore(attempt + 1))
                    return
                if item["kind"] == "bookmark":
                    if "page_y" in item:
                        try:
                            total_h = max(1, float(self.pdf_canvas.cget("scrollregion").split()[3]))
                            total_w = max(1, float(self.pdf_canvas.cget("scrollregion").split()[2]))
                            target_y = self.pdf_origin[1] + item.get("page_y", 0.0) * self.pdf_scale
                            target_x = self.pdf_origin[0] + item.get("page_x", 0.0) * self.pdf_scale
                            self.pdf_canvas.yview_moveto(max(0.0, min(1.0, target_y / total_h)))
                            self.pdf_canvas.xview_moveto(max(0.0, min(1.0, target_x / total_w)))
                        except Exception:
                            self.pdf_canvas.xview_moveto(item.get("scroll_x", 0.0))
                            self.pdf_canvas.yview_moveto(item.get("scroll_y", 0.0))
                    else:
                        self.pdf_canvas.xview_moveto(item.get("scroll_x", 0.0))
                        self.pdf_canvas.yview_moveto(item.get("scroll_y", 0.0))
                else:
                    rects = item.get("rects", [])
                    if rects:
                        _x0, y0, _x1, y1 = rects[0]
                        try:
                            total = max(1, float(self.pdf_canvas.cget("scrollregion").split()[3]))
                            target = self.pdf_origin[1] + ((y0 + y1) / 2) * self.pdf_scale
                            self.pdf_canvas.yview_moveto(max(0.0, min(1.0, (target - self.pdf_canvas.winfo_height() / 2) / total)))
                        except Exception:
                            pass
                self.draw_saved_pdf_annotations()
            self.root.after(100, restore)
        else:
            content = self.text.get("1.0", "end-1c")
            start_offset, end_offset = self._resolved_text_offsets(item, content)
            index = f"1.0+{max(0, int(start_offset))}c"
            try:
                self.text.see(index)
                self.text.mark_set("insert", index)
                if item["kind"] == "highlight":
                    end = f"1.0+{max(0, int(end_offset))}c"
                    self.text.tag_remove("sel", "1.0", tk.END)
                    self.text.tag_add("sel", index, end)
                self.root.after(30, self._on_text_scrolled)
            except tk.TclError:
                pass

    def show_annotations(self):
        if not self.book:
            messagebox.showinfo(APP, "Open a book first, then choose Bookmarks & Highlights.")
            return
        win = tk.Toplevel(self.root)
        win.title(f"Manage Bookmarks & Highlights — {self.book.get('title', 'Current book')}")
        win.transient(self.root)
        win.geometry("850x520"); win.minsize(650, 380)
        win.configure(bg=self.palette().get("bg", LIGHT["bg"]))
        outer = ttk.Frame(win, padding=12); outer.pack(fill="both", expand=True)
        ttk.Label(outer, text="Bookmarks & Highlights", font=("Segoe UI", 14, "bold")).pack(anchor="w")
        ttk.Label(outer, text="Saved with this book. Double-click an item to return to its page and position.",
                  style="Muted.TLabel").pack(anchor="w", pady=(3, 10))
        P = self.palette()
        self.style.configure("Annotations.Treeview", background=P.get("field", "#ffffff"),
                             foreground=P.get("fg", "#202020"), fieldbackground=P.get("field", "#ffffff"),
                             bordercolor=P.get("border", "#888888"), rowheight=26)
        self.style.map("Annotations.Treeview", background=[("selected", P.get("select_bg", "#3b6ea5"))],
                       foreground=[("selected", P.get("select_fg", "#ffffff"))])
        self.style.configure("Annotations.Treeview.Heading", background=P.get("btn", "#eeeeee"),
                             foreground=P.get("fg", "#202020"), relief="flat")
        cols = ("kind", "location", "title", "note", "color")
        tree = ttk.Treeview(outer, columns=cols, show="headings", selectmode="browse", style="Annotations.Treeview")
        headings = {"kind": "Type", "location": "Location", "title": "Name / passage", "note": "Note", "color": "Color"}
        widths = {"kind": 95, "location": 90, "title": 240, "note": 300, "color": 80}
        for col in cols:
            tree.heading(col, text=headings[col]); tree.column(col, width=widths[col], minwidth=60, anchor="w")
        tree.pack(fill="both", expand=True)
        row_items = {}
        def refresh():
            tree.delete(*tree.get_children()); row_items.clear()
            for item in self._book_annotations():
                iid = item["id"]
                kind = "Bookmark" if item["kind"] == "bookmark" else "Highlight"
                location = (f"Page {item['page'] + 1}" if self.pdf is not None or self.book.get("format") == ".pdf"
                            else f"Position {item.get('char_offset', item.get('start_offset', 0)):,}")
                content = item.get("text", "") or item.get("title", "")
                tree.insert("", "end", iid=iid, values=(kind, location, content[:120], item.get("note", ""), item.get("color_name", "Yellow")))
                row_items[iid] = item
        def selected_item():
            choice = tree.selection()
            return row_items.get(choice[0]) if choice else None
        def add_bookmark():
            self._add_bookmark(); refresh()
            try: win.grab_set()
            except tk.TclError: pass
        def add_highlight():
            if self.pdf is not None:
                try: win.grab_release()
                except tk.TclError: pass
                win.withdraw()
                def done():
                    try: win.deiconify(); win.lift(); win.grab_set()
                    except tk.TclError: pass
                    refresh()
                self._begin_pdf_highlight(done)
            else:
                self._add_text_highlight(); refresh()
                try: win.grab_set()
                except tk.TclError: pass
        def jump(_event=None):
            item = selected_item()
            if item:
                self._jump_to_annotation(item)
                self.status.config(text=f"Opened {item['kind']} · {item.get('title', '')}")
        def edit_selected():
            item = selected_item()
            if not item:
                messagebox.showinfo("Select an item", "Select a bookmark or highlight first.", parent=win); return
            details = self._annotation_details(item["kind"], item.get("title", ""), item.get("note", ""), item.get("color_name", "Yellow"))
            try: win.grab_set()
            except tk.TclError: pass
            if not details: return
            candidate = []
            for old in self._book_annotations():
                updated = dict(old)
                if old["id"] == item["id"]: updated.update(details)
                candidate.append(updated)
            if self._persist_annotations(candidate):
                refresh(); self.draw_saved_pdf_annotations(); self._apply_text_annotations()
        def delete_selected():
            item = selected_item()
            if not item:
                messagebox.showinfo("Select an item", "Select a bookmark or highlight first.", parent=win); return
            if not messagebox.askyesno("Delete annotation", f"Delete ‘{item.get('title', item['kind'])}’?", parent=win): return
            candidate = [old for old in self._book_annotations() if old["id"] != item["id"]]
            if self._persist_annotations(candidate):
                refresh(); self.draw_saved_pdf_annotations(); self._apply_text_annotations()
        actions = ttk.Frame(outer); actions.pack(fill="x", pady=(10, 0))
        ttk.Button(actions, text="＋ Add Bookmark", command=add_bookmark).pack(side="left")
        ttk.Button(actions, text="✎ Add Highlight", command=add_highlight).pack(side="left", padx=(6, 0))
        ttk.Button(actions, text="Edit note / color", command=edit_selected).pack(side="left", padx=(6, 0))
        ttk.Button(actions, text="Delete", command=delete_selected).pack(side="left", padx=(6, 0))
        ttk.Button(actions, text="Close", command=win.destroy).pack(side="right")
        tree.bind("<<TreeviewSelect>>", lambda _e: self.root.after_idle(jump))
        tree.bind("<Double-1>", jump)
        tree.bind("<Return>", jump)
        refresh()
        win.grab_set()

    def show_pronunciation_dictionary(self):
        """Edit per-book pronunciation rules used by live narration and export."""
        if not self.book:
            messagebox.showinfo(APP, "Open a book first, then choose Tools > Personal Pronunciation Dictionary.")
            return
        if self.playing or self.paused:
            messagebox.showinfo(
                "Stop narration first",
                "Please stop narration before changing pronunciation rules.\n\n"
                "This keeps every sentence in one reading session consistent. The new rules will be used "
                "the next time you start playback or export an audiobook.")
            return

        book = self.book
        win = tk.Toplevel(self.root)
        win.title("Personal Pronunciation Dictionary")
        win.transient(self.root)
        win.geometry("850x590")
        win.minsize(680, 480)
        win.configure(bg=self.palette().get("bg", LIGHT["bg"]))
        outer = ttk.Frame(win, padding=14)
        outer.pack(fill="both", expand=True)
        ttk.Label(outer, text="Personal Pronunciation Dictionary",
                  font=("Segoe UI", 14, "bold")).pack(anchor="w")
        ttk.Label(
            outer,
            text=(f"Book: {book.get('title') or 'Current book'}\n"
                  "Add a word or phrase exactly as it appears, then enter what the narrator should say. "
                  "These rules affect live narration and audiobook export only; the original text, PDF, "
                  "search results and highlights are not changed. Enter ordinary text the voice can read "
                  "(not IPA symbols), preferably in the same language as the selected voice."),
            justify="left", wraplength=800).pack(anchor="w", pady=(5, 12))

        P = self.palette()
        self.style.configure("Pronunciation.Treeview", background=P.get("field", "#ffffff"),
                             foreground=P.get("fg", "#202020"), fieldbackground=P.get("field", "#ffffff"),
                             bordercolor=P.get("border", "#888888"), rowheight=25)
        self.style.map("Pronunciation.Treeview",
                       background=[("selected", P.get("select_bg", "#3b6ea5"))],
                       foreground=[("selected", P.get("select_fg", "#ffffff"))])
        self.style.configure("Pronunciation.Treeview.Heading", background=P.get("btn", "#eeeeee"),
                             foreground=P.get("fg", "#202020"), relief="flat")
        columns = ("source", "spoken", "language", "voice")
        tree = ttk.Treeview(outer, columns=columns, show="headings", height=11,
                            selectmode="browse", style="Pronunciation.Treeview")
        headings = {"source": "Word / phrase in the book", "spoken": "Narrator says", 
                    "language": "Language", "voice": "Voice"}
        widths = {"source": 210, "spoken": 220, "language": 100, "voice": 170}
        for col in columns:
            tree.heading(col, text=headings[col])
            tree.column(col, width=widths[col], minwidth=80, anchor="w")
        tree.pack(fill="both", expand=True)

        form = ttk.LabelFrame(outer, text="Pronunciation rule", padding=10)
        form.pack(fill="x", pady=(12, 0))
        form.columnconfigure(1, weight=1)
        source_var = tk.StringVar()
        spoken_var = tk.StringVar()
        language_var = tk.StringVar(value="Any language")
        voice_var = tk.StringVar(value="All voices")
        ttk.Label(form, text="Word / phrase:").grid(row=0, column=0, sticky="w", padx=(0, 8), pady=4)
        source_entry = ttk.Entry(form, textvariable=source_var)
        source_entry.grid(row=0, column=1, sticky="ew", pady=4)
        ttk.Label(form, text="Narrator says:").grid(row=1, column=0, sticky="w", padx=(0, 8), pady=4)
        spoken_entry = ttk.Entry(form, textvariable=spoken_var)
        spoken_entry.grid(row=1, column=1, sticky="ew", pady=4)
        ttk.Label(form, text="Language:").grid(row=0, column=2, sticky="w", padx=(12, 8), pady=4)
        language_box = ttk.Combobox(form, textvariable=language_var, state="readonly", width=13,
                                    values=("Any language", "English", "Persian"))
        language_box.grid(row=0, column=3, sticky="ew", pady=4)
        ttk.Label(form, text="Voice:").grid(row=1, column=2, sticky="w", padx=(12, 8), pady=4)
        voice_labels = ["All voices", "All English voices", "Persian voice"] + [c["name"] for c in CHARACTERS]
        voice_box = ttk.Combobox(form, textvariable=voice_var, state="readonly", width=18, values=voice_labels)
        voice_box.grid(row=1, column=3, sticky="ew", pady=4)

        selected = {"index": None}
        entries = pronunciation.clean_entries(book.get("pronunciation_dictionary", []))
        language_to_key = {"Any language": "any", "English": "english", "Persian": "persian"}
        voice_to_key = {"All voices": "all", "All English voices": "english", "Persian voice": "persian"}
        voice_to_key.update({c["name"]: c["key"] for c in CHARACTERS})
        language_from_key = {v: k for k, v in language_to_key.items()}
        voice_from_key = {v: k for k, v in voice_to_key.items()}

        def refresh_rows():
            tree.delete(*tree.get_children())
            for i, item in enumerate(entries):
                tree.insert("", "end", iid=str(i), values=(
                    item["source"], item["spoken"], language_from_key.get(item["language"], "Any language"),
                    voice_from_key.get(item["voice"], "All voices")))

        def clear_form():
            selected["index"] = None
            source_var.set("")
            spoken_var.set("")
            language_var.set("Any language")
            voice_var.set("All voices")
            tree.selection_remove(tree.selection())
            source_entry.focus_set()

        def on_select(_event=None):
            choice = tree.selection()
            if not choice:
                return
            try:
                index = int(choice[0])
                item = entries[index]
            except (ValueError, IndexError):
                return
            selected["index"] = index
            source_var.set(item["source"])
            spoken_var.set(item["spoken"])
            language_var.set(language_from_key.get(item["language"], "Any language"))
            voice_var.set(voice_from_key.get(item["voice"], "All voices"))

        def persist(candidate):
            old = book.get("pronunciation_dictionary")
            book["pronunciation_dictionary"] = candidate
            if not save_library(self.books):
                book["pronunciation_dictionary"] = old
                messagebox.showerror(
                    "Could not save pronunciation dictionary",
                    "Heshbil could not save this rule. Your previous dictionary has been kept.", parent=win)
                return False
            return True

        def save_entry():
            source = source_var.get().strip()
            spoken = spoken_var.get().strip()
            if not source or not spoken:
                messagebox.showinfo("Missing text", "Enter both the word / phrase and what the narrator should say.", parent=win)
                return
            try:
                item = pronunciation.clean_entry({
                    "source": source, "spoken": spoken,
                    "language": language_to_key.get(language_var.get(), "any"),
                    "voice": voice_to_key.get(voice_var.get(), "all"),
                })
            except ValueError as exc:
                messagebox.showinfo("Check this rule", str(exc), parent=win)
                return
            candidate = list(entries)
            index = selected["index"]
            duplicate = next((i for i, old in enumerate(candidate)
                              if i != index and old["source"].casefold() == item["source"].casefold()
                              and old["language"] == item["language"] and old["voice"] == item["voice"]), None)
            if duplicate is not None:
                messagebox.showinfo(
                    "Rule already exists", "A rule with this word, language and voice already exists. "
                    "Select that rule in the list to edit it.", parent=win)
                return
            if index is None:
                if len(candidate) >= pronunciation.MAX_ENTRIES:
                    messagebox.showinfo("Dictionary is full", f"You can save up to {pronunciation.MAX_ENTRIES} rules per book.", parent=win)
                    return
                candidate.append(item)
            else:
                if not (0 <= index < len(candidate)):
                    return
                candidate[index] = item
            if not persist(candidate):
                return
            entries[:] = candidate
            refresh_rows()
            clear_form()
            self.status.config(text=f"Pronunciation dictionary saved · {len(entries)} rule(s).")

        def delete_entry():
            index = selected["index"]
            if index is None or not (0 <= index < len(entries)):
                messagebox.showinfo("Select a rule", "Select a pronunciation rule in the list first.", parent=win)
                return
            item = entries[index]
            if not messagebox.askyesno("Delete pronunciation rule", f"Delete the rule for ‘{item['source']}’?", parent=win):
                return
            candidate = list(entries)
            candidate.pop(index)
            if not persist(candidate):
                return
            entries[:] = candidate
            refresh_rows()
            clear_form()
            self.status.config(text=f"Pronunciation dictionary saved · {len(entries)} rule(s).")

        buttons = ttk.Frame(outer)
        buttons.pack(fill="x", pady=(10, 0))
        ttk.Button(buttons, text="Add / Update rule", command=save_entry).pack(side="left")
        ttk.Button(buttons, text="Delete selected", command=delete_entry).pack(side="left", padx=(8, 0))
        ttk.Button(buttons, text="Clear fields", command=clear_form).pack(side="left", padx=(8, 0))
        ttk.Button(buttons, text="Close", command=win.destroy).pack(side="right")
        tree.bind("<<TreeviewSelect>>", on_select)
        refresh_rows()
        win.grab_set()
        source_entry.focus_set()

    def show_smart_reading_settings(self):
        """Configure speech pauses without changing the OCR/text cache."""
        win = tk.Toplevel(self.root)
        win.title("Smart Reading pauses")
        win.transient(self.root)
        win.resizable(False, False)
        win.configure(bg=LIGHT["bg"])
        outer = ttk.Frame(win, padding=16)
        outer.pack(fill="both", expand=True)
        enabled = tk.BooleanVar(value=self.smart_pauses_enabled)
        paragraph = tk.StringVar(value=f"{self.paragraph_pause_seconds:.1f}")
        heading = tk.StringVar(value=f"{self.heading_pause_seconds:.1f}")
        unmarked = tk.StringVar(value=f"{self.unmarked_pause_seconds:.1f}")
        long_pause = tk.StringVar(value=f"{self.long_pause_seconds:.1f}")
        long_chars = tk.StringVar(value=str(int(self.long_paragraph_chars)))

        ttk.Label(outer, text="Smart Reading", font=("Segoe UI", 13, "bold")).pack(anchor="w")
        ttk.Label(
            outer,
            text=("Adds real silence between detected PDF paragraphs, around headings, after list "
                  "items and after long paragraphs. The original OCR text is not modified."),
            wraplength=430, justify="left",
        ).pack(anchor="w", pady=(5, 12))
        ttk.Checkbutton(outer, text="Enable smart pauses", variable=enabled).pack(anchor="w", pady=(0, 10))

        grid = ttk.Frame(outer)
        grid.pack(fill="x")
        ttk.Label(grid, text="Between paragraphs").grid(row=0, column=0, sticky="w", padx=(0, 18), pady=5)
        ttk.Spinbox(grid, from_=0.0, to=3.0, increment=0.1, textvariable=paragraph,
                    width=7, format="%.1f").grid(row=0, column=1, sticky="e", pady=5)
        ttk.Label(grid, text="Before and after headings").grid(row=1, column=0, sticky="w", padx=(0, 18), pady=5)
        ttk.Spinbox(grid, from_=0.0, to=3.0, increment=0.1, textvariable=heading,
                    width=7, format="%.1f").grid(row=1, column=1, sticky="e", pady=5)
        ttk.Label(grid, text="After lines without ending punctuation\n(lists, titles, captions)",
                  justify="left").grid(row=2, column=0, sticky="w", padx=(0, 18), pady=5)
        ttk.Spinbox(grid, from_=0.0, to=3.0, increment=0.1, textvariable=unmarked,
                    width=7, format="%.1f").grid(row=2, column=1, sticky="e", pady=5)
        ttk.Label(grid, text="After long paragraphs").grid(row=3, column=0, sticky="w", padx=(0, 18), pady=5)
        ttk.Spinbox(grid, from_=0.0, to=3.0, increment=0.1, textvariable=long_pause,
                    width=7, format="%.1f").grid(row=3, column=1, sticky="e", pady=5)
        ttk.Label(grid, text="A paragraph is long from (characters)").grid(row=4, column=0, sticky="w",
                                                                         padx=(0, 18), pady=5)
        ttk.Spinbox(grid, from_=150, to=5000, increment=50, textvariable=long_chars,
                    width=7).grid(row=4, column=1, sticky="e", pady=5)
        grid.columnconfigure(0, weight=1)

        ttk.Label(
            outer,
            text=("'After lines without ending punctuation' also cuts the page text at short lines "
                  "that have no ending punctuation (list items, titles), judged by the page's normal "
                  "line width, so it works even when the text has no blank lines. Set it and "
                  "'After long paragraphs' to 0.0 to get the old behaviour. No extra pause is added "
                  "where a sentence simply continues."),
            wraplength=430, justify="left", style="Muted.TLabel",
        ).pack(anchor="w", pady=(10, 12))

        buttons = ttk.Frame(outer)
        buttons.pack(fill="x")

        def reset_defaults():
            paragraph.set("0.7")
            heading.set("0.7")
            unmarked.set("0.6")
            long_pause.set("0.8")
            long_chars.set("600")
            enabled.set(True)

        def save_and_close():
            try:
                paragraph_value = float(paragraph.get())
                heading_value = float(heading.get())
                unmarked_value = float(unmarked.get())
                long_value = float(long_pause.get())
                chars_value = int(float(long_chars.get()))
                if not all(0.0 <= value <= 3.0 for value in
                           (paragraph_value, heading_value, unmarked_value, long_value)):
                    raise ValueError("Pause values must be between 0.0 and 3.0 seconds.")
                if not 150 <= chars_value <= 5000:
                    raise ValueError("A long paragraph must be between 150 and 5000 characters.")
            except (TypeError, ValueError) as exc:
                messagebox.showerror("Invalid pause value", str(exc), parent=win)
                return
            self.smart_pauses_enabled = bool(enabled.get())
            self.paragraph_pause_seconds = round(paragraph_value, 1)
            self.heading_pause_seconds = round(heading_value, 1)
            self.unmarked_pause_seconds = round(unmarked_value, 1)
            self.long_pause_seconds = round(long_value, 1)
            self.long_paragraph_chars = chars_value
            self.settings.update({
                "smart_pauses_enabled": self.smart_pauses_enabled,
                "paragraph_pause_seconds": self.paragraph_pause_seconds,
                "heading_pause_seconds": self.heading_pause_seconds,
                "unmarked_pause_seconds": self.unmarked_pause_seconds,
                "long_pause_seconds": self.long_pause_seconds,
                "long_paragraph_chars": self.long_paragraph_chars,
            })
            save_settings(self.settings)
            # Invalidate the cue signature. Existing segments were built with the
            # previous values; merely saving settings must not leave stale timing
            # cues attached to the next Play session.
            self._pdf_narration_cue_signature = None
            if self.playing:
                self.status.config(text="Smart Reading settings saved; they apply to the next Play session.")
            else:
                if self.pdf is not None and self.pdf_page_texts:
                    self.sync_pdf_narration_from_cache()
                state = "enabled" if self.smart_pauses_enabled else "disabled"
                self.status.config(text=f"Smart Reading pauses {state}.")
            win.destroy()

        ttk.Button(buttons, text="Defaults", command=reset_defaults).pack(side="left")
        ttk.Button(buttons, text="Cancel", command=win.destroy).pack(side="right", padx=(6, 0))
        ttk.Button(buttons, text="Save", command=save_and_close).pack(side="right")
        win.protocol("WM_DELETE_WINDOW", win.destroy)
        win.grab_set()
        win.update_idletasks()
        x = self.root.winfo_rootx() + max(0, (self.root.winfo_width() - win.winfo_width()) // 2)
        y = self.root.winfo_rooty() + max(0, (self.root.winfo_height() - win.winfo_height()) // 2)
        win.geometry(f"+{x}+{y}")
        win.focus_set()

    def set_engine_power(self, label):
        self.engine_power = label
        self.settings["engine_power"] = label; save_settings(self.settings)
        _KPROC.threads, _KPROC.eco = ENGINE_POWER[label]
        if self.playing:
            self.status.config(text=f"Engine power: {label}. It applies the next time you press Play.")
        else:
            _KPROC.shutdown()
            self.status.config(text=f"Engine power: {label}.")

    def set_kokoro_method(self, method):
        if method not in ("engine", "stream") or method == self.kokoro_method:
            return
        self.kokoro_method = method
        self.settings["kokoro_method"] = method
        save_settings(self.settings)
        label = "Kokoro streaming" if method == "stream" else "Standard Kokoro engine"
        if self.playing:
            self.status.config(text=f"{label} selected. It applies the next time you press Play.")
        else:
            self.status.config(text=f"{label} selected.")

    def show_gpu_install_instructions(self):
        messagebox.showinfo(
            APP,
            "Optional GPU support is not installed yet.\n\n"
            "1. Close Heshbil Reader.\n"
            "2. In the app folder, double-click INSTALL_GPU_ACCELERATION.bat.\n"
            "3. When it finishes, restart Heshbil Reader and choose Tools → Kokoro processing device → GPU balanced (auto-select GPU).\n\n"
            "This downloads an optional DirectML runtime (about 25 MB) into the app folder. "
            "Heshbil will detect DXGI adapters, try a dedicated GPU first, and validate it with a real Kokoro inference. "
            "If no adapter works, it automatically returns to CPU. It does not replace your CPU runtime or voice models. "
            "Your CPU-only option remains available."
        )

    def set_kokoro_device(self, device):
        """Choose CPU or the optional conservative DirectML GPU execution path."""
        if device not in ("cpu", "dml"):
            return
        if device == "dml" and not kokoro_gpu_runtime_installed():
            if hasattr(self, "_kokoro_device_var"):
                self._kokoro_device_var.set(self.kokoro_device)
            self.show_gpu_install_instructions()
            return
        if device == self.kokoro_device:
            return
        self.kokoro_device = device
        self.settings["kokoro_device"] = device
        save_settings(self.settings)
        label = ("GPU balanced (DirectML; automatic adapter selection)"
                 if device == "dml" else "CPU only")
        gpu_note = (" Heshbil tries a dedicated GPU first, validates the selected adapter, "
                    "and falls back to CPU if GPU initialization or inference fails. "
                    "GPU utilisation is not hard-capped." if device == "dml" else "")
        if self.playing:
            self.status.config(text=f"{label} selected. It applies the next time you press Play.{gpu_note}")
        else:
            _KPROC.provider = device
            _KPROC.shutdown()
            self.status.config(text=f"Kokoro processing device: {label}.{gpu_note}")

    def set_edge_audio_mode(self, mode):
        """Choose whether the explicitly selected Classic Guy voice is cached on disk."""
        if mode not in ("stream", "cache") or mode == self.edge_audio_mode:
            return
        self.edge_audio_mode = mode
        self.settings["edge_audio_mode"] = mode
        save_settings(self.settings)
        if mode == "cache":
            message = "Classic Guy MP3 caching enabled. Only English Classic Guy segments are saved; Kokoro and Persian audio are never cached."
        else:
            message = "Classic Guy online mode enabled. Audio is decoded in memory and no MP3 files are saved."
        if self.playing:
            self.status.config(text=message + " It applies to the next Play session.")
        else:
            self.status.config(text=message)

    def _stream_synthesize_for_playback(self, text, voice_id, speed):
        """Apply the same per-book rules to Kokoro's optional live streaming path."""
        entries = pronunciation.clean_entries((self.book or {}).get("pronunciation_dictionary", []))
        spoken_text = pronunciation.apply_pronunciations(text, entries, voice_id)
        yield from synthesize_stream_chunk(spoken_text, voice_id, speed)

    def _synthesize_for_playback(self, text, voice_id, speed):
        """Apply book pronunciation rules before any live TTS engine or audio cache."""
        entries = pronunciation.clean_entries((self.book or {}).get("pronunciation_dictionary", []))
        spoken_text = pronunciation.apply_pronunciations(text, entries, voice_id)
        should_cache = (self.voice_key == "edge_guy" and getattr(self, "edge_audio_mode", "stream") == "cache"
                        and voice_id == EDGE_GUY_VOICE_ID)
        if should_cache:
            return edge_synthesize(spoken_text, voice_id, speed, use_cache=True)
        return synthesize_chunk(spoken_text, voice_id, speed)

    def set_voice_model(self, quality):
        if quality == self.voice_model or quality not in KOKORO_MODELS:
            return
        previous = self.voice_model
        self.voice_model = quality
        set_kokoro_quality(quality)
        if not kokoro_installed(quality):
            self.ensure_kokoro()                  # explains what is missing / offers the download
            if not self.kokoro_busy:              # declined or impossible: keep the old model
                self.voice_model = previous
                set_kokoro_quality(previous)
                return
        self.settings["voice_model"] = self.voice_model; save_settings(self.settings)
        if self.playing:
            self.status.config(text="Voice model changed. It applies the next time you press Play.")
        else:
            _KPROC.shutdown()
            self.status.config(text=f"Voice model: {quality}.")

    def clear_audio_cache(self):
        if not messagebox.askyesno(APP, "Delete the old saved narration audio?\n\n"
                                        "Newer versions read aloud live and no longer save audio, so these "
                                        "files are not needed. Books and reading positions are not affected."):
            return
        removed, freed = clear_cache()
        self.status.config(text=f"Deleted {removed} old audio file(s), freed {freed / (1024 * 1024):.0f} MB.")

    # ------------------------------------------------------------ speed
    def speed_factor(self):
        return clamp_speed(self.speed_pct / 100.0)

    def on_speed_slide(self, value):
        pct = int(round(float(value)))
        self.speed_text.set(str(pct))
        self._schedule_speed(pct)

    def on_speed_entry(self, focus_away=False):
        """The percentage box: accepts '150', '150%' and Persian digits; limits it to 50-200."""
        raw = (self.speed_text.get() or "").translate(DIGIT_MAP)
        digits = re.sub(r"[^0-9.]", "", raw)
        try:
            pct = float(digits)
        except ValueError:
            self.speed_text.set(str(self.speed_pct))
            return
        self.set_speed_pct(int(round(max(MIN_SPEED_PCT, min(MAX_SPEED_PCT, pct)))))
        if focus_away:
            self.root.focus_set()

    def set_speed_pct(self, pct):
        pct = max(MIN_SPEED_PCT, min(MAX_SPEED_PCT, int(pct)))
        self.speed_scale.set(pct); self.speed_text.set(str(pct))
        self._schedule_speed(pct, delay=0)

    def _schedule_speed(self, pct, delay=180):
        """Apply a speed change shortly after the slider stops moving."""
        self.speed_pct = pct
        if self._speed_job is not None:
            try:
                self.root.after_cancel(self._speed_job)
            except Exception:
                pass
        self._speed_job = self.root.after(delay, self._apply_speed)

    def _apply_speed(self):
        self._speed_job = None
        self.settings["speed_pct"] = self.speed_pct; save_settings(self.settings)
        if self.session is not None:
            self.session.set_speed(self.speed_factor())
        self.status.config(text=f"Speed {self.speed_pct}%.")

    # ------------------------------------------------------ automatic background OCR
    def _set_auto_ocr_status(self, text):
        try:
            label = getattr(self, "auto_ocr_label", None)
            if label is not None:
                label.config(text=str(text or ""))
        except tk.TclError:
            pass

    def _auto_ocr_page_segments(self, page_number):
        """Return this physical PDF page's latest narration segments and global indices."""
        page_number = int(page_number)
        if page_number in self.auto_ocr_page_indices:
            indices = list(self.auto_ocr_page_indices[page_number])
        else:
            indices = [i for i, page in enumerate(self.segment_pages or [])
                       if int(page) == page_number]
        indices = [i for i in indices if 0 <= i < len(self.paragraphs)]
        cues = [dict(self.segment_cues[i] or {}) if i < len(self.segment_cues) else {}
                for i in indices]
        return [self.paragraphs[i] for i in indices], indices, cues

    def _append_auto_ocr_page(self, page_number):
        """Append exactly one physical page to the live PDF narration stream."""
        page_number = int(page_number)
        if page_number in self.auto_ocr_prefetched_pages:
            return 0
        self.auto_ocr_prefetched_pages.add(page_number)
        if not self.pdf_live_session or self.session is None or not self.playing:
            return 0
        segments, global_indices, cues = self._auto_ocr_page_segments(page_number)
        if segments:
            self.pdf_live_global_indices.extend(global_indices)
            self.session.append_paragraphs(segments, cues=cues)
            return len(segments)
        return 0

    def _auto_ocr_current_page(self, session):
        local = session.current_para() if session is not None else None
        if local is not None and 0 <= int(local) < len(self.pdf_live_global_indices):
            global_index = self.pdf_live_global_indices[int(local)]
            if 0 <= global_index < len(self.segment_pages or []):
                return int(self.segment_pages[global_index])
        return self.auto_ocr_last_current_page

    def _start_auto_ocr_worker(self):
        if self.auto_ocr_task is not None or self.pdf is None or not self.pdf_path:
            return False
        engine, language = self.auto_ocr_engine, self.auto_ocr_language
        try:
            if engine == "paddle":
                check_paddleocr_support()
            else:
                check_ocr_support(language, OCR_TESSDATA_DIR, self.ocr_tesseract_cmd)
            self.auto_ocr_task = start_persistent_ocr_worker(
                self.pdf_path, engine, language, self.ocr_tesseract_cmd,
                OCR_TESSDATA_DIR, OCR_PADDLE_CACHE_DIR,
            )
            self.auto_ocr_book_id = str(self.book.get("id", ""))
            self.auto_ocr_pdf_path = str(self.pdf_path)
            self._set_auto_ocr_status("OCR: starting…")
            return True
        except Exception as exc:
            self._set_auto_ocr_status("OCR: unavailable")
            self.status.config(text=f"Background OCR is unavailable: {str(exc)[:180]}")
            if self.session is not None and self.pdf_live_session:
                self.session.close_input()
            return False

    def _stop_auto_ocr_worker(self, force=False):
        task = getattr(self, "auto_ocr_task", None)
        if task is None:
            self._set_auto_ocr_status("")
            return
        process = task.get("process")
        connection = task.get("connection")
        if force:
            try:
                if process is not None and process.is_alive():
                    process.terminate()
                    process.join(timeout=0.8)
                    if process.is_alive() and hasattr(process, "kill"):
                        process.kill()
                        process.join(timeout=0.8)
            except Exception:
                pass
            try:
                if connection is not None:
                    connection.close()
            except Exception:
                pass
            self.auto_ocr_task = None
            self._set_auto_ocr_status("")
            return
        if task.get("shutdown_requested_at") is None:
            task["shutdown_requested_at"] = time.monotonic()
            try:
                if connection is not None and process is not None and process.is_alive():
                    connection.send({"op": "shutdown"})
            except (BrokenPipeError, EOFError, OSError):
                pass
            self._set_auto_ocr_status("OCR: stopping…")

    def _auto_ocr_save_page_result(self, payload):
        """Persist a completed background page immediately, without resetting playback."""
        page = int(payload.get("page", -1))
        if page < 0 or self.book is None or self.pdf is None or not self.pdf_path:
            return
        if str(self.book.get("id", "")) != str(self.auto_ocr_book_id or self.book.get("id", "")):
            return
        if str(self.pdf_path) != str(self.auto_ocr_pdf_path or self.pdf_path):
            return
        if not Path(self.pdf_path).is_file() or pdf_signature(self.pdf_path) != self.pdf_signature:
            self.status.config(text="Background OCR result was discarded because the PDF changed.")
            return

        text = str(payload.get("text", "") or "").strip()
        error = str(payload.get("error", "") or "")
        diagnostic = payload.get("diagnostic") or {}
        tags = dict(self.book.get("ocr_pages", {}) or {})
        expected_tag = ocr_cache_tag(self.auto_ocr_engine, self.auto_ocr_language)
        old_text = str(self.pdf_page_texts.get(page, "") or "")
        if text:
            merged_text, native_kept = merge_page_ocr_update(
                page, old_text, text, tags,
                spread_verified=(str(diagnostic.get("layout_strategy") or "") ==
                                 "wide_spread_independent_passes"),
                force_replace=page in self._force_ocr_replace_pages,
            )
            tag = build_ocr_page_source_tag(
                expected_tag,
                is_partial=diagnostic.get("status") == "partial_text",
                native_kept=native_kept,
                ocr_contributed=(native_kept and str(merged_text).strip() != old_text.strip()),
            )
            self.pdf_page_texts[page] = merged_text
            tags[str(page)] = tag
            remember_ocr_layout(self.book, page, self.pdf_signature, diagnostic)
        else:
            # Mark this attempt so blank/scanned-no-text pages do not cause an
            # endless OCR loop during a reading session. Retain the partial tag
            # when an existing page result was present but the retry failed.
            suffix = "|error" if error else "|no-text"
            if old_text and "|partial" in str(tags.get(str(page), "")):
                suffix = "|partial" + suffix
            tags[str(page)] = expected_tag + suffix
        self.book["ocr_pages"] = tags
        page_items = sorted((int(n), str(t)) for n, t in self.pdf_page_texts.items() if str(t).strip())
        try:
            save_pdf_cache(
                self.book, self.pdf_path, page_items,
                "native PDF extraction; playback-triggered background OCR",
                complete=bool(self.pdf_cache_complete),
            )
            rebuilt_paragraphs, rebuilt_pages, rebuilt_cues = self.build_pdf_narration_segments(
                page_items, book_title=self.book.get("title", "")
            )
            if self.pdf_live_session and self.session is not None and self.playing:
                # Do not reorder the active session's global paragraph indices.
                # Append just this page to the application's segment table; on
                # the next Play command, sync_pdf_narration_from_cache rebuilds
                # the complete sorted table from the authoritative cache.
                new_page_segments = [(value, int(number), dict(cue or {}))
                                     for value, number, cue in
                                     zip(rebuilt_paragraphs, rebuilt_pages, rebuilt_cues)
                                     if int(number) == page]
                start_index = len(self.paragraphs)
                self.paragraphs.extend(value for value, _number, _cue in new_page_segments)
                self.segment_pages.extend(number for _value, number, _cue in new_page_segments)
                self.segment_cues.extend(cue for _value, _number, cue in new_page_segments)
                self.auto_ocr_page_indices[page] = list(
                    range(start_index, start_index + len(new_page_segments))
                )
                self._pdf_narration_cache_fingerprint = None
            else:
                self.paragraphs, self.segment_pages, self.segment_cues = (
                    rebuilt_paragraphs, rebuilt_pages, rebuilt_cues)
                self._pdf_narration_cache_fingerprint = pdf_page_texts_fingerprint(page_items)
                self._pdf_narration_cue_signature = self.pdf_narration_cue_signature()
            self.full_text = "\n\n".join(value for _number, value in page_items)
            self.book["segment_count"] = len(self.paragraphs)
            save_library(self.books)
            pages_with_text = len(set(self.segment_pages or []))
            author = f" · {self.book['author']}" if self.book.get("author") else ""
            self.meta.config(text=f"Original PDF{author} · {len(self.pdf)} pages · readable text on {pages_with_text} pages")
            if page == self.pdf_page:
                self.update_page_source_badge()
        except Exception as exc:
            self.status.config(text=f"OCR completed, but cache saving failed: {str(exc)[:180]}")
            return

        self.auto_ocr_attempted_pages.add(page)
        self.auto_ocr_prefetched_pages.discard(page)
        added = self._append_auto_ocr_page(page)
        # If the page was blank, contained only a running header, or OCR failed,
        # it has no speakable segments. Advance rather than leaving the live
        # Narration session waiting forever for a page that cannot be appended.
        self.auto_ocr_next_page = advance_background_ocr_target(
            self.auto_ocr_next_page, page, added
        )
        elapsed = payload.get("elapsed_seconds")
        if error:
            self.status.config(text=f"Background OCR failed on page {page + 1}: {error[:180]}")
        elif text:
            timing = f" in {float(elapsed):.1f}s" if isinstance(elapsed, (int, float)) else ""
            self._set_auto_ocr_status(f"OCR: page {page + 1} ready{timing}")
            if added:
                log_play(f"background OCR cached PDF page {page + 1}: {len(text)} chars, {elapsed}s")
        else:
            self._set_auto_ocr_status(f"OCR: page {page + 1} contained no readable text")

    def _poll_auto_ocr_worker(self):
        task = self.auto_ocr_task
        if task is None:
            return
        process = task.get("process")
        connection = task.get("connection")
        try:
            while connection is not None and connection.poll():
                kind, payload = connection.recv()
                task["last_message"] = time.monotonic()
                if kind == "ready":
                    task["ready"] = True
                    task["model_initialization_seconds"] = payload.get("model_initialization_seconds")
                    self._set_auto_ocr_status("OCR: engine ready")
                elif kind == "page_started":
                    task["busy_page"] = int(payload.get("page", -1))
                    self._set_auto_ocr_status(f"OCR: preparing page {task['busy_page'] + 1}…")
                elif kind == "page_result":
                    task["busy_page"] = None
                    self._auto_ocr_save_page_result(payload)
                elif kind == "fatal":
                    task["fatal_error"] = str(payload.get("error", "OCR worker failed"))
        except (EOFError, OSError) as exc:
            task["fatal_error"] = str(exc)

        if process is not None and process.is_alive():
            shutdown_at = task.get("shutdown_requested_at")
            now = time.monotonic()
            if shutdown_at is not None:
                if task.get("terminate_sent_at") is None and now - float(shutdown_at) >= AUTO_OCR_SHUTDOWN_GRACE_SECONDS:
                    try:
                        process.terminate()
                    except Exception:
                        pass
                    task["terminate_sent_at"] = now
                elif task.get("terminate_sent_at") is not None and now - float(task["terminate_sent_at"]) >= 1.0:
                    if hasattr(process, "kill"):
                        try:
                            process.kill()
                        except Exception:
                            pass
            return

        if process is not None:
            try:
                process.join(timeout=0.1)
            except Exception:
                pass
        try:
            if connection is not None:
                connection.close()
        except Exception:
            pass
        fatal = task.get("fatal_error")
        self.auto_ocr_task = None
        if fatal and self.playing and self.pdf_live_session and self.session is not None:
            self.status.config(text=f"Background OCR stopped: {fatal[:220]}")
            self.session.close_input()
            self.pdf_live_session = False
            self._set_auto_ocr_status("OCR: stopped")
        elif not fatal:
            self._set_auto_ocr_status("")

    def _auto_ocr_tick(self, session):
        """Keep exactly the next physical PDF page prepared during active playback."""
        if (session is None or session is not self.session or not self.playing
                or self.paused or self.preview or not self.pdf_live_session
                or self.pdf is None or self.book is None):
            if self.paused and self.pdf_live_session:
                task = getattr(self, "auto_ocr_task", None)
                if task is not None:
                    set_process_priority(task.get("process"), idle=True)
                self._set_auto_ocr_status("OCR: paused with narration")
            return

        current_page = self._auto_ocr_current_page(session)
        if current_page is not None:
            current_page = int(current_page)
            if self.auto_ocr_last_current_page is None or current_page > self.auto_ocr_last_current_page:
                self.auto_ocr_last_current_page = current_page
                self.auto_ocr_next_page = current_page + 1

        if self.auto_ocr_next_page is None:
            return
        total_pages = len(self.pdf)
        # Skip pages that are already prepared; do not OCR them again.
        for _ in range(max(1, total_pages - self.auto_ocr_next_page + 1)):
            page = int(self.auto_ocr_next_page)
            if page >= total_pages:
                session.close_input()
                self._stop_auto_ocr_worker(force=False)
                self._set_auto_ocr_status("OCR: end of document")
                return
            if page in self.auto_ocr_prefetched_pages:
                self._set_auto_ocr_status(f"OCR: page {page + 1} ready")
                return
            text = str(self.pdf_page_texts.get(page, "") or "").strip()
            tag = str((self.book.get("ocr_pages", {}) or {}).get(str(page), ""))
            attempted = page in self.auto_ocr_attempted_pages
            needs_ocr = auto_ocr_page_needs_processing(
                text, tag, attempted, self.auto_ocr_engine, self.auto_ocr_language
            )
            if not needs_ocr:
                if text:
                    added = self._append_auto_ocr_page(page)
                    if added:
                        self._set_auto_ocr_status(f"OCR: page {page + 1} already ready")
                        return
                else:
                    self.auto_ocr_prefetched_pages.add(page)
                # Empty after running-header suppression / a known blank page: advance.
                self.auto_ocr_next_page = page + 1
                continue

            task = self.auto_ocr_task
            buffer_seconds = session.buffered_seconds()
            waiting_for_page = bool(getattr(session, "waiting_for_input", False))
            can_start = should_start_background_ocr(
                buffer_seconds, waiting_for_page=waiting_for_page, paused=self.paused
            )
            if not can_start:
                set_process_priority(task.get("process") if task else None, idle=True) if task else None
                self._set_auto_ocr_status("OCR: waiting for audio buffer")
                return
            if task is None:
                if not self._start_auto_ocr_worker():
                    return
                task = self.auto_ocr_task
            if task is None:
                return
            set_process_priority(task.get("process"), idle=(
                buffer_seconds < AUTO_OCR_CRITICAL_BUFFER_SECONDS and not waiting_for_page
            ))
            if task.get("shutdown_requested_at") is not None:
                return
            if task.get("fatal_error"):
                self.status.config(text=f"Background OCR failed: {str(task['fatal_error'])[:180]}")
                session.close_input()
                return
            if not task.get("ready"):
                self._set_auto_ocr_status("OCR: loading engine (one-time per reading session)…")
                return
            if task.get("busy_page") is None:
                try:
                    task["connection"].send({"op": "ocr_page", "page": page})
                    task["busy_page"] = page
                    self.auto_ocr_active_page = page
                    self._set_auto_ocr_status(f"OCR: preparing next page {page + 1}…")
                except (BrokenPipeError, EOFError, OSError) as exc:
                    task["fatal_error"] = str(exc)
            return

    def _engine_failed(self, exc, voice_id):
        """Called by the narration thread when a voice fails. True = try the piece again
        (the free voice is then replaced by the Classic voice)."""
        if str(voice_id).startswith("kokoro:"):
            self.kokoro_broken = True
            log_play(f"free voice failed, switching to Classic: {str(exc)[:300]!r}")
            return True
        return False

    def _show_engine_failed(self, msg):
        self.status.config(text="The free voice failed - continuing with the Classic voice.")
        if not self._kokoro_warned:
            self._kokoro_warned = True
            messagebox.showwarning(APP, "The free voice engine stopped:\n\n" + msg[-600:] +
                                   "\n\nNarration continues with the Classic voice (needs internet).\n"
                                   "Select a free voice again to retry.")

    def _begin_playback(self, start_index, paragraphs=None, preview=False):
        if getattr(self, "_export_active", False):
            messagebox.showinfo(APP, "An audiobook export is running and is using the voices.\n\n"
                                     "Wait until it finishes, or press Cancel in the Export Audiobook window.")
            return False
        if not LivePlayer.available():
            messagebox.showerror("Audio component missing",
                                 "The live audio component is not installed.\n\nClose the app, double-click "
                                 "SETUP_FIRST_TIME.bat in the app folder, wait until it finishes, then start the "
                                 "app again.")
            return False
        self.stop()
        # A live PDF session appends newly OCR'd page segments to avoid changing
        # indices underneath the active player. Before EVERY fresh PDF session,
        # synchronize both the text cache and Smart Reading cue settings. This is
        # essential because changing pause values does not change the OCR fingerprint.
        if self.pdf is not None and not preview and paragraphs is None:
            wanted_page = None
            wanted_text = None
            if self.segment_pages and 0 <= int(start_index) < len(self.segment_pages):
                wanted_page = int(self.segment_pages[int(start_index)])
                if 0 <= int(start_index) < len(self.paragraphs):
                    wanted_text = self.paragraphs[int(start_index)]
            self.sync_pdf_narration_from_cache()
            if wanted_page is not None:
                mapped = None
                if wanted_text:
                    mapped = next((i for i, (value, page) in enumerate(
                        zip(self.paragraphs, self.segment_pages or [])
                    ) if int(page) == wanted_page and value == wanted_text), None)
                if mapped is None:
                    mapped = self.first_segment_for_pdf_page(wanted_page)
                if mapped is not None:
                    start_index = mapped
        # A new session must not inherit a worker that was shutting down for the
        # previous session. The model is persistent within one reading session.
        self._stop_auto_ocr_worker(force=True)
        _KPROC.provider = getattr(self, "kokoro_device", "cpu")

        pdf_live_mode = (self.pdf is not None and not preview and paragraphs is None
                         and bool(self.segment_pages) and bool(self.paragraphs))
        source_paragraphs = paragraphs if paragraphs is not None else (self.paragraphs or split_paragraphs(self.full_text))
        if not source_paragraphs:
            self.status.config(text="No readable text was extracted from this book.")
            return False
        start_index = max(0, min(int(start_index), len(source_paragraphs) - 1))

        if pdf_live_mode:
            start_page = int(self.segment_pages[start_index])
            global_indices = [i for i, page in enumerate(self.segment_pages)
                              if int(page) == start_page and i >= start_index]
            session_paragraphs = [self.paragraphs[i] for i in global_indices]
            if not session_paragraphs:
                self.status.config(text="No readable text is available on the selected PDF page.")
                return False
            session_start_index = 0
        else:
            session_paragraphs = source_paragraphs
            global_indices = []
            session_start_index = start_index
            start_page = None

        session_cues = ([dict(self.segment_cues[i] or {}) if i < len(self.segment_cues) else {}
                         for i in global_indices] if pdf_live_mode else None)
        session = Narration(
            session_paragraphs, session_start_index, self._synthesize_for_playback,
            self.voice_id_for, self.speed_factor, player_factory=LivePlayer,
            engine_failed=self._engine_failed,
            stream_synth=(self._stream_synthesize_for_playback if self.kokoro_method == "stream" else None),
            volume=self.volume.get(), wait_for_more=pdf_live_mode,
            segment_cues=session_cues,
        )
        try:
            session.start()
        except Exception as exc:
            messagebox.showerror("Audio output problem", str(exc))
            return False
        self.session = session
        self.playing = True; self.paused = False; self.preview = preview
        self.pdf_live_session = pdf_live_mode
        self.pdf_live_global_indices = list(global_indices)
        self.auto_ocr_page_indices = {}
        self._pending_error = None; self.played_para = None; self.last_synced_page = None
        self._box_para = None; self._box_key = None
        if pdf_live_mode:
            # Auto OCR is deliberately opt-in through playback. It processes no
            # more than the next physical page and reuses one engine/model process.
            self.auto_ocr_engine = self.ocr_engine
            self.auto_ocr_language = self.ocr_language
            self.auto_ocr_pdf_path = str(self.pdf_path)
            self.auto_ocr_book_id = str(self.book.get("id", "")) if self.book else None
            self.auto_ocr_active_page = None
            self.auto_ocr_next_page = int(start_page) + 1
            self.auto_ocr_last_current_page = int(start_page)
            self.auto_ocr_attempted_pages = set()
            self.auto_ocr_prefetched_pages = {int(start_page)}
            self.auto_ocr_shutdown_requested_at = None
            self._set_auto_ocr_status("OCR: waiting for audio buffer")
        else:
            self.auto_ocr_next_page = None
            self.auto_ocr_last_current_page = None
            self.auto_ocr_attempted_pages = set()
            self.auto_ocr_prefetched_pages = set()
            self._set_auto_ocr_status("")

        if not preview:
            self.segment_index = start_index
            self.book["audio_segment"] = start_index
            save_library(self.books)
        self.pause_btn.config(text="Ⅱ Pause")
        first_index = 0 if pdf_live_mode else start_index
        first_voice = self.voice_id_for(session_paragraphs[first_index])
        if first_voice.startswith("kokoro:") and not _KPROC.alive():
            self.status.config(text="Starting the free voice (the first start can take a minute) …")
        else:
            self.status.config(text="Preparing the first sentence …")
        return True

    def preview_voice(self):
        """Say a short sample in the chosen voice (not while narrating)."""
        if self.playing:
            self.status.config(text="Stop the narration first, then preview a voice.")
            return
        ch = self.character()
        if ch["engine"] == "kokoro" and not self.ensure_kokoro():
            return
        self._begin_playback(0, paragraphs=[f"Hello, I am {ch['name']}. This is how I will read your book to you."],
                             preview=True)

    def toggle_pause_resume(self):
        """Pause or resume; never starts a new book."""
        if not self.playing or self.session is None:
            self.status.config(text="Use Play from this page or Resume saved to begin narration.")
            return
        self.paused = not self.paused
        self.session.set_paused(self.paused)
        self.pause_btn.config(text="▶ Resume current" if self.paused else "Ⅱ Pause")

    def save_playback_position(self):
        if self.book is not None:
            self.book["audio_segment"] = int(self.segment_index)
            save_library(self.books)

    def poll_audio(self):
        """Follow narration and coordinate one-page-ahead OCR without blocking audio."""
        self._poll_ticks += 1
        try:
            self._poll_auto_ocr_worker()
        except Exception as exc:
            log_play(f"background OCR monitor error: {exc}")
        if self.sleep_deadline is not None:
            if not self.sleep_expired and time.monotonic() >= self.sleep_deadline:
                self.sleep_expired = True
                if self.session is not None and self.playing and not self.preview:
                    self.session.stop_after_paragraph()
                else:
                    self.clear_sleep()
            if self._poll_ticks % 10 == 0 and self.sleep_deadline is not None:
                self.update_sleep_label()
        session = self.session
        if session is not None and self.playing:
            try:
                for kind, payload in session.drain_events():
                    if kind == "engine_failed":
                        self._show_engine_failed(payload)
                    elif kind == "error":
                        self._pending_error = payload   # buffered sentences are still played first
                self._follow(session)
                if self.session is session and self.playing and self.pdf_live_session:
                    self._auto_ocr_tick(session)
            except Exception as exc:
                self.status.config(text=f"Audio monitor error: {exc}")
        try:
            self.root.after(100, self.poll_audio)
        except tk.TclError:
            pass

    def _follow(self, session):
        if not self.preview:
            piece = session.current_piece()
            if piece is not None:
                local_para, start, length = piece
                if self.pdf_live_session and 0 <= int(local_para) < len(self.pdf_live_global_indices):
                    para = self.pdf_live_global_indices[int(local_para)]
                else:
                    para = int(local_para)
                if (para, start) != self._box_key:                # a new sentence is being spoken
                    self._box_key = (para, start)
                    self.show_now_piece(para, start, length)      # use the current full-book segment index
                    self.update_reading_highlight(para, start, length)
                    if para != self.played_para:                  # a new paragraph
                        self.played_para = para; self.segment_index = para
                        self.show_segment_location(para)          # page turn / highlight
                        self.save_playback_position()
        if session.finished():
            self._finish(session)
        elif self._poll_ticks % 5 == 0:
            self.update_live_label(session)

    def update_live_label(self, session):
        if session.is_buffering():
            text = "Buffering …"
        else:
            text = f"Buffer {session.buffered_seconds():.0f} s"
        rtf = session.real_time_factor()
        if rtf is not None:
            text += f" · voice {rtf:.1f}x" + (" (too slow for smooth playback)" if rtf < 1.0 else "")
        self.live_label.config(text=text)

    def _finish(self, session):
        """The narration ended: end of book, sleep timer, an error, or a finished preview."""
        error, resume = self._pending_error or session.error, session.queue.resume_para
        was_preview = self.preview
        if error:
            last = session.current_para()          # everything that was prepared has been heard
            if last is not None and self.pdf_live_session and 0 <= int(last) < len(self.pdf_live_global_indices):
                last = self.pdf_live_global_indices[int(last)]
            if last is not None and not was_preview:
                self.segment_index = last + 1      # resume at the paragraph that could not be read
            self.stop()
            messagebox.showerror("Audio error", str(error))
        elif was_preview:
            self.stop()
            self.status.config(text="Preview finished.")
        elif resume is not None:
            self.segment_index = resume
            self.stop()
            self.status.config(text="Sleep timer finished - narration stopped. Use Resume saved to continue.")
        else:
            self.segment_index = 0
            self.stop()
            self.status.config(text="End of book reached.")

    def stop(self):
        session, self.session = self.session, None
        if session is not None:
            if getattr(self, "pdf_live_session", False):
                close_input = getattr(session, "close_input", None)
                if callable(close_input):
                    close_input()
            session.stop()
            if not self.preview:                  # only a real reading session changes the saved position
                self.save_playback_position()
        self._stop_auto_ocr_worker(force=False)
        self.playing = False; self.paused = False; self.preview = False
        self.pdf_live_session = False
        self.pdf_live_global_indices = []
        self.auto_ocr_page_indices = {}
        self.auto_ocr_next_page = None
        self.auto_ocr_last_current_page = None
        self.auto_ocr_active_page = None
        self.played_para = None; self._pending_error = None; self._box_key = None
        self.clear_reading_highlight()
        self._hl_last_piece = None; self._hl_hint = {}
        self.clear_sleep()
        try:
            self.play_btn.config(text="▶ Play from this page")
            self.pause_btn.config(text="Ⅱ Pause")
            self.live_label.config(text="")
            if self.pdf is None and self.paragraphs:
                self.text.tag_remove("current", "1.0", tk.END)
        except Exception:
            pass

    def seek(self, seconds):
        if not self.playing or self.session is None:
            self.status.config(text="Start playback before using the 7-second seek buttons.")
            return
        moved = self.session.seek(seconds)
        if seconds > 0 and moved < seconds - 0.5:
            self.status.config(text=f"Moved {moved:.0f} s: that is the end of the audio prepared so far.")
        else:
            self.status.config(text=f"Jumped {moved:+.0f} s.")

    def set_volume(self, value):
        self.vol_label.config(text=f"{int(float(value) * 100)}%")
        if self.session is not None:
            self.session.set_volume(float(value))

    def audio_error(self, msg):
        self.stop(); messagebox.showerror("Audio error", msg)


SLEEP_CHOICES = ["Off", "5 min", "10 min", "15 min", "30 min", "45 min", "60 min", "90 min"]
_SINGLE_INSTANCE_HANDLES = []
STARTUP_ERROR_LOG = DATA / "startup_error.log"


def acquire_single_instance():
    """True when no other Heshbil is running. All copies/versions share ONE data folder
    (~/.heshbil_reader: library, settings, OCR), so two running at once overwrite each
    other's changes. Set HESHBIL_ALLOW_MULTIPLE=1 to switch the guard off."""
    if sys.platform != "win32" or os.environ.get("HESHBIL_ALLOW_MULTIPLE") == "1":
        return True
    try:
        import ctypes
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        handle = kernel.CreateMutexW(None, False, "Local\\HeshbilReaderSingleInstance")
        if ctypes.get_last_error() == 183:             # ERROR_ALREADY_EXISTS
            return False
        _SINGLE_INSTANCE_HANDLES.append(handle)        # keep it alive until the process ends
        return True
    except Exception:
        return True                                    # never block startup because of the guard itself


def focus_running_instance():
    """Bring the already running Heshbil window to the front (best effort)."""
    try:
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        found = []

        @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        def visit(hwnd, _lparam):
            length = user32.GetWindowTextLengthW(hwnd)
            if length:
                buffer = ctypes.create_unicode_buffer(length + 1)
                user32.GetWindowTextW(hwnd, buffer, length + 1)
                if buffer.value.startswith("Heshbil Reader V") and user32.IsWindowVisible(hwnd):
                    found.append(hwnd)
            return True
        user32.EnumWindows(visit, 0)
        if found:
            user32.ShowWindow(found[0], 9)             # SW_RESTORE
            user32.SetForegroundWindow(found[0])
            return True
    except Exception:
        pass
    return False


def write_startup_error(exc_text):
    try:
        STARTUP_ERROR_LOG.parent.mkdir(parents=True, exist_ok=True)
        with STARTUP_ERROR_LOG.open("a", encoding="utf-8") as handle:
            handle.write(f"\n=== {time.strftime('%Y-%m-%d %H:%M:%S')}  Heshbil Reader V{VERSION} ===\n{exc_text}\n")
        return True
    except OSError:
        return False


def clear_always_on_top(widget):
    """Make sure a window is NOT 'always on top'. True when the flag was set (now removed)."""
    changed = False
    try:
        if widget.attributes("-topmost"):
            widget.attributes("-topmost", False)
            changed = True
    except Exception:
        pass
    if sys.platform == "win32":
        try:
            import ctypes
            from ctypes import wintypes
            user32 = ctypes.WinDLL("user32", use_last_error=True)
            user32.GetParent.argtypes = [wintypes.HWND]
            user32.GetParent.restype = wintypes.HWND
            user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
            user32.GetWindowLongW.restype = ctypes.c_long
            user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
                                            ctypes.c_int, ctypes.c_int, wintypes.UINT]
            hwnd = widget.winfo_id()
            hwnd = user32.GetParent(hwnd) or hwnd       # Tk's real top-level frame
            if user32.GetWindowLongW(hwnd, -20) & 0x00000008:               # GWL_EXSTYLE & WS_EX_TOPMOST
                user32.SetWindowPos(hwnd, -2, 0, 0, 0, 0, 0x0013)           # HWND_NOTOPMOST, no move/size/activate
                changed = True
        except Exception:
            pass
    return changed


def main():
    multiprocessing.freeze_support()
    if not acquire_single_instance():
        focus_running_instance()
        try:
            note = tk.Tk(); note.withdraw()
            messagebox.showinfo(
                "Heshbil Reader is already running",
                "Another copy of Heshbil Reader is already open (look in the taskbar - it was just "
                "brought to the front).\n\nAll copies and versions share one library and settings "
                "folder, so two at once would overwrite each other's changes. Close the other one first.")
            note.destroy()
        except Exception:
            pass
        return
    try:
        _run_app()
    except Exception:
        import traceback
        text = traceback.format_exc()
        write_startup_error(text)
        try:
            err = tk.Tk(); err.withdraw()
            messagebox.showerror("Heshbil Reader could not start",
                                 f"{text.strip().splitlines()[-1]}\n\nThe full details were saved in:\n{STARTUP_ERROR_LOG}")
            err.destroy()
        except Exception:
            pass
        raise


def _run_app():
    multiprocessing.freeze_support()
    # TkinterDnD.Tk loads the tkdnd extension into this Tk interpreter and
    # enables DnD methods on the root and all descendant widgets. If the small
    # optional package is not installed, keep the reader fully usable; only
    # Explorer drag-and-drop will be unavailable until INSTALL_DRAG_DROP.bat.
    dnd_startup_error = None
    if sys.platform == "win32" and TkinterDnD is not None:
        try:
            root = TkinterDnD.Tk()
        except Exception as exc:
            dnd_startup_error = str(exc)
            root = tk.Tk()
    else:
        root = tk.Tk()
        if sys.platform == "win32":
            dnd_startup_error = "tkinterdnd2 could not be imported by this Python environment."
    app = Reader(root)
    if dnd_startup_error:
        app.status.config(text=f"Drag & Drop NOT READY: {dnd_startup_error[:150]}")
        root.title(f"Heshbil Reader V{VERSION} — Desktop [Drag & Drop NOT READY]")

    def close_app():
        app.persist_view()
        if app.ocr_cancel_event is not None:
            app.ocr_cancel_event.set()
        app.stop()
        app._stop_auto_ocr_worker(force=True)
        app.close_pdf()
        if app.file_drop_target is not None:
            app.file_drop_target.close()
            app.file_drop_target = None
        app._hl_close_paddle()
        app._cancel_export()
        shutdown_pdf_workers()
        shutdown_kokoro()
        root.destroy()
    root.protocol("WM_DELETE_WINDOW", close_app)
    root.mainloop()


if __name__ == "__main__":
    main()
