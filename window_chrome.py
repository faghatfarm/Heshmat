"""Native Windows window behaviour for Heshmat's frameless pywebview window.

Why this module exists
----------------------
pywebview's frameless window is a plain borderless WinForms form (WS_POPUP, no
sizing frame).  Two things follow from that:

* Windows does not treat it as a real top-level window.  "Maximize" just resizes
  a popup (and covers the taskbar), and pywebview's own title-bar drag simply
  calls ``window.move()`` from JavaScript, so the window can still be shoved around
  while "maximized" and Windows Snap never sees a drag.
* Windows Snap (drag to an edge or corner, Win+Arrow, Snap Assist) only works for
  windows that have the sizing-frame/maximize-box styles and that are moved by the
  system's own move loop.

What this module does (Windows only, and only through documented Win32 calls)
-----------------------------------------------------------------------------
1. Subclasses the form's window procedure and
   * answers WM_NCCALCSIZE with "the whole window is client area", so even though
     the window now has the standard overlapped-window styles there is NO title bar
     and NO visible border - the custom HTML title bar stays the only chrome;
   * corrects WM_GETMINMAXINFO so a maximized window fills exactly the monitor's
     *work area* (the taskbar stays visible and reachable);
   * runs the native caption drag on the UI thread when the page asks for it.
2. Adds WS_CAPTION | WS_SYSMENU | WS_THICKFRAME | WS_MINIMIZEBOX | WS_MAXIMIZEBOX
   so Windows considers the window snappable and maximizable (the same recipe
   Electron uses for frameless windows).
3. Maximize / restore are real ShowWindow(SW_MAXIMIZE / SW_RESTORE) calls, and
   the maximized state is read back from the OS (IsZoomed), never guessed.
4. Dragging the title bar starts the system move loop (WM_NCLBUTTONDOWN with
   HTCAPTION), so Snap, Snap Assist, drag-to-top maximize and
   "drag a maximized window to restore it" are performed by Windows itself.

Everything here is best effort: if any step fails the module rolls back and the
callers fall back to the previous behaviour, so the application never becomes
unusable because of it.  All Win32 access goes through the small ``_Win32``
class so the message handling can be unit-tested with a fake.
"""
from __future__ import annotations

import ctypes
import sys
import threading
from ctypes import wintypes
from typing import Any, Optional

# Window messages
WM_GETMINMAXINFO = 0x0024
WM_NCDESTROY = 0x0082
WM_NCCALCSIZE = 0x0083
WM_NCLBUTTONDOWN = 0x00A1
WM_APP = 0x8000
WM_HESHMAT_START_DRAG = WM_APP + 0x4D   # private message: "start the native caption drag"

HTCAPTION = 2
GWL_STYLE = -16
GWLP_WNDPROC = -4

# Window styles that make Windows treat the window as a normal, snappable top-level window.
WS_CAPTION = 0x00C00000
WS_SYSMENU = 0x00080000
WS_THICKFRAME = 0x00040000
WS_MINIMIZEBOX = 0x00020000
WS_MAXIMIZEBOX = 0x00010000
SNAP_STYLES = WS_CAPTION | WS_SYSMENU | WS_THICKFRAME | WS_MINIMIZEBOX | WS_MAXIMIZEBOX

SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOZORDER = 0x0004
SWP_NOACTIVATE = 0x0010
SWP_FRAMECHANGED = 0x0020
SW_MAXIMIZE = 3
SW_RESTORE = 9
MONITOR_DEFAULTTONEAREST = 2
SM_SWAPBUTTON = 23
VK_LBUTTON = 0x01
VK_RBUTTON = 0x02
DWMWA_BORDER_COLOR = 34            # Windows 11: colour of the 1px window outline
DWMWA_COLOR_NONE = 0xFFFFFFFE      # "draw no outline"


class MINMAXINFO(ctypes.Structure):
    _fields_ = [("ptReserved", wintypes.POINT), ("ptMaxSize", wintypes.POINT),
                ("ptMaxPosition", wintypes.POINT), ("ptMinTrackSize", wintypes.POINT),
                ("ptMaxTrackSize", wintypes.POINT)]


class MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT),
                ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD)]


def make_lparam(x: int, y: int) -> int:
    """MAKELPARAM for screen coordinates (negative values are valid on multi-monitor setups)."""
    value = ((int(y) & 0xFFFF) << 16) | (int(x) & 0xFFFF)
    return value - 0x100000000 if value & 0x80000000 else value


def _log(message: str) -> None:
    print(f"Native window frame: {message}", file=sys.stderr)


# --------------------------------------------------------------------------- Win32 layer

