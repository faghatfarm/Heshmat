"""Page text corrected by the user, saved per book and page.

Stored in <data dir>/texts/<book_id>.edits.json, apart from the OCR cache, so that
background OCR, cache rebuilds and reuse of Heshbil's cache can never overwrite
what the user typed. The PDF and Heshbil's own files are never touched.
"""
from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path
from typing import Any

from backend import atomic_json_write

SCHEMA = 1


def content_key(signature: Any) -> list | None:
    """Size and content digest: a copied or re-dated PDF is still the same book."""
    try:
        return [signature[0], signature[5]]
    except (IndexError, TypeError):
        return None


class PageEditStore:
    def __init__(self, folder: Path):
        self.folder = Path(folder)
        self._lock = threading.RLock()
        self._cache: dict[str, tuple[tuple, dict]] = {}

    def path(self, book_id: str) -> Path:
        return self.folder / f"{book_id}.edits.json"

    def _load(self, book_id: str) -> dict:
        """Entries of one book. Raises OSError if the file exists but cannot be read."""
        path = self.path(book_id)
        try:
            stat = path.stat()
        except FileNotFoundError:
            self._cache.pop(book_id, None)
            return {}
        stamp = (stat.st_mtime_ns, stat.st_size)
        cached = self._cache.get(book_id)
        if cached and cached[0] == stamp:
            return cached[1]
        try:
            pages = json.loads(path.read_text(encoding="utf-8"))["pages"]
            if not isinstance(pages, dict):
                raise ValueError("pages is not an object")
        except (ValueError, KeyError, TypeError):
            # Keep a damaged file for recovery instead of overwriting it on the next save.
            os.replace(path, path.with_name(path.name + f".damaged-{int(time.time())}"))
            return {}
        self._cache[book_id] = (stamp, pages)
        return pages

    def _write(self, book_id: str, pages: dict) -> None:
        path = self.path(book_id)
        self._cache.pop(book_id, None)
        if pages:
            atomic_json_write(path, {"schema": SCHEMA, "pages": pages})
        else:
            path.unlink(missing_ok=True)

    def get(self, book_id: str, signature: Any, page: int) -> str | None:
        with self._lock:
            try:
                entry = self._load(str(book_id)).get(str(int(page)))
            except OSError:
                return None
        if not isinstance(entry, dict) or entry.get("sig") != content_key(signature):
            return None
        text = str(entry.get("text") or "")
        return text if text.strip() else None

    def save(self, book_id: str, signature: Any, page: int, text: str) -> None:
        with self._lock:
            pages = dict(self._load(str(book_id)))
            pages[str(int(page))] = {"text": str(text), "sig": content_key(signature),
                                     "saved_at": time.time()}
            self._write(str(book_id), pages)

    def remove(self, book_id: str, signature: Any, page: int, saved_before: float | None = None) -> bool:
        """Drop one page's edit. With saved_before, a newer edit is left in place."""
        with self._lock:
            pages = dict(self._load(str(book_id)))
            entry = pages.get(str(int(page)))
            if not isinstance(entry, dict) or entry.get("sig") != content_key(signature):
                return False
            if saved_before is not None and float(entry.get("saved_at") or 0) > saved_before:
                return False
            del pages[str(int(page))]
            self._write(str(book_id), pages)
            return True

    def pages(self, book_id: str, signature: Any) -> set[int]:
        with self._lock:
            try:
                entries = self._load(str(book_id))
            except OSError:
                return set()
        key = content_key(signature)
        return {int(n) for n, e in entries.items() if isinstance(e, dict) and e.get("sig") == key}
