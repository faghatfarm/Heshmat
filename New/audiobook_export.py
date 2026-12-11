"""Heshbil Reader - Export Audiobook (engine; no window code in this file).

How it works
  The book's text is prepared with the SAME functions live narration uses (the PDF page
  texts including OCR and hand-corrected pages, the segment/cue builder, the chapter list),
  then the SAME narration producer (narrator.Narration) makes the audio: sentence
  splitting, Smart Reading pauses, voice routing, Edge padding trim. The only difference is
  that the audio goes to a file writer instead of the sound card.

  * Smart Reading settings used here are a separate set (see load_export_settings); the
    live reading settings are never read or written by this module.
  * Output is written to "<name>.part" and renamed only when everything succeeded, so a
    cancelled or failed export never looks like a finished audiobook.
  * Nothing here modifies the book, the PDF/EPUB/DOCX/TXT file, the OCR caches or the library.
"""
import bisect
import os
import queue
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import time
import wave
from dataclasses import dataclass, field

import numpy as np

from narrator import Narration, SAMPLE_RATE, normalize_text

EXPORT_SETTINGS_KEY = "export_audiobook"
FORMAT_MP3, FORMAT_WAV = "mp3", "wav"
FORMAT_LABELS = {FORMAT_MP3: "MP3 \u2013 128 kbps", FORMAT_WAV: "WAV \u2013 Uncompressed PCM"}
MP3_BITRATE_KBPS = 128
MODE_ENTIRE, MODE_PAGES, MODE_CHAPTERS = "entire", "pages", "chapters"
WAV_MAX_BYTES = 0xFFFFFFFF - 4096 - 1_000_000          # RIFF stores sizes in 32 bits
CHARS_PER_SECOND = 14.5                                  # typical speech rate, for the time estimate only

SMART_DEFAULTS = {            # the same starting values live Smart Reading has
    "enabled": True,
    "paragraph_pause": 0.7,
    "heading_pause": 0.7,
    "unmarked_pause": 0.6,
    "long_pause": 0.8,
    "long_paragraph_chars": 600,
}
PAUSE_FIELDS = (("paragraph_pause", "Pause between paragraphs"),
                ("heading_pause", "Pause before and after headings"),
                ("unmarked_pause", "Pause after lines without ending punctuation (lists, titles, captions)"),
                ("long_pause", "Pause after long paragraphs"))
PAUSE_MIN, PAUSE_MAX = 0.0, 3.0
CHARS_MIN, CHARS_MAX = 150, 5000


class ExportError(Exception):
    """A problem the user should read (shown in the window)."""


class ExportCancelled(Exception):
    pass


# ----------------------------------------------------------------------------- settings
def _clamp_pause(value, default):
    try:
        return round(max(PAUSE_MIN, min(PAUSE_MAX, float(value))), 1)
    except (TypeError, ValueError):
        return default


def _clamp_chars(value, default):
    try:
        return max(CHARS_MIN, min(CHARS_MAX, int(float(value))))
    except (TypeError, ValueError):
        return default


def clean_smart_values(raw):
    """A complete, valid set of export Smart Reading values from whatever was saved."""
    raw = raw if isinstance(raw, dict) else {}
    out = {"enabled": bool(raw.get("enabled", SMART_DEFAULTS["enabled"]))}
    for key in ("paragraph_pause", "heading_pause", "unmarked_pause", "long_pause"):
        out[key] = _clamp_pause(raw.get(key, SMART_DEFAULTS[key]), SMART_DEFAULTS[key])
    out["long_paragraph_chars"] = _clamp_chars(raw.get("long_paragraph_chars", SMART_DEFAULTS["long_paragraph_chars"]),
                                               SMART_DEFAULTS["long_paragraph_chars"])
    return out