class _Win32:
    """The few Win32 calls this module needs, with explicit ctypes signatures."""

    def __init__(self) -> None:
        u = ctypes.WinDLL("user32", use_last_error=True)
        hwnd, uint, wp, lp = wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM
        lresult, voidp = ctypes.c_ssize_t, ctypes.c_void_p
        signatures = {
            "GetWindowLongW": ([hwnd, ctypes.c_int], ctypes.c_uint32),
            "SetWindowLongW": ([hwnd, ctypes.c_int, ctypes.c_uint32], ctypes.c_uint32),
            "CallWindowProcW": ([voidp, hwnd, uint, wp, lp], lresult),
            "DefWindowProcW": ([hwnd, uint, wp, lp], lresult),
            "PostMessageW": ([hwnd, uint, wp, lp], wintypes.BOOL),
            "ReleaseCapture": ([], wintypes.BOOL),
            "GetCursorPos": ([ctypes.POINTER(wintypes.POINT)], wintypes.BOOL),
            "GetAsyncKeyState": ([ctypes.c_int], ctypes.c_short),
            "GetSystemMetrics": ([ctypes.c_int], ctypes.c_int),
            "IsZoomed": ([hwnd], wintypes.BOOL),
            "IsIconic": ([hwnd], wintypes.BOOL),
            "SetForegroundWindow": ([hwnd], wintypes.BOOL),
            "ShowWindow": ([hwnd, ctypes.c_int], wintypes.BOOL),
            "SetWindowPos": ([hwnd, hwnd, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, uint],
                             wintypes.BOOL),
            "MonitorFromWindow": ([hwnd, wintypes.DWORD], voidp),
            "GetMonitorInfoW": ([voidp, ctypes.POINTER(MONITORINFO)], wintypes.BOOL),
        }
        for name, (args, result) in signatures.items():
            function = getattr(u, name)
            function.argtypes, function.restype = args, result
        # GWLP_WNDPROC needs the pointer-sized variants (only SetWindowLongW exists on 32-bit).
        self._get_ptr = getattr(u, "GetWindowLongPtrW", None)
        self._set_ptr = getattr(u, "SetWindowLongPtrW", None)
        if self._get_ptr is None or self._set_ptr is None:
            self._get_ptr, self._set_ptr = u.GetWindowLongW, u.SetWindowLongW
        self._get_ptr.argtypes, self._get_ptr.restype = [hwnd, ctypes.c_int], voidp
        self._set_ptr.argtypes, self._set_ptr.restype = [hwnd, ctypes.c_int, voidp], voidp
        self.user32 = u
        self.WNDPROC = ctypes.WINFUNCTYPE(lresult, hwnd, uint, wp, lp)
        try:
            self._dwm = ctypes.WinDLL("dwmapi")
            self._dwm.DwmSetWindowAttribute.argtypes = [hwnd, wintypes.DWORD, voidp, wintypes.DWORD]
            self._dwm.DwmSetWindowAttribute.restype = ctypes.c_long
        except (OSError, AttributeError):
            self._dwm = None

    # window style / procedure
    def get_style(self, hwnd: int) -> int:
        return int(self.user32.GetWindowLongW(hwnd, GWL_STYLE))

    def set_style(self, hwnd: int, style: int) -> None:
        self.user32.SetWindowLongW(hwnd, GWL_STYLE, style & 0xFFFFFFFF)

    def get_window_proc(self, hwnd: int) -> Optional[int]:
        return self._get_ptr(hwnd, GWLP_WNDPROC)

    def set_window_proc(self, hwnd: int, proc: Any) -> None:
        pointer = proc if isinstance(proc, int) else ctypes.cast(proc, ctypes.c_void_p).value
        self._set_ptr(hwnd, GWLP_WNDPROC, pointer)

    def make_callback(self, function: Any) -> Any:
        return self.WNDPROC(function)

    def call_window_proc(self, previous: int, hwnd: int, msg: int, wparam: int, lparam: int) -> int:
        return self.user32.CallWindowProcW(previous, hwnd, msg, wparam, lparam)

    def def_window_proc(self, hwnd: int, msg: int, wparam: int, lparam: int) -> int:
        return self.user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    def post_message(self, hwnd: int, msg: int, wparam: int, lparam: int) -> bool:
        return bool(self.user32.PostMessageW(hwnd, msg, wparam, lparam))

    def refresh_frame(self, hwnd: int) -> None:
        flags = SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE | SWP_FRAMECHANGED
        self.user32.SetWindowPos(hwnd, None, 0, 0, 0, 0, flags)

    def hide_border(self, hwnd: int) -> None:
        if self._dwm is None:
            return
        color = ctypes.c_uint32(DWMWA_COLOR_NONE)
        self._dwm.DwmSetWindowAttribute(hwnd, DWMWA_BORDER_COLOR, ctypes.byref(color), ctypes.sizeof(color))

    # window state
    def is_zoomed(self, hwnd: int) -> bool:
        return bool(self.user32.IsZoomed(hwnd))

    def show_window(self, hwnd: int, command: int) -> None:
        self.user32.ShowWindow(hwnd, command)

    def is_iconic(self, hwnd: int) -> bool:
        return bool(self.user32.IsIconic(hwnd))

    def set_foreground(self, hwnd: int) -> bool:
        return bool(self.user32.SetForegroundWindow(hwnd))

    def monitor_rects(self, hwnd: int):
        """((left, top, right, bottom) of the monitor, same for its work area) or None."""
        monitor = self.user32.MonitorFromWindow(hwnd, MONITOR_DEFAULTTONEAREST)
        info = MONITORINFO()
        info.cbSize = ctypes.sizeof(MONITORINFO)
        if not monitor or not self.user32.GetMonitorInfoW(monitor, ctypes.byref(info)):
            return None
        m, w = info.rcMonitor, info.rcWork
        return (m.left, m.top, m.right, m.bottom), (w.left, w.top, w.right, w.bottom)

    # mouse
    def primary_button_down(self) -> bool:
        # GetAsyncKeyState reads the physical buttons, so honour swapped mouse buttons.
        button = VK_RBUTTON if self.user32.GetSystemMetrics(SM_SWAPBUTTON) else VK_LBUTTON
        return bool(self.user32.GetAsyncKeyState(button) & 0x8000)

    def cursor_position(self) -> tuple[int, int]:
        point = wintypes.POINT()
        self.user32.GetCursorPos(ctypes.byref(point))
        return point.x, point.y

    def release_capture(self) -> None:
        self.user32.ReleaseCapture()


