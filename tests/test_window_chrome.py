import ctypes
import sys
import unittest
from types import SimpleNamespace

import window_chrome as wc

HWND = 4242


class FakeWin32:
    """Records Win32 calls; the real class needs Windows, the logic under test does not."""

    def __init__(self, style=0x16000000, zoomed=False, button_down=True, cursor=(640, 12),
                 monitor=((0, 0, 1920, 1080), (0, 0, 1920, 1040)), fail_on=None):
        self.style, self.zoomed, self.button_down, self.cursor = style, zoomed, button_down, cursor
        self.monitor, self.fail_on = monitor, fail_on
        self.proc = 0xAAAA            # the "WinForms" window procedure
        self.calls = []
        self.forward_result = 7

    def _check(self, name):
        if self.fail_on == name:
            raise OSError(f"{name} failed")

    def get_style(self, hwnd): self.calls.append(("get_style",)); return self.style
    def set_style(self, hwnd, style):
        self.calls.append(("set_style", style)); self._check("set_style"); self.style = style
    def get_window_proc(self, hwnd): self.calls.append(("get_proc",)); return self.proc
    def set_window_proc(self, hwnd, proc): self.calls.append(("set_proc", proc)); self.proc = proc
    def make_callback(self, function): return function
    def refresh_frame(self, hwnd): self.calls.append(("refresh_frame",))
    def hide_border(self, hwnd): self.calls.append(("hide_border",))
    def is_zoomed(self, hwnd): return self.zoomed
    def show_window(self, hwnd, command):
        self.calls.append(("show", command))
        self.zoomed = command == wc.SW_MAXIMIZE
    def monitor_rects(self, hwnd): return self.monitor
    def primary_button_down(self): return self.button_down
    def cursor_position(self): return self.cursor
    def release_capture(self): self.calls.append(("release_capture",))
    def def_window_proc(self, hwnd, msg, wparam, lparam):
        self.calls.append(("def_proc", msg, wparam, lparam)); return 0
    def post_message(self, hwnd, msg, wparam, lparam):
        self.calls.append(("post", msg, wparam, lparam)); return True

    def call_window_proc(self, previous, hwnd, msg, wparam, lparam):
        self.calls.append(("previous", previous, msg, wparam, lparam))
        if msg == wc.WM_GETMINMAXINFO and lparam:   # what WinForms does: fill in the minimum size
            info = ctypes.cast(lparam, ctypes.POINTER(wc.MINMAXINFO)).contents
            info.ptMinTrackSize.x, info.ptMinTrackSize.y = 800, 600
            info.ptMaxTrackSize.x, info.ptMaxTrackSize.y = 1000, 700
            info.ptMaxSize.x, info.ptMaxSize.y = 1000, 700     # the OS default, to be corrected
            return 0
        return self.forward_result

    def names(self): return [c[0] for c in self.calls]


def fake_window(handle=HWND):
    return SimpleNamespace(native=SimpleNamespace(Handle=SimpleNamespace(ToInt64=lambda: handle)))


class ChromeTestCase(unittest.TestCase):
    def setUp(self):
        wc._chromes.clear()

    def tearDown(self):
        wc._chromes.clear()

    def installed(self, **kwargs):
        api = FakeWin32(**kwargs)
        chrome = wc.install(fake_window(), api)
        self.assertIsNotNone(chrome)
        api.calls.clear()
        return api, chrome


class InstallTests(ChromeTestCase):
    def test_window_gets_snap_styles_after_the_procedure_is_hooked(self):
        api = FakeWin32(style=0x90000000)
        chrome = wc.install(fake_window(), api)
        self.assertIsNotNone(chrome)
        for flag in (wc.WS_CAPTION, wc.WS_SYSMENU, wc.WS_THICKFRAME, wc.WS_MINIMIZEBOX, wc.WS_MAXIMIZEBOX):
            self.assertTrue(api.style & flag, hex(flag))
        self.assertTrue(api.style & 0x80000000)                      # original bits are kept
        order = api.names()
        # the frame must already be collapsed (hook installed) before the frame styles appear
        self.assertLess(order.index("set_proc"), order.index("set_style"))
        self.assertLess(order.index("set_style"), order.index("refresh_frame"))
        self.assertIn("hide_border", order)

    def test_install_is_done_once_per_window(self):
        api = FakeWin32()
        first = wc.install(fake_window(), api)
        count = api.names().count("set_proc")
        self.assertIs(wc.install(fake_window(), api), first)
        self.assertEqual(api.names().count("set_proc"), count)

    def test_failed_install_rolls_back_and_reports_unavailable(self):
        api = FakeWin32(style=0x90000000, fail_on="set_style")
        original_proc = api.proc
        self.assertIsNone(wc.install(fake_window(), api))
        self.assertEqual(api.proc, original_proc)       # window procedure handed back
        self.assertEqual(api.style, 0x90000000)         # styles untouched
        self.assertIsNone(wc.toggle_maximize(fake_window(), api))   # callers fall back to old behaviour


