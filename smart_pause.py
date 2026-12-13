"""Smart Pause for Heshmat: paragraph, heading, long-paragraph and list pauses.

The segmentation and pause logic in this module is the working Smart Reading
implementation from Heshbil Reader V2.11.59, extracted unchanged (apart from
being separated from Heshbil's Tk application so it can be imported without
creating Heshbil data folders or a window). The Heshmat-specific parts are at
the bottom: persistent settings, a settings signature, and
``build_narration_segments`` which connects the settings to the segment builder.

Nothing here changes stored page text. Pauses are timing cues that the
Narration engine (narrator.py: ``pause_before`` / ``pause_after``) plays as
genuine silence between narration units.
"""
from __future__ import annotations

import math
import re
import threading

from narrator import has_sentence_ending, normalize_text, split_complete_sentences

DIGIT_MAP = {ord(c): str(i) for i, c in enumerate("۰۱۲۳۴۵۶۷۸۹")}
DIGIT_MAP.update({ord(c): str(i) for i, c in enumerate("٠١٢٣٤٥٦٧٨٩")})



# ---- extracted from Heshbil app.py: _split_long_text ----
def _split_long_text(text, max_chars=1800):
    """Pack whole sentences into page-sized narration units.

    `max_chars` is a soft target. A single long sentence is kept intact instead
    of being cut at a comma or arbitrary word boundary. Kokoro applies its own
    phoneme-aware model limit; Edge receives the intact sentence as one request.
    """
    text = re.sub(r"\s+", " ", text or "").strip()
    if not text:
        return []
    max_chars = max(80, int(max_chars))
    chunks, current = [], ""
    for sentence in split_complete_sentences(text):
        proposed = f"{current} {sentence}".strip()
        if current and len(proposed) > max_chars:
            chunks.append(current)
            current = sentence
        else:
            current = proposed
    if current:
        chunks.append(current)
    return chunks



# ---- extracted from Heshbil app.py: hyphen..safe_pause ----
_PDF_LINE_END_HYPHEN_RE = re.compile(
    r"(?P<left>[^\W\d_]{2,})(?P<hyphen>[-\u00ad\u2010-\u2014\u2212])"
    r"(?P<gap>[ \t]*(?:\n[ \t]*|[ \t]+))(?P<right>[^\W\d_]+)",
    flags=re.UNICODE,
)
# These are lexical compounds, not words broken by typesetting. Preserve their
# hyphen when a PDF happens to wrap immediately after it.
_PDF_KEEP_HYPHENATED_BREAKS = frozenset({
    "well-known", "long-term", "short-term", "high-quality", "low-cost",
    "part-time", "full-time", "half-time", "self-esteem", "first-class",
    "second-hand", "third-party", "up-to-date", "non-fiction",
    "anti-inflammatory", "ex-wife", "co-worker", "pre-existing", "post-war",
    "multi-purpose", "cross-platform", "over-the-counter", "mother-in",
    "father-in", "brother-in", "sister-in", "son-in", "daughter-in",
    "state-of", "of-the", "in-law", "out-of", "end-of", "face-to", "one-on", "one-way",
})


def repair_pdf_line_end_hyphenation(text):
    """Repair words split at PDF/OCR line endings for narration only.

    Handles hard/soft/nonbreaking/dash-like hyphens, optional OCR whitespace
    around the line break, and OCR that has flattened a line break to one space
    after an ALL-CAPS fragment (e.g. ``EMO- tional``). It deliberately does not
    alter the cached PDF/OCR text. Known lexical compounds retain their hyphen.
    """
    if not text:
        return ""
    value = str(text).replace("\r\n", "\n").replace("\r", "\n")
    value = value.replace("\u2028", "\n").replace("\u2029", "\n")

    def replace(match):
        left = match.group("left")
        hyphen = match.group("hyphen")
        gap = match.group("gap")
        right = match.group("right")
        candidate = f"{left}-{right}".casefold()

        # Soft hyphens are discretionary. A known compound keeps its hyphen.
        if hyphen != "\u00ad" and candidate in _PDF_KEEP_HYPHENATED_BREAKS:
            return f"{left}-{right}"

        first = right[0]
        is_lower_or_uncased = first.islower() or not first.isupper()
        has_line_break = "\n" in gap

        # A true line break followed by lowercase/uncased text is a normal
        # typesetting split. Also handle OCR engines that flatten the line break
        # to a space, but only when the fragment before the hyphen is ALL CAPS.
        flattened_caps_split = bool(gap and "\n" not in gap and left.isupper()
                                    and first.islower())
        if hyphen == "\u00ad" or (has_line_break and is_lower_or_uncased) or flattened_caps_split:
            return left + right

        # A capitalized continuation is more likely a new sentence/word.
        return f"{left}{hyphen} {right}"

    previous = None
    while previous != value:
        previous = value
        value = _PDF_LINE_END_HYPHEN_RE.sub(replace, value)
    return value


# A small, conservative repair table for decorative drop-cap initials that OCR
# commonly confuses at the beginning of a narration unit.  This is applied to
# the speech copy only; the original OCR/native page cache remains untouched.
_DROP_CAP_FIRST_WORD_REPAIRS = {
    "lvery": "Every", "ivery": "Every",
    "lveryone": "Everyone", "iveryone": "Everyone",
    "lverything": "Everything", "iverything": "Everything",
    "lach": "Each", "iach": "Each",
    "lither": "Either", "iither": "Either",
    "lxample": "Example", "ixample": "Example",
    "lxamples": "Examples", "ixamples": "Examples",
    "lxact": "Exact", "ixact": "Exact",
    "lffect": "Effect", "iffect": "Effect",
    "lffects": "Effects", "iffects": "Effects",
    "lntire": "Entire", "intire": "Entire",
}


def _starts_with_known_drop_cap_confusion(text):
    """Whether a line begins with one of the small, high-confidence OCR confusions."""
    match = re.match(r"^\s*([A-Za-z]+)\b", str(text or ""))
    return bool(match and match.group(1).casefold() in _DROP_CAP_FIRST_WORD_REPAIRS)


def _repair_drop_cap_initial_word(text):
    """Repair a known decorative-initial OCR confusion at a narration-unit start.

    This deliberately does not spell-check arbitrary words or change text in the
    page cache.  Only exact, high-confidence first-word confusions are corrected.
    """
    value = str(text or "")
    match = re.match(r"^(\s*)([A-Za-z]+)(?=\b)", value)
    if not match:
        return value
    replacement = _DROP_CAP_FIRST_WORD_REPAIRS.get(match.group(2).casefold())
    if not replacement:
        return value
    return value[:match.start(2)] + replacement + value[match.end(2):]


def _split_leading_heading_drop_cap(line):
    """Split `Display Heading Lvery ...` when OCR flattened the visual line break.

    Only split when the prefix is independently heading-shaped and the first word
    of the remainder is one of the exact drop-cap OCR confusions above.  This avoids
    guessing boundaries in ordinary prose.
    """
    value = re.sub(r"[ \t]+", " ", str(line or "")).strip()
    matches = list(re.finditer(r"\S+", value))
    if len(matches) < 3:
        return None
    max_prefix_words = min(12, len(matches) - 1)
    for word_count in range(max_prefix_words, 1, -1):
        split_at = matches[word_count].start()
        heading = value[:split_at].strip()
        body = value[split_at:].strip()
        first = re.match(r"([A-Za-z]+)\b", body)
        if not first or first.group(1).casefold() not in _DROP_CAP_FIRST_WORD_REPAIRS:
            continue
        if len(body) < 28 or not _looks_like_heading_unit(heading):
            continue
        return heading, _repair_drop_cap_initial_word(body)
    return None


