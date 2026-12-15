"""Heshmat bridge to the Heshbil narrator (Edge TTS only)."""
from __future__ import annotations

import asyncio
import bisect
import io
import itertools
import math
import re
import threading
import time
import traceback
import unicodedata

import pymupdf as fitz

from pdf_text import extract_native_page_text
from kokoro_engine import KokoroEngine, VOICE_CHOICES, VOICE_BY_KEY, CPU_PROFILES, DEFAULT_CPU_PROFILE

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
    """``(mp3_bytes, [(start_seconds, duration_seconds, word)])`` for one utterance."""
    import edge_tts
    data, words = bytearray(), []
    try:
        speech = edge_tts.Communicate(text, voice_id, rate=rate, boundary="WordBoundary")
    except TypeError:                     # edge-tts 6.x: no option, it reports words already
        speech = edge_tts.Communicate(text, voice_id, rate=rate)
    async for message in speech.stream():
        if message.get("type") == "audio":
            data += message["data"]
        elif message.get("type") == "WordBoundary":     # times are in 100 ns units
            words.append((message["offset"] / 1e7, message["duration"] / 1e7, message["text"]))
    return bytes(data), words


def edge_synthesize(text, voice_id, speed):
    rate = f"{round((speed - 1) * 100):+d}%"
    last_error = None
    for attempt in range(2):
        try:
            data, words = asyncio.run(_edge_bytes(text, voice_id, rate))
            if not data:
                raise SpeechSkip("no audio")
            return (*decode_mp3(data), words)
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

    def __init__(self, backend, synth=edge_synthesize, player_factory=None, ocr=None, smart=None):
        self.backend, self.synth, self.player_factory = backend, synth, player_factory
        settings = backend.get_settings()
        self.voice_key = str(settings.get("voice_key", "edge_guy"))
        if self.voice_key not in VOICE_BY_KEY: self.voice_key = "edge_guy"
        self.kokoro_method = settings.get("kokoro_method", "engine")
        if self.kokoro_method not in ("engine", "stream"): self.kokoro_method = "engine"
        self.kokoro_model = settings.get("kokoro_model", "standard")
        if self.kokoro_model not in ("standard", "light"): self.kokoro_model = "standard"
        self.kokoro_cpu_power = settings.get("kokoro_cpu_power", DEFAULT_CPU_PROFILE)
        if self.kokoro_cpu_power not in CPU_PROFILES: self.kokoro_cpu_power = DEFAULT_CPU_PROFILE
        self._kokoro = KokoroEngine(backend.heshbil_data_dir, backend.heshmat_data_dir)
        self._kokoro.configure(self.kokoro_model, self.kokoro_cpu_power)
        self._kokoro_broken = False
        self._preview = False
        self._voice_warning = ""
        # ocr: OcrService (OCR text + one-page-ahead background OCR); smart: SmartPauseStore.
        # Without them (or for EPUB/TXT/DOCX) the narrator behaves exactly as before.
        self.ocr, self.smart = ocr, smart
        self.speed, self.volume = 1.0, 0.8
        self._lock = threading.RLock()
        self._session = None
        self._book_id = None
        self._error = ""
        self._pdf_mode = False
        self._segmenter = None
        self._pages = []
        self._cur_page = 0
        self._start_page = 0
        self._audio_queued = False
        self._note = ""
        self._last_ocr_tick = 0.0
        # Highlight of the word being spoken (narrator_highlight.py). It only reads.
        self._highlight = None
        # Incremented on every successful seek. The UI uses it to drop stale
        # highlights (and ignores position polls that were started before the jump).
        self._seek_serial = 0
        self._sheet_ids = itertools.count(1)
        self._sheet = None
        self._carry_page, self._segment_carry = 0, ("", 0)
        try:
            self.highlight_enabled = bool(backend.get_settings().get("narrator_highlight", True))
        except Exception:
            self.highlight_enabled = True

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
            carry, carry_page = self._carry, self._carry_page
            sentences = split_complete_sentences(f"{self._carry} {self._page_text(page)}")
            self._carry = ""
            if sentences and self._next_page < self._page_count and not has_sentence_ending(sentences[-1]):
                self._carry = sentences.pop()
                self._carry_page = carry_page if carry and carry in self._carry else page
            text = " ".join(sentences)
            if has_speakable(text):
                self._segment_carry = (carry, carry_page)
                return text, page
        return None

    def is_active(self):
        with self._lock:
            return self._session is not None

    # ---- PDF narration with Smart Pause and background OCR
    def _smart_settings(self):
        return self.smart.get() if self.smart is not None else None

    def _collect_pdf(self):
        """Next page's segments: ("segments", texts, cues, page), ("pending", page) or ("end",)."""
        while self._next_page < self._page_count:
            page = self._next_page
            if self.ocr.prefetch_state(page) == "pending":
                return ("pending", page)
            self._segmenter.set_settings(self._smart_settings())
            carry, carry_page = self._segmenter.carry, self._carry_page
            segments = self._segmenter.segments_for_page(page, first_in_session=not self._audio_queued)
            kept = self._segmenter.carry
            if kept != carry:
                self._carry_page = carry_page if carry and carry in kept else page
            self._segment_carry = (carry, carry_page)
            self._next_page += 1
            if segments:
                self._audio_queued = True
                return ("segments", [t for t, _ in segments], [c for _, c in segments], page)
        return ("end",)

    def _feed_pdf(self, session):
        """Stay one page ahead of the voice. Returns True when no more text will arrive."""
        waiting = session.waiting_for_input
        para = session.current_para()
        if para is not None and para < len(self._pages):
            self._cur_page = self._pages[para]
        while True:
            if self._next_page >= self._page_count:
                if not self._audio_queued and not self._error:
                    reason = self.ocr.background_status().get("error", "")
                    self._error = "No readable text found. Scanned pages need OCR." + (f" {reason}" if reason else "")
                self._note = ""
                session.close_input()
                return True
            if self._next_page > self._cur_page + 1 and not waiting:
                return False
            try:
                result = self._collect_pdf()
            except Exception as exc:
                self._error = f"Could not read the next page: {exc}"
                session.close_input()
                return True
            if result[0] == "segments":
                first_index = len(self._pages)
                self._pages.extend([result[3]] * len(result[1]))
                self._register(first_index, result[1], result[3])
                session.append_paragraphs(result[1], cues=result[2])
                self._note, waiting = "", False
                continue
            if result[0] == "pending":
                self._note = f"Preparing page {result[1] + 1} (OCR)…" if waiting else ""
                now = time.monotonic()
                if now - self._last_ocr_tick >= 0.25:
                    self._last_ocr_tick = now
                    self.ocr.background_tick(result[1], session.buffered_seconds(), waiting,
                                             bool(session.queue.paused))
                return False
            # ("end",): the loop head closes the input on the next pass
            self._next_page = self._page_count

    def play(self, page):
        with self._lock:
            self.stop()
            self._kokoro.configure(self.kokoro_model, self.kokoro_cpu_power)
            self._kokoro_broken = False
            self._voice_warning = ""
            try:
                from narrator import LivePlayer, Narration
                with self.backend._lock:
                    if not self.backend._open_book_id:
                        return {"ok": False, "error": "Open a book first."}
                    self._book_id = self.backend._open_book_id
                    pdf = self.backend._pdf_service
                    self._page_count = pdf.page_count if pdf.is_open else len(self.backend._text_pages)
                    title = str((self.backend._open_book or {}).get("title") or "")
                    pdf_open = bool(pdf.is_open)
                self._next_page = max(0, min(int(page), self._page_count - 1))
                self._carry = ""
                self._carry_page, self._segment_carry = self._next_page, ("", 0)
                self._pdf_mode = bool(self.ocr is not None and pdf_open and self.ocr.has_book())
                paragraphs, cues = [], []
                if self._pdf_mode:
                    from smart_pause import PdfPageSegmenter
                    self._start_page = self._cur_page = self._next_page
                    self._audio_queued, self._note, self._last_ocr_tick = False, "", 0.0
                    from smart_pause_geometry import narration_page_text
                    self._segmenter = PdfPageSegmenter(
                        self._page_count,
                        lambda index: narration_page_text(
                            self.ocr, index, focus_page=self._next_page
                        ),
                        title,
                        self._smart_settings(),
                    )
                    self.ocr.begin_session()
                    first = self._collect_pdf()
                    if first[0] == "end":
                        self.ocr.end_session()
                        self._pdf_mode = False
                        return {"ok": False, "error": "No readable text found. Scanned pages need OCR."}
                    if first[0] == "segments":
                        paragraphs, cues = first[1], first[2]
                        self._pages = [first[3]] * len(paragraphs)
                    else:
                        self._pages = []        # first page is being OCRed: the session waits for it
                else:
                    first = self._next_segment()
                    if first is None:
                        return {"ok": False, "error": "No readable text found. Scanned pages need OCR."}
                    paragraphs = [first[0]]
                    self._pages = [first[1]]
                self._highlight = self._new_highlight(pdf_open)
                if paragraphs:
                    self._register(0, paragraphs, self._pages[0])
                self._preview = False
                session = Narration(
                    paragraphs, 0, self._synthesize, self._voice_id_for,
                    lambda: self.speed, player_factory=self.player_factory or LivePlayer,
                    engine_failed=self._engine_failed,
                    stream_synth=(self._stream_synthesize if self.kokoro_method == "stream" else None),
                    volume=self.volume, wait_for_more=True, segment_cues=cues)
                session.start()
            except Exception as exc:
                traceback.print_exc()  # full technical detail stays in the console
                if self._pdf_mode and self.ocr is not None:
                    self.ocr.end_session()
                    self._pdf_mode = False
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
                if self._pdf_mode:
                    if self._feed_pdf(session):
                        return
                    continue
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
                self._register(len(self._pages) - 1, [segment[0]], segment[1])
                session.append_paragraphs([segment[0]])

    # ---- highlight of the spoken word
    def _new_highlight(self, pdf_open):
        """A tracker for the session being started. Highlighting must never stop narration."""
        try:
            from narrator_highlight import HighlightTracker, PdfWords, TextWords
            if not pdf_open:
                return HighlightTracker(TextWords(self.backend._text_pages))
            with self.backend._lock:
                path = self.backend._pdf_service.path
            return HighlightTracker(PdfWords(self.backend, path, self.ocr if self._pdf_mode else None))
        except Exception:
            traceback.print_exc()
            return None

    def _register(self, first_index, texts, page):
        """Tell the highlighter which page each new segment belongs to."""
        tracker = self._highlight
        if tracker is None:
            return
        try:
            carry, carry_page = self._segment_carry
            for number, text in enumerate(texts):
                if number == 0:
                    tracker.add(first_index, text, page, carry_page, carry)
                else:
                    tracker.add(first_index + number, text, page)
            if self.highlight_enabled:
                tracker.prepare(page)
        except Exception:
            traceback.print_exc()

    def position(self):
        """Where the word being heard is. Polled by the UI several times a second, so it
        does not take the service lock (the feed thread may be busy reading the next page)."""
        session, tracker = self._session, self._highlight
        if session is None or tracker is None or session.stop_event.is_set() or session.queue.output_finished():
            return {"ok": True, "active": False, "enabled": self.highlight_enabled,
                    "seek": self._seek_serial}
        result = {"ok": True, "active": True, "enabled": self.highlight_enabled,
                  "book": str(self._book_id), "paused": bool(session.queue.paused),
                  "seek": self._seek_serial}
        if not self.highlight_enabled:
            return result
        try:
            # Read the sound card's actual playhead once so the word and its
            # within-word progress always refer to the same audio position.
            heard = session.queue.heard()
            if heard is None:
                return result
            chunk, sample = heard
            if chunk.is_silence:
                return result

            marks = chunk.marks
            if not marks:
                segment, start, end = chunk.para, None, None
                progress = 0.0
            else:
                index = bisect.bisect_right([mark[0] for mark in marks], sample) - 1
                if index < 0:
                    return result
                first, last, start, end = marks[index]
                from narrator import WORD_HOLD_SECONDS
                if sample - last > WORD_HOLD_SECONDS * session.queue.rate:
                    return result
                segment = chunk.para
                progress = (1.0 if last <= first else
                            max(0.0, min(1.0, (sample - first) / (last - first))))

            if start is None:                 # this voice sent no word timing: never guess
                result["untimed"] = True
                result["segment"] = segment
                if segment < len(self._pages):
                    result["page"] = self._pages[segment]
                return result

            found = tracker.locate(segment, start, end)
            if found:
                # The TTS engine supplies word timing, not per-character timing.
                # Interpolate within this word using the real audio playhead.
                token_text = ""
                try:
                    local_start = max(0, int(start) - int(chunk.start))
                    local_end = max(local_start, int(end) - int(chunk.start))
                    token_text = str(chunk.text or "")[local_start:local_end]
                except (TypeError, ValueError):
                    pass
                rtl = False
                for character in token_text:
                    direction = unicodedata.bidirectional(character)
                    if direction in ("R", "AL"):
                        rtl = True
                        break
                    if direction == "L":
                        break
                result.update(
                    found,
                    key=f"{segment}:{start}",
                    segment=segment,
                    progress=progress,
                    char_count=max(1, int(end) - int(start)),
                    rtl=rtl,
                )
        except Exception:
            traceback.print_exc()
        return result

    def highlight_frame(self, known_sheet=None):
        """Send geometry once, then inexpensive absolute output-clock samples.
        Re-sample AFTER page alignment. If the device crossed a chunk, or a
        seek or speed edit won the race, discard that layout and retry.
        """
        started = time.monotonic()
        session, tracker, serial = self._session, self._highlight, self._seek_serial
        if (not self.highlight_enabled or not session or not tracker
                or session.stop_event.is_set() or session.queue.output_finished()):
            return {"active": False, "seek": serial}
        q = session.queue
        result = {"active": True, "book": str(self._book_id), "seek": serial,
                  "paused": bool(q.paused)}
        with q.lock:
            snapshot = q.playback_snapshot(require_output=True)
            if not snapshot:
                return dict(result, waiting=True)
            chunk, _, _, marks = snapshot
            if chunk.is_silence:
                return dict(result, silence=True, segment=chunk.para)
            cached = self._sheet
            if cached is None or cached[0] is not marks:
                # Chunks replace their mark list on retiming. Keep references
                # only while building this sheet, never copy PCM into the UI.
                i = q.chunks.index(chunk)
                j = i
                while j and q.chunks[j-1].para == chunk.para:
                    j -= 1
                previous = [c.marks for c in q.chunks[j:i] if c.marks]
                cached = None

        if cached is None:
            layout = tracker.timed_layout(chunk.para, previous, marks)
            if layout is None:
                return dict(result, pending=True)
            cached = marks, next(self._sheet_ids), layout
        with q.lock:
            latest = q.playback_snapshot(require_output=True)
            if (session is not self._session or tracker is not self._highlight
                    or serial != self._seek_serial or not latest or latest[3] is not marks):
                return dict(result, retry=True)
            _, sample, ahead, _ = latest
            self._sheet = cached
            result.update(sheet=cached[1], sample=sample, rate=q.rate, ahead=ahead,
                          paused=bool(q.paused), work_ms=(time.monotonic() - started) * 1000)
        if known_sheet != cached[1]:
            result["layout"] = cached[2]
        return result

    def set_highlight(self, enabled=None):
        """Read (``None``) or change the Highlight switch. Playback is not touched."""
        if enabled is not None:
            self.backend.save_setting("narrator_highlight", bool(enabled))
            self.highlight_enabled = bool(enabled)
        return {"ok": True, "enabled": self.highlight_enabled}

    def toggle_pause(self):
        with self._lock:
            if self._session:
                self._session.set_paused(not self._session.queue.paused)
            return self.status()

    def seek(self, seconds):
        """Move the active narration by ``seconds`` (negative goes back).

        Like Heshbil's 7-second buttons, this moves inside the audio that is
        already prepared (or still kept in history) and reports how far it
        actually moved. The highlight serial changes so the UI discards
        highlights from before the jump and follows the new play position.
        """
        try:
            seconds = float(seconds)
            if not math.isfinite(seconds):
                raise ValueError
        except (TypeError, ValueError):
            return {"ok": False, "state": "stopped", "error": "Invalid seek amount."}
        with self._lock:
            session = self._session
            if session is None:
                return {"ok": False, "state": "stopped",
                        "error": "Start playback before using the 7-second seek buttons."}
            with session.queue.lock:
                moved = float(session.seek(seconds))
                if abs(moved) > 1e-6:
                    self._seek_serial += 1
            result = self.status()
            result.update({"moved": round(moved, 2), "requested": seconds,
                           "seek": self._seek_serial})
            return result

    def stop(self):
        with self._lock:
            session, self._session = self._session, None
            self._highlight = None
            self._sheet = None
            self._error = ""
            self._preview = False
            self._note = ""
            if self._pdf_mode and self.ocr is not None:
                self._pdf_mode = False
                self.ocr.end_session()
            if session:
                session.stop()
            return {"ok": True, "state": "stopped"}

    def _voice_id_for(self, text):
        if is_persian(text): return VOICES["fa"]
        choice = VOICE_BY_KEY.get(self.voice_key, VOICE_BY_KEY["edge_guy"])
        if choice["engine"] == "kokoro" and not self._kokoro_broken:
            return f"kokoro:{choice['voice']}:{choice['lang']}"
        return VOICES["en"]

    def _synthesize(self, text, voice_id, speed):
        if str(voice_id).startswith("kokoro:"):
            _tag, voice, lang = str(voice_id).split(":", 2)
            return self._kokoro.synthesize(text, voice, speed, lang, timed=True)
        return self.synth(text, voice_id, speed)

    def _stream_synthesize(self, text, voice_id, speed):
        if not str(voice_id).startswith("kokoro:"):
            raise RuntimeError("Kokoro streaming was requested for a non-Kokoro voice.")
        _tag, voice, lang = str(voice_id).split(":", 2)
        yield from self._kokoro.synthesize_stream(text, voice, speed, lang, timed=True)

    def _engine_failed(self, exc, voice_id):
        if str(voice_id).startswith("kokoro:"):
            self._kokoro_broken = True
            self._voice_warning = f"Kokoro failed, so Classic Guy is reading instead. {exc}"
            return True
        return False

    def voice_settings(self):
        return {"ok": True, "voices": VOICE_CHOICES, "voice_key": self.voice_key,
                "kokoro_method": self.kokoro_method, "kokoro_model": self.kokoro_model,
                "kokoro_cpu_power": self.kokoro_cpu_power, "kokoro": self._kokoro.status(),
                "persian_voice": "Farid · fa-IR-FaridNeural"}

    def preview_voice(self):
        """Speak a sample with exactly the selected settings. A failure is reported,
        never covered up by another voice."""
        with self._lock:
            self.stop()
            self._kokoro.configure(self.kokoro_model, self.kokoro_cpu_power)
            try:
                from narrator import LivePlayer, Narration
                self._kokoro_broken = False
                self._voice_warning = ""
                self._page_count = 1
                self._pages = [0]
                self._pdf_mode = False
                name = VOICE_BY_KEY.get(self.voice_key, VOICE_BY_KEY["edge_guy"])["name"]
                session = Narration(
                    [f"Hello, this is {name}. This is a preview of the selected voice, "
                     "using your current settings."], 0,
                    self._synthesize, self._voice_id_for, lambda: self.speed,
                    player_factory=self.player_factory or LivePlayer,
                    stream_synth=(self._stream_synthesize if self.kokoro_method == "stream" else None),
                    volume=self.volume, wait_for_more=False)
                session.start()
                self._session = session
                self._preview = True
                return self.status()
            except Exception as exc:
                traceback.print_exc()
                return {"ok": False, "error": start_error_message(exc)}

    def download_voice_files(self):
        self._kokoro.configure(self.kokoro_model, self.kokoro_cpu_power)
        self._kokoro.start_download()
        return self.voice_settings()

    def shutdown_voice_engine(self):
        self._kokoro.shutdown()
        return {"ok": True}

    def set_option(self, name, value):
        with self._lock:
            if name == "speed":
                self.speed = max(0.5, min(2.0, float(value)))
                if self._session:
                    self._session.set_speed(self.speed)
            elif name == "volume":
                self.volume = max(0.0, min(1.0, float(value)))
                if self._session: self._session.set_volume(self.volume)
            elif name == "voice":
                key = str(value)
                if key not in VOICE_BY_KEY: return {"ok": False, "error": "Unknown voice selection."}
                self.voice_key = key; self._kokoro_broken = False
                self.backend.save_setting("voice_key", key)
            elif name == "engine_mode":
                mode = str(value)
                if mode not in ("standard", "streaming"): return {"ok": False, "error": "Unknown generation mode."}
                self.kokoro_method = "stream" if mode == "streaming" else "engine"
                self.backend.save_setting("kokoro_method", self.kokoro_method)
            elif name == "model_quality":
                quality = str(value)
                if quality not in ("standard", "light"): return {"ok": False, "error": "Unknown model quality."}
                self.kokoro_model = quality
                self._kokoro.configure(quality=quality)
                self.backend.save_setting("kokoro_model", quality)
            elif name == "cpu_power":
                profile = str(value)
                if profile not in CPU_PROFILES: return {"ok": False, "error": "Unknown CPU profile."}
                self.kokoro_cpu_power = profile
                self._kokoro.configure(profile=profile)
                self.backend.save_setting("kokoro_cpu_power", profile)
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
            if para is not None and para < len(self._pages):
                page = self._pages[para]
            else:
                page = self._cur_page if self._pdf_mode else (self._pages[0] if self._pages else 0)
            result = {"ok": True, "state": state, "page": page, "page_count": self._page_count}
            if self._pdf_mode:
                result["note"] = self._note
                result["ocr"] = self.ocr.background_status()
            if self._preview:
                result["preview"] = True
            if self._voice_warning:
                result["warning"] = self._voice_warning
            return result