class WindowProcedureTests(ChromeTestCase):
    def test_no_native_title_bar_or_border(self):
        api, chrome = self.installed()
        self.assertEqual(chrome.window_proc(HWND, wc.WM_NCCALCSIZE, 1, 0), 0)
        self.assertEqual(chrome.window_proc(HWND, wc.WM_NCCALCSIZE, 0, 0), 0)
        self.assertEqual(api.names(), [])               # never reaches the default frame code

    def test_other_messages_pass_straight_through(self):
        api, chrome = self.installed()
        self.assertEqual(chrome.window_proc(HWND, 0x0200, 5, 99), api.forward_result)
        self.assertEqual(api.calls, [("previous", 0xAAAA, 0x0200, 5, 99)])

    def test_maximized_window_fills_the_work_area_only(self):
        # taskbar at the bottom: monitor 1920x1080, work area 1920x1040
        api, chrome = self.installed()
        info = wc.MINMAXINFO()
        chrome.window_proc(HWND, wc.WM_GETMINMAXINFO, 0, ctypes.addressof(info))
        self.assertEqual((info.ptMaxPosition.x, info.ptMaxPosition.y), (0, 0))
        self.assertEqual((info.ptMaxSize.x, info.ptMaxSize.y), (1920, 1040))
        self.assertEqual((info.ptMinTrackSize.x, info.ptMinTrackSize.y), (800, 600))  # WinForms' minimum kept
        self.assertGreaterEqual(info.ptMaxTrackSize.x, 1920)
        self.assertGreaterEqual(info.ptMaxTrackSize.y, 1040)

    def test_taskbar_on_top_and_second_monitor_use_monitor_relative_origin(self):
        api, chrome = self.installed(monitor=((-1920, 0, 0, 1080), (-1920, 40, 0, 1080)))
        info = wc.MINMAXINFO()
        chrome.window_proc(HWND, wc.WM_GETMINMAXINFO, 0, ctypes.addressof(info))
        self.assertEqual((info.ptMaxPosition.x, info.ptMaxPosition.y), (0, 40))
        self.assertEqual((info.ptMaxSize.x, info.ptMaxSize.y), (1920, 1040))

    def test_title_bar_drag_is_handed_to_windows_as_a_caption_drag(self):
        api, chrome = self.installed(cursor=(-300, 25))
        self.assertEqual(chrome.window_proc(HWND, wc.WM_HESHMAT_START_DRAG, 0, 0), 0)
        self.assertEqual([c[0] for c in api.calls], ["release_capture", "def_proc"])
        _, msg, wparam, lparam = api.calls[1]
        self.assertEqual((msg, wparam), (wc.WM_NCLBUTTONDOWN, wc.HTCAPTION))
        self.assertEqual(lparam, wc.make_lparam(-300, 25))
        self.assertEqual(lparam & 0xFFFF, (-300) & 0xFFFF)        # x in the low word, y in the high word
        self.assertEqual((lparam >> 16) & 0xFFFF, 25)

    def test_drag_is_ignored_when_the_button_is_already_released(self):
        api, chrome = self.installed(button_down=False)
        chrome.window_proc(HWND, wc.WM_HESHMAT_START_DRAG, 0, 0)
        self.assertEqual(api.calls, [])

    def test_destroying_the_window_hands_the_procedure_back(self):
        api, chrome = self.installed()
        chrome.window_proc(HWND, wc.WM_NCDESTROY, 0, 0)
        self.assertEqual(api.proc, 0xAAAA)
        self.assertEqual(api.calls[-1][0], "previous")             # message still reaches WinForms

    def test_errors_never_break_the_message_loop(self):
        api, chrome = self.installed()
        api.monitor_rects = lambda hwnd: 1 / 0
        info = wc.MINMAXINFO()
        chrome.window_proc(HWND, wc.WM_GETMINMAXINFO, 0, ctypes.addressof(info))   # must not raise


class PublicHelperTests(ChromeTestCase):
    def test_maximize_and_restore_follow_the_real_window_state(self):
        api = FakeWin32(zoomed=False)
        window = fake_window()
        self.assertIs(wc.toggle_maximize(window, api), True)
        self.assertIn(("show", wc.SW_MAXIMIZE), api.calls)
        self.assertIs(wc.toggle_maximize(window, api), False)
        self.assertIn(("show", wc.SW_RESTORE), api.calls)
        api.zoomed = True                      # maximized by Windows itself (Win+Up, snap to top, ...)
        self.assertIs(wc.toggle_maximize(window, api), False)       # so the next click restores
        self.assertEqual(api.calls[-1], ("show", wc.SW_RESTORE))

    def test_window_state_is_read_from_the_os(self):
        api = FakeWin32(zoomed=True)
        self.assertEqual(wc.window_state(fake_window(), api), {"native": True, "maximized": True})
        api.zoomed = False
        self.assertEqual(wc.window_state(fake_window(), api), {"native": True, "maximized": False})

    def test_drag_posts_the_private_message_when_hooked(self):
        api = FakeWin32()
        self.assertTrue(wc.start_drag(fake_window(), api))
        self.assertEqual(api.calls[-1], ("post", wc.WM_HESHMAT_START_DRAG, 0, 0))

    def test_drag_does_nothing_if_the_button_is_not_down(self):
        api = FakeWin32(button_down=False)
        self.assertFalse(wc.start_drag(fake_window(), api))
        self.assertNotIn("post", api.names())

    def test_drag_still_starts_a_caption_drag_if_the_hook_is_unavailable(self):
        api = FakeWin32(fail_on="set_style", cursor=(10, 20))
        self.assertTrue(wc.start_drag(fake_window(), api))
        self.assertEqual(api.calls[-1], ("post", wc.WM_NCLBUTTONDOWN, wc.HTCAPTION, wc.make_lparam(10, 20)))

    def test_make_lparam_packs_signed_coordinates(self):
        self.assertEqual(wc.make_lparam(100, 50), (50 << 16) | 100)
        self.assertLess(wc.make_lparam(0, -1), 0)     # fits a signed 32-bit LPARAM

    @unittest.skipIf(sys.platform == "win32", "real Win32 is available here")
    def test_helpers_report_unavailable_off_windows(self):
        window = fake_window()
        self.assertIsNone(wc.window_state(window))
        self.assertIsNone(wc.toggle_maximize(window))
        self.assertFalse(wc.start_drag(window))


if __name__ == "__main__":
    unittest.main()
