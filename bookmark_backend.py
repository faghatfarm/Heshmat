"""Heshmat bookmark API mixin.

Bookmarks are stored in Heshmat's own state.json, keyed by stable book ID.
The shared Heshbil library is only read and is never modified.
"""
from __future__ import annotations

import uuid
from typing import Any


class BookmarkApiMixin:
    """Expose per-book bookmark CRUD methods on the existing pywebview API."""

    def _bookmark_book(self, book_id: str) -> dict[str, Any] | None:
        value = str(book_id or "").strip()
        if not value:
            return None
        return self._backend._find_book(value)

    @staticmethod
    def _bookmark_list(state: dict[str, Any], book_id: str) -> list[dict[str, Any]]:
        root = state.get("bookmarks")
        if not isinstance(root, dict):
            root = {}
            state["bookmarks"] = root
        entries = root.get(book_id)
        if not isinstance(entries, list):
            entries = []
            root[book_id] = entries
        return [item for item in entries if isinstance(item, dict)]

    def get_bookmark_context(self) -> dict[str, Any]:
        """Return the currently open book and its persisted zero-based page."""
        with self._backend._lock:
            book_id = self._backend._open_book_id
            book = self._backend._open_book
            if not book_id or not isinstance(book, dict):
                return {"ok": False, "error": "No book is open."}
            state = self._backend._read_state()
            progress = state.get("progress", {})
            saved = progress.get(str(book_id), {}) if isinstance(progress, dict) else {}
            page = saved.get("page", book.get("page", 0)) if isinstance(saved, dict) else book.get("page", 0)
            try:
                page = max(0, int(page))
            except (TypeError, ValueError):
                page = 0
            return {"ok": True, "book_id": str(book_id), "book_title": str(book.get("title") or "Untitled"), "page": page, "page_count": int(book.get("page_count") or 0)}

    def get_bookmarks(self, book_id: str) -> dict[str, Any]:
        book = self._bookmark_book(book_id)
        if not book:
            return {"ok": False, "error": "This book is not in the library."}
        key = str(book_id)
        with self._backend._lock:
            state = self._backend._read_state()
            entries = self._bookmark_list(state, key)
            entries.sort(key=lambda item: (int(item.get("page", 0)), str(item.get("title", "")).casefold()))
            return {"ok": True, "book_id": key, "book_title": str(book.get("title") or "Untitled"), "bookmarks": [dict(item) for item in entries]}

    def add_bookmark(self, book_id: str, page: int, title: str | None = None) -> dict[str, Any]:
        book = self._bookmark_book(book_id)
        if not book:
            return {"ok": False, "error": "This book is not in the library."}
        try:
            page_number = int(page)
        except (TypeError, ValueError):
            return {"ok": False, "error": "Invalid page number."}
        page_count = int(book.get("page_count") or 0)
        if page_number < 0 or (page_count and page_number >= page_count):
            return {"ok": False, "error": "The bookmark page is outside this book."}
        label = str(title or f"Page {page_number + 1}").strip()[:120]
        if not label:
            label = f"Page {page_number + 1}"
        key = str(book_id)
        with self._backend._lock:
            state = self._backend._read_state()
            entries = self._bookmark_list(state, key)
            existing = next((item for item in entries if int(item.get("page", -1)) == page_number), None)
            if existing:
                return {"ok": True, "created": False, "bookmark": dict(existing)}
            item = {"id": uuid.uuid4().hex, "page": page_number, "title": label, "description": ""}
            entries.append(item)
            state.setdefault("bookmarks", {})[key] = entries
            self._backend._write_state(state)
            return {"ok": True, "created": True, "bookmark": dict(item)}

    def remove_bookmark(self, book_id: str, bookmark_id: str) -> dict[str, Any]:
        book = self._bookmark_book(book_id)
        if not book:
            return {"ok": False, "error": "This book is not in the library."}
        key, target = str(book_id), str(bookmark_id or "")
        with self._backend._lock:
            state = self._backend._read_state()
            entries = self._bookmark_list(state, key)
            kept = [item for item in entries if str(item.get("id", "")) != target]
            if len(kept) == len(entries):
                return {"ok": False, "error": "Bookmark not found."}
            state.setdefault("bookmarks", {})[key] = kept
            self._backend._write_state(state)
            return {"ok": True}

    def rename_bookmark(self, book_id: str, bookmark_id: str, title: str) -> dict[str, Any]:
        book = self._bookmark_book(book_id)
        if not book:
            return {"ok": False, "error": "This book is not in the library."}
        label = str(title or "").strip()[:120]
        if not label:
            return {"ok": False, "error": "Bookmark title cannot be empty."}
        key, target = str(book_id), str(bookmark_id or "")
        with self._backend._lock:
            state = self._backend._read_state()
            entries = self._bookmark_list(state, key)
            item = next((entry for entry in entries if str(entry.get("id", "")) == target), None)
            if not item:
                return {"ok": False, "error": "Bookmark not found."}
            item["title"] = label
            state.setdefault("bookmarks", {})[key] = entries
            self._backend._write_state(state)
            return {"ok": True, "bookmark": dict(item)}

    def update_bookmark_description(self, book_id: str, bookmark_id: str, description: str) -> dict[str, Any]:
        """Save an optional user-written description for a bookmark."""
        book = self._bookmark_book(book_id)
        if not book:
            return {"ok": False, "error": "This book is not in the library."}
        value = str(description or "").strip()[:1000]
        key, target = str(book_id), str(bookmark_id or "")
        with self._backend._lock:
            state = self._backend._read_state()
            entries = self._bookmark_list(state, key)
            item = next((entry for entry in entries if str(entry.get("id", "")) == target), None)
            if not item:
                return {"ok": False, "error": "Bookmark not found."}
            item["description"] = value
            state.setdefault("bookmarks", {})[key] = entries
            self._backend._write_state(state)
            return {"ok": True, "bookmark": dict(item)}