# --------------------------------------------------------------------------- window procedure

class NativeChrome:
    """Window-procedure hook that gives the frameless window native frame behaviour."""

    def __init__(self, api: Any, hwnd: int):
        self.api = api
        self.hwnd = hwnd
        self.previous: Optional[int] = None
        self.callback: Any = None
        self.original_style = 0
        self.active = False

    # -- installation ---------------------------------------------------------

    def attach(self) -> None:
        api, hwnd = self.api, self.hwnd
        self.original_style = api.get_style(hwnd)
        self.previous = api.get_window_proc(hwnd)
        if not self.previous:
            raise OSError("the window procedure could not be read")
        self.callback = api.make_callback(self.window_proc)
        api.set_window_proc(hwnd, self.callback)       # frame collapsing is live from here on
        self.active = True
        api.set_style(hwnd, self.original_style | SNAP_STYLES)
        api.refresh_frame(hwnd)                        # re-run WM_NCCALCSIZE with the new styles
        try:
            api.hide_border(hwnd)                      # Windows 11 outline; harmless elsewhere
        except Exception:
            pass

    def detach(self, restore_style: bool = True) -> None:
        """Undo attach(); used for rollback and when the window is destroyed."""
        api, hwnd = self.api, self.hwnd
        if self.active and self.previous:
            api.set_window_proc(hwnd, self.previous)
        self.active = False
        if restore_style:
            try:
                api.set_style(hwnd, self.original_style)
                api.refresh_frame(hwnd)
            except Exception:
                pass

    # -- message handling -----------------------------------------------------

    def window_proc(self, hwnd: int, msg: int, wparam: int, lparam: int) -> int:
        api = self.api
        try:
            if msg == WM_NCCALCSIZE:
                # The client area is the whole window: no native title bar, no native border.
                return 0
            if msg == WM_GETMINMAXINFO:
                result = api.call_window_proc(self.previous, hwnd, msg, wparam, lparam)
                self._fit_maximized_bounds(hwnd, lparam)
                return result
            if msg == WM_HESHMAT_START_DRAG:
                self._begin_caption_drag(hwnd)
                return 0
            if msg == WM_NCDESTROY:
                self.detach(restore_style=False)       # hand the window back before it dies
        except Exception as exc:  # never let a Python error break the window's message loop
            _log(f"message {msg:#06x} failed: {exc}")
        return api.call_window_proc(self.previous, hwnd, msg, wparam, lparam)

    def _fit_maximized_bounds(self, hwnd: int, lparam: int) -> None:
        """A maximized window fills the monitor's work area, so the taskbar stays visible."""
        rects = self.api.monitor_rects(hwnd)
        if not rects or not lparam:
            return
        (m_left, m_top, _mr, _mb), (w_left, w_top, w_right, w_bottom) = rects
        info = ctypes.cast(lparam, ctypes.POINTER(MINMAXINFO)).contents
        info.ptMaxPosition.x = w_left - m_left        # relative to the monitor's top-left
        info.ptMaxPosition.y = w_top - m_top
        info.ptMaxSize.x = w_right - w_left
        info.ptMaxSize.y = w_bottom - w_top
        info.ptMaxTrackSize.x = max(info.ptMaxTrackSize.x, info.ptMaxSize.x)
        info.ptMaxTrackSize.y = max(info.ptMaxTrackSize.y, info.ptMaxSize.y)

    def _begin_caption_drag(self, hwnd: int) -> None:
        """Runs on the UI thread: hand the mouse press to Windows as a title-bar drag."""
        api = self.api
        if not api.primary_button_down():
            return                                     # button already released: nothing to drag
        x, y = api.cursor_position()
        api.release_capture()                          # the web view currently holds the capture
        api.def_window_proc(hwnd, WM_NCLBUTTONDOWN, HTCAPTION, make_lparam(x, y))


