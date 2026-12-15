"""Check This Page's Text: a separate window to read and correct the text of one PDF page.

Adapted from Heshbil's show_pdf_page_text_preview / apply_edited_page_text /
restore_original_page_text (New/app.py). Page text itself lives in OcrService, so the
window, the OCR page and Narrator always agree on it.
"""
from __future__ import annotations

import base64
import hashlib
import math
import sys
import threading
from pathlib import Path
from typing import Any

import pymupdf as fitz

import ocr_logic as L
import window_chrome
import window_resize
from smart_pause_geometry import narration_page_text

WINDOW_TITLE = "Check This Page's Text — Heshmat"
BACKGROUNDS = {"light": "#f7f3ec", "sepia": "#eee3d1", "dark": "#1b1f23"}
MAX_RENDER_WIDTH = 4200
MAX_RENDER_PIXELS = 24_000_000


class PageTextService:
    """What the window can do with a page. Has no GUI code, so it can be tested directly."""

    def __init__(self, backend, ocr, narrator=None):
        self.backend, self.ocr, self.narrator = backend, ocr, narrator
        # Books whose pages the window has loaded: a draft can still be saved to its own
        # book after the reader has moved on to another one.
        self._known: dict[str, dict] = {}
        self.request = {"seq": 0, "book_id": "", "page": 0}
        self.attention = 0                      # bumped to ask the window to deal with a draft
        self.dirty = False                      # the window holds unsaved typing

    # ---- helpers
    def _current(self):
        """The OCR cache of the PDF open in the reader, or None."""
        with self.ocr._lock:
            book = self.ocr._book
            if book is None or str(self.backend._open_book_id or "") != book.book_id:
                return None
            return book

    def _reader_page(self, book_id: str) -> int:
        entry = self.backend._read_state().get("progress", {}).get(book_id)
        if isinstance(entry, dict) and "page" in entry:
            return int(entry.get("page") or 0)
        return int((self.backend._open_book or {}).get("page", 0) or 0)

    def _narrating(self) -> bool:
        return bool(self.narrator is not None and self.narrator.is_active())

    def _narration_allows(self, stop_narration: bool) -> bool:
        """True once no narration can read stale text. It is stopped only if the user agreed."""
        if not self._narrating():
            return True
        if not stop_narration:
            return False
        self.narrator.stop()                    # the reading position is already saved
        return not self._narrating()

    def _digest(self, page: int) -> str:
        value = f"{self.ocr.page_tag(page)}\0{self.ocr.page_text(page)}"
        return hashlib.sha1(value.encode("utf-8", "surrogatepass")).hexdigest()[:16]

    # ---- requests from the reader
    def open_request(self, page: int) -> dict[str, Any]:
        book = self._current()
        if book is None:
            return {"ok": False, "error": "Open a PDF book first."}
        page = max(0, min(int(page), book.page_count - 1))
        self.request = {"seq": self.request["seq"] + 1, "book_id": book.book_id, "page": page}
        return {"ok": True}

    # ---- requests from the window
    def poll(self, book_id: str = "", page: int = 0) -> dict[str, Any]:
        book = self._current()
        settings = self.backend.get_settings()
        theme = settings.get("theme", "light")
        result = {"ok": True, "theme": theme if theme in BACKGROUNDS else "light",
                  "page_theme": settings.get("page_theme") is True, "request": dict(self.request),
                  "attention": self.attention, "reader_book": str(self.backend._open_book_id or ""),
                  "reader_is_pdf": book is not None, "narrating": self._narrating()}
        if book is not None and book.book_id == str(book_id):
            result["digest"] = self._digest(int(page))
        return result

    def load(self, book_id: str = "", page: int | None = None) -> dict[str, Any]:
        """Text and state of one page. An empty book_id means the reader's current page."""
        book = self._current()
        if book is None:
            return {"ok": False, "reason": "no_pdf", "error": "Open a PDF book in Heshmat first."}
        if book_id and book.book_id != str(book_id):
            return {"ok": False, "reason": "book_changed", "error": "The reader has switched to another book."}
        if page is None:
            page = self._reader_page(book.book_id)
        page = max(0, min(int(page), book.page_count - 1))
        self._known[book.book_id] = {"path": book.path, "signature": list(book.signature),
                                     "page_count": book.page_count, "title": book.title}
        digest = self._digest(page)
        # The same text Narrator is given, including paragraph breaks found on OCR pages.
        text = narration_page_text(self.ocr, page, focus_page=page).strip()
        source = self.ocr.page_source(page)
        return {"ok": True, "book_id": book.book_id, "title": book.title, "page": page,
                "page_count": book.page_count, "text": text, "digest": digest,
                "edited": self.ocr.is_page_edited(page), "source": source["label"], "kind": source["kind"]}

    def render(self, book_id: str, page: int, width: int) -> dict[str, Any]:
        """The PDF page as a picture about ``width`` pixels wide."""
        info = self._known.get(str(book_id))
        if not info:
            return {"ok": False, "error": "Load the page first."}
        width = max(200, min(MAX_RENDER_WIDTH, int(width)))
        try:
            with self.backend._lock:            # PyMuPDF is not thread-safe
                with fitz.open(info["path"]) as document:
                    pdf_page = document.load_page(max(0, min(int(page), document.page_count - 1)))
                    rect = pdf_page.rect
                    scale = width / max(1.0, float(rect.width))
                    area = max(1.0, float(rect.width) * float(rect.height))
                    scale = min(scale, math.sqrt(MAX_RENDER_PIXELS / area))
                    png = pdf_page.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False).tobytes("png")
                    size = (float(rect.width), float(rect.height))
        except Exception as exc:
            return {"ok": False, "error": f"Could not show this page: {exc}"}
        return {"ok": True, "image": "data:image/png;base64," + base64.b64encode(png).decode("ascii"),
                "page_width": size[0], "page_height": size[1]}

    def save(self, book_id: str, page: int, text: str, stop_narration: bool = False) -> dict[str, Any]:
        info = self._known.get(str(book_id))
        if not info:
            return {"ok": False, "error": "Load the page first."}
        text = str(text or "").replace("\r\n", "\n").replace("\r", "\n").strip()
        if not text:
            return {"ok": False, "error": "The edited text is empty. Type the page text, then press Save."}
        if not 0 <= int(page) < info["page_count"]:
            return {"ok": False, "error": "That page does not exist in this book."}
        try:
            now = L.pdf_signature(info["path"])
            if [now[0], now[5]] != [info["signature"][0], info["signature"][5]]:
                return {"ok": False, "error": "The PDF file has changed. Open the book again before editing."}
            if not self._narration_allows(stop_narration):     # asked last: never stop for a rejected save
                return {"ok": False, "reason": "narrating", "error": "Narration is playing."}
            self.ocr.edits.save(str(book_id), info["signature"], int(page), text)
        except OSError as exc:
            return {"ok": False, "error": f"Could not save the page text: {exc}"}
        self.ocr.text_revision += 1
        return {"ok": True}

    def restore(self, book_id: str, page: int, stop_narration: bool = False) -> dict[str, Any]:
        book = self._current()
        if book is None or book.book_id != str(book_id):
            return {"ok": False, "reason": "book_changed", "error": "The reader has switched to another book."}
        nothing = {"ok": False, "error": "This page already shows its original text."}
        if not self.ocr.is_page_edited(int(page)):
            return nothing
        if not self._narration_allows(stop_narration):
            return {"ok": False, "reason": "narrating", "error": "Narration is playing."}
        try:
            restored = self.ocr.restore_original(int(page))
        except OSError as exc:
            return {"ok": False, "error": f"Could not restore the text: {exc}"}
        return {"ok": True} if restored else nothing


