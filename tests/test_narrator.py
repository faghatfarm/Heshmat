import tempfile, time, unittest
from pathlib import Path

import numpy as np

from backend import HeshmatBackend
from narrator_service import NarratorService


class FakePlayer:
    def __init__(self, queue): self.queue = queue
    def start(self): pass
    def stop(self): pass


class NarratorServiceTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.backend = HeshmatBackend(Path(temp.name) / "a", Path(temp.name) / "b")
        self.backend._open_book_id = "x"
        self.backend._text_pages = ["First page. This sentence", "ends here."]
        self.spoken = []
        def synth(text, voice, speed):
            self.spoken.append((text, voice))
            return np.zeros(2400, dtype=np.float32), 24000
        self.service = NarratorService(self.backend, synth, FakePlayer)
        self.addCleanup(self.service.stop)

    def wait(self, check):
        end = time.time() + 5
        while not check() and time.time() < end:
            time.sleep(0.02)
        self.assertTrue(check())

    def test_reads_pages_in_order_and_joins_split_sentence(self):
        self.assertTrue(self.service.play(0)["ok"])
        self.wait(lambda: len(self.spoken) == 2)
        self.assertEqual([t for t, _ in self.spoken], ["First page.", "This sentence ends here."])
        self.assertEqual(self.spoken[0][1], "en-US-GuyNeural")

    def test_controls_and_book_switch_stop(self):
        self.service.play(0)
        self.assertEqual(self.service.toggle_pause()["state"], "paused")
        self.assertNotEqual(self.service.toggle_pause()["state"], "paused")
        self.service.set_option("speed", 1.5)
        self.service.set_option("volume", 0.3)
        self.assertEqual((self.service.speed, self.service._session.queue.volume), (1.5, 0.3))
        session = self.service._session
        self.backend._open_book_id = "other"
        self.wait(session.stop_event.is_set)
        self.assertEqual(self.service.status()["state"], "stopped")

    def test_audio_start_failures_give_plain_messages(self):
        for error, expected in (
                (ModuleNotFoundError("No module named 'sounddevice'"), "SETUP_HESHMAT.bat"),
                (RuntimeError("The sound output could not be opened: x"), "No audio output")):
            def broken(queue, error=error):
                player = FakePlayer(queue)
                def start(): raise error
                player.start = start
                return player
            self.service.player_factory = broken
            result = self.service.play(0)
            self.assertFalse(result["ok"])
            self.assertIn(expected, result["error"])
            self.assertNotIn("sounddevice", result["error"])
