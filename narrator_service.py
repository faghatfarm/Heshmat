"""Heshmat bridge to the Heshbil narrator (Edge TTS only)."""
from __future__ import annotations

import asyncio
import io
import re
import threading
import time
import traceback

import pymupdf as fitz

from pdf_text import extract_native_page_text

VOICES = {"en": "en-US-GuyNeural", "fa": "fa-IR-FaridNeural"}


class SpeechSkip(Exception):
    """Nothing the voice can say; the narrator skips it."""


def is_persian(text):
    return len(re.findall(r"[\u0600-\u06FF]", text)) > max(2, len(text) * .03)


def decode_mp3(data):
    import soundfile as sf
    audio, rate = sf.read(io.BytesIO(data), dtype="float32")
    if audio.ndim > 1:
        audio = audio.mean(axis=1)
    return audio.astype("float32"), int(rate)


async def _edge_bytes(text, voice_id, rate):
    import edge_tts
    data = bytearray()
    async for message in edge_tts.Communicate(text, voice_id, rate=rate).stream():
        if message.get("type") == "audio":
            data += message["data"]
    return bytes(data)


def edge_synthesize(text, voice_id, speed):
    rate = f"{round((speed - 1) * 100):+d}%"
    last_error = None
    for attempt in range(2):
        try:
            data = asyncio.run(_edge_bytes(text, voice_id, rate))
            if not data:
                raise SpeechSkip("no audio")
            return decode_mp3(data)
        except SpeechSkip:
            raise
        except Exception as exc:
            if exc.__class__.__name__ == "NoAudioReceived":
                raise SpeechSkip(str(exc))
            last_error = exc
            if attempt == 0:
                time.sleep(1.0)
    raise RuntimeError(f"Text-to-speech failed. Check your internet connection. ({last_error})")


def start_error_message(exc):
    """Plain-language reason why narration could not start."""
    detail = str(exc)
    if isinstance(exc, ModuleNotFoundError):
        return ("Audio components are not installed. Close Heshmat, run "
                "SETUP_HESHMAT.bat, then start it again.")
    if isinstance(exc, OSError) and "portaudio" in detail.lower():
        return "The audio library is damaged or incomplete. Run SETUP_HESHMAT.bat again."
    if "sound output could not be opened" in detail:
        return ("No audio output is available. Connect speakers or headphones, check "
                "Windows sound settings, then restart Heshmat.")
    return "Narration could not start. See the Heshmat console window for details."


class NarratorService:
    """One live reading session, from the current page to the end of the book."""

    def __init__(self, backend, synth=edge_synthesize, player_factory=None):
        self.backend, self.synth, self.player_factory = backend, synth, player_factory
        self.speed, self.volume = 1.0, 0.8
        self._lock = threading.RLock()
        self._session = None
        self._book_id = None
        self._error = ""

    def _page_text(self, index):
        with self.backend._lock:
            if self.backend._open_book_id != self._book_id:
                return ""
            path = self.backend._pdf_service.path if self.backend._pdf_service.is_open else None
            if path is None:
                return self.backend._text_pages[index]
            with fitz.open(str(path)) as document:
                return extract_native_page_text(document.load_page(index))

    def _next_segment(self):
        """Next (text, page). An unfinished last sentence is carried to the next page."""
        from narrator import has_sentence_ending, has_speakable, split_complete_sentences
        while self._next_page < self._page_count:
            page = self._next_page
            self._next_page += 1
            sentences = split_complete_sentences(f"{self._carry} {self._page_text(page)}")
            self._carry = ""
            if sentences and self._next_page < self._page_count and not has_sentence_ending(sentences[-1]):
                self._carry = sentences.pop()
            text = " ".join(sentences)
            if has_speakable(text):
                return text, page
        return None

    def play(self, page):
        with self._lock:
            self.stop()
            try:
                from narrator import LivePlayer, Narration
                with self.backend._lock:
                    if not self.backend._open_book_id:
                        return {"ok": False, "error": "Open a book first."}
                    self._book_id = self.backend._open_book_id
                    pdf = self.backend._pdf_service
                    self._page_count = pdf.page_count if pdf.is_open else len(self.backend._text_pages)
                self._next_page = max(0, min(int(page), self._page_count - 1))
                self._carry = ""
                first = self._next_segment()
                if first is None:
                    return {"ok": False, "error": "No readable text found. Scanned pages need OCR."}
                session = Narration(
                    [first[0]], 0, self.synth,
                    lambda text: VOICES["fa" if is_persian(text) else "en"],
                    lambda: self.speed, player_factory=self.player_factory or LivePlayer,
                    volume=self.volume, wait_for_more=True)
                self._pages = [first[1]]
                session.start()
            except Exception as exc:
                traceback.print_exc()  # full technical detail stays in the console
                return {"ok": False, "error": start_error_message(exc)}
            self._session = session
            threading.Thread(target=self._feed, args=(session,), daemon=True).start()
            return self.status()

    def _feed(self, session):
        while not session.stop_event.wait(0.1):
            with self._lock:
                if session is not self._session:
                    return
                if self.backend._open_book_id != self._book_id:
                    self.stop()
                    return
                if not session.waiting_for_input:
                    continue
                try:
                    segment = self._next_segment()
                except Exception as exc:
                    self._error = f"Could not read the next page: {exc}"
                    segment = None
                if segment is None:
                    session.close_input()
                    return
                self._pages.append(segment[1])
                session.append_paragraphs([segment[0]])

    def toggle_pause(self):
        with self._lock:
            if self._session:
                self._session.set_paused(not self._session.queue.paused)
            return self.status()

    def stop(self):
        with self._lock:
            session, self._session = self._session, None
            self._error = ""
            if session:
                session.stop()
            return {"ok": True, "state": "stopped"}

    def set_option(self, name, value):
        with self._lock:
            if name == "speed":
                self.speed = max(0.5, min(2.0, float(value)))
                if self._session:
                    self._session.set_speed(self.speed)
            elif name == "volume":
                self.volume = max(0.0, min(1.0, float(value)))
                if self._session:
                    self._session.set_volume(self.volume)
            else:
                return {"ok": False, "error": "Unsupported option."}
            return {"ok": True}

    def status(self):
        with self._lock:
            session = self._session
            if session is None:
                return {"ok": True, "state": "stopped"}
            error = session.error or self._error
            if session.finished():
                self.stop()
                return {"ok": not error, "state": "stopped", "error": error}
            para = session.current_para()
            state = ("paused" if session.queue.paused else
                     "buffering" if para is None or session.is_buffering() else "playing")
            return {"ok": True, "state": state, "page": self._pages[para or 0],
                    "page_count": self._page_count}


class NarratorApiMixin:
    """pywebview methods; narration stops on book switch and window close."""

    def __init__(self, backend):
        super().__init__(backend)
        self._narrator = NarratorService(backend)

    def narrator_play(self, page): return self._narrator.play(page)
    def narrator_toggle_pause(self): return self._narrator.toggle_pause()
    def narrator_stop(self): return self._narrator.stop()
    def narrator_set(self, name, value): return self._narrator.set_option(name, value)
    def narrator_status(self): return self._narrator.status()

    def open_book(self, book_id):
        if str(book_id) != self._backend._open_book_id:
            self._narrator.stop()
        return super().open_book(book_id)

    def close_window(self):
        self._narrator.stop()
        return super().close_window()
