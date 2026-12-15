from pathlib import Path
import faulthandler
import sys
import threading
import time

import webview

import window_chrome
import window_resize

from backend import APP_NAME, APP_VERSION, HeshmatApi, HeshmatBackend
from bookmark_backend import BookmarkApiMixin
from narrator_service import NarratorApiMixin
from ocr_service import OcrApiMixin
from page_text_service import PageTextApiMixin
from smart_pause import SmartPauseApiMixin


class WindowApi(PageTextApiMixin, NarratorApiMixin, OcrApiMixin, SmartPauseApiMixin, BookmarkApiMixin,
                HeshmatApi):
    """Adds frameless-window behaviour and bookmark API to the existing API."""

    def start_resize(self, edge):
        return window_resize.start_resize(self._window, edge)

    def window_state(self):
        """Real maximized state, read from Windows (also sets up the native frame behaviour)."""
        state = window_chrome.window_state(self._window)
        if state is None:
            return {"ok": True, "native": False, "maximized": bool(self._maximized)}
        return {"ok": True, **state}

    def start_window_drag(self):
        """Title-bar mouse press: let Windows run the drag, which is what makes Snap work."""
        return {"ok": window_chrome.start_drag(self._window)}

    def toggle_maximize(self):
        maximized = window_chrome.toggle_maximize(self._window)
        if maximized is None:
            return super().toggle_maximize()  # native frame unavailable: previous behaviour
        self._maximized = maximized
        return {"ok": True, "maximized": maximized}


def start_crash_log(folder):
    """Record what every thread was doing if Heshmat crashes, or stops running Python for 20 s."""
    try:
        path = Path(folder) / "crash.log"
        if path.exists() and path.stat().st_size > 1_000_000:
            path.unlink()
        log = open(path, "a", encoding="utf-8")     # stays open for faulthandler
        faulthandler.enable(log)
    except (OSError, RuntimeError, ValueError):
        return None

    def heartbeat():
        # A frozen interpreter cannot postpone this timer, so the timer writes the stacks.
        while True:
            faulthandler.dump_traceback_later(20, file=log)
            time.sleep(5)

    threading.Thread(target=heartbeat, name="freeze-watch", daemon=True).start()
    return log


def main():
    root = Path(__file__).resolve().parent
    backend = HeshmatBackend()
    start_crash_log(backend.heshmat_data_dir)
    webview.settings["ALLOW_FILE_URLS"] = True
    api = WindowApi(backend)
    window = webview.create_window(
        f"{APP_NAME} {APP_VERSION}",
        (root / "ui" / "index.html").as_uri(),
        js_api=api,
        min_size=(800, 600),
        width=1440,
        height=920,
        background_color="#f7f3ec",
        frameless=True,
        easy_drag=False,
        resizable=True,
    )
    api._window = window
    bookmark_script = (root / "ui" / "bookmarks.js").read_text(encoding="utf-8")
    window.events.loaded += lambda: window.evaluate_js(bookmark_script)
    window.events.closing += api._main_window_closing
    window.events.closed += api._close_page_text_window
    try:
        webview.start(debug="--debug" in sys.argv)
    finally:
        api.narrator_stop()
        api.narrator_shutdown_voice_engine()
        api.ocr_shutdown()
        backend.shutdown()


if __name__ == "__main__":
    main()