def _is_page_start_display_heading(lines, index):
    """Recognize a display heading at the top of a page/block before body prose.

    The older inline-heading detector required a preceding line, so a large title
    at the very start of a page was swallowed into the first paragraph.  A subtitle
    that is itself heading-shaped is left for the existing two-heading handling.
    """
    if index != 0 or len(lines) < 2:
        return False
    heading = re.sub(r"\s+", " ", str(lines[0] or "")).strip()
    following = re.sub(r"\s+", " ", str(lines[1] or "")).strip()
    if not heading or not following or not _looks_like_heading_unit(heading):
        return False
    if _looks_like_heading_unit(following):
        return False  # e.g. a chapter title followed by a subtitle
    first = re.match(r"([A-Za-z]+)\b", following)
    is_drop_cap_body = bool(first and first.group(1).casefold() in _DROP_CAP_FIRST_WORD_REPAIRS)
    first_word = (re.findall(r"[^\W_]+", following, flags=re.UNICODE) or [""])[0].casefold()
    body_like = (len(following) >= max(30, int(len(heading) * 0.80)) or
                 first_word in _LIST_SENTENCE_OPENERS or
                 _ends_with_terminal(following) or is_drop_cap_body)
    return body_like


def _pdf_paragraph_units(text):
    """Return narration units, splitting isolated display headings even when OCR
    preserved only single line breaks around them.

    Paddle/Tesseract sometimes preserve a large display heading as a separate
    OCR line but omit the extra blank line that the paragraph segmenter expects.
    A short, standalone heading surrounded by longer body lines is split into
    its own unit so Smart Reading can insert the configured heading silences.
    The original OCR cache is never modified.
    """
    if not text:
        return []
    # Repair line-end hyphenation before whitespace normalization.
    text = join_dangling_lines(repair_pdf_line_end_hyphenation(text))
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    raw_units = re.split(r"\n\s*\n", normalized)
    units = []
    for raw in raw_units:
        lines = []
        for raw_line in raw.split("\n"):
            line = re.sub(r"[ \t]+", " ", raw_line).strip()
            if not line:
                continue
            flattened_heading = _split_leading_heading_drop_cap(line)
            if flattened_heading:
                lines.extend(flattened_heading)
            else:
                lines.append(line)
        if not lines:
            continue
        current = []
        for index, line in enumerate(lines):
            # OCR may omit the blank line before a decorative drop-cap paragraph.
            # A known, exact first-word confusion after a completed sentence is a
            # sufficiently strong signal to begin a new narration unit.
            if (index > 0 and _starts_with_known_drop_cap_confusion(line) and
                    _ends_with_terminal(lines[index - 1])):
                if current:
                    units.append(" ".join(current).strip())
                current = [line]
                continue
            # Keep the legacy segmentation when unmarked-line pauses are disabled.
            # The richer long-heading/list detector is used by the Smart Reading path
            # when its unmarked-line setting is active.
            is_inline_heading = _is_page_start_display_heading(lines, index)
            if (not is_inline_heading and 0 < index < len(lines) - 1 and len(line) <= 30 and
                    3 <= len(re.findall(r"[^\W_]+", line, flags=re.UNICODE)) <= 5 and
                    _looks_like_heading_unit(line)):
                previous_line, next_line = lines[index - 1], lines[index + 1]
                min_neighbor = max(40, int(len(line) * 1.5))
                is_inline_heading = (
                    len(previous_line) >= min_neighbor and
                    len(next_line) >= min_neighbor and
                    not _looks_like_heading_unit(previous_line) and
                    not _looks_like_heading_unit(next_line)
                )
            if is_inline_heading:
                if current:
                    units.append(" ".join(current).strip())
                    current = []
                units.append(line)
            else:
                current.append(line)
        if current:
            units.append(" ".join(current).strip())
    return [unit for unit in units if unit]



# --------------------------------------------------------------------------
# Smart Reading: pauses after UNMARKED lines/paragraphs and after LONG paragraphs.
#
# Why this exists: a pause can only be inserted BETWEEN narration units, and units used to
# exist only where the page text had a blank line. OCR text usually has plain line breaks,
# so a page with a list ("President / Sales Manager / ..."), a title and a paragraph was ONE
# unit and the configured pause had nowhere to go. These helpers find the boundaries from the
# SHAPE of the lines: a short line that does not end with punctuation is a list item, title or
# caption, while the lines of a normal wrapped paragraph are all about as long as the page's
# typical line. Nothing is ever changed in the stored OCR text, only how it is split for speech.
# --------------------------------------------------------------------------
_UNIT_TERMINALS = ".!?;:,…؟۔،؛"
_UNIT_CLOSERS = "\"'”’»)]}›"
_DANGLING_WORDS = frozenset({
    "a", "an", "the", "of", "and", "or", "but", "to", "in", "on", "at", "for", "with", "by", "from",
    "as", "than", "that", "which", "who", "is", "are", "was", "were", "be", "if", "so", "nor", "into",
    "your", "my", "our", "their", "his", "her", "its", "this", "these", "those", "not",
})


def _ends_with_terminal(value):
    """True if the text ends with sentence/phrase punctuation (a closing quote may follow it)."""
    value = (value or "").rstrip().rstrip(_UNIT_CLOSERS + " ")
    return bool(value) and value[-1] in _UNIT_TERMINALS


def _starts_lowercase(value):
    """True if the first letter is lower-case: the text continues an earlier sentence."""
    for char in value or "":
        if char.isalpha():
            return char.islower()
        if char.isdigit():
            return False
    return False


def _strong_heading_style(value):
    letters = [char for char in (value or "") if char.isalpha()]
    return bool(letters) and sum(char.isupper() for char in letters) / len(letters) >= 0.55


def _is_short_unmarked_line(line, typical):
    """A line that is much shorter than the page's normal line and ends without punctuation."""
    value = re.sub(r"\s+", " ", line or "").strip()
    if not value or len(value) > max(48, int(typical * 0.62)):
        return False
    if _ends_with_terminal(value):
        return False
    words = re.findall(r"[^\W_]+", value, flags=re.UNICODE)
    if not words:
        return False
    if len(value) <= 6 and all(word.isdecimal() for word in words):
        return False                       # a page number, not a list item
    if words[-1].casefold() in _DANGLING_WORDS:
        return False                       # "... of the": the sentence is still open
    first = next((char for char in value if char.isalpha() or char.isdigit()), "")
    return not first.islower()             # a lower-case start continues the line above


