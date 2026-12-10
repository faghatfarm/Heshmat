import json
import tempfile
import threading
import unittest
from pathlib import Path

from bookmark_backend import BookmarkApiMixin


class FakeBackend:
    def __init__(self, state_path):
        self.state_file = Path(state_path)
        self._lock = threading.RLock()
        self.books = {
            "book-a": {"id": "book-a", "title": "Book A", "page_count": 12},
            "book-b": {"id": "book-b", "title": "Book B", "page_count": 4},
        }
        self._open_book_id = "book-a"
        self._open_book = self.books["book-a"]

    def _find_book(self, book_id):
        return self.books.get(str(book_id))

    def _read_state(self):
        try:
            value = json.loads(self.state_file.read_text(encoding="utf-8"))
            return value if isinstance(value, dict) else {}
        except (OSError, ValueError):
            return {}

    def _write_state(self, state):
        self.state_file.parent.mkdir(parents=True, exist_ok=True)
        self.state_file.write_text(json.dumps(state), encoding="utf-8")


class BookmarkApi(BookmarkApiMixin):
    def __init__(self, backend):
        self._backend = backend


class BookmarkTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.api = BookmarkApi(FakeBackend(Path(self.temp.name) / "state.json"))

    def tearDown(self):
        self.temp.cleanup()

    def test_context_reports_current_book_and_saved_page(self):
        self.api._backend._write_state({"progress": {"book-a": {"page": 5}}})
        result = self.api.get_bookmark_context()
        self.assertTrue(result["ok"])
        self.assertEqual(result["book_id"], "book-a")
        self.assertEqual(result["page"], 5)

    def test_add_and_persist_bookmark_per_book(self):
        result = self.api.add_bookmark("book-a", 3, "Important passage")
        self.assertTrue(result["ok"])
        self.assertTrue(result["created"])
        loaded = self.api.get_bookmarks("book-a")
        self.assertEqual(loaded["bookmarks"][0]["page"], 3)
        self.assertEqual(loaded["bookmarks"][0]["title"], "Important passage")
        self.assertEqual(self.api.get_bookmarks("book-b")["bookmarks"], [])

    def test_duplicate_page_is_not_added_twice(self):
        first = self.api.add_bookmark("book-a", 2)
        second = self.api.add_bookmark("book-a", 2, "Another title")
        self.assertTrue(first["created"])
        self.assertFalse(second["created"])
        self.assertEqual(len(self.api.get_bookmarks("book-a")["bookmarks"]), 1)

    def test_rename_and_remove(self):
        added = self.api.add_bookmark("book-a", 1)
        bookmark_id = added["bookmark"]["id"]
        renamed = self.api.rename_bookmark("book-a", bookmark_id, "Chapter one")
        self.assertTrue(renamed["ok"])
        self.assertEqual(renamed["bookmark"]["title"], "Chapter one")
        removed = self.api.remove_bookmark("book-a", bookmark_id)
        self.assertTrue(removed["ok"])
        self.assertEqual(self.api.get_bookmarks("book-a")["bookmarks"], [])

    def test_description_is_saved_and_persists_per_book(self):
        added = self.api.add_bookmark("book-a", 4)
        bookmark_id = added["bookmark"]["id"]
        saved = self.api.update_bookmark_description("book-a", bookmark_id, "Remember this argument.")
        self.assertTrue(saved["ok"])
        loaded = self.api.get_bookmarks("book-a")["bookmarks"][0]
        self.assertEqual(loaded["description"], "Remember this argument.")
        self.assertEqual(self.api.get_bookmarks("book-b")["bookmarks"], [])

    def test_description_can_be_cleared_and_is_limited_to_1000_chars(self):
        added = self.api.add_bookmark("book-a", 5)
        bookmark_id = added["bookmark"]["id"]
        long_text = "x" * 1200
        saved = self.api.update_bookmark_description("book-a", bookmark_id, long_text)
        self.assertEqual(len(saved["bookmark"]["description"]), 1000)
        cleared = self.api.update_bookmark_description("book-a", bookmark_id, "  ")
        self.assertTrue(cleared["ok"])
        self.assertEqual(cleared["bookmark"]["description"], "")

    def test_description_rejects_unknown_bookmark_or_book(self):
        self.assertFalse(self.api.update_bookmark_description("missing", "x", "text")["ok"])
        self.assertFalse(self.api.update_bookmark_description("book-a", "missing", "text")["ok"])

    def test_rejects_invalid_book_page_and_empty_title(self):
        self.assertFalse(self.api.add_bookmark("missing", 0)["ok"])
        self.assertFalse(self.api.add_bookmark("book-a", 12)["ok"])
        added = self.api.add_bookmark("book-a", 0)
        self.assertFalse(self.api.rename_bookmark("book-a", added["bookmark"]["id"], " ")["ok"])


if __name__ == "__main__":
    unittest.main()