class PageTextWindowApi:
    """js_api of the separate window. Attributes stay private so only the methods are exposed."""

    def __init__(self, service: PageTextService):
        self._service = service
        self._window = None
        self._maximized = False

    def page_text_state(self, book_id="", page=0): return self._service.poll(book_id, page)
    def page_text_load(self, book_id="", page=None): return self._service.load(book_id, page)
    def page_text_render(self, book_id, page, width): return self._service.render(book_id, page, width)
    def page_text_save(self, book_id, page, text, stop_narration=False):
        return self._service.save(book_id, page, text, stop_narration is True)

    def page_text_restore(self, book_id, page, stop_narration=False):
        return self._service.restore(book_id, page, stop_narration is True)

    def page_text_dirty(self, dirty):
        self._service.dirty = bool(dirty)
        return {"ok": True}

    # ---- frameless window controls, same behaviour as the main window
    def start_resize(self, edge):
        return window_resize.start_resize(self._window, edge)

    def start_window_drag(self):
        return {"ok": window_chrome.start_drag(self._window)}

    def window_state(self):
        state = window_chrome.window_state(self._window)
        if state is None:
            return {"ok": True, "native": False, "maximized": self._maximized}
        return {"ok": True, **state}

    def toggle_maximize(self):
        maximized = window_chrome.toggle_maximize(self._window)
        if maximized is None:
            maximized = not self._maximized
            if self._window:
                self._window.maximize() if maximized else self._window.restore()
        self._maximized = maximized
        return {"ok": True, "maximized": maximized}

    def minimize_window(self):
        if self._window:
            self._window.minimize()
        return {"ok": True}

    def close_window(self):
        if self._window:
            self._window.destroy()
        return {"ok": True}


