"""Heshbil Reader - live narration (no audio files).

How it works
  text --group complete sentences--> voice engine --audio in memory--> PCMQueue --> sound card

  * The text is grouped into small, natural segments made from complete sentences.
    Nearby sentences stay together to give the voice more context. Normal sentences
    are not cut just to hit a character target. A background "producer" thread
    prepares one segment at a time and stays a few seconds ahead of playback.
  * Nothing is written to disk.
  * Speed: new pieces are made at the new speed by the voice engine itself. Audio
    that is already waiting in the queue is re-timed immediately (pitch is kept),
    so a speed change is heard at once.
  * If the voice engine is slower than playback, playback pauses and refills
    ("buffering") instead of stuttering.

This module needs only numpy (and sounddevice for the real sound card); it knows
nothing about the window, so it can be tested without a screen or speakers.
"""
import re
import time
import queue
import bisect
from collections import deque
from itertools import islice
import math
import threading

import numpy as np

SAMPLE_RATE = 24000
MIN_SPEED, MAX_SPEED = 0.5, 2.0
WORD_HOLD_SECONDS = 0.6   # a spoken word stays marked this long into a pause inside one utterance

_SPEAKABLE = re.compile(r"[^\W_]")
_SENTENCE_END_CHARS = frozenset(".!?…؟۔")
_CLOSING_PUNCTUATION = frozenset('"\'”’»)]}')
_ABBREVIATIONS = frozenset({
    "mr.", "mrs.", "ms.", "dr.", "prof.", "rev.", "hon.", "sr.", "jr.", "st.",
    "vs.", "etc.", "e.g.", "i.e.", "a.m.", "p.m.", "u.s.", "u.k.", "no.", "fig.",
    "inc.", "ltd.", "dept.", "approx.", "jan.", "feb.", "mar.", "apr.", "jun.",
    "jul.", "aug.", "sep.", "sept.", "oct.", "nov.", "dec.",
})
_TITLE_ABBREVIATIONS = frozenset({"mr.", "mrs.", "ms.", "dr.", "prof.", "rev.", "hon.", "sr.", "jr.", "st."})
_SENTENCE_CAPABLE_ABBREVIATIONS = frozenset({"u.s.", "u.k.", "a.m.", "p.m.", "etc."})


def has_speakable(text):
    return bool(_SPEAKABLE.search(text or ""))


def normalize_text(text):
    """The text exactly as it is cut into pieces (whitespace collapsed). The window shows
    this version so that the position of each spoken piece lines up with it."""
    return re.sub(r"\s+", " ", text or "").strip()


def clamp_speed(value):
    try:
        return max(MIN_SPEED, min(MAX_SPEED, float(value)))
    except (TypeError, ValueError):
        return 1.0


# --------------------------------------------------------------------------
# Grouping complete sentences into natural TTS segments
# --------------------------------------------------------------------------
def _period_is_abbreviation(text, index):
    """Return True when a dot is part of a decimal, abbreviation or list marker."""
    # A leading ordered-list marker such as ``1. Cash flow`` is not a sentence
    # boundary. Keep the number attached to its item so TTS says "one, Cash flow"
    # rather than creating a separate "one" fragment.
    prefix = text[:index].strip()
    if (0 <= len(prefix) <= 3 and prefix.isdigit() and
            re.match(r"\s+[A-Za-z\u00c0-\u024f\u0600-\u06ff]", text[index + 1:])):
        return True
    if index > 0 and index + 1 < len(text) and text[index - 1].isdigit() and text[index + 1].isdigit():
        return True  # decimal number, e.g. 3.14
    token_start = text.rfind(" ", 0, index) + 1
    token = text[token_start:index + 1].strip("\"'“‘([{ ").lower()
    if token in _TITLE_ABBREVIATIONS or token in {"e.g.", "i.e.", "no.", "fig.", "inc.", "ltd.",
                                                   "dept.", "approx.", "jan.", "feb.", "mar.",
                                                   "apr.", "jun.", "jul.", "aug.", "sep.",
                                                   "sept.", "oct.", "nov.", "dec.", "vs."}:
        return True
    if token in _SENTENCE_CAPABLE_ABBREVIATIONS:
        next_word = re.match(r"\s+[\"'“‘(]*([A-Za-z]+)", text[index + 1:])
        if next_word and next_word.group(1)[:1].isupper():
            return False  # e.g. "It is 3 p.m. We went home."
        return True
    # Initialisms (U.S., U.K.) and dotted lower-case abbreviations (p.m.).
    if re.fullmatch(r"(?:[a-z]\.){2,}", token):
        return True
    return False


def has_sentence_ending(text):
    """Whether the last visible character is a sentence-ending mark.

    Closing quotation marks/brackets are ignored. This is used when deciding
    whether text at a PDF page edge should be carried into the next page.
    """
    value = normalize_text(text)
    while value and value[-1] in _CLOSING_PUNCTUATION:
        value = value[:-1].rstrip()
    return bool(value and value[-1] in _SENTENCE_END_CHARS)


def split_complete_sentences(text):
    """Split normalized text only after sentence-ending punctuation.

    Decimal points and common abbreviations are not treated as sentence ends.
    Semicolons and commas are deliberately NOT sentence boundaries.
    """
    text = normalize_text(text)
    if not text:
        return []
    sentences = []
    start = 0
    i = 0
    while i < len(text):
        char = text[i]
        if char not in _SENTENCE_END_CHARS:
            i += 1
            continue
        if char == "." and _period_is_abbreviation(text, i):
            i += 1
            continue
        # Treat punctuation runs and closing quotes/brackets as part of the same ending.
        end = i + 1
        while end < len(text) and text[end] in (_SENTENCE_END_CHARS | _CLOSING_PUNCTUATION):
            end += 1
        if end == len(text) or text[end].isspace():
            sentence = text[start:end].strip()
            if sentence:
                sentences.append(sentence)
            while end < len(text) and text[end].isspace():
                end += 1
            start = end
            i = end
        else:
            i = end
    tail = text[start:].strip()
    if tail:
        sentences.append(tail)
    return sentences