def load_export_settings(settings):
    """The saved export preferences (format, voice, folder, Smart Reading), validated.
    Lives under its own key, so it can never touch the live-reading settings."""
    raw = (settings or {}).get(EXPORT_SETTINGS_KEY)
    raw = raw if isinstance(raw, dict) else {}
    fmt = raw.get("format") if raw.get("format") in FORMAT_LABELS else FORMAT_MP3
    voice = raw.get("voice") if isinstance(raw.get("voice"), str) and raw.get("voice") else None
    folder = raw.get("folder") if isinstance(raw.get("folder"), str) else ""
    try:
        volume = max(0, min(100, int(round(float(raw.get("volume", 100))))))
    except (TypeError, ValueError):
        volume = 100
    return {"format": fmt, "voice": voice, "folder": folder,
            "volume": volume, "smart": clean_smart_values(raw.get("smart"))}


def save_export_settings(settings, values):
    """Store export preferences under EXPORT_SETTINGS_KEY only. Returns True when changed."""
    clean = load_export_settings({EXPORT_SETTINGS_KEY: values})
    changed = (settings.get(EXPORT_SETTINGS_KEY) != clean)
    settings[EXPORT_SETTINGS_KEY] = clean
    return changed


def parse_smart_form(enabled, pauses, chars):
    """Validate what the user typed. -> clean values; raises ValueError with a readable message."""
    out = {"enabled": bool(enabled)}
    for key, label in PAUSE_FIELDS:
        text = str(pauses.get(key, "")).strip().replace(",", ".")
        try:
            value = float(text)
        except ValueError:
            raise ValueError(f"'{label}': please enter a number of seconds (for example 0.5).")
        if not (PAUSE_MIN <= value <= PAUSE_MAX):
            raise ValueError(f"'{label}': use a value from {PAUSE_MIN:g} to {PAUSE_MAX:g} seconds.")
        out[key] = round(value, 1)
    try:
        number = int(float(str(chars).strip()))
    except ValueError:
        raise ValueError("Long-paragraph threshold: please enter a whole number of characters.")
    if not (CHARS_MIN <= number <= CHARS_MAX):
        raise ValueError(f"Long-paragraph threshold: use a value from {CHARS_MIN} to {CHARS_MAX} characters.")
    out["long_paragraph_chars"] = number
    return out


def default_file_name(title, fmt):
    """A safe default file name from the book title."""
    bad = '<>:"/\\|?*\x00'
    name = "".join("_" if (ch in bad or ord(ch) < 32) else ch for ch in str(title or "Audiobook")).strip(" .")
    name = " ".join(name.split()) or "Audiobook"
    return f"{name[:120]}.{fmt}"


# ----------------------------------------------------------------------------- selection
@dataclass
class Selection:
    mode: str = MODE_ENTIRE
    page_from: int = 1            # 1-based, inclusive (Page Range)
    page_to: int = 1
    chapter_from: int = 0         # index into the book's TOC list (Chapter Selection)
    chapter_to: int = 0


def _chapter_bounds(toc, start_i, end_i):
    """-> (start_target, boundary_target or None). The chosen chapters run from the start of
    `start_i` up to (not including) the first following entry that is NOT part of `end_i`:
    the next entry of the same or a higher level. Sub-chapters of the last chosen chapter
    are therefore included, and the book's own order is respected."""
    if not toc:
        raise ValueError("This book has no usable table of contents. Choose Entire Book or Page Range.")
    if not (0 <= start_i < len(toc)) or not (0 <= end_i < len(toc)):
        raise ValueError("Please choose both a starting and an ending chapter.")
    if start_i > end_i:
        raise ValueError("The ending chapter comes before the starting chapter. Please swap them.")
    start_target = int(toc[start_i][2])
    level = int(toc[end_i][3])
    for k in range(end_i + 1, len(toc)):
        if int(toc[k][3]) <= level and int(toc[k][2]) >= start_target:
            return start_target, int(toc[k][2])
    return start_target, None


def resolve_pdf_span(selection, total_pages, toc):
    """-> (first_page, last_page): 0-based, inclusive, in the book's own page numbers."""
    if selection.mode == MODE_PAGES:
        first, last = int(selection.page_from), int(selection.page_to)
        if not (1 <= first <= total_pages) or not (1 <= last <= total_pages):
            raise ValueError(f"Pages must be between 1 and {total_pages}.")
        if first > last:
            raise ValueError("The first page is after the last page.")
        return first - 1, last - 1
    if selection.mode == MODE_CHAPTERS:
        start, boundary = _chapter_bounds(toc, int(selection.chapter_from), int(selection.chapter_to))
        last = total_pages - 1 if boundary is None else max(start, boundary - 1)
        return max(0, start), min(total_pages - 1, last)
    return 0, total_pages - 1


