"""Mouse resizing for the frameless pywebview window on Windows.

A frameless WinForms window has no sizing border, and WebView2 covers the whole
client area. The page therefore reports which edge was pressed, and this module
follows the cursor with Win32 calls until the mouse button is released.
"""
import ctypes
import sys
import threading
import time
from ctypes import wintypes

EDGES = {"n", "s", "e", "w", "ne", "nw", "se", "sw"}
WM_GETMINMAXINFO = 0x0024
SWP_FLAGS = 0x0004 | 0x0010  # NOZORDER | NOACTIVATE
_busy = threading.Lock()


def new_rect(start, edge, dx, dy, min_w, min_h):
    """Return (x, y, width, height); the opposite edge stays fixed."""
    left, top, right, bottom = start
    if "w" in edge:
        left = min(left + dx, right - min_w)
    if "e" in edge:
        right = max(right + dx, left + min_w)
    if "n" in edge:
        top = min(top + dy, bottom - min_h)
    if "s" in edge:
        bottom = max(bottom + dy, top + min_h)
    return left, top, right - left, bottom - top


def _load_user32():
    u = ctypes.WinDLL("user32", use_last_error=True)
    signatures = {
        "GetCursorPos": ([ctypes.POINTER(wintypes.POINT)], wintypes.BOOL),
        "GetWindowRect": ([wintypes.HWND, ctypes.POINTER(wintypes.RECT)], wintypes.BOOL),
        "GetAsyncKeyState": ([ctypes.c_int], ctypes.c_short),
        "GetSystemMetrics": ([ctypes.c_int], ctypes.c_int),
        "IsZoomed": ([wintypes.HWND], wintypes.BOOL),
        "IsWindow": ([wintypes.HWND], wintypes.BOOL),
        "SendMessageW": ([wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM], wintypes.LPARAM),
        "SetWindowPos": ([wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
                          ctypes.c_int, ctypes.c_int, wintypes.UINT], wintypes.BOOL),
    }
    for name, (args, result) in signatures.items():
        function = getattr(u, name)
        function.argtypes, function.restype = args, result
    return u


def resize_loop(user32, hwnd, edge, sleep=time.sleep):
    if user32.IsZoomed(hwnd):
        return False
    # GetAsyncKeyState reads physical buttons, so honour swapped mouse buttons.
    button = 0x02 if user32.GetSystemMetrics(23) else 0x01
    start_cursor, rect = wintypes.POINT(), wintypes.RECT()
    if not user32.GetCursorPos(ctypes.byref(start_cursor)):
        return False
    if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
        return False
    start = (rect.left, rect.top, rect.right, rect.bottom)
    # MINMAXINFO is five POINTs; the fourth is the minimum tracking size,
    # which WinForms fills from the form's MinimumSize (pywebview's min_size).
    info = (wintypes.POINT * 5)()
    user32.SendMessageW(hwnd, WM_GETMINMAXINFO, 0, ctypes.addressof(info))
    min_w, min_h = max(info[3].x, 1), max(info[3].y, 1)
    cursor, last = wintypes.POINT(), None
    while user32.IsWindow(hwnd) and user32.GetAsyncKeyState(button) & 0x8000:
        if user32.GetCursorPos(ctypes.byref(cursor)):
            target = new_rect(start, edge, cursor.x - start_cursor.x,
                              cursor.y - start_cursor.y, min_w, min_h)
            moved = (cursor.x, cursor.y) != (start_cursor.x, start_cursor.y)
            if moved and target != last:
                user32.SetWindowPos(hwnd, None, *target, SWP_FLAGS)
                last = target
        sleep(0.01)
    return True


def start_resize(window, edge):
    if sys.platform != "win32" or window is None or edge not in EDGES:
        return {"ok": False, "error": "Resize is not available."}
    if not _busy.acquire(blocking=False):
        return {"ok": False, "error": "Resize already in progress."}
    try:
        hwnd = window.native.Handle.ToInt64()
        return {"ok": resize_loop(_load_user32(), hwnd, edge)}
    except Exception as exc:
        print(f"Window resize failed: {exc}", file=sys.stderr)
        return {"ok": False, "error": str(exc)}
    finally:
        _busy.release()