def split_long_sentence(sentence, max_chars=350):
    """Safely divide a single overlong sentence at clause/word boundaries.

    This is a last-resort guard for TTS model/service input limits. Normal
    playback grouping never cuts an ordinary sentence in the middle.
    """
    parts = []
    remaining = str(sentence or "").strip()
    max_chars = max(80, int(max_chars))
    clause_marks = (",", "،", ";", "؛", ":", "—", "–")
    while len(remaining) > max_chars:
        window = remaining[:max_chars + 1]
        min_cut = int(max_chars * 0.48)
        clause_cut = max((window.rfind(mark, min_cut, max_chars + 1) for mark in clause_marks), default=-1)
        if clause_cut >= min_cut:
            cut = clause_cut + 1  # retain clause punctuation to cue continuation
        else:
            cut = window.rfind(" ", min_cut, max_chars + 1)
            if cut < min_cut:
                cut = max_chars
        part = remaining[:cut].strip()
        if not part:
            cut = max_chars
            part = remaining[:cut].strip()
        parts.append(part)
        remaining = remaining[cut:].strip()
    if remaining:
        parts.append(remaining)
    return parts


def split_sentences(text, max_chars=320, min_chars=140, max_sentences=3):
    """Group complete sentences into natural TTS requests.

    The character target is soft: a normal sentence is never cut to satisfy it.
    Nearby sentences are combined to preserve context and speaking rhythm. Only
    the number of sentences and the soft target determine ordinary boundaries.
    Any engine-specific hard input limit is handled inside that engine, not by
    cutting a sentence in the reader's shared playback layer.
    """
    sentences = split_complete_sentences(text)
    if not sentences:
        return []
    max_chars = max(80, int(max_chars))
    min_chars = max(0, int(min_chars))
    max_sentences = max(1, int(max_sentences))
    groups, current = [], []
    current_chars = 0
    for sentence in sentences:
        proposed = current_chars + (1 if current else 0) + len(sentence)
        exceeds_soft_limit = proposed > max_chars
        exceeds_short_group_grace = proposed > int(max_chars * 1.25)
        if current and (len(current) >= max_sentences or
                        (exceeds_soft_limit and (current_chars >= min_chars or exceeds_short_group_grace))):
            groups.append(" ".join(current))
            current = []
            current_chars = 0
        current.append(sentence)
        current_chars += (1 if len(current) > 1 else 0) + len(sentence)
    if current:
        groups.append(" ".join(current))
    return groups


# --------------------------------------------------------------------------
# Audio helpers
# --------------------------------------------------------------------------
def resample_linear(samples, rate_in, rate_out=SAMPLE_RATE):
    samples = np.asarray(samples, dtype=np.float32)
    if rate_in == rate_out or len(samples) < 2:
        return samples
    n_out = max(1, int(round(len(samples) * rate_out / rate_in)))
    positions = np.linspace(0, len(samples) - 1, n_out)
    return np.interp(positions, np.arange(len(samples)), samples).astype(np.float32)