def resolve_text_span(selection, paragraph_count, page_starts, toc):
    """-> (first_paragraph, last_paragraph_exclusive) of a text book."""
    if selection.mode == MODE_PAGES:
        pages = max(1, len(page_starts))
        first, last = int(selection.page_from), int(selection.page_to)
        if not (1 <= first <= pages) or not (1 <= last <= pages):
            raise ValueError(f"Pages must be between 1 and {pages}.")
        if first > last:
            raise ValueError("The first page is after the last page.")
        end = page_starts[last] if last < len(page_starts) else paragraph_count
        return page_starts[first - 1], end
    if selection.mode == MODE_CHAPTERS:
        start, boundary = _chapter_bounds(toc, int(selection.chapter_from), int(selection.chapter_to))
        return start, paragraph_count if boundary is None else boundary
    return 0, paragraph_count


# ----------------------------------------------------------------------------- plan
@dataclass
class ExportPlan:
    kind: str
    paragraphs: list
    cues: list
    pages: list                    # 0-based page of every paragraph (the book's own page numbering)
    first_page: int
    last_page: int
    missing_pages: list = field(default_factory=list)   # PDF pages in range that have no text (need OCR)
    total_chars: int = 0

    @property
    def paragraph_count(self):
        return len(self.paragraphs)

    @property
    def pause_seconds(self):
        return sum(float((c or {}).get("pause_before", 0) or 0) + float((c or {}).get("pause_after", 0) or 0)
                   for c in self.cues)


def estimate_seconds(plan):
    return plan.total_chars / CHARS_PER_SECOND + plan.pause_seconds


def format_duration(seconds):
    seconds = int(max(0, round(seconds)))
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    return f"{h} h {m:02d} min" if h else (f"{m} min {s:02d} s" if m else f"{s} s")


def plan_pdf(page_texts, total_pages, toc, selection, build_segments, retitle=None, smart=None):
    """Text of the chosen PDF pages, ready for narration.

    `build_segments(items, smart)` is the app's segment builder (the one live narration uses),
    run over the WHOLE book so repeated running titles are suppressed exactly as in live reading;
    only then the chosen pages are kept."""
    smart = clean_smart_values(smart)
    first, last = resolve_pdf_span(selection, total_pages, toc)
    items = sorted((int(p), str(t)) for p, t in (page_texts or {}).items() if str(t).strip())
    with_text = {p for p, _t in items}
    if retitle is not None:
        items = retitle(items)
    paragraphs, pages, cues = build_segments(items, smart)
    keep = [i for i, p in enumerate(pages) if first <= int(p) <= last]
    chosen = [paragraphs[i] for i in keep]
    return ExportPlan(
        kind="pdf", paragraphs=chosen, cues=[dict(cues[i] or {}) if i < len(cues) else {} for i in keep],
        pages=[int(pages[i]) for i in keep], first_page=first, last_page=last,
        missing_pages=[p for p in range(first, last + 1) if p not in with_text],
        total_chars=sum(len(p) for p in chosen))


def plan_text(paragraphs, page_starts, toc, selection, build_segments, smart=None):
    """EPUB / DOCX / TXT: the chosen paragraphs, optionally with Smart Reading pauses added by
    the same cue builder (live reading of these formats adds no pauses)."""
    smart = clean_smart_values(smart)
    first, last = resolve_text_span(selection, len(paragraphs), page_starts, toc)
    chosen = [str(p) for p in paragraphs[first:last] if str(p).strip()]
    index_of = []                                       # page number of each chosen paragraph
    for i, p in enumerate(paragraphs[first:last], start=first):
        if str(p).strip():
            index_of.append(max(0, bisect.bisect_right(page_starts, i) - 1))
    first_page = index_of[0] if index_of else 0
    last_page = index_of[-1] if index_of else 0
    if not smart["enabled"] or not chosen:
        return ExportPlan("text", chosen, [{} for _ in chosen], index_of, first_page, last_page,
                          total_chars=sum(len(p) for p in chosen))
    items, bucket, current = [], [], None
    for text, page in zip(chosen, index_of):
        if current is not None and page != current:
            items.append((current, "\n\n".join(bucket)))
            bucket = []
        current = page
        bucket.append(text)
    if bucket:
        items.append((current, "\n\n".join(bucket)))
    built, pages, cues = build_segments(items, smart)
    return ExportPlan("text", list(built), [dict(c or {}) for c in cues], [int(p) for p in pages],
                      first_page, last_page, total_chars=sum(len(p) for p in built))


