
from pathlib import Path
import sys

import webview

import window_resize

from backend import APP_NAME, APP_VERSION, HeshmatApi, HeshmatBackend


class WindowApi(HeshmatApi):
    """Adds frameless-window resizing to the existing API."""

    def start_resize(self, edge):
        return window_resize.start_resize(self._window, edge)


def main():
    root = Path(__file__).resolve().parent
    backend = HeshmatBackend()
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
    try:
        webview.start(debug="--debug" in sys.argv)
    finally:
        backend.shutdown()


if __name__ == "__main__":
    main()
