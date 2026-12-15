"""Heshmat Stage 1 backend.

Reads Heshbil's library as a read-only source and stores Heshmat state separately.
This module deliberately does not import Heshbil's Tkinter application.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import threading
import subprocess
import sys
from pathlib import Path
from typing import Any

import pymupdf as fitz
from book_covers import CoverStore
from pdf_service import PdfDocumentService

APP_NAME = "Heshmat"
APP_VERSION = "0.2.0-stage1"
SUPPORTED_EXTENSIONS = {".pdf", ".txt", ".docx", ".epub"}


def default_heshbil_data_dir() -> Path:
    override = os.environ.get("HESHBIL_DATA_DIR")
    return Path(override).expanduser() if override else Path.home() / ".heshbil_reader"


def default_heshmat_data_dir() -> Path:
    override = os.environ.get("HESHMAT_DATA_DIR")
    return Path(override).expanduser() if override else Path.home() / ".heshmat"


def stable_book_id(path: str | Path) -> str:
    return hashlib.sha1(str(path).lower().encode("utf-8")).hexdigest()[:16]


def canonical_path_key(path: str | Path) -> str:
    """Normalize a file path for duplicate detection across case/slash variants."""
    return os.path.normcase(os.path.abspath(os.path.expanduser(str(path)))).casefold()


def atomic_json_write(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + f".{os.getpid()}.tmp")
    temp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temp, path)


class HeshmatBackend:
    def __init__(self, heshbil_data_dir: Path | None = None, heshmat_data_dir: Path | None = None):
        self.heshbil_data_dir = Path(heshbil_data_dir or default_heshbil_data_dir())
        self.heshmat_data_dir = Path(heshmat_data_dir or default_heshmat_data_dir())
        self.heshbil_library_file = self.heshbil_data_dir / "library.json"
        self.heshmat_library_file = self.heshmat_data_dir / "library.json"
        self.state_file = self.heshmat_data_dir / "state.json"
        self.settings_file = self.heshmat_data_dir / "settings.json"
        self._lock = threading.RLock()
        self._library_cache_lock = threading.RLock()
        self._library_snapshot_file = self.heshmat_data_dir / "library_snapshot.json"
        self._library_snapshot_signature: tuple[Any, ...] | None = None
        self._library_snapshot: list[dict[str, Any]] | None = None
        self._pdf_service = PdfDocumentService()
        self._covers = CoverStore(self.heshmat_data_dir / "covers", render_pdf=self._render_pdf_cover)
        self._open_book_id: str | None = None
        self._open_book: dict[str, Any] | None = None
        self._text_pages: list[str] = []
        self._load_error: str | None = None
        self.heshmat_data_dir.mkdir(parents=True, exist_ok=True)

    def _read_json_list(self, path: Path) -> list[dict[str, Any]]:
        if not path.exists():
            return []
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, list):
            raise ValueError(f"Expected a list in {path.name}")
        return [x for x in raw if isinstance(x, dict)]

    def _read_state(self) -> dict[str, Any]:
        try:
            raw = json.loads(self.state_file.read_text(encoding="utf-8"))
            return raw if isinstance(raw, dict) else {}
        except (OSError, ValueError):
            return {}

    def _write_state(self, state: dict[str, Any]) -> None:
        atomic_json_write(self.state_file, state)

    def _read_local_books(self) -> list[dict[str, Any]]:
        try:
            return self._read_json_list(self.heshmat_library_file)
        except (OSError, ValueError):
            return []

    @staticmethod
    def _file_signature(path: Path) -> tuple[Any, ...]:
        try:
            stat = path.stat()
            return (True, stat.st_mtime_ns, stat.st_size)
        except OSError:
            return (False, 0, 0)

    def _build_library_snapshot(self, signature: tuple[Any, ...]) -> list[dict[str, Any]]:
        try:
            shared = self._read_json_list(self.heshbil_library_file)
            self._load_error = None
        except (OSError, ValueError) as exc:
            shared = []
            self._load_error = f"Could not read Heshbil library: {exc}"

        try:
            local = self._read_local_books()
        except Exception:
            local = []

        combined: dict[str, dict[str, Any]] = {}
        for item in shared:
            path = str(item.get("path") or "")
            key = str(item.get("id") or stable_book_id(path or item.get("title", "")))
            book = dict(item)
            book["id"] = key
            book["source"] = "Heshbil"
            book["read_only_source"] = True
            combined[key] = book

        for item in local:
            path = str(item.get("path") or "")
            key = str(item.get("id") or stable_book_id(path or item.get("title", "")))
            if key not in combined:
                book = dict(item)
                book["id"] = key
                book["source"] = "Heshmat"
                book["read_only_source"] = False
                combined[key] = book

        books = []
        for book in combined.values():
            path = str(book.get("path") or "")
            book["available"] = bool(path and Path(path).is_file())
            book["page"] = max(0, int(book.get("page", 0) or 0))
            pages = max(0, int(book.get("page_count", 0) or 0))
            if pages:
                book["progress"] = round(min(100, (book["page"] + 1) / pages * 100))
            else:
                book["progress"] = max(0, min(100, int(book.get("progress", 0) or 0)))
            books.append(book)
        books.sort(key=lambda b: (0 if b.get("page", 0) else 1, str(b.get("title", "")).casefold()))
        return books

    def _get_library_snapshot(self) -> list[dict[str, Any]]:
        signature = (self._file_signature(self.heshbil_library_file),
                     self._file_signature(self.heshmat_library_file))
        with self._library_cache_lock:
            if self._library_snapshot is not None and signature == self._library_snapshot_signature:
                return self._library_snapshot

            # A small Heshmat-owned snapshot avoids reparsing a potentially large
            # Heshbil library.json every time the application starts.
            try:
                cached = json.loads(self._library_snapshot_file.read_text(encoding="utf-8"))
                signature_json = json.loads(json.dumps(signature))
                if (isinstance(cached, dict) and cached.get("signature") == signature_json
                        and isinstance(cached.get("books"), list)):
                    books = [x for x in cached["books"] if isinstance(x, dict)]
                    self._library_snapshot = books
                    self._library_snapshot_signature = signature
                    self._load_error = cached.get("warning")
                    return books
            except (OSError, ValueError, TypeError):
                pass

            books = self._build_library_snapshot(signature)
            self._library_snapshot = books
            self._library_snapshot_signature = signature
            try:
                atomic_json_write(self._library_snapshot_file,
                                  {"signature": signature, "books": books,
                                   "warning": self._load_error})
            except OSError:
                # Cache is only an optimization; the library remains usable.
                pass
            return books

    def get_library(self) -> dict[str, Any]:
        """Return a cached Heshbil read-only snapshot plus Heshmat-only imports."""
        state = self._read_state()
        progress = state.get("progress", {}) if isinstance(state.get("progress", {}), dict) else {}
        last_opened = state.get("last_opened", {}) if isinstance(state.get("last_opened", {}), dict) else {}
        books = []
        for cached_book in self._get_library_snapshot():
            book = dict(cached_book)
            book["last_opened"] = last_opened.get(book["id"])
            local = progress.get(book["id"], {})
            if isinstance(local, dict) and "page" in local:
                book["page"] = max(0, int(local.get("page", 0) or 0))
                pages = max(0, int(book.get("page_count", 0) or 0))
                if pages:
                    book["progress"] = round(min(100, (book["page"] + 1) / pages * 100))
            books.append(book)
        last_book_id = state.get("last_book_id")
        if last_book_id is not None:
            last_book_id = str(last_book_id)
        return {"books": books, "count": len(books), "warning": self._load_error,
                "last_book_id": last_book_id,
                "heshbil_library_found": self.heshbil_library_file.exists()}

    def import_files(self, paths: list[str] | None = None) -> dict[str, Any]:
        if not paths:
            try:
                import webview
                if not webview.windows:
                    return {"ok": False, "error": "The application window is not ready."}
                paths = webview.windows[0].create_file_dialog(
                    webview.OPEN_DIALOG, allow_multiple=True,
                    file_types=("Books (*.pdf;*.epub;*.txt;*.docx)",))
            except Exception as exc:
                return {"ok": False, "error": f"Could not open file picker: {exc}"}
        if not paths:
            return {"ok": True, "added": 0, "skipped": 0, "cancelled": True, "errors": []}

        local = self._read_local_books()
        by_path: dict[str, dict[str, Any]] = {}
        for item in local:
            raw_path = item.get("path")
            if raw_path:
                by_path.setdefault(canonical_path_key(raw_path), item)

        # Heshbil's library is a read-only source, but importing one of its
        # existing files into Heshmat would still create a confusing duplicate
        # attempt. Check its paths without ever writing to the shared library.
        shared_paths: set[str] = set()
        try:
            for item in self._read_json_list(self.heshbil_library_file):
                raw_path = item.get("path")
                if raw_path:
                    shared_paths.add(canonical_path_key(raw_path))
        except (OSError, ValueError):
            # Keep Heshmat imports available if the optional shared library
            # cannot be read; get_library() reports the shared-library warning.
            pass

        added = 0
        skipped = 0
        errors: list[str] = []
        for raw in paths:
            try:
                path = Path(raw).expanduser().resolve()
                ext = path.suffix.lower()
                if not path.is_file() or ext not in SUPPORTED_EXTENSIONS:
                    errors.append(f"Unsupported or missing file: {path.name}")
                    continue

                key = canonical_path_key(path)
                if key in by_path or key in shared_paths:
                    skipped += 1
                    continue

                item: dict[str, Any] = {
                    "id": stable_book_id(path), "title": path.stem,
                    "path": str(path), "format": ext, "source": "Heshmat",
                }
                if ext == ".pdf":
                    with fitz.open(path) as doc:
                        if not doc.page_count:
                            raise ValueError("PDF has no pages")
                        item["page_count"] = doc.page_count
                        item["author"] = str(doc.metadata.get("author") or "")
                        item["title"] = str(doc.metadata.get("title") or path.stem)
                elif ext == ".txt":
                    content = path.read_text(encoding="utf-8-sig", errors="replace")
                    item["page_count"] = max(1, (len(content) + 2499) // 2500)
                elif ext == ".docx":
                    from docx import Document
                    doc = Document(str(path))
                    content = "\n\n".join(p.text for p in doc.paragraphs if p.text.strip())
                    item["page_count"] = max(1, (len(content) + 2499) // 2500)
                elif ext == ".epub":
                    from ebooklib import epub, ITEM_DOCUMENT
                    from bs4 import BeautifulSoup
                    epub_book = epub.read_epub(str(path))
                    docs = [BeautifulSoup(x.get_content(), "html.parser").get_text("\n", strip=True)
                            for x in epub_book.get_items_of_type(ITEM_DOCUMENT)]
                    content = "\n\n".join(x for x in docs if x)
                    item["page_count"] = max(1, (len(content) + 2499) // 2500)
                    metadata = epub_book.get_metadata("DC", "title")
                    if metadata and metadata[0][0]:
                        item["title"] = str(metadata[0][0])

                by_path[key] = item
                added += 1
            except Exception as exc:
                filename = Path(str(raw)).name or str(raw)
                errors.append(f"{filename}: {exc}")

        if added:
            atomic_json_write(self.heshmat_library_file, list(by_path.values()))
            with self._library_cache_lock:
                self._library_snapshot = None
                self._library_snapshot_signature = None
        return {"ok": True, "added": added, "skipped": skipped, "errors": errors}

    def _find_book(self, book_id: str) -> dict[str, Any] | None:
        target = str(book_id)
        for book in self._get_library_snapshot():
            if book["id"] == target:
                result = dict(book)
                state = self._read_state()
                progress = state.get("progress", {}).get(target, {})
                if isinstance(progress, dict) and "page" in progress:
                    result["page"] = max(0, int(progress.get("page", 0) or 0))
                return result
        return None

    def get_cover(self, book_id: str) -> dict[str, Any]:
        """Cover thumbnail of one library book as a data URI, or None if it has no cover.

        Covers are built on first request and then read from <data dir>/covers, so
        existing books need no re-import and the library files are never modified.
        """
        target = str(book_id)
        book = next((item for item in self._get_library_snapshot() if item.get("id") == target), None)
        if not book:
            return {"ok": False, "error": "This book is not in the library."}
        path_text = str(book.get("path") or "")
        if not path_text:
            return {"ok": True, "cover": None}
        try:
            data = self._covers.get(Path(path_text), canonical_path_key(path_text), self._recorded_cover(book))
        except Exception:
            data = None
        if not data:
            return {"ok": True, "cover": None}
        return {"ok": True, "cover": "data:image/jpeg;base64," + base64.b64encode(data).decode("ascii")}

    @staticmethod
    def _recorded_cover(book: dict[str, Any]) -> Path | None:
        """A cover image file already recorded on the library entry itself, if there is one."""
        for key in ("cover", "cover_path", "cover_image", "thumbnail"):
            value = book.get(key)
            if isinstance(value, str) and value.strip():
                candidate = Path(value.strip()).expanduser()
                if candidate.suffix.lower() in {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp"} and candidate.is_file():
                    return candidate
        return None

    def _render_pdf_cover(self, path: Path) -> bytes | None:
        """PNG of page 1, the cover page of a PDF book (None for encrypted/empty files)."""
        with self._lock:  # PyMuPDF is not thread-safe: share the lock used for page rendering
            with fitz.open(str(path)) as doc:
                if getattr(doc, "needs_pass", False) or doc.page_count < 1:
                    return None
                page = doc.load_page(0)
                longest = max(float(page.rect.width), float(page.rect.height)) or 1.0
                scale = max(0.25, min(2.0, 720.0 / longest))
                pixmap = page.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False)
                return pixmap.tobytes("png")

    def open_book(self, book_id: str) -> dict[str, Any]:
        with self._lock:
            book = self._find_book(book_id)
            if not book:
                return {"ok": False, "error": "This book is not in the library."}
            path = Path(str(book.get("path") or ""))
            if not path.is_file():
                return {"ok": False, "error": "The original book file cannot be found."}
            ext = path.suffix.lower()
            if ext == ".pdf":
                # PdfDocumentService opens the replacement before closing its
                # previous document, so a failed open does not discard the
                # currently displayed PDF.
                page_count = self._pdf_service.open(path)
                self._text_pages = []
            else:
                text = self._load_text_book(path)
                new_text_pages = [text[i:i + 2500] for i in range(0, len(text), 2500)] or [""]
                self._pdf_service.close()
                self._text_pages = new_text_pages
                page_count = len(self._text_pages)
            self._open_book_id = str(book_id)
            self._open_book = book
            state = self._read_state()
            import datetime
            state.setdefault("last_opened", {})[str(book_id)] = datetime.datetime.now().astimezone().isoformat(timespec="seconds")
            # Remember the most recently opened book even when it is still on page 1.
            state["last_book_id"] = str(book_id)
            self._write_state(state)
            local = state.get("progress", {}).get(str(book_id), {})
            page = int(local.get("page", book.get("page", 0)) or 0) if isinstance(local, dict) else int(book.get("page", 0) or 0)
            page = max(0, min(page, page_count - 1))
            return {"ok": True, "book": self._public_book(book), "page": page,
                    "page_count": page_count, "render": self.get_page(page)}

    @staticmethod
    def _load_text_book(path: Path) -> str:
        ext = path.suffix.lower()
        if ext == ".txt":
            return path.read_text(encoding="utf-8-sig", errors="replace")
        if ext == ".docx":
            from docx import Document
            return "\n\n".join(p.text for p in Document(str(path)).paragraphs if p.text.strip())
        if ext == ".epub":
            from ebooklib import epub, ITEM_DOCUMENT
            from bs4 import BeautifulSoup
            book = epub.read_epub(str(path))
            return "\n\n".join(BeautifulSoup(x.get_content(), "html.parser").get_text("\n", strip=True)
                              for x in book.get_items_of_type(ITEM_DOCUMENT))
        return ""

    @staticmethod
    def _public_book(book: dict[str, Any]) -> dict[str, Any]:
        return {k: book.get(k) for k in ("id", "title", "author", "format", "path", "source", "page_count")}

    def get_page(self, page_number: int) -> dict[str, Any]:
        with self._lock:
            if self._open_book is None:
                return {"ok": False, "error": "No book is open."}
            page_number = max(0, int(page_number))
            if self._pdf_service.is_open:
                return self._pdf_service.render_page(page_number)
            page_number = min(page_number, len(self._text_pages) - 1)
            return {"ok": True, "page": page_number, "page_count": len(self._text_pages),
                    "text": self._text_pages[page_number], "source": "Text file"}

    def get_page_thumbnails(self, start: int = 0, count: int = 12) -> dict[str, Any]:
        """Render a small, bounded batch of thumbnails without changing reading progress."""
        with self._lock:
            if not self._open_book or not self._pdf_service.is_open:
                return {"ok": False, "error": "Page thumbnails are available for open PDF books only."}
            pdf_path = self._pdf_service.path
            if not pdf_path:
                return {"ok": False, "error": "The open PDF path is unavailable."}
            try:
                first = max(0, int(start))
                batch_size = max(1, min(16, int(count)))
                pages: list[dict[str, Any]] = []
                with fitz.open(str(pdf_path)) as document:
                    if getattr(document, "needs_pass", False):
                        return {"ok": False, "error": "This PDF is password protected."}
                    total = document.page_count
                    first = min(first, max(0, total - 1))
                    last = min(total, first + batch_size)
                    for index in range(first, last):
                        page = document.load_page(index)
                        longest = max(float(page.rect.width), float(page.rect.height)) or 1.0
                        scale = max(0.18, min(0.48, 180.0 / longest))
                        pixmap = page.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False)
                        image = base64.b64encode(pixmap.tobytes("png")).decode("ascii")
                        pages.append({"page": index, "image": image})
                return {"ok": True, "page_count": total, "pages": pages,
                        "start": first, "next": last if last < total else None,
                        "previous": max(0, first - batch_size) if first > 0 else None}
            except Exception as exc:
                return {"ok": False, "error": f"Could not render page thumbnails: {exc}"}

    def set_page(self, page_number: int) -> dict[str, Any]:
        with self._lock:
            if not self._open_book_id or not self._open_book:
                return {"ok": False, "error": "No book is open."}
            result = self.get_page(page_number)
            if not result.get("ok"):
                return result
            state = self._read_state()
            state.setdefault("progress", {})[self._open_book_id] = {"page": result["page"]}
            state["last_book_id"] = self._open_book_id
            self._write_state(state)
            return result

    def get_settings(self) -> dict[str, Any]:
        try:
            raw = json.loads(self.settings_file.read_text(encoding="utf-8"))
            return raw if isinstance(raw, dict) else {"theme": "light"}
        except (OSError, ValueError):
            return {"theme": "light"}

    def save_setting(self, key: str, value: Any) -> dict[str, Any]:
        if key == "highlight_appearance":
            if (not isinstance(value, dict) or value.get("style") not in ("soft", "silk")
                    or value.get("format") not in ("box", "line", "both")):
                return {"ok": False, "error": "Unsupported highlight appearance."}
            value = {"style": value["style"], "format": value["format"]}
        elif key not in {"theme", "pdf_theme_mode", "narrator_highlight", "voice_key", "kokoro_method", "kokoro_model", "kokoro_cpu_power", "page_theme"}:
            return {"ok": False, "error": "Unsupported setting."}
        with self._lock:
            settings = self.get_settings()
            settings[key] = value
            atomic_json_write(self.settings_file, settings)
        return {"ok": True}

    def close_book(self) -> None:
        self._pdf_service.close()
        self._open_book = None
        self._open_book_id = None
        self._text_pages = []

    def shutdown(self) -> None:
        self.close_book()


class HeshmatApi:
    """Methods exposed to the local JavaScript UI through pywebview."""
    def __init__(self, backend: HeshmatBackend):
        self._backend = backend
        self._window = None
        self._maximized = False

    def get_library(self): return self._backend.get_library()
    def import_files(self): return self._backend.import_files()
    def open_book(self, book_id): return self._backend.open_book(book_id)
    def get_cover(self, book_id): return self._backend.get_cover(book_id)
    def set_page(self, page): return self._backend.set_page(page)
    def get_page_thumbnails(self, start=0, count=12): return self._backend.get_page_thumbnails(start, count)
    def get_settings(self): return self._backend.get_settings()
    def save_setting(self, key, value): return self._backend.save_setting(key, value)
    def minimize_window(self):
        if self._window: self._window.minimize()
        return {"ok": True}
    def toggle_maximize(self):
        if self._window:
            if self._maximized:
                self._window.restore()
            else:
                self._window.maximize()
            self._maximized = not self._maximized
        return {"ok": True, "maximized": self._maximized}
    def close_window(self):
        if self._window: self._window.destroy()
        return {"ok": True}
    def open_data_folder(self):
        path = str(self._backend.heshmat_data_dir)
        try:
            if sys.platform == "win32": os.startfile(path)
            elif sys.platform == "darwin": subprocess.Popen(["open", path])
            else: subprocess.Popen(["xdg-open", path])
            return {"ok": True}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}
    def shutdown(self): self._backend.shutdown(); return {"ok": True}