def chapter_label_for(toc, kind, page_starts=None):
    """-> function(page) giving the title of the TOC entry the page belongs to (or None)."""
    entries = []
    for title, _k, target, _lvl in toc or []:
        page = int(target) if kind == "pdf" else max(0, bisect.bisect_right(page_starts or [0], int(target)) - 1)
        entries.append((page, str(title)))
    entries.sort(key=lambda e: e[0])
    pages = [e[0] for e in entries]

    def label(page):
        i = bisect.bisect_right(pages, int(page)) - 1
        return entries[i][1] if i >= 0 else None
    return label


def count_matching(paragraphs, predicate):
    return sum(1 for p in paragraphs if predicate(p))


# ----------------------------------------------------------------------------- MP3 helpers
_MPEG1_L3 = [0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320]
_MPEG2_L3 = [0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160]
_SAMPLE_RATES = {3: (44100, 48000, 32000), 2: (22050, 24000, 16000), 0: (11025, 12000, 8000)}


def mp3_frames(path, max_frames=400, max_bytes=4_000_000):
    """[(bitrate_kbps, sample_rate)] of the first MPEG audio frames of a file (Layer III only)."""
    with open(path, "rb") as handle:
        data = handle.read(max_bytes)
    pos = 0
    if data[:3] == b"ID3" and len(data) >= 10:
        size = (data[6] << 21) | (data[7] << 14) | (data[8] << 7) | data[9]
        pos = 10 + size
    frames = []
    while len(frames) < max_frames and pos + 4 <= len(data):
        b1, b2 = data[pos + 1], data[pos + 2]
        if data[pos] == 0xFF and (b1 & 0xE0) == 0xE0:
            version, layer = (b1 >> 3) & 3, (b1 >> 1) & 3
            br_index, sr_index, padding = (b2 >> 4) & 15, (b2 >> 2) & 3, (b2 >> 1) & 1
            if version != 1 and layer == 1 and br_index not in (0, 15) and sr_index != 3:
                kbps = (_MPEG1_L3 if version == 3 else _MPEG2_L3)[br_index]
                rate = _SAMPLE_RATES[version][sr_index]
                length = (144 if version == 3 else 72) * kbps * 1000 // rate + padding
                if not any(tag in data[pos + 4:pos + 4 + 48] for tag in (b"Xing", b"Info")):   # not the tag frame
                    frames.append((kbps, rate))
                pos += max(length, 4)
                continue
        pos += 1
    return frames


def mp3_bitrate_kbps(path):
    """-> (kbps, is_constant) read from the file itself, or None if no MP3 frame was found."""
    frames = mp3_frames(path)
    if not frames:
        return None
    rates = {f[0] for f in frames}
    return frames[0][0], len(rates) == 1


def to_pcm16(samples):
    return (np.clip(np.asarray(samples, dtype=np.float32), -1.0, 1.0) * 32767.0).astype("<i2").tobytes()


# ----------------------------------------------------------------------------- writers
class WavWriter:
    """Uncompressed 16-bit PCM, mono, written straight to disk (no big buffers in memory)."""
    def __init__(self, path, rate=SAMPLE_RATE):
        self.path, self.bytes = path, 0
        self._wav = wave.open(path, "wb")
        self._wav.setnchannels(1)
        self._wav.setsampwidth(2)
        self._wav.setframerate(int(rate))

    def write(self, pcm16):
        if self.bytes + len(pcm16) > WAV_MAX_BYTES:
            raise ExportError("A WAV file cannot be larger than 4 GB. Choose MP3, or export fewer pages "
                              "or chapters.")
        self._wav.writeframes(pcm16)
        self.bytes += len(pcm16)

    def close(self):
        self._wav.close()

    def abort(self):
        try:
            self._wav.close()
        except Exception:
            pass