class PageTextApiMixin:
    """Main-window methods: open the window, and close it together with Heshmat."""

    def __init__(self, backend):
        super().__init__(backend)
        self._page_text = PageTextService(backend, self._ocr, getattr(self, "_narrator", None))
        self._page_text_window = None
        self._page_text_lock = threading.Lock()

    def page_text_open(self, page):
        result = self._page_text.open_request(page)
        if not result["ok"]:
            return result
        try:
            self._show_page_text_window()
        except Exception as exc:
            return {"ok": False, "error": f"Could not open the text window: {exc}"}
        return {"ok": True}

    def _show_page_text_window(self):
        with self._page_text_lock:
            if self._page_text_window is not None:
                self._raise_page_text_window()
                return
            import webview
            api = PageTextWindowApi(self._page_text)
            theme = self._page_text.backend.get_settings().get("theme", "light")
            url = (Path(__file__).resolve().parent / "ui" / "page_text.html").as_uri()
            self._page_text.dirty = False
            window = webview.create_window(
                WINDOW_TITLE, url, js_api=api, width=1180, height=740, min_size=(800, 560),
                frameless=True, easy_drag=False, resizable=True, text_select=True,
                background_color=BACKGROUNDS.get(theme, BACKGROUNDS["light"]))
            api._window = window
            window.events.closing += self._page_text_closing
            window.events.closed += self._page_text_closed
            self._page_text_window = window

    def _raise_page_text_window(self):
        window = self._page_text_window
        if window is None:
            return
        try:
            if not window_chrome.bring_to_front(window):    # not Windows
                window.restore()
                window.show()
        except Exception as exc:
            print(f"Could not bring the text window forward: {exc}", file=sys.stderr)

    # The handlers below take no arguments: pywebview decides what to pass from the signature.
    def _page_text_closing(self):
        """Alt+F4 and the taskbar close too: never drop unsaved typing silently."""
        if self._page_text.dirty:
            self._page_text.attention += 1      # the window asks; no JavaScript calls on the UI thread
            return False
        return True

    def _page_text_closed(self):
        self._page_text_window = None
        self._page_text.dirty = False

    def _main_window_closing(self):
        if self._page_text_window is not None and self._page_text.dirty:
            self._page_text.attention += 1
            threading.Thread(target=self._raise_page_text_window, daemon=True).start()
            return False
        return True

    def _close_page_text_window(self):
        """pywebview keeps running while any window is open, so Heshmat takes this one with it."""
        window, self._page_text_window = self._page_text_window, None
        self._page_text.dirty = False
        if window is not None:
            try:
                window.destroy()
            except Exception as exc:
                print(f"Could not close the text window: {exc}", file=sys.stderr)

    def close_window(self):
        if self._page_text_window is not None and self._page_text.dirty:
            self._page_text.attention += 1
            self._raise_page_text_window()
            return {"ok": False, "error": "Save or discard your text changes first."}
        self._close_page_text_window()
        return super().close_window()