def _old_inline_heading(lines, index):
    """Recognize a display heading embedded between ordinary text lines.

    The former 30-character cap missed the long sentence-case display headings common in
    scanned marketing books. A long heading is accepted only when it is heading-shaped,
    followed by body prose, and preceded by a compact line/list entry (or a finished line).
    """
    if not (0 < index < len(lines) - 1):
        return False
    line = re.sub(r"\s+", " ", str(lines[index] or "")).strip()
    if not (20 <= len(line) <= 150 and _looks_like_heading_unit(line)):
        return False
    if _starts_lowercase(line):
        return False
    previous_line = re.sub(r"\s+", " ", str(lines[index - 1] or "")).strip()
    next_line = re.sub(r"\s+", " ", str(lines[index + 1] or "")).strip()
    if not previous_line or not next_line:
        return False

    words = re.findall(r"[^\W_]+", line, flags=re.UNICODE)
    title_ratio = (sum(bool(word[:1].isupper()) for word in words) / len(words)) if words else 0.0
    sentence_case_display = len(line) >= 28 and len(words) >= 4 and title_ratio < 0.55
    strong_display = _strong_heading_style(line)
    if not (sentence_case_display or strong_display):
        return False

    next_first = next((word.casefold() for word in re.findall(r"[^\W_]+", next_line, flags=re.UNICODE)), "")
    next_is_body = (len(next_line) >= max(38, int(len(line) * 0.85)) or
                    next_first in _LIST_SENTENCE_OPENERS)
    previous_is_compact = (len(previous_line) <= max(60, int(len(line) * 1.35)) and
                           not _ends_with_terminal(previous_line))
    previous_is_finished = _ends_with_terminal(previous_line)
    return next_is_body and (previous_is_compact or previous_is_finished)


_LIST_MARKER_RE = re.compile(
    r"^\s*(?P<marker>(?:[☐☑☒□■▪◦●•○✓✔➢➤]+|\[[ xX✓✔]?\]|\(\s*[xX ]\s*\)|\d{1,3}[.)]|[-*+]))\s*(?P<text>.*?)\s*$"
)
_LIST_SENTENCE_OPENERS = frozenset({
    "a", "an", "and", "as", "at", "because", "but", "for", "from", "he", "here",
    "however", "i", "if", "in", "it", "on", "or", "she", "so", "that", "the",
    "there", "they", "this", "to", "we", "when", "where", "which", "while", "who",
    "you", "your",
})


def _list_line_info(line, typical, *, allow_wide=False):
    """Describe a possible list/checklist line without relying on a fixed 48-char limit.

    OCR may merge a checkbox glyph, a label and a small recognition fragment into one
    unusually long line. The previous greedy splitter rejected that one line; every later
    item then lost its required "previous item" context and was swallowed into the paragraph.
    Here we expose both a conservative short-line test and a wider in-list continuation test.
    """
    raw = re.sub(r"[ \t]+", " ", str(line or "")).strip()
    if not raw:
        return {"candidate": False, "strict": False, "explicit": False, "text": ""}
    marker_match = _LIST_MARKER_RE.match(raw)
    explicit = bool(marker_match)
    value = (marker_match.group("text") if marker_match else raw).strip()
    value = re.sub(r"\s+", " ", value)
    if not value:
        return {"candidate": False, "strict": False, "explicit": explicit, "text": ""}

    words = re.findall(r"[^\W_]+", value, flags=re.UNICODE)
    if not words:
        return {"candidate": False, "strict": False, "explicit": explicit, "text": value}
    if len(value) <= 6 and all(word.isdecimal() for word in words):
        return {"candidate": False, "strict": False, "explicit": explicit, "text": value}

    first = next((char for char in value if char.isalpha() or char.isdigit()), "")
    starts_lower = bool(first and first.islower())
    ends_terminal = _ends_with_terminal(value)
    last_word = words[-1].casefold()
    dangling = last_word in _DANGLING_WORDS
    if not explicit and (starts_lower or ends_terminal or dangling):
        return {"candidate": False, "strict": False, "explicit": False, "text": value}

    # Preserve the old conservative threshold for ordinary prose. Explicit list markers
    # override it. A wider limit is only used once a list has clearly started (or when an
    # introductory line ends in a colon), so normal wrapped paragraphs are not fragmented.
    strict_limit = max(48, int(max(1, typical) * 0.62))
    strict = explicit or (len(value) <= strict_limit and len(words) <= 14)
    broad_limit = max(84, min(132, int(max(1, typical) * 1.30)))
    first_word = words[0].casefold()
    wide = (explicit or (allow_wide and len(value) <= broad_limit and len(words) <= 16
                         and first_word not in _LIST_SENTENCE_OPENERS))
    marker = marker_match.group("marker") if marker_match else ""
    # Ordered-list numbering is meaningful narration, not decoration. Keep numeric
    # markers for speech while continuing to omit checkbox/bullet glyphs.
    numbered_marker = bool(re.fullmatch(r"\d{1,3}[.)]", marker))
    speech_text = f"{marker} {value}" if numbered_marker else value
    return {"candidate": bool(strict or wide), "strict": bool(strict),
            "explicit": bool(explicit), "text": value, "speech_text": speech_text,
            "marker": marker, "wide": bool(wide)}