class _LameencBackend:
    name = "lameenc"

    @staticmethod
    def available():
        try:
            import lameenc  # noqa: F401
            return True
        except Exception:
            return False

    def __init__(self, path, rate):
        import lameenc
        encoder = lameenc.Encoder()
        encoder.set_bit_rate(MP3_BITRATE_KBPS)
        encoder.set_in_sample_rate(int(rate))
        encoder.set_channels(1)
        encoder.set_quality(2)
        self._encoder, self._file = encoder, open(path, "wb")

    def write(self, pcm16):
        data = self._encoder.encode(pcm16)
        if data:
            self._file.write(bytes(data))

    def close(self):
        self._file.write(bytes(self._encoder.flush()))
        self._file.close()

    def abort(self):
        try:
            self._file.close()
        except Exception:
            pass


class _SoundfileBackend:
    """libsndfile's MP3 writer. Its bitrate is chosen with a 'compression level', so the level
    that gives exactly 128 kbps constant bitrate is FOUND BY TESTING (and read back from the
    frame headers) instead of being assumed."""
    name = "soundfile"
    _levels = {}

    @staticmethod
    def available():
        try:
            import soundfile as sf
            return "MP3" in sf.available_formats()
        except Exception:
            return False

    @classmethod
    def _open(cls, path, rate, level):
        import soundfile as sf
        handle = sf.SoundFile(path, "w", samplerate=int(rate), channels=1, format="MP3", subtype="MPEG_LAYER_III")
        try:
            handle.bitrate_mode = "CONSTANT"
        except Exception:
            pass
        if level is not None:
            try:
                handle.compression_level = level
            except Exception:
                pass
        return handle

    @classmethod
    def calibrate(cls, rate):
        """-> (found, level). Probes a few seconds of sound at several levels."""
        if rate in cls._levels:
            return cls._levels[rate]
        t = np.arange(rate * 3) / rate
        probe = (np.sin(2 * np.pi * 220 * t) * 0.3 + np.random.default_rng(1).normal(0, 0.05, t.size)).astype(np.float32)
        pcm = to_pcm16(probe)
        found = (False, None)
        for level in (None, 0.0, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 1.0):
            tmp = tempfile.NamedTemporaryFile(suffix=".mp3", delete=False)
            tmp.close()
            try:
                handle = cls._open(tmp.name, rate, level)
                handle.write(np.frombuffer(pcm, dtype="<i2"))
                handle.close()
                info = mp3_bitrate_kbps(tmp.name)
                if info and info[0] == MP3_BITRATE_KBPS and info[1]:
                    found = (True, level)
                    break
            except Exception:
                continue
            finally:
                try:
                    os.unlink(tmp.name)
                except OSError:
                    pass
        cls._levels[rate] = found
        return found

    def __init__(self, path, rate):
        found, level = self.calibrate(int(rate))
        if not found:
            raise ExportError("This computer's MP3 writer cannot make exactly 128 kbps files.")
        self._handle = self._open(path, rate, level)

    def write(self, pcm16):
        self._handle.write(np.frombuffer(pcm16, dtype="<i2"))

    def close(self):
        self._handle.close()

    def abort(self):
        try:
            self._handle.close()
        except Exception:
            pass


class _FfmpegBackend:
    name = "ffmpeg"

    @staticmethod
    def available():
        return shutil.which("ffmpeg") is not None

    def __init__(self, path, rate):
        command = [shutil.which("ffmpeg"), "-y", "-loglevel", "error", "-f", "s16le", "-ar", str(int(rate)), "-ac", "1",
                   "-i", "pipe:0", "-codec:a", "libmp3lame", "-b:a", f"{MP3_BITRATE_KBPS}k", "-f", "mp3", path]
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        self._process = subprocess.Popen(command, stdin=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=flags)

    def write(self, pcm16):
        try:
            self._process.stdin.write(pcm16)
        except (BrokenPipeError, OSError):
            raise ExportError("The MP3 encoder stopped unexpectedly.")

    def close(self):
        try:
            self._process.stdin.close()
        except Exception:
            pass
        error = (self._process.stderr.read() or b"").decode("utf-8", "replace").strip()
        code = self._process.wait()
        self._process.stderr.close()
        if code != 0:
            raise ExportError(f"The MP3 encoder reported an error: {error[-300:]}")

    def abort(self):
        for pipe in (self._process.stdin,):
            try:
                pipe.close()
            except Exception:
                pass
        try:
            self._process.kill()
            self._process.wait(timeout=5)
        except Exception:
            pass
        try:
            self._process.stderr.close()
        except Exception:
            pass


