import unittest

import window_resize as wr

START = (100, 100, 1100, 900)  # left, top, right, bottom


class FakeUser32:
    def __init__(self, zoomed=False):
        self.zoomed, self.calls = zoomed, []
        self.cursor = iter([(1100, 900), (1150, 940), (0, 0)])
        self.held = iter([0x8000, 0x8000, 0])

    def IsZoomed(self, h): return self.zoomed
    def IsWindow(self, h): return True
    def GetSystemMetrics(self, i): return 0
    def GetAsyncKeyState(self, k): return next(self.held)

    def GetCursorPos(self, ref):
        ref._obj.x, ref._obj.y = next(self.cursor)
        return True

    def GetWindowRect(self, h, ref):
        r = ref._obj
        r.left, r.top, r.right, r.bottom = START
        return True

    def SendMessageW(self, *args): return 0
    def SetWindowPos(self, h, after, x, y, w, height, flags): self.calls.append((x, y, w, height))


class ResizeTests(unittest.TestCase):
    def test_all_edges_keep_the_opposite_side_fixed(self):
        for edge in wr.EDGES:
            x, y, w, h = wr.new_rect(START, edge, 30, 20, 800, 600)
            if "w" not in edge: self.assertEqual(x, 100)
            if "e" not in edge: self.assertEqual(x + w, 1100)
            if "n" not in edge: self.assertEqual(y, 100)
            if "s" not in edge: self.assertEqual(y + h, 900)

    def test_minimum_size(self):
        self.assertEqual(wr.new_rect(START, "nw", 5000, 5000, 800, 600), (300, 300, 800, 600))
        self.assertEqual(wr.new_rect(START, "se", -5000, -5000, 800, 600), (100, 100, 800, 600))

    def test_loop_follows_cursor_until_release(self):
        fake = FakeUser32()
        self.assertTrue(wr.resize_loop(fake, 1, "se", sleep=lambda s: None))
        self.assertEqual(fake.calls[0], (100, 100, 1050, 840))

    def test_maximized_window_is_not_resized(self):
        fake = FakeUser32(zoomed=True)
        self.assertFalse(wr.resize_loop(fake, 1, "e"))
        self.assertEqual(fake.calls, [])


if __name__ == "__main__":
    unittest.main()
