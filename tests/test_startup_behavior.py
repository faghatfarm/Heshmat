import ast
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def read(*parts):
    return ROOT.joinpath(*parts).read_text(encoding="utf-8")


class StartupBehaviorTests(unittest.TestCase):
    """The application opens on Library; a book opens only when the user chooses one."""

    def test_library_is_the_default_visible_page(self):
        html = read("ui", "index.html")
        active_pages = re.findall(r'<section class="page active" id="(\w+)"', html)
        self.assertEqual(active_pages, ["library"])
        self.assertRegex(html, r'class="nav active" data-page="library"')
        self.assertNotRegex(html, r'class="nav active" data-page="reading"')

    def test_startup_does_not_open_a_book_or_the_reading_page(self):
        js = read("ui", "app.js")
        self.assertNotIn("restoreLastSession", js)
        self.assertNotIn("sessionRestoreAttempted", js)
        handler = re.search(r"addEventListener\('pywebviewready',(.*?)\n", js, re.S)
        self.assertIsNotNone(handler, "pywebviewready handler not found")
        body = handler.group(1)
        self.assertIn("refreshLibrary(true)", body)
        self.assertNotIn("openBook", body)
        self.assertNotIn("showPage('reading')", body)

    def test_a_book_can_still_be_opened_and_resumed_from_library(self):
        js = read("ui", "app.js")
        # Clicking a book card and the Continue Reading "Resume" button both open the book,
        # and openBook is what switches to the Reading page.
        self.assertIn("el.addEventListener('click',()=>openBook(book))", js)
        self.assertIn("$('resumeBtn').onclick=()=>openBook(candidate)", js)
        self.assertRegex(js, r"async function openBook\(book\)\{.*?showPage\('reading'\)")

    def test_window_stays_frameless_with_the_custom_title_bar(self):
        main = read("main.py")
        self.assertIn("frameless=True", main)
        self.assertIn("easy_drag=False", main)
        html = read("ui", "index.html")
        self.assertIn('id="titleBar"', html)
        for button in ("minimizeWindow", "maximizeWindow", "closeWindow"):
            self.assertIn(f'id="{button}"', html)
        # pywebview's JavaScript drag (which only calls window.move) must not be used any more:
        # the title bar starts a native Windows drag so that Snap works.
        self.assertNotIn("pywebview-drag-region", html)

    def test_window_api_exposes_native_window_methods(self):
        tree = ast.parse(read("main.py"))
        window_api = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "WindowApi")
        methods = {n.name for n in window_api.body if isinstance(n, ast.FunctionDef)}
        self.assertTrue({"start_resize", "window_state", "start_window_drag", "toggle_maximize"} <= methods)


if __name__ == "__main__":
    unittest.main()