MP3_BACKENDS = (_LameencBackend, _SoundfileBackend, _FfmpegBackend)


def pick_mp3_backend(backends=None):
    """First MP3 writer that is installed (and, for soundfile, proven to give 128 kbps) or None."""
    for backend in (backends or MP3_BACKENDS):
        try:
            if not backend.available():
                continue
            if backend is _SoundfileBackend and not backend.calibrate(SAMPLE_RATE)[0]:
                continue
            return backend
        except Exception:
            continue
    return None


def mp3_support_message(backends=None):
    backend = pick_mp3_backend(backends)
    if backend is not None:
        return True, f"MP3 128 kbps is ready (encoder: {backend.name})."
    return False, ("MP3 export needs an MP3 encoder and none was found. Choose WAV, or double-click "
                   "INSTALL_MP3_SUPPORT.bat in the Heshbil folder (it installs the small 'lameenc' package).")


# ----------------------------------------------------------------------------- runner
class _NullPlayer:
    """Stands in for the sound card: export makes no sound."""
    def __init__(self, _queue=None):
        pass

    def start(self):
        pass

    def stop(self):
        pass


@dataclass
class Progress:
    fraction: float
    page: int
    page_label: str
    chapter: object
    seconds: float


@dataclass
class ExportResult:
    path: str
    fmt: str
    seconds: float
    size_bytes: int
    first_page: int
    last_page: int
    missing_pages: list
    encoder: str = ""
    bitrate_note: str = ""


class _Sink:
    """Takes the place of the sound-card queue: gets every chunk the narration engine makes,
    in reading order, and writes it to the file."""
    resume_seconds = 3.0

    def __init__(self, writer, plan, cancel, progress, chapter_of, volume=1.0):
        self.writer, self.plan, self.cancel, self.progress, self.chapter_of = writer, plan, cancel, progress, chapter_of
        self.paused = False
        self.finished = False
        try:
            self.volume = max(0.0, min(1.0, float(volume)))
        except (TypeError, ValueError):
            self.volume = 1.0
        self.samples_written = 0
        self.prefix, running = [], 0
        for p in plan.paragraphs:
            self.prefix.append(running)
            running += max(1, len(p))
        self.total = max(1, running)
        self._last_report = 0.0
        self._last_fraction = -1.0

    def buffered_seconds(self):
        return 0.0

    def add(self, chunk):
        if self.cancel.is_set():
            raise ExportCancelled()
        samples = np.asarray(chunk.samples, dtype=np.float32)
        if len(samples):
            # Apply export gain to the generated samples before PCM conversion.
            # to_pcm16 performs the final [-1, 1] clipping for safe WAV/MP3 input.
            if self.volume != 1.0:
                samples = samples * self.volume
            self.writer.write(to_pcm16(samples))
            self.samples_written += len(samples)
        if self.progress is not None and not chunk.is_silence:
            para = min(int(chunk.para), len(self.plan.paragraphs) - 1)
            done = self.prefix[para] + min(len(self.plan.paragraphs[para]), int(chunk.start) + int(chunk.length))
            fraction = min(0.999, done / self.total)
            now = time.monotonic()
            if fraction - self._last_fraction >= 0.001 or now - self._last_report >= 0.5:
                self._last_fraction, self._last_report = fraction, now
                page = self.plan.pages[para] if para < len(self.plan.pages) else 0
                self.progress(Progress(fraction, page, f"Page {page + 1}", self.chapter_of(page) if self.chapter_of else None,
                                       self.samples_written / SAMPLE_RATE))

    def mark_done(self):
        self.finished = True

    def retarget(self, *_args, **_kwargs):
        pass