def _is_display_heading_list_item(value, run_lengths, index, next_line=""):
    """Recognize a sentence-case display heading at the end of a list run.

    Job titles such as "Person in Charge of Hiring Lawyers" are longer than the other
    checklist labels but remain list entries when more checklist rows follow. A large
    sentence-case heading such as "More low cost secrets that boost sales" is normally
    the final standalone item immediately before body prose. Use that context instead of
    requiring ALL CAPS or an arbitrary 30-character maximum.
    """
    if not value or index != len(run_lengths) - 1:
        return False
    if not _looks_like_heading_unit(value):
        return False
    if _strong_heading_style(value):
        return True
    words = re.findall(r"[^\W_]+", value, flags=re.UNICODE)
    title_ratio = (sum(bool(word[:1].isupper()) for word in words) / len(words)) if words else 0.0
    # This catches display headings in sentence case, but deliberately excludes long
    # title-case labels (the common style used by job-role checklists).
    sentence_case_display = len(value) >= 28 and len(words) >= 4 and title_ratio < 0.55
    if not sentence_case_display:
        return False
    if next_line and _list_line_info(next_line, 70, allow_wide=False)["strict"]:
        return False
    if len(run_lengths) <= 1:
        return True
    lengths = sorted(int(length) for length in run_lengths[:-1])
    median = lengths[len(lengths) // 2] if lengths else 0
    return len(value) >= max(28, int(median * 1.35))


def _split_unmarked_lines(lines, typical):
    """Split lines into body paragraphs, checklist items and display headings.

    List detection is run-based rather than a greedy per-line decision. Once a list is
    identified (by a marker, an introductory colon, or a run of compact labels), one noisy
    or unusually long OCR line no longer disables splitting for every item after it.
    A single lower-case continuation line is joined to the current item instead of being
    mistaken for a new item. Returns ``[(text, kind_hint)]``.
    """
    cleaned = []
    for raw_line in lines:
        line = re.sub(r"[ \t]+", " ", str(raw_line or "")).strip()
        if not line:
            continue
        flattened_heading = _split_leading_heading_drop_cap(line)
        if flattened_heading:
            cleaned.extend(flattened_heading)
        else:
            cleaned.append(line)
    if not cleaned:
        return []

    infos = [_list_line_info(line, typical, allow_wide=False) for line in cleaned]
    explicit = [info["explicit"] for info in infos]
    strict = [info["strict"] for info in infos]

    # An unusually long label can be retained inside an already-established list run.
    # Do not use this relaxed rule to start a list in the middle of ordinary prose.
    wide_infos = [_list_line_info(line, typical, allow_wide=True) for line in cleaned]

    parts = []
    body_buffer = []
    index = 0
    count = len(cleaned)

    def flush_body():
        if body_buffer:
            parts.append(("body", " ".join(body_buffer).strip()))
            body_buffer.clear()

    while index < count:
        previous_line = cleaned[index - 1] if index > 0 else ""
        prev_finished = bool(previous_line) and _ends_with_terminal(previous_line)
        if index > 0 and _starts_with_known_drop_cap_confusion(cleaned[index]) and prev_finished:
            flush_body()
            body_buffer.append(cleaned[index])
            index += 1
            continue
        prev_colon = bool(previous_line) and previous_line.rstrip().endswith(":")
        next_is_strict = index + 1 < count and strict[index + 1]
        next_is_relaxed = index + 1 < count and wide_infos[index + 1].get("wide", False)
        current_candidate = strict[index] or wide_infos[index].get("wide", False) or explicit[index]
        starts_list = explicit[index] or (
            current_candidate and (prev_colon or (strict[index] and (prev_finished or next_is_strict))
                                   or (prev_finished and next_is_relaxed))
        )

        if not starts_list and _is_page_start_display_heading(cleaned, index):
            flush_body()
            parts.append(("heading", cleaned[index]))
            index += 1
            continue

        # A short standalone title between prose lines is also a separate unit even if
        # it is not a list. _old_inline_heading has the neighbour checks for this case.
        if not starts_list and _old_inline_heading(cleaned, index):
            flush_body()
            parts.append(("heading", cleaned[index]))
            index += 1
            continue

        if not starts_list:
            body_buffer.append(cleaned[index])
            index += 1
            continue

        flush_body()
        item_texts = []          # clean labels used for classification
        item_speech_texts = []   # spoken labels; retains ordered-list numbers
        j = index
        list_context = True
        while j < count:
            info = (infos[j] if strict[j] or explicit[j] else wide_infos[j])
            if not (info.get("strict") or info.get("explicit") or
                    (list_context and info.get("wide"))):
                break
            value = info["text"]
            speech_value = info.get("speech_text", value)
            if not value:
                break

            # Wrapped checklist labels may continue on a lower-case line. Keep that text
            # with its item; it must not terminate the list and cascade into the body.
            while (j + 1 < count and not explicit[j + 1] and
                   _starts_lowercase(cleaned[j + 1])):
                continuation = cleaned[j + 1]
                value = (value + " " + continuation).strip()
                speech_value = (speech_value + " " + continuation).strip()
                j += 1
            item_texts.append(value)
            item_speech_texts.append(speech_value)
            j += 1
            # After the first item, accept one or more wide-but-not-strict labels as part
            # of this established list. Sentence-openers are rejected by _list_line_info.
            list_context = True

        # A lone unmarked candidate is not automatically a checklist. Require an
        # introductory completed line, an explicit marker, a heading, or another item.
        if len(item_texts) == 1 and not explicit[index] and not prev_finished:
            body_buffer.append(item_texts[0])
            index = max(index + 1, j)
            continue

        lengths = [len(value) for value in item_texts]
        for item_index, value in enumerate(item_texts):
            next_line = cleaned[j] if j < count else ""
            is_heading = (
                _strong_heading_style(value)
                or _is_display_heading_list_item(value, lengths, item_index, next_line)
            )
            # Use the clean value for pause/heading classification, but send the
            # preserved numeric marker to TTS (e.g. "1. Cash flow").
            parts.append(("heading" if is_heading else "item", item_speech_texts[item_index]))
        index = max(index + 1, j)

    flush_body()

    units = []
    for kind, text in parts:
        if kind == "body":
            units.append((text, None))
        elif kind == "heading":
            units.append((text, "heading"))
        else:
            units.append((text, "unmarked"))
    return units


_DANGLING_END_WORDS = frozenset({
    "a", "an", "the", "of", "to", "in", "on", "at", "by", "for", "with", "from", "and", "or", "but",
    "as", "into", "upon", "about", "your", "my", "our", "his", "her", "its", "their", "this", "that",
    "than", "between", "through", "over", "under"})


def _is_dangling_line(line):
    """A short line that cannot be finished: it ends in 'of', 'a', 'the', 'and' ... with no
    closing punctuation, so the next line is its continuation (typically a wrapped title)."""
    stripped = str(line or "").strip()
    words = stripped.split()
    if len(words) < 2 or len(stripped) > 140 or _ends_with_terminal(stripped):
        return False
    return re.sub(r"[^A-Za-z]", "", words[-1]).lower() in _DANGLING_END_WORDS and words[-1][-1:].isalpha()


def join_dangling_lines(text):
    """Join a line that ends mid-phrase ('...Important Secrets of a') with the line after it,
    even when OCR/extraction put a blank line between them, so a wrapped title is read as ONE
    unit without a pause in the middle. The cached page text itself is never changed."""
    if not text:
        return text
    result = []
    for raw in str(text).replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        stripped = raw.strip()
        if not stripped:
            result.append(raw)
            continue
        previous = next((i for i in range(len(result) - 1, -1, -1) if result[i].strip()), None)
        if (previous is not None and _is_dangling_line(result[previous])
                and not _LIST_MARKER_RE.match(stripped)):
            del result[previous + 1:]                    # drop blank lines between the two halves
            result[previous] = result[previous].rstrip() + " " + stripped
            continue
        result.append(raw)
    return "\n".join(result)


def _pdf_narration_units(text, split_lines=False):
    """Return ``[(unit_text, kind_hint)]`` for one PDF page.

    Native extraction can place every checklist row in its own blank-line-separated text
    block (especially when rows have generous vertical spacing). OCR often puts the same
    rows in one block with ordinary newlines. Treat adjacent single-line candidate blocks
    as one page-level list run before splitting, so a list does not lose its context at each
    blank line. Multi-line prose blocks remain independent paragraphs.
    """
    if not split_lines:
        return [(unit, None) for unit in _pdf_paragraph_units(text)]
    if not text:
        return []
    text = join_dangling_lines(repair_pdf_line_end_hyphenation(text))
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    blocks = []
    for raw in re.split(r"\n\s*\n", normalized):
        lines = [re.sub(r"[ \t]+", " ", line).strip() for line in raw.split("\n") if line.strip()]
        if lines:
            blocks.append(lines)
    widths = sorted(len(line) for block in blocks for line in block if len(line) >= 30)
    typical = widths[len(widths) // 2] if len(widths) >= 3 else 70

    units = []
    index = 0
    while index < len(blocks):
        block = blocks[index]
        if len(block) == 1:
            # Gather consecutive isolated text blocks that look like compact, unmarked
            # labels. This preserves checklist context even when PyMuPDF inserted blank
            # lines between each visually separated row.
            run = []
            end = index
            while end < len(blocks) and len(blocks[end]) == 1:
                line = blocks[end][0]
                info = _list_line_info(line, typical, allow_wide=True)
                if not (info.get("strict") or info.get("explicit") or info.get("wide")):
                    break
                run.append(line)
                end += 1

            previous_ends_colon = (index > 0 and bool(blocks[index - 1]) and
                                    blocks[index - 1][-1].rstrip().endswith(":"))
            explicit_run = any(_LIST_MARKER_RE.match(line or "") for line in run)
            strict_count = sum(1 for line in run
                               if _list_line_info(line, typical, allow_wide=False).get("strict"))
            # A run made only of broad/long lines is more likely to be ordinary prose.
            # Accept wide-only groups when an intro colon or explicit list marker anchors them.
            if ((len(run) >= 3 and strict_count >= 2)
                    or (len(run) >= 2 and (previous_ends_colon or explicit_run))):
                units.extend((unit, hint) for unit, hint in _split_unmarked_lines(run, typical) if unit)
                index = end
                continue

        units.extend((unit, hint) for unit, hint in _split_unmarked_lines(block, typical) if unit)
        index += 1
    return units


def _classify_pdf_unit(unit):
    if _looks_like_heading_unit(unit):
        return "heading"
    return "paragraph" if _ends_with_terminal(unit) else "unmarked"


def _append_pdf_sentences(sentences, page_number, chunks, pages):
    """Pack complete sentences, keeping their starting PDF page."""
    if not sentences:
        return
    for chunk in _split_long_text(" ".join(sentences)):
        chunks.append(chunk)
        pages.append(page_number)


def _looks_like_heading_unit(text):
    """Conservative text-only heading detector for isolated PDF text blocks.

    This deliberately avoids trying to infer font size from flattened OCR text.
    It recognizes obvious all-caps/title-case headings and short, standalone
    display phrases, while rejecting normal sentence/list paragraphs.
    """
    value = normalize_text(text)
    if not value or len(value) > 160:
        return False
    words = re.findall(r"[^\W_]+(?:['’][^\W_]+)?", value, flags=re.UNICODE)
    if not 2 <= len(words) <= 20:
        return False
    if re.match(r"^(?:\d+[.)]|[•●▪◦*-])\s*", value):
        return False
    if value[-1:] in ".!;:,؟۔":
        return False
    # A block containing internal sentence/phrase punctuation is body text.
    # One terminal question mark is allowed for display headings phrased as a
    # question (common in marketing books and magazine layouts).
    terminal_question = value.endswith("?")
    punctuation_count = sum(value.count(mark) for mark in ".!?؟۔;:,")
    if punctuation_count > (1 if terminal_question else 0):
        return False

    letters = [char for char in value if char.isalpha()]
    if not letters:
        return False
    uppercase_ratio = sum(char.isupper() for char in letters) / len(letters)
    titlecase_ratio = sum(bool(word[:1].isupper()) for word in words) / len(words)
    strong_heading_style = uppercase_ratio >= 0.55 or titlecase_ratio >= 0.65
    if strong_heading_style:
        return True
    if terminal_question:
        return False

    # Some printed display headings use sentence case rather than title case
    # (for example, "Prepare yourself to write"). Keep this fallback short and
    # reject common sentence openings to avoid pausing every short sentence.
    first = words[0].casefold()
    sentence_openers = {
        "a", "an", "and", "as", "at", "because", "but", "for", "from",
        "he", "here", "however", "i", "if", "in", "it", "on", "or",
        "she", "so", "that", "the", "there", "they", "this", "to",
        "we", "when", "where", "which", "while", "who", "you",
    }
    return (len(value) <= 58 and 3 <= len(words) <= 8 and first not in sentence_openers)


def _safe_pause(value, default=0.0):
    try:
        return max(0.0, min(3.0, float(value)))
    except (TypeError, ValueError):
        return float(default)



# ---- extracted from Heshbil app.py: running headers ----
def _running_header_tokens(text: str) -> list[str]:
    """Tokenize the leading margin text for conservative running-header detection."""
    import unicodedata
    prefix = "\n".join((text or "").replace("\r", "\n").splitlines()[:2])[:220]
    prefix = unicodedata.normalize("NFKC", prefix).casefold()
    tokens = re.findall(r"[^\W_]+", prefix, flags=re.UNICODE)
    # Ignore a page number printed before the running title.
    while tokens and (tokens[0].isdecimal() or
                      re.fullmatch(r"[ivxlcdm]{1,6}", tokens[0], flags=re.I)):
        tokens.pop(0)
    return tokens[:14]


def _header_prefix_candidates(records, required):
    """Return the strongest repeated leading phrase for a set of pages."""
    page_sets = {}
    for page_number, tokens in records:
        for length in range(3, min(10, len(tokens)) + 1):
            key = tuple(tokens[:length])
            if sum(len(token) for token in key) >= 12:
                page_sets.setdefault(key, set()).add(int(page_number))
    candidates = [
        (len(key), len(page_numbers), key)
        for key, page_numbers in page_sets.items()
        if len(page_numbers) >= int(required)
    ]
    if not candidates:
        return None
    candidates.sort(key=lambda item: (item[0], item[1]), reverse=True)
    _length, _count, key = candidates[0]
    return key


def _header_matches_book_title(header_tokens, book_title):
    """Return True when a normalized running phrase is the book's title prefix."""
    if not header_tokens or not str(book_title or "").strip():
        return False
    import unicodedata
    title = unicodedata.normalize("NFKC", str(book_title)).casefold()
    title_tokens = re.findall(r"[^\W_]+", title, flags=re.UNICODE)
    if len(title_tokens) < 3:
        return False
    # Library titles often append source labels such as '(PDFDrive)'. A page
    # header matching the leading title words is still the book's running title.
    return (len(header_tokens) <= len(title_tokens) and
            tuple(title_tokens[:len(header_tokens)]) == tuple(header_tokens))


def _detect_repeated_running_headers(page_texts, book_title=""):
    """Detect ordinary and alternating odd/even running headers.

    Many printed books use two different top-margin strings on facing pages:
    the book title on one parity and the current chapter title on the other.
    The earlier single-candidate detector found only one of those strings.

    Results are ``(tokens, preserve_first_page)`` pairs. A ``None`` preserve
    page means suppress every occurrence (appropriate for the known book title).
    For a repeated non-book-title phrase, preserve its first occurrence because
    it may be the genuine chapter heading; suppress later repetitions.
    """
    import unicodedata
    records = []
    for page_number, text in (page_texts or []):
        if not str(text or "").strip():
            continue
        tokens = _running_header_tokens(str(text))
        if len(tokens) >= 3:
            records.append((int(page_number), tokens))
    if len(records) < 3:
        return []

    # Detect independently on even/odd physical PDF pages FIRST. If we check
    # the all-page candidate first, the more frequent of two alternating headers
    # wins and the other (usually the chapter title) is missed.
    # Requiring two
    # occurrences on BOTH sides prevents a two-page repeated phrase from being
    # mistaken for a running head, while recognizing an alternating pair after
    # four pages (two occurrences per header).
    by_parity = {0: [], 1: []}
    for page_number, tokens in records:
        by_parity[page_number % 2].append((page_number, tokens))
    parity_headers = {}
    for parity, group in by_parity.items():
        if len(group) < 2:
            continue
        candidate = _header_prefix_candidates(group, 2)
        if candidate:
            support_pages = [page for page, tokens in group
                             if tuple(tokens[:len(candidate)]) == tuple(candidate)]
            parity_headers[parity] = (candidate, support_pages)

    if len(parity_headers) == 2:
        left = parity_headers[0][0]
        right = parity_headers[1][0]
        if left != right:
            detected = []
            for candidate, support_pages in parity_headers.values():
                preserve_first = (None if _header_matches_book_title(candidate, book_title)
                                  else min(support_pages))
                detected.append((candidate, preserve_first))
            return detected

    # If the same phrase repeats on both parities (or no alternating pair was
    # found), use the original all-page detector. This also keeps the prior
    # behavior for book titles printed on every single page.
    global_required = max(3, int(math.ceil(len(records) * 0.22)))
    global_header = _header_prefix_candidates(records, global_required)
    if global_header:
        if not book_title or _header_matches_book_title(global_header, book_title):
            return [(global_header, None)]
        first_page = min(page for page, tokens in records
                         if tuple(tokens[:len(global_header)]) == tuple(global_header))
        return [(global_header, first_page)]

    # A phrase repeated at least three times on just one parity is also likely
    # to be a running chapter header. Preserve its first occurrence unless it
    # matches the explicit library title.
    for group in by_parity.values():
        if len(group) < 3:
            continue
        candidate = _header_prefix_candidates(group, 3)
        if candidate:
            support_pages = [page for page, tokens in group
                             if tuple(tokens[:len(candidate)]) == tuple(candidate)]
            preserve_first = (None if _header_matches_book_title(candidate, book_title)
                              else min(support_pages))
            return [(candidate, preserve_first)]
    return []

def _strip_repeated_running_header(text: str, header_tokens) -> str:
    """Remove a detected running title from the very start of one page only."""
    if not header_tokens or not text:
        return text or ""
    token_matches = list(re.finditer(r"[^\W_]+", text, flags=re.UNICODE))
    if not token_matches:
        return text
    # Detection ignores a leading printed page number; remove it along with
    # the running header so it is not spoken as an orphaned numeral.
    start_index = 0
    if (token_matches[0].group(0).isdecimal() or
            re.fullmatch(r"[ivxlcdm]{1,6}", token_matches[0].group(0), flags=re.I)):
        start_index = 1
    if len(token_matches) - start_index < len(header_tokens):
        return text
    # Tokens are Unicode-normalized/case-folded exactly as in detection.
    import unicodedata
    actual = [unicodedata.normalize("NFKC", m.group(0)).casefold()
              for m in token_matches[start_index:start_index + len(header_tokens)]]
    if tuple(actual) != tuple(header_tokens):
        return text
    end = token_matches[start_index + len(header_tokens) - 1].end()
    remainder = text[end:]
    # Remove only separator marks after the header, not the first body word.
    remainder = re.sub(r"^[\s:|—–•·]+", "", remainder, count=1)
    return remainder.lstrip()


_PAGE_FOLIO_LINE_RE = re.compile(r"^(?:[0-9]{1,4}|[ivxlcdm]{2,8})$", re.IGNORECASE)


def _is_standalone_page_folio(value):
    """True only for an isolated numeric/Roman folio token, not list markers or prose."""
    import unicodedata
    token = unicodedata.normalize("NFKC", str(value or "")).strip()
    token = token.translate(DIGIT_MAP)
    return bool(_PAGE_FOLIO_LINE_RE.fullmatch(token))


def _strip_edge_page_folio_blocks_for_speech(text):
    """Remove a clearly isolated trailing folio block (legacy OCR safeguard).

    The stronger sequence-aware detector below handles top or bottom folios that
    native PDF extraction places on a single line rather than a blank-line block.
    This fallback is retained for PaddleOCR pages whose layout engine has already
    separated a geometrically certain footer folio from the body.
    """
    value = str(text or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if not value:
        return value
    blocks = re.split(r"\n[ \t]*\n+", value)
    if len(blocks) < 2:
        return value
    tail = blocks[-1].strip()
    body = " ".join(blocks[:-1]).strip()
    if (_is_standalone_page_folio(tail) and
            sum(char.isalpha() for char in body) >= 60):
        blocks.pop()
    return "\n\n".join(block.strip() for block in blocks if block.strip()).strip()


def _folio_number_value(token):
    """Convert decimal or Roman folio labels to comparable integers."""
    import unicodedata
    value = unicodedata.normalize("NFKC", str(token or "")).strip().translate(DIGIT_MAP)
    if value.isdecimal():
        try:
            return int(value)
        except ValueError:
            return None
    roman = value.upper()
    if not re.fullmatch(r"[IVXLCDM]{1,8}", roman):
        return None
    values = {"I": 1, "V": 5, "X": 10, "L": 50, "C": 100, "D": 500, "M": 1000}
    total = 0
    previous = 0
    for char in reversed(roman):
        current = values[char]
        total += -current if current < previous else current
        previous = max(previous, current)
    return total


def _detect_sequential_page_folios(page_texts, minimum_pages=3):
    """Find standalone top/bottom numbers that form a printed folio sequence.

    A bare number is ambiguous: it may be a year, a list item, a section number,
    or a page label. We only classify it as a page folio when the same edge
    (leading/trailing) on at least three distinct PDF pages follows one consistent
    printed-number offset. This works with sparse OCR caches too, because the
    number-to-PDF-page offset remains constant when intermediate pages are absent.
    """
    candidates = []
    for page_number, text in (page_texts or []):
        value = str(text or "").replace("\r\n", "\n").replace("\r", "\n")
        lines = [line.strip() for line in value.split("\n") if line.strip()]
        if len(lines) < 2:
            continue
        for edge, token in (("leading", lines[0]), ("trailing", lines[-1])):
            if not _is_standalone_page_folio(token):
                continue
            body_lines = lines[1:] if edge == "leading" else lines[:-1]
            body = " ".join(body_lines)
            if sum(char.isalpha() for char in body) < 45:
                continue
            number = _folio_number_value(token)
            if number is not None:
                candidates.append((int(page_number), edge, number))

    # Group by physical edge and fixed offset (printed number - zero-based PDF page).
    groups = {}
    for page_number, edge, number in candidates:
        groups.setdefault((edge, number - page_number), set()).add(page_number)
    confirmed = {
        (page_number, edge)
        for page_number, edge, number in candidates
        if len(groups.get((edge, number - page_number), ())) >= int(minimum_pages)
    }
    return confirmed


def _strip_confirmed_edge_folio(text, edges):
    """Remove only the edge line(s) already confirmed as sequential page folios."""
    if not edges:
        return str(text or "").strip()
    lines = str(text or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    if "leading" in edges:
        index = next((i for i, line in enumerate(lines) if line.strip()), None)
        if index is not None and _is_standalone_page_folio(lines[index].strip()):
            lines.pop(index)
    if "trailing" in edges:
        index = next((i for i in range(len(lines) - 1, -1, -1) if lines[i].strip()), None)
        if index is not None and _is_standalone_page_folio(lines[index].strip()):
            lines.pop(index)
    # Collapse only excess blank lines created by removing the folio; preserve
    # intentional paragraph separation everywhere else.
    value = "\n".join(lines).strip()
    value = re.sub(r"\n[ \t]*\n(?:[ \t]*\n)+", "\n\n", value)
    return value


def narration_page_texts_without_running_headers(page_texts, book_title=""):
    """Return narration text with repeated book and alternating chapter headers removed.

    The original cache is never modified. When the same phrase recurs on every
    page it is stripped as before. When facing pages alternate between the book
    title and chapter title, the book title is stripped on every occurrence while
    the first chapter-title occurrence is retained as genuine chapter content;
    later copies of that chapter running head are omitted from speech.
    """
    ordered = sorted(list(page_texts or []), key=lambda item: int(item[0]))
    headers = _detect_repeated_running_headers(ordered, book_title=book_title)
    confirmed_folios = _detect_sequential_page_folios(ordered)
    folio_edges_by_page = {}
    for page_number, edge in confirmed_folios:
        folio_edges_by_page.setdefault(int(page_number), set()).add(edge)
    cleaned = []
    for page_number, text in ordered:
        value = str(text or "")
        for header_tokens, preserve_first_page in headers:
            if preserve_first_page is None or int(page_number) != int(preserve_first_page):
                value = _strip_repeated_running_header(value, header_tokens)
        # A printed folio may be the first line, the last line, or be attached to
        # a line-wrapped text block. Remove only edge numbers that form a stable
        # sequence across at least three PDF pages. The legacy OCR-footer rule is
        # retained for geometrically separated PaddleOCR footer blocks.
        value = _strip_confirmed_edge_folio(value, folio_edges_by_page.get(int(page_number), set()))
        value = _strip_edge_page_folio_blocks_for_speech(value)
        cleaned.append((int(page_number), value))
    return cleaned



# ---- extracted from Heshbil app.py: build_pdf_segments ----
def build_pdf_segments(page_texts, book_title="", include_cues=False,
                       paragraph_pause=0.7, heading_pause=0.7,
                       unmarked_pause=0.0, long_pause=0.0, long_paragraph_chars=600):
    """Build page-local narration chunks and suppress repeated running titles.

    Narration remains segmented *within each physical page*, preserving the
    selected page's opening words. Before segmentation, a conservative
    cross-page pass detects recurring top-margin title text. Such headers are
    omitted from speech only; page text preview, search and exports keep the
    original extracted text. One-off chapter headings are preserved; for alternating book/chapter
    headers, the first chapter-title occurrence is kept and later copies skipped.

    Smart Reading: `unmarked_pause` is the silence after a short line/paragraph that does not
    end with punctuation (list items, titles, captions) and `long_pause` the silence after a
    paragraph of at least `long_paragraph_chars` characters. If BOTH are 0 the behaviour is
    exactly what it was before these options existed.
    """
    chunks, pages, cues = [], [], []
    paragraph_pause = _safe_pause(paragraph_pause)
    heading_pause = _safe_pause(heading_pause)
    unmarked_pause = _safe_pause(unmarked_pause)
    long_pause = _safe_pause(long_pause)
    try:
        long_chars = max(150, int(long_paragraph_chars))
    except (TypeError, ValueError):
        long_chars = 600
    narration_pages = narration_page_texts_without_running_headers(page_texts, book_title=book_title)

    if unmarked_pause <= 0 and long_pause <= 0:
        have_previous_unit = False
        previous_was_heading = False
        for page_number, text in narration_pages:
            for unit in _pdf_paragraph_units(text):
                unit = _repair_drop_cap_initial_word(unit)
                is_heading = _looks_like_heading_unit(unit)
                if is_heading:
                    pause_before = heading_pause
                    pause_after = heading_pause
                else:
                    # The preceding heading already contributes its trailing pause;
                    # do not stack a second paragraph pause immediately afterward.
                    pause_before = (paragraph_pause if have_previous_unit and not previous_was_heading else 0.0)
                    pause_after = 0.0
                sentences = split_complete_sentences(unit)
                if not sentences and normalize_text(unit):
                    sentences = [normalize_text(unit)]
                before_count = len(chunks)
                _append_pdf_sentences(sentences, int(page_number), chunks, pages)
                added = len(chunks) - before_count
                if added:
                    for part in range(added):
                        cues.append({
                            "pause_before": pause_before if part == 0 else 0.0,
                            "pause_after": pause_after if part == added - 1 else 0.0,
                            "kind": "heading" if is_heading else "paragraph",
                        })
                    have_previous_unit = True
                    previous_was_heading = is_heading
        return (chunks, pages, cues) if include_cues else (chunks, pages)

    # ---- Smart Reading with unmarked/long-paragraph pauses -----------------------------
    infos = []                      # one entry per narration unit, across all pages
    for page_number, text in narration_pages:
        for unit, hint in _pdf_narration_units(text, split_lines=(unmarked_pause > 0)):
            unit = _repair_drop_cap_initial_word(unit)
            kind = hint or _classify_pdf_unit(unit)
            sentences = split_complete_sentences(unit)
            if not sentences and normalize_text(unit):
                sentences = [normalize_text(unit)]
            before_count = len(chunks)
            _append_pdf_sentences(sentences, int(page_number), chunks, pages)
            added = len(chunks) - before_count
            if not added:
                continue
            for _part in range(added):
                cues.append({"pause_before": 0.0, "pause_after": 0.0, "kind": kind})
            last_word = (re.findall(r"[^\W_]+", unit, flags=re.UNICODE) or [""])[-1].casefold()
            infos.append({"kind": kind, "chars": len(normalize_text(unit)), "first": before_count,
                          "last": len(chunks) - 1, "starts_lower": _starts_lowercase(unit),
                          "open_end": last_word in _DANGLING_WORDS})   # "... up to": the sentence goes on
    # One silence per boundary, decided from BOTH neighbours (so pauses never stack up).
    for index, unit in enumerate(infos):
        if index == 0:
            if unit["kind"] == "heading":
                cues[unit["first"]]["pause_before"] = heading_pause
            continue
        previous = infos[index - 1]
        if previous["kind"] == "heading":
            gap = heading_pause
        elif unit["kind"] == "heading":
            # When a checklist/list item is immediately followed by a display heading,
            # honour both semantics: it is the end of the list item AND the approach to
            # a heading. Use the longer configured silence rather than silently replacing
            # the user's list-item pause with the shorter heading pause.
            gap = heading_pause
            if previous["kind"] == "unmarked":
                gap = max(gap, unmarked_pause)
            if previous["chars"] >= long_chars:
                gap = max(gap, long_pause)
        else:
            gap = paragraph_pause
            # No extra pause when the sentence simply goes on (e.g. onto the next page).
            if previous["kind"] == "unmarked" and not unit["starts_lower"] and not previous["open_end"]:
                gap = max(gap, unmarked_pause)
            if previous["chars"] >= long_chars:
                gap = max(gap, long_pause)
        cues[previous["last"]]["pause_after"] = gap
    if infos and infos[-1]["kind"] == "heading":
        cues[infos[-1]["last"]]["pause_after"] = heading_pause
    return (chunks, pages, cues) if include_cues else (chunks, pages)




# ==========================================================================
# Heshmat integration: settings, and the connection to Narrator playback
# ==========================================================================
# Everything above is Heshbil's Smart Reading code. Everything below is new and
# only wires it to Heshmat.

SMART_PAUSE_DEFAULTS = {
    "smart_pauses_enabled": True,
    "paragraph_pause_seconds": 0.7,   # between ordinary paragraphs
    "heading_pause_seconds": 0.7,     # before and after a heading
    "unmarked_pause_seconds": 0.6,    # after list items / titles / captions (lines with no end punctuation)
    "long_pause_seconds": 0.8,        # extra pause after a long paragraph
    "long_paragraph_chars": 600,      # what counts as "long"
}
PAUSE_SECONDS_RANGE = (0.0, 3.0)
LONG_PARAGRAPH_CHARS_RANGE = (150, 5000)


def normalize_smart_pause_settings(raw=None):
    """Return a complete, validated settings dict (unknown or invalid values fall back to defaults)."""
    raw = raw if isinstance(raw, dict) else {}
    defaults = SMART_PAUSE_DEFAULTS
    result = {"smart_pauses_enabled": bool(raw.get("smart_pauses_enabled", defaults["smart_pauses_enabled"]))}
    for key in ("paragraph_pause_seconds", "heading_pause_seconds",
                "unmarked_pause_seconds", "long_pause_seconds"):
        result[key] = round(_safe_pause(raw.get(key, defaults[key]), default=defaults[key]), 1)
    try:
        chars = int(float(raw.get("long_paragraph_chars", defaults["long_paragraph_chars"])))
    except (TypeError, ValueError):
        chars = defaults["long_paragraph_chars"]
    low, high = LONG_PARAGRAPH_CHARS_RANGE
    result["long_paragraph_chars"] = max(low, min(high, chars))
    return result


def smart_pause_signature(settings):
    """Hashable summary of every setting that changes generated pauses or unit boundaries."""
    s = normalize_smart_pause_settings(settings)
    return (s["smart_pauses_enabled"], s["paragraph_pause_seconds"], s["heading_pause_seconds"],
            s["unmarked_pause_seconds"], s["long_pause_seconds"], s["long_paragraph_chars"])


def build_narration_segments(page_texts, book_title="", settings=None):
    """(chunks, pages, cues) for PDF narration, built from the user's Smart Pause settings.

    With Smart Pause switched off every pause is 0, which is exactly how the
    narrator behaved before Smart Pause existed.
    """
    s = normalize_smart_pause_settings(settings)
    on = s["smart_pauses_enabled"]
    return build_pdf_segments(
        page_texts, book_title=book_title, include_cues=True,
        paragraph_pause=(s["paragraph_pause_seconds"] if on else 0.0),
        heading_pause=(s["heading_pause_seconds"] if on else 0.0),
        unmarked_pause=(s["unmarked_pause_seconds"] if on else 0.0),
        long_pause=(s["long_pause_seconds"] if on else 0.0),
        long_paragraph_chars=s["long_paragraph_chars"],
    )


class PdfPageSegmenter:
    """Builds narration segments one physical PDF page at a time, with Smart Pause cues.

    Heshbil builds the segments of a whole book at once. Heshmat's Narrator reads
    a page at a time (so a page that still needs OCR never blocks the start), so
    this class runs Heshbil's own ``build_pdf_segments`` over a small window of
    neighbouring pages. The window is what lets it detect running headers and
    page numbers, and decide the pause between the last unit of the previous
    page and the first unit of this one.

    ``text_for_page(index)`` must return the page's current text (native or OCR).
    A sentence that is cut off at the bottom of a page is carried to the start of
    the next page, as the Narrator did before Smart Pause was added back.
    """
    WINDOW = 8

    def __init__(self, page_count, text_for_page, book_title="", settings=None):
        self.page_count = int(page_count)
        self.text_for_page = text_for_page
        self.book_title = str(book_title or "")
        self.settings = normalize_smart_pause_settings(settings)
        self.carry = ""

    def set_settings(self, settings):
        self.settings = normalize_smart_pause_settings(settings)

    def segments_for_page(self, page, first_in_session=False):
        """List of ``(text, cue)`` for ``page`` (empty if it has nothing to say)."""
        page = int(page)
        low, high = max(0, page - self.WINDOW), min(self.page_count, page + self.WINDOW + 1)
        carry = self.carry
        pairs = []
        for index in range(low, high):
            pairs.append((index, str(self.text_for_page(index) or "")))
        chunks, pages, cues = build_narration_segments(pairs, self.book_title, self.settings)
        own = [k for k, number in enumerate(pages) if int(number) == page]
        if not own:
            return []           # nothing readable here; a carried sentence waits for the next page
        out = [[chunks[k], dict(cues[k])] for k in own]
        if carry:
            # Joined AFTER running headers were removed, so a header is never glued to the sentence.
            out[0][0] = f"{carry} {out[0][0]}"

        # The pause between the previous page's last unit and this page's first
        # unit is decided from both neighbours. It becomes this unit's
        # pause_before; the previous page's own pause_after is always 0, so the
        # two never stack.
        previous = [k for k, number in enumerate(pages) if int(number) < page]
        gap = float(cues[previous[-1]].get("pause_after", 0.0)) if previous else 0.0
        if first_in_session or carry:
            # Nothing to pause after (start of narration), or the carried sentence simply continues.
            out[0][1]["pause_before"] = 0.0
        else:
            out[0][1]["pause_before"] = max(float(out[0][1].get("pause_before", 0.0)), gap)
        out[-1][1]["pause_after"] = 0.0

        self.carry = ""
        if page + 1 < self.page_count:
            following = [chunks[k] for k, number in enumerate(pages) if int(number) == page + 1]
            self.carry = self._take_unfinished_sentence(out, page, following[0] if following else "")
        return [(text, cue) for text, cue in out if has_speakable_text(text)]

    def _take_unfinished_sentence(self, out, page, next_page_start=""):
        """Cut a sentence that continues on the next page off the end of ``out``.

        ``next_page_start`` is the first unit of the next page (running header already
        removed). When that page is known to start a new sentence, nothing is cut off;
        when it is unknown (e.g. still waiting for OCR) the sentence is carried, as the
        Narrator always did.
        """
        text, cue = out[-1]
        if cue.get("kind") == "heading":
            return ""
        sentences = split_complete_sentences(text)
        if not sentences or has_sentence_ending(sentences[-1]):
            return ""
        if next_page_start and not _starts_lowercase(next_page_start):
            return ""
        carried = sentences.pop()
        out[-1][0] = " ".join(sentences)
        return carried


def has_speakable_text(text):
    return bool(re.search(r"[^\W_]", text or ""))


class SmartPauseStore:
    """Smart Pause settings, stored with Heshmat's own settings (same keys Heshbil used)."""

    def __init__(self, backend):
        self.backend = backend
        self._lock = threading.Lock()

    def get(self):
        return normalize_smart_pause_settings(self.backend.get_settings())

    def update(self, key, value):
        if key not in SMART_PAUSE_DEFAULTS:
            raise KeyError(key)
        if key == "smart_pauses_enabled":
            value = bool(value)
        merged = self.get()
        merged[key] = value
        return self._write(normalize_smart_pause_settings(merged))

    def reset(self):
        return self._write(dict(SMART_PAUSE_DEFAULTS))

    def _write(self, values):
        from backend import atomic_json_write
        with self._lock:
            data = self.backend.get_settings()
            data.update(values)
            atomic_json_write(self.backend.settings_file, data)
        return dict(values)


class SmartPauseApiMixin:
    """pywebview methods behind the Smart Pause controls (Voice & playback page)."""

    def __init__(self, backend):
        super().__init__(backend)
        self._smart = SmartPauseStore(backend)

    def smart_pause_get(self):
        return {"ok": True, "settings": self._smart.get(), "defaults": dict(SMART_PAUSE_DEFAULTS),
                "limits": {"seconds": list(PAUSE_SECONDS_RANGE), "chars": list(LONG_PARAGRAPH_CHARS_RANGE)}}

    def smart_pause_set(self, key, value):
        try:
            settings = self._smart.update(str(key), value)
        except KeyError:
            return {"ok": False, "error": "Unsupported Smart Pause setting."}
        except OSError as exc:
            return {"ok": False, "error": f"Could not save the setting: {exc}"}
        return {"ok": True, "settings": settings}

    def smart_pause_reset(self):
        try:
            return {"ok": True, "settings": self._smart.reset()}
        except OSError as exc:
            return {"ok": False, "error": f"Could not save the settings: {exc}"}