# --------------------------------------------------------------------------- public helpers

_default_api: Optional[_Win32] = None
_chromes: dict[int, NativeChrome] = {}
_install_lock = threading.Lock()


def _api() -> Optional[_Win32]:
    global _default_api
    if sys.platform != "win32":
        return None
    if _default_api is None:
        _default_api = _Win32()
    return _default_api


def handle_of(window: Any) -> int:
    """HWND of the pywebview window (same lookup the resize helper uses)."""
    return int(window.native.Handle.ToInt64())


def install(window: Any, api: Any = None) -> Optional[NativeChrome]:
    """Give the window its native frame behaviour once; None if that is not possible."""
    api = api or _api()
    if api is None or window is None:
        return None
    try:
        hwnd = handle_of(window)
        with _install_lock:
            existing = _chromes.get(hwnd)
            if existing is not None and existing.active:
                return existing
            chrome = NativeChrome(api, hwnd)
            try:
                chrome.attach()
            except Exception as exc:
                _log(f"not available ({exc}); using the standard behaviour")
                try:
                    chrome.detach()
                except Exception:
                    pass
                return None
            _chromes[hwnd] = chrome   # kept for the process lifetime: the OS may still call the callback
            return chrome
    except Exception as exc:
        _log(f"install failed: {exc}")
        return None


def window_state(window: Any, api: Any = None) -> Optional[dict]:
    """{"native": bool, "maximized": bool} read from the OS, or None off Windows."""
    api = api or _api()
    if api is None or window is None:
        return None
    try:
        chrome = install(window, api)
        return {"native": chrome is not None, "maximized": api.is_zoomed(handle_of(window))}
    except Exception as exc:
        _log(f"state query failed: {exc}")
        return None


def toggle_maximize(window: Any, api: Any = None) -> Optional[bool]:
    """Really maximize or restore the window; returns the new state, None if unavailable."""
    api = api or _api()
    if api is None or window is None:
        return None
    try:
        if install(window, api) is None:
            return None
        hwnd = handle_of(window)
        api.show_window(hwnd, SW_RESTORE if api.is_zoomed(hwnd) else SW_MAXIMIZE)
        return bool(api.is_zoomed(hwnd))
    except Exception as exc:
        _log(f"maximize failed: {exc}")
        return None


def bring_to_front(window: Any, api: Any = None) -> bool:
    """Un-minimize (keeping a maximized window maximized) and focus; False if unavailable.

    Uses ctypes on purpose. Setting a WinForms property such as TopMost from a background
    thread keeps Python's lock while Windows waits for the window procedure, which is
    Python code here: the two threads then wait for each other and the app freezes.
    ctypes releases the lock during the call.
    """
    api = api or _api()
    if api is None or window is None:
        return False
    try:
        hwnd = handle_of(window)
        if api.is_iconic(hwnd):
            api.show_window(hwnd, SW_RESTORE)
        api.set_foreground(hwnd)
        return True
    except Exception as exc:
        _log(f"bring to front failed: {exc}")
        return False


def start_drag(window: Any, api: Any = None) -> bool:
    """Start a native title-bar drag for the button press that is happening right now."""
    api = api or _api()
    if api is None or window is None:
        return False
    try:
        chrome = install(window, api)
        if not api.primary_button_down():
            return False
        hwnd = handle_of(window)
        if chrome is not None:
            return bool(api.post_message(hwnd, WM_HESHMAT_START_DRAG, 0, 0))
        x, y = api.cursor_position()   # no hook available: still let Windows drag the caption
        return bool(api.post_message(hwnd, WM_NCLBUTTONDOWN, HTCAPTION, make_lparam(x, y)))
    except Exception as exc:
        _log(f"drag failed: {exc}")
        return False