def resilient(synth, cancel, delays=(2.0, 6.0)):
    """A long export must survive a short network hiccup: retry a failed piece, then give up."""
    def call(text, voice_id, speed):
        last = None
        for attempt in range(len(delays) + 1):
            try:
                return synth(text, voice_id, speed)
            except Exception as exc:
                if exc.__class__.__name__ == "SpeechSkip":
                    raise
                last = exc
                if attempt >= len(delays) or cancel.is_set():
                    raise
                cancel.wait(delays[attempt])
        raise last
    return call


def run_export(plan, out_path, fmt, voice_for, synth, stream_synth=None, progress=None, cancel=None,
               chapter_of=None, mp3_backends=None, retry_delays=(2.0, 6.0), status=None, volume=1.0):
    """Make the audiobook. Blocking: call it from a background thread.

    Returns ExportResult. Raises ExportCancelled / ExportError. In every failure case the
    partial file is removed, and the finished file only appears (renamed) at the very end."""
    cancel = cancel or threading.Event()
    if not plan.paragraphs or plan.total_chars <= 0:
        raise ExportError("There is no readable text in the chosen part of the book.")
    if fmt not in FORMAT_LABELS:
        raise ExportError("Unknown audio format.")
    folder = os.path.dirname(os.path.abspath(out_path)) or "."
    if not os.path.isdir(folder):
        raise ExportError(f"The folder does not exist: {folder}")
    part = out_path + ".part"
    encoder_name = "wave"
    writer = None
    try:
        if status is not None:
            status("Preparing the audio file…")
        if fmt == FORMAT_WAV:
            writer = WavWriter(part, SAMPLE_RATE)
        else:
            backend = pick_mp3_backend(mp3_backends)
            if backend is None:
                raise ExportError(mp3_support_message(mp3_backends)[1])
            encoder_name = backend.name
            writer = _Mp3Writer(backend, part, SAMPLE_RATE)
        sink = _Sink(writer, plan, cancel, progress, chapter_of, volume=volume)
        if status is not None:
            status("Generating speech and writing the audiobook…")
        narration = Narration(plan.paragraphs, 0, resilient(synth, cancel, retry_delays), voice_for, lambda: 1.0,
                              player_factory=_NullPlayer, engine_failed=None, stream_synth=stream_synth,
                              volume=1.0, wait_for_more=False, segment_cues=plan.cues)
        narration.queue = sink                    # the file replaces the sound card
        narration.start()
        while narration._producer.is_alive():
            narration._producer.join(0.2)
            if cancel.is_set():
                narration.stop()
        narration._producer.join()
        if cancel.is_set():
            raise ExportCancelled()
        if narration.error:
            raise ExportError(narration.error)
        if sink.samples_written <= 0:
            raise ExportError("No audio was produced. The chosen text has nothing that can be spoken.")
        if status is not None:
            status("Finalizing the audio file…")
        writer.close()
        writer = None
        bitrate_note = ""
        if fmt == FORMAT_MP3:
            if status is not None:
                status("Checking the MP3 file…")
            info = mp3_bitrate_kbps(part)
            if info is None:
                raise ExportError("The MP3 file could not be verified. Nothing was saved.")
            if info[0] != MP3_BITRATE_KBPS or not info[1]:
                raise ExportError(f"The MP3 encoder produced {info[0]} kbps instead of {MP3_BITRATE_KBPS} kbps. "
                                  "Nothing was saved.")
            bitrate_note = f"{info[0]} kbps constant bitrate (checked in the file)"
        size = os.path.getsize(part)
        if status is not None:
            status("Saving the completed audiobook…")
        os.replace(part, out_path)               # only now does the audiobook appear
        if progress is not None:
            progress(Progress(1.0, plan.last_page, f"Page {plan.last_page + 1}", None, sink.samples_written / SAMPLE_RATE))
        return ExportResult(out_path, fmt, sink.samples_written / SAMPLE_RATE, size, plan.first_page, plan.last_page,
                            list(plan.missing_pages), encoder_name, bitrate_note)
    except BaseException:
        if writer is not None:
            writer.abort()
        _remove(part)
        raise