def trim_edge_tts_padding(samples, rate=SAMPLE_RATE, threshold=0.005,
                          frame_ms=10, keep_head_ms=20, keep_tail_ms=50,
                          min_edge_silence_ms=70, max_head_trim_ms=450,
                          max_tail_trim_ms=1200, fade_ms=3, return_start=False):
    """Remove Edge TTS's encoder/service padding from the OUTSIDE of one utterance.

    Edge TTS MP3 utterances commonly contain about 0.15-0.20 s of leading and
    0.75-0.90 s of trailing silence. Leaving that padding in every separately
    synthesized paragraph makes a configured 0.1 s Smart Reading gap sound
    close to a second. We detect only the first/last active 10 ms frames, retain
    a small safety margin around speech, and apply a short edge fade to avoid
    clicks. Silence *inside* an utterance is never touched.

    This helper is called for Edge/online voices only. Kokoro output and the
    explicit PCM silence chunks created by Smart Reading are left unchanged.

    With ``return_start=True`` the result is ``(audio, samples_cut_from_the_start)``.
    """
    def done(value, start=0):
        return (value, start) if return_start else value

    audio = np.asarray(samples, dtype=np.float32)
    if audio.ndim > 1:
        audio = audio.mean(axis=1).astype(np.float32, copy=False)
    audio = audio.reshape(-1)
    rate = max(1, int(rate))
    if len(audio) < int(rate * 0.15):
        return done(audio)
    peak = float(np.max(np.abs(audio))) if len(audio) else 0.0
    # Do not apply a fixed absolute threshold to near-silent/very quiet material.
    if not np.isfinite(peak) or peak < max(0.02, float(threshold) * 4.0):
        return done(audio)

    frame_samples = max(1, int(round(rate * max(1, int(frame_ms)) / 1000.0)))
    frame_count = (len(audio) + frame_samples - 1) // frame_samples
    padded_len = frame_count * frame_samples
    if padded_len != len(audio):
        padded = np.pad(audio, (0, padded_len - len(audio)))
    else:
        padded = audio
    frames = padded.reshape(frame_count, frame_samples)
    rms = np.sqrt(np.mean(frames * frames, axis=1))
    active = np.flatnonzero(rms >= float(threshold))
    if active.size == 0:
        return done(audio)

    first_sample = int(active[0]) * frame_samples
    last_sample = min(len(audio), (int(active[-1]) + 1) * frame_samples)
    leading_ms = first_sample * 1000.0 / rate
    trailing_ms = (len(audio) - last_sample) * 1000.0 / rate
    minimum = max(0, int(min_edge_silence_ms))

    start = 0
    if leading_ms >= minimum:
        candidate = max(0, first_sample - int(rate * max(0, keep_head_ms) / 1000.0))
        # Safety cap: this is a guard against anomalous detection, not a target.
        start = min(candidate, int(rate * max(0, max_head_trim_ms) / 1000.0))

    end = len(audio)
    if trailing_ms >= minimum:
        candidate = min(len(audio), last_sample + int(rate * max(0, keep_tail_ms) / 1000.0))
        earliest_allowed_end = max(0, len(audio) - int(rate * max(0, max_tail_trim_ms) / 1000.0))
        end = max(candidate, earliest_allowed_end)

    if start <= 0 and end >= len(audio):
        return done(audio)
    if end - start < int(rate * 0.08):
        return done(audio)

    trimmed = audio[start:end].copy()
    fade_samples = min(int(rate * max(0, fade_ms) / 1000.0), len(trimmed) // 2)
    if fade_samples >= 2:
        fade_in = np.linspace(0.0, 1.0, fade_samples, endpoint=True, dtype=np.float32)
        fade_out = np.linspace(1.0, 0.0, fade_samples, endpoint=True, dtype=np.float32)
        trimmed[:fade_samples] *= fade_in
        trimmed[-fade_samples:] *= fade_out
    return done(trimmed, start)


_BOUNDARY_PUNCT = str.maketrans({"’": "'", "‘": "'", "ʼ": "'", "‐": "-", "‑": "-"})


def word_marks(piece, words, piece_start, trimmed_start, length, rate=SAMPLE_RATE):
    """Turn the voice engine's word boundaries into [first_sample, last_sample, char_start, char_end].

    ``words`` is ``[(start_seconds, duration_seconds, word)]`` measured on the engine's own
    audio and ``trimmed_start`` is the number of leading samples cut from that audio. Character
    positions are inside ``normalize_text(paragraph)``; ``piece_start`` is where this piece
    begins there. Words are matched in order, so a repeated word is never matched twice.
    A word that cannot be found in the text is skipped, never guessed.
    """
    marks, cursor = [], 0
    # A provider may change casing or normalize punctuation. Prefer the
    # FIRST matching occurrence, even if a later one has identical casing.
    canonical = piece.translate(_BOUNDARY_PUNCT)
    lowered = canonical.lower()
    for mark in words or ():
        try:
            seconds, duration, word = mark[:3]
            seconds, duration = float(seconds), float(duration)
            if not math.isfinite(seconds + duration) or duration <= 0:
                continue
        except (ValueError, TypeError, OverflowError):
            continue
        word = str(word or "").strip()
        if not word:
            continue
        if len(mark) == 4:
            # Partial Kokoro alignment: repeated words need explicit offsets.
            found = mark[3]
            if not isinstance(found, int) or found < cursor or not piece.startswith(word, found):
                continue
        else:
            needle = word.translate(_BOUNDARY_PUNCT)
            if len(lowered) == len(piece) and len(needle.lower()) == len(word):
                found = lowered.find(needle.lower(), cursor)
            else:
                found = canonical.find(needle, cursor)
        if found < 0 or (len(mark) != 4 and found - cursor > 80):
            continue
        cursor = found + len(word)
        if seconds > (length + trimmed_start) / rate or seconds + duration <= trimmed_start / rate:
            continue
        first = int(round(max(0., seconds) * rate)) - trimmed_start
        last = int(round(min(seconds + duration, (length + trimmed_start) / rate) * rate)) - trimmed_start
        first = max(0, min(length, first))
        if last <= first or first >= length or (marks and first < marks[-1][0]):
            continue
        marks.append([first, min(length, last), piece_start + found, piece_start + cursor])
    return marks


def _scale_marks(marks, factor, pivot=0):
    """Word positions after the audio behind ``pivot`` was re-timed by ``factor``."""
    def move(value):
        return value if value <= pivot else int(round(pivot + (value - pivot) / factor))
    return [[move(first), move(last), a, b] for first, last, a, b in marks]


def time_stretch(samples, factor, frame=1024, tolerance=320):
    """Change the duration of speech WITHOUT changing its pitch (WSOLA).
    factor > 1 = faster/shorter, factor < 1 = slower/longer."""
    x = np.asarray(samples, dtype=np.float32)
    n = len(x)
    if abs(factor - 1.0) < 0.005 or n == 0:
        return x.copy()
    if n < 3 * frame:  # too short for the method: plain resampling is fine for a blip
        return resample_linear(x, SAMPLE_RATE * factor, SAMPLE_RATE)
    hop = frame // 2
    window = np.hanning(frame + 1)[:frame].astype(np.float32)  # periodic Hann: 50 % overlap sums to 1
    n_out = max(frame, int(n / factor))
    pad = frame + 2 * tolerance
    xp = np.concatenate([x, np.zeros(pad + frame, dtype=np.float32)])
    energy = np.concatenate([[0.0], np.cumsum(xp.astype(np.float64) ** 2)])
    out = np.zeros(n_out + frame, dtype=np.float32)
    weight = np.zeros(n_out + frame, dtype=np.float32)
    out[:frame] += xp[:frame] * window
    weight[:frame] += window
    previous, out_pos = 0, hop
    while out_pos < n_out:
        nominal = int(round(out_pos * factor))
        if nominal >= n:
            break
        lo = max(0, nominal - tolerance)
        hi = min(n + tolerance, nominal + tolerance)
        reference = xp[previous + hop: previous + hop + frame]
        segment = xp[lo: hi + frame]
        scores = np.correlate(segment, reference, mode="valid")
        spans = energy[lo + frame: lo + frame + len(scores)] - energy[lo: lo + len(scores)]
        best = lo + int(np.argmax(scores / np.sqrt(spans + 1e-3)))
        out[out_pos: out_pos + frame] += xp[best: best + frame] * window
        weight[out_pos: out_pos + frame] += window
        previous = best
        out_pos += hop
    weight[weight < 1e-3] = 1.0
    return (out / weight)[:n_out].astype(np.float32)


# --------------------------------------------------------------------------
# The buffer between the voice engine and the sound card
# --------------------------------------------------------------------------
class Chunk:
    """A piece of audio that belongs to paragraph number `para`."""
    __slots__ = ("samples", "original", "orig_speed", "speed", "para", "text", "start", "length", "is_silence",
                 "marks", "base_marks")

    def __init__(self, samples, para, speed=1.0, text="", start=0, length=0, is_silence=False):
        self.samples = np.asarray(samples, dtype=np.float32)
        self.original = self.samples      # as the engine made it (kept to re-time without extra damage)
        self.orig_speed = float(speed)
        self.speed = float(speed)         # speed that `samples` currently corresponds to
        self.para = para
        self.text = text
        self.start = start      # where this piece begins inside normalize_text(paragraph)
        self.length = length
        # Silence is queued as real PCM (not a spoken TTS token). Keeping an
        # explicit marker prevents speed changes from running WSOLA over it.
        self.is_silence = bool(is_silence)
        # Spoken words of this audio, from the voice engine (see word_marks). ``marks``
        # follows ``samples``; ``base_marks`` follows ``original``.
        self.marks = []
        self.base_marks = []


class PCMQueue:
    """Thread-safe audio buffer. The sound card calls read(); the producer calls add()."""

    def __init__(self, rate=SAMPLE_RATE, start_seconds=1.0, resume_seconds=3.0, history_seconds=90.0):
        self.rate = rate
        self.lock = threading.RLock()
        self.chunks = []
        self.idx = 0           # chunk being played
        self.pos = 0           # sample inside that chunk
        self.volume = 0.8
        self.paused = False
        self.producer_done = False
        self.finished = False
        self.rebuffering = True
        self.start_seconds = start_seconds
        self.resume_seconds = resume_seconds
        self.threshold = start_seconds
        self.history_samples = int(history_seconds * rate)
        self.stop_after_para = None
        self.resume_para = None
        self.underruns = 0
        # Real play position: samples handed to the sound card, and how far the card is
        # behind (seconds between a callback and its audio being heard; set by LivePlayer).
        self.consumed = 0
        self.output_delay = 0.0
        # Only callback spans still waiting to reach the output device.
        # Each span is (DAC start on monotonic clock, first PCM index, count).
        self._scheduled = deque()
        self._seek_floor = None
        self._drain_until = 0.
        self._heard_floor = 0
        self._retarget_lock = threading.Lock()

    # ----- producer side
    def add(self, chunk):
        with self.lock:
            self.chunks.append(chunk)

    def mark_done(self):
        with self.lock:
            self.producer_done = True

    # ----- information
    def _remaining(self):
        if self.idx >= len(self.chunks):
            return 0
        total = len(self.chunks[self.idx].samples) - self.pos
        for i in range(self.idx + 1, len(self.chunks)):
            total += len(self.chunks[i].samples)
        return total

    def buffered_seconds(self):
        with self.lock:
            return self._remaining() / self.rate

    def current_chunk(self):
        with self.lock:
            if not self.chunks:
                return None
            return self.chunks[min(self.idx, len(self.chunks) - 1)]

    def current_para(self):
        chunk = self.current_chunk()
        return None if chunk is None else chunk.para

    def _retire_output(self, now):
        while self._scheduled:
            start, _, size = self._scheduled[0]
            if now < start + size / self.rate:
                break
            self._scheduled.popleft()

    def _output_cursor(self, now):
        """Return audible PCM count and how far the current callback can advance.
        A paused or starved callback sends zeros. Those gaps must never count as
        narration, even when several older blocks are still inside the driver.
        Caller holds lock. No page lookup or synthesis runs under this lock.
        """
        spans = self._scheduled
        self._retire_output(now)
        if not spans:
            return self.consumed, 0
        stamp, base, size = spans[0]
        if now < stamp:
            return base, 0
        offset = min(size, int((now - stamp) * self.rate))
        # Permit smooth interpolation through adjacent output blocks only.
        limit = base + size
        until = stamp + size / self.rate
        for start, first, count in islice(spans, 1, None):
            if abs(start - until) > .002 or first != limit:
                break
            limit += count
            until = start + count / self.rate
        return base + offset, limit - base - offset

    def playback_snapshot(self, require_output=False):
        """Audible chunk, sample, safely projectable frames and its timing revision."""
        with self.lock:
            if not self.chunks or (not self.consumed and self._seek_floor is None):
                return None
            now = time.monotonic()
            heard, ahead = self._output_cursor(now)
            # During device pre-roll, withhold the first word. After an active
            # seek the driver can still be draining pre-jump audio. A paused
            # seek, however, should show the destination immediately.
            if require_output and not (self.paused and self._seek_floor is not None):
                if not heard or (self._seek_floor == heard and (self._scheduled or now < self._drain_until)):
                    return None
            self._heard_floor = max(self._heard_floor, heard)
            back = self.consumed - self._heard_floor
            idx = min(self.idx, len(self.chunks))
            pos = self.pos if idx < len(self.chunks) else 0
            while back > pos and idx > 0:
                back -= pos
                idx -= 1
                pos = len(self.chunks[idx].samples)
            pos = max(0, pos - back)
            if idx >= len(self.chunks):
                idx = len(self.chunks) - 1
                pos = len(self.chunks[idx].samples)
            chunk = self.chunks[idx]
            return chunk, pos, min(ahead, len(chunk.samples) - pos), chunk.marks

    def heard(self):
        snapshot = self.playback_snapshot()
        return snapshot[:2] if snapshot else None

    def output_finished(self):
        with self.lock:
            return self.finished and self._output_cursor(time.monotonic())[0] >= self.consumed

    def _after_seek(self):
        self._heard_floor = self.consumed
        self._drain_until = max((t + n / self.rate for t, _, n in self._scheduled),
                                default=self._drain_until)
        self._scheduled.clear()
        self._seek_floor = self.consumed

    # ----- sound card side
    def read_into(self, out, dac_start=None):
        """Fill a caller-owned float32 buffer (used by the real-time sound callback).

        Reusing sounddevice's output buffer avoids allocating and copying a fresh
        array on every audio callback. The public read(n) helper below remains
        convenient for tests and other callers.
        """
        out.fill(0)
        n = len(out)
        with self.lock:
            if self.paused or self.finished:
                return out
            if self.rebuffering:
                remaining = self._remaining()
                if remaining >= self.threshold * self.rate or (self.producer_done and remaining > 0):
                    self.rebuffering = False
                else:
                    if self.producer_done and remaining == 0:
                        self.finished = True
                    return out
            filled = 0
            while filled < n:
                if self.idx >= len(self.chunks):
                    if self.producer_done:
                        self.finished = True
                    else:
                        self.rebuffering = True        # ran dry: wait until a few seconds are ready
                        self.threshold = self.resume_seconds
                        self.underruns += 1
                    break
                ch = self.chunks[self.idx]
                if self.stop_after_para is not None and ch.para != self.stop_after_para:
                    self.finished = True               # sleep timer: the paragraph is complete
                    self.resume_para = ch.para
                    break
                take = min(n - filled, len(ch.samples) - self.pos)
                out[filled:filled + take] = ch.samples[self.pos:self.pos + take]
                filled += take
                self.pos += take
                if self.pos >= len(ch.samples):
                    self.idx += 1
                    self.pos = 0
            if filled:
                if dac_start is not None or self.output_delay > 0:
                    now = time.monotonic()
                    self._retire_output(now)
                    stamp = dac_start if dac_start is not None else now + self.output_delay
                    self._scheduled.append((stamp, self.consumed, filled))
                self.consumed += filled
            self._trim_history()
            volume = self.volume
        if volume != 1.0:
            out *= volume
        return out

    def read(self, n):
        """Return exactly n samples (silence when there is nothing to play)."""
        return self.read_into(np.empty(n, dtype=np.float32))

    def _trim_history(self):
        played = sum(len(c.samples) for c in self.chunks[:self.idx])
        while self.idx > 1 and played > self.history_samples:
            played -= len(self.chunks[0].samples)
            del self.chunks[0]
            self.idx -= 1
        for ch in self.chunks[:self.idx]:
            ch.original = None                         # no longer needed

    # ----- controls
    def stop_after_paragraph(self):
        with self.lock:
            para = self.current_para()
            if para is None:
                self.finished = True
            else:
                self.stop_after_para = para

    def seek(self, seconds):
        """Move the play position by `seconds` inside the audio that is available.
        Returns the number of seconds actually moved."""
        with self.lock:
            moved = 0
            if seconds < 0:
                need = int(-seconds * self.rate)
                while need > 0:
                    if self.pos >= need:
                        self.pos -= need
                        moved += need
                        need = 0
                    else:
                        need -= self.pos
                        moved += self.pos
                        if self.idx == 0:
                            self.pos = 0
                            need = 0
                        else:
                            self.idx -= 1
                            self.pos = len(self.chunks[self.idx].samples)
                self.finished = False if self.stop_after_para is None else self.finished
                if moved:
                    self._after_seek()
                return -moved / self.rate
            need = int(seconds * self.rate)
            while need > 0 and self.idx < len(self.chunks):
                left = len(self.chunks[self.idx].samples) - self.pos
                if left > need:
                    self.pos += need
                    moved += need
                    need = 0
                else:
                    need -= left
                    moved += left
                    self.idx += 1
                    self.pos = 0
            if moved:
                # A pre-jump output delay must not point into the previous chunk.
                self._after_seek()
            return moved / self.rate

    def retarget(self, new_speed):
        """Re-time all audio that has not been played yet so it matches `new_speed`
        (pitch unchanged). Safe to call while playing."""
        with self._retarget_lock:
            jobs = []
            with self.lock:
                for i in range(self.idx, len(self.chunks)):
                    ch = self.chunks[i]
                    if ch.is_silence:
                        continue
                    if abs(new_speed / ch.speed - 1.0) < 0.02:
                        continue
                    if i == self.idx:
                        jobs.append((ch, ch.samples, self.pos, new_speed / ch.speed, ch.samples[self.pos:]))
                    else:
                        base = ch.original if ch.original is not None else ch.samples
                        base_speed = ch.orig_speed if ch.original is not None else ch.speed
                        jobs.append((ch, ch.samples, None, new_speed / base_speed, base))
            results = [(ch, old, start, factor, time_stretch(src, factor)) for ch, old, start, factor, src in jobs]
            with self.lock:
                for ch, old, start, factor, new in results:
                    if ch.samples is not old or ch not in self.chunks[self.idx:]:
                        continue                       # changed or already played meanwhile
                    here = self.chunks[self.idx] is ch
                    if start is None:
                        if here and self.pos > 0:
                            continue                   # playback entered it while we worked
                        from_original = ch.original is not None
                        ch.samples = new
                        ch.marks = _scale_marks(ch.base_marks if from_original else ch.marks, factor)
                    else:
                        if not here or self.pos < start:
                            continue
                        skip = int((self.pos - start) / factor)
                        ch.samples = np.concatenate([old[:self.pos], new[skip:]])
                        ch.marks = _scale_marks(ch.marks, factor, pivot=self.pos)
                    ch.speed = new_speed


# --------------------------------------------------------------------------
# Sound card
# --------------------------------------------------------------------------
class LivePlayer:
    """Feeds the PCMQueue to the default sound device (needs the 'sounddevice' package)."""

    def __init__(self, pcm_queue):
        self.queue = pcm_queue
        self.stream = None

    @staticmethod
    def available():
        import importlib.util
        try:
            return importlib.util.find_spec("sounddevice") is not None
        except (ImportError, ValueError):
            return False

    def _callback(self, outdata, frames, time_info, status):
        started = time.monotonic()
        try:
            delay = time_info.outputBufferDacTime - time_info.currentTime
        except Exception:
            delay = 0.0
        try:
            if not 0.0 < delay < 1.0:            # some Windows drivers report no usable time
                delay = float(getattr(self.stream, "latency", 0.0) or 0.0)
            self.queue.output_delay = max(0.0, min(1.0, delay))
        except Exception:
            pass
        try:
            self.queue.read_into(outdata[:, 0], started + self.queue.output_delay)
        except Exception:
            outdata.fill(0)

    def start(self):
        import sounddevice as sd
        try:
            # a large block = fewer Python callbacks per second (less CPU, steadier sound)
            self.stream = sd.OutputStream(samplerate=self.queue.rate, channels=1, dtype="float32",
                                          blocksize=2048, latency="high", callback=self._callback)
            self.stream.start()
        except Exception as exc:
            self.stream = None
            raise RuntimeError(f"The sound output could not be opened: {exc}")

    def stop(self):
        stream, self.stream = self.stream, None
        if stream is not None:
            try:
                stream.stop()
                stream.close()
            except Exception:
                pass


# --------------------------------------------------------------------------
# One reading session: from a paragraph to the end of the book
# --------------------------------------------------------------------------
class Narration:
    """Reads paragraphs aloud, live.

    synth(text, voice_id, speed) -> (float32 samples, sample_rate); raises
        SpeechSkip-like exceptions named 'SpeechSkip' for text with nothing to say.
    voice_for(paragraph_text) -> voice id (asked again for every piece, so a change
        of character applies to the next piece).
    speed_fn() -> current speed multiplier (0.5 .. 2.0).
    engine_failed(exc, voice_id) -> True if the piece should be tried again
        (e.g. after switching to another voice).
    """

    def __init__(self, paragraphs, start_index, synth, voice_for, speed_fn,
                 player_factory=LivePlayer, engine_failed=None, stream_synth=None,
                 max_ahead_seconds=10.0, volume=0.8, wait_for_more=False,
                 segment_cues=None):
        self.paragraphs = list(paragraphs or [])
        # Optional per-segment timing cues. PDF segments use these to add
        # paragraph/heading pauses while keeping the source text unchanged.
        self.segment_cues = [dict(item or {}) for item in (segment_cues or [])]
        if len(self.segment_cues) < len(self.paragraphs):
            self.segment_cues.extend({} for _ in range(len(self.paragraphs) - len(self.segment_cues)))
        elif len(self.segment_cues) > len(self.paragraphs):
            self.segment_cues = self.segment_cues[:len(self.paragraphs)]
        self.start_index = start_index
        # PDF playback can stream page segments into the same session as
        # background OCR finishes. Ordinary EPUB/TXT/DOCX playback keeps the
        # original finite-list behavior (wait_for_more=False).
        self._input_closed = threading.Event()
        if not wait_for_more:
            self._input_closed.set()
        self._more_available = threading.Event()
        self._waiting_for_input = False
        self.synth, self.voice_for, self.speed_fn = synth, voice_for, speed_fn
        self.engine_failed = engine_failed
        self.stream_synth = stream_synth
        self.queue = PCMQueue()
        self.max_ahead = max(max_ahead_seconds, self.queue.resume_seconds + 2.0)  # must exceed the refill level
        self.queue.volume = volume
        self.player = player_factory(self.queue)
        self.stop_event = threading.Event()
        self.events = queue.Queue()        # ("error", text) ... read by the window
        self.error = None
        self.audio_made = 0.0              # seconds of speech produced
        self.work_time = 0.0               # seconds spent producing it (the first piece is not counted:
        self._pieces_made = 0              # it includes the engine's start-up time)
        self._speed_target = clamp_speed(speed_fn())
        self._retarget_thread = None
        self._producer = threading.Thread(target=self._produce, daemon=True)

    # ----- life cycle
    def start(self):
        self.player.start()
        self._producer.start()

    def stop(self):
        self.stop_event.set()
        self.queue.finished = True
        self.player.stop()

    def current_word(self):
        """The word being heard: ``(paragraph, char_start, char_end)`` inside
        ``normalize_text(paragraph)``. ``None`` in silences and before the first word;
        ``(paragraph, None, None)`` if the voice reported no word timing for this audio."""
        if self.queue.output_finished():
            return None
        heard = self.queue.heard()
        if heard is None:
            return None
        chunk, position = heard
        if chunk.is_silence:
            return None
        marks = chunk.marks
        if not marks:
            return (chunk.para, None, None)
        index = bisect.bisect_right([mark[0] for mark in marks], position) - 1
        if index < 0:
            return None
        _first, last, start, end = marks[index]
        if position - last > WORD_HOLD_SECONDS * self.queue.rate:
            return None
        return (chunk.para, start, end)

    # ----- information
    def current_para(self):
        return self.queue.current_para()

    def current_piece(self):
        """(paragraph number, start, length) of the sentence being heard right now, or None.
        start/length point into normalize_text(paragraph)."""
        chunk = self.queue.current_chunk()
        return None if chunk is None else (chunk.para, chunk.start, chunk.length)

    def finished(self):
        return self.queue.output_finished()

    @property
    def waiting_for_input(self):
        """True when playback reached the current end and awaits another page."""
        return bool(self._waiting_for_input and not self._input_closed.is_set()
                    and not self.stop_event.is_set())

    def append_paragraphs(self, paragraphs, cues=None):
        """Append newly prepared page segments without restarting the voice/player."""
        items = [str(item) for item in (paragraphs or []) if str(item).strip()]
        if not items or self._input_closed.is_set() or self.stop_event.is_set():
            return 0
        self.paragraphs.extend(items)
        supplied_cues = [dict(item or {}) for item in (cues or [])]
        if len(supplied_cues) < len(items):
            supplied_cues.extend({} for _ in range(len(items) - len(supplied_cues)))
        self.segment_cues.extend(supplied_cues[:len(items)])
        self._waiting_for_input = False
        self._more_available.set()
        return len(items)

    def close_input(self):
        """Tell a streaming PDF session that no more page text will arrive."""
        self._input_closed.set()
        self._waiting_for_input = False
        self._more_available.set()

    def buffered_seconds(self):
        return self.queue.buffered_seconds()

    def real_time_factor(self):
        """How many seconds of speech the engine makes per second of work (>1 is fast enough)."""
        return self.audio_made / self.work_time if self.work_time > 0.2 else None

    def is_buffering(self):
        return self.queue.rebuffering and not self.queue.finished and not self.queue.paused

    def drain_events(self):
        items = []
        while True:
            try:
                items.append(self.events.get_nowait())
            except queue.Empty:
                return items

    # ----- controls
    def set_paused(self, paused):
        """Pause playback and ask the producer not to synthesize more audio."""
        with self.queue.lock:
            self.queue.paused = bool(paused)

    def set_volume(self, volume):
        self.queue.volume = max(0.0, min(1.0, float(volume)))

    def seek(self, seconds):
        return self.queue.seek(seconds)

    def stop_after_paragraph(self):
        self.queue.stop_after_paragraph()

    def set_speed(self, speed):
        """Change the speed now: waiting audio is re-timed, new audio is made at the new speed."""
        self._speed_target = clamp_speed(speed)
        if self._retarget_thread is None or not self._retarget_thread.is_alive():
            self._retarget_thread = threading.Thread(target=self._retarget_loop, daemon=True)
            self._retarget_thread.start()

    def _retarget_loop(self):
        applied = None
        while not self.stop_event.is_set():
            target = self._speed_target
            if applied == target:
                return
            applied = target
            try:
                self.queue.retarget(target)
            except Exception:
                return

    # ----- the producer
    def _wait_for_room(self):
        """Respect pause and the bounded audio-ahead limit before queuing audio."""
        while not self.stop_event.is_set():
            if self.queue.paused or self.queue.buffered_seconds() >= self.max_ahead:
                self.stop_event.wait(0.05)
                continue
            return True
        return False

    @staticmethod
    def _pause_seconds(value):
        try:
            return max(0.0, min(3.0, float(value)))
        except (TypeError, ValueError):
            return 0.0

    def _queue_silence(self, seconds, para_index):
        """Queue a short, genuine silence between narration units."""
        seconds = self._pause_seconds(seconds)
        if seconds <= 0 or self.stop_event.is_set():
            return True
        if not self._wait_for_room():
            return False
        sample_count = max(1, int(round(seconds * SAMPLE_RATE)))
        silence = np.zeros(sample_count, dtype=np.float32)
        self.queue.add(Chunk(silence, para_index, self._speed_target,
                             text="", start=0, length=0, is_silence=True))
        return not self.stop_event.is_set()

    def _produce(self):
        try:
            pi = int(self.start_index)
            while not self.stop_event.is_set():
                if pi >= len(self.paragraphs):
                    if self._input_closed.is_set():
                        break
                    # A PDF session waits at a page boundary. OCR appends the next
                    # page's segments and signals this event; audio is never given
                    # a fake/empty paragraph to read while OCR is working.
                    self._waiting_for_input = True
                    self._more_available.wait(0.25)
                    self._more_available.clear()
                    continue
                self._waiting_for_input = False
                para = self.paragraphs[pi]
                if not has_speakable(para):
                    pi += 1
                    continue
                cue = self.segment_cues[pi] if pi < len(self.segment_cues) else {}
                if not self._queue_silence(cue.get("pause_before", 0.0), pi):
                    return
                normalized, cursor = normalize_text(para), 0
                for piece in split_sentences(para, max_chars=320, min_chars=140, max_sentences=3):
                    if self.stop_event.is_set():
                        return
                    start = normalized.find(piece, cursor)
                    if start < 0:
                        start = max(0, normalized.find(piece))
                    cursor = start + len(piece)
                    if not has_speakable(piece):
                        continue

                    voice = self.voice_for(para)
                    if self.stream_synth is not None and str(voice).startswith("kokoro:"):
                        # The streaming callback yields one PCM batch at a time. Queue
                        # each batch immediately, while keeping the existing RAM limit.
                        streamed = self._make_stream_chunks(piece, pi, para, start, voice)
                        try:
                            while self._wait_for_room():
                                try:
                                    chunk = next(streamed)
                                except StopIteration:
                                    break
                                if self.stop_event.is_set():
                                    return
                                self.queue.add(chunk)
                                if abs(self._speed_target / chunk.speed - 1.0) >= 0.02:
                                    self.set_speed(self._speed_target)
                        finally:
                            streamed.close()
                        continue

                    if not self._wait_for_room():
                        return
                    chunk = self._make_chunk(piece, pi, para, start)
                    # Stop cannot interrupt native inference safely, but the result of
                    # an in-flight request must not be queued after the user has stopped.
                    if self.stop_event.is_set():
                        return
                    if chunk is not None:
                        self.queue.add(chunk)
                        if abs(self._speed_target / chunk.speed - 1.0) >= 0.02:
                            self.set_speed(self._speed_target)
                if not self._queue_silence(cue.get("pause_after", 0.0), pi):
                    return
                pi += 1
        except Exception as exc:
            self.error = str(exc)
            self.events.put(("error", str(exc)))
        finally:
            self._waiting_for_input = False
            self.queue.mark_done()

    def _make_stream_chunks(self, piece, para_index, para, start=0, voice_id=None):
        """Yield Kokoro stream batches as playback chunks, without joining them first."""
        voice = voice_id or self.voice_for(para)
        speed = clamp_speed(self.speed_fn())
        started = time.monotonic()
        made_audio = False
        produced_seconds = 0.0
        stream = None
        try:
            stream = self.stream_synth(piece, voice, speed)
            cursor = 0
            for batch in stream:
                samples, rate = batch[:2]
                part = batch[3] if len(batch) > 3 else ""
                offset = piece.find(part, cursor) if part else -1
                if offset >= 0:
                    cursor = offset + len(part)
                if self.stop_event.is_set():
                    return
                samples = resample_linear(samples, rate, SAMPLE_RATE)
                if len(samples) == 0:
                    continue
                produced_seconds += len(samples) / SAMPLE_RATE
                made_audio = True
                self._pieces_made += 1
                if offset < 0:
                    yield Chunk(samples, para_index, speed, piece, start, len(piece))
                    continue
                chunk = Chunk(samples, para_index, speed, part, start + offset, len(part))
                chunk.marks = word_marks(part, batch[2], chunk.start, 0, len(samples))
                chunk.base_marks = list(chunk.marks)
                yield chunk
        except Exception as exc:
            if exc.__class__.__name__ == "SpeechSkip":
                return
            # If stream setup fails before audio starts, preserve the old safety
            # behavior: switch to Classic and retry this text once. Never replay a
            # partially delivered sentence, which would make the audio repeat.
            if not made_audio and self.engine_failed is not None and self.engine_failed(exc, voice):
                self.events.put(("engine_failed", str(exc)))
                fallback = self._make_chunk(piece, para_index, para, start)
                if fallback is not None:
                    yield fallback
                return
            raise
        finally:
            close = getattr(stream, "close", None)
            if callable(close):
                try:
                    close()
                except Exception:
                    pass
            if self._pieces_made > 1:
                self.work_time += time.monotonic() - started
                self.audio_made += produced_seconds

    def _make_chunk(self, piece, para_index, para, start=0):
        for attempt in range(2):
            voice = self.voice_for(para)
            speed = clamp_speed(self.speed_fn())
            started = time.monotonic()
            try:
                made = self.synth(piece, voice, speed)
                samples, rate = made[0], made[1]
                words = made[2] if len(made) > 2 else None     # word boundaries, if the engine has them
            except Exception as exc:
                if exc.__class__.__name__ == "SpeechSkip":
                    return None
                if attempt == 0 and self.engine_failed is not None and self.engine_failed(exc, voice):
                    self.events.put(("engine_failed", str(exc)))
                    continue
                raise
            samples = resample_linear(samples, rate, SAMPLE_RATE)
            # Edge TTS embeds almost a second of fixed head/tail silence in each
            # utterance MP3. Trim only the outer padding before adding Heshbil's
            # user-configured Smart Reading silence. Keep Kokoro untouched.
            trimmed_start = 0
            if not str(voice).startswith("kokoro:"):
                samples, trimmed_start = trim_edge_tts_padding(samples, SAMPLE_RATE, return_start=True)
            if len(samples) == 0:
                return None
            if self._pieces_made > 0:
                self.work_time += time.monotonic() - started
                self.audio_made += len(samples) / SAMPLE_RATE
            self._pieces_made += 1
            chunk = Chunk(samples, para_index, speed, piece, start, len(piece))
            chunk.marks = word_marks(piece, words, start, trimmed_start, len(samples))
            chunk.base_marks = list(chunk.marks)
            return chunk
        return None