class NarratorApiMixin:
    """pywebview methods; narration stops on book switch and window close."""

    def __init__(self, backend):
        super().__init__(backend)
        # The OCR and Smart Pause mixins (when present) are initialised first (see main.py).
        self._narrator = NarratorService(backend, ocr=getattr(self, "_ocr", None),
                                         smart=getattr(self, "_smart", None))

    def narrator_play(self, page): return self._narrator.play(page)
    def narrator_toggle_pause(self): return self._narrator.toggle_pause()
    def narrator_seek(self, seconds): return self._narrator.seek(seconds)
    def narrator_stop(self): return self._narrator.stop()
    def narrator_set(self, name, value): return self._narrator.set_option(name, value)
    def narrator_status(self): return self._narrator.status()
    def narrator_frame(self, known_sheet=None): return self._narrator.highlight_frame(known_sheet)
    def narrator_position(self): return self._narrator.position()
    def narrator_highlight(self, enabled=None): return self._narrator.set_highlight(enabled)
    def narrator_voice_settings(self): return self._narrator.voice_settings()
    def narrator_preview_voice(self): return self._narrator.preview_voice()
    def narrator_shutdown_voice_engine(self): return self._narrator.shutdown_voice_engine()
    def narrator_download_voices(self): return self._narrator.download_voice_files()

    def open_book(self, book_id):
        if str(book_id) != self._backend._open_book_id:
            self._narrator.stop()
        return super().open_book(book_id)

    def close_window(self):
        self._narrator.stop()
        return super().close_window()