class _Mp3Writer:
    """Thin adapter so the runner treats WAV and MP3 writers the same."""
    def __init__(self, backend, path, rate):
        self._backend = backend(path, rate)

    def write(self, pcm16):
        self._backend.write(pcm16)

    def close(self):
        self._backend.close()

    def abort(self):
        self._backend.abort()


def _remove(path):
    for _ in range(5):
        try:
            if os.path.exists(path):
                os.unlink(path)
            return
        except OSError:
            time.sleep(0.1)


# ----------------------------------------------------------------------------- controller (no Tk)
class ExportJob:
    """Runs run_export on a background thread and hands progress/status to the window through a queue."""
    def __init__(self, plan, out_path, fmt, engine, chapter_of=None, mp3_backends=None,
                 retry_delays=(2.0, 6.0), volume=1.0):
        self.events = queue.Queue()
        self.cancel = threading.Event()
        self.result = None
        self.error = None
        self.cancelled = False
        self.finished = threading.Event()
        self._args = (plan, out_path, fmt, engine, chapter_of, mp3_backends, retry_delays, volume)
        self._thread = threading.Thread(target=self._work, daemon=True)

    def start(self):
        self._thread.start()

    def _work(self):
        plan, out_path, fmt, engine, chapter_of, backends, delays, volume = self._args
        try:
            self.result = run_export(plan, out_path, fmt, engine.voice_for, engine.synth, engine.stream_synth,
                                     progress=lambda p: self.events.put(("progress", p)), cancel=self.cancel,
                                     chapter_of=chapter_of, mp3_backends=backends, retry_delays=delays,
                                     status=lambda message: self.events.put(("status", str(message))),
                                     volume=volume)
            self.events.put(("done", self.result))
        except ExportCancelled:
            self.cancelled = True
            self.events.put(("cancelled", None))
        except ExportError as exc:
            self.error = str(exc)
            self.events.put(("error", self.error))
        except Exception as exc:  # unexpected: still report it clearly
            self.error = f"{exc.__class__.__name__}: {exc}"
            self.events.put(("error", self.error))
        finally:
            self.finished.set()

    def request_cancel(self):
        self.cancel.set()

    def is_running(self):
        return self._thread.is_alive()

    def wait(self, timeout=None):
        return self.finished.wait(timeout)


@dataclass
class VoiceChoice:
    key: str
    label: str
    engine: str          # "edge" (online) or "kokoro" (offline)
    ready: bool
    note: str = ""


@dataclass
class Engine:
    voice_for: object
    synth: object
    stream_synth: object
    description: str


@dataclass
class ExportContext:
    """Everything the window needs from the open book. Built by the application; the export
    code never reaches into the reader itself."""
    kind: str                       # "pdf" or "text"
    title: str
    total_pages: int
    toc: list
    voices: list
    default_voice: str
    build_segments: object          # (items, smart) -> (paragraphs, pages, cues)
    make_engine: object             # (voice_key) -> Engine ; raises ExportError for an unusable voice
    is_rtl_paragraph: object        # paragraph -> bool (Persian)
    persian_voice_label: str
    page_texts: dict = field(default_factory=dict)
    paragraphs: list = field(default_factory=list)
    page_starts: list = field(default_factory=list)
    retitle: object = None
    text_ready: object = None       # () -> (bool, message)

    def make_plan(self, selection, smart):
        if self.kind == "pdf":
            return plan_pdf(self.page_texts, self.total_pages, self.toc, selection, self.build_segments,
                            self.retitle, smart)
        return plan_text(self.paragraphs, self.page_starts, self.toc, selection, self.build_segments, smart)

    def chapter_labeler(self):
        return chapter_label_for(self.toc, self.kind, self.page_starts)


def format_pages(pages):
    """[3, 4, 5, 9] -> "4-6, 10" (1-based, for messages)."""
    pages = sorted(set(int(p) for p in pages))
    runs, start, prev = [], None, None
    for p in pages:
        if start is None:
            start = prev = p
        elif p == prev + 1:
            prev = p
        else:
            runs.append((start, prev))
            start = prev = p
    if start is not None:
        runs.append((start, prev))
    return ", ".join(f"{a + 1}" if a == b else f"{a + 1}-{b + 1}" for a, b in runs)
