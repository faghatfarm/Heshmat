"""OCR bookkeeping helpers for Heshmat, extracted unchanged from Heshbil Reader V2.11.59.

These are the pure functions behind Heshbil's OCR behaviour: provenance tags for
every page (Native / OCR engine / partial / native-kept / mixed), the rules that
decide when a page needs OCR, how a fresh OCR result is merged with native PDF
text, native-text quality checks, OCR layout/title grouping and the background
OCR scheduling decisions. They are separated from Heshbil's Tk application so
importing this module never creates a window or any Heshbil data folder.
"""
from __future__ import annotations

import hashlib
import re
import unicodedata
from difflib import SequenceMatcher
from pathlib import Path

from ocr_engine import LANGUAGES as OCR_LANGUAGES, ocr_text_score  # noqa: F401
from paddle_ocr_engine import title_line_groups

EXTRACT_VERSION = 7
OCR_ALGORITHM_VERSION = 10  # Tesseract pipeline remains unchanged
PADDLE_OCR_ALGORITHM_VERSION = 15  # independent OCR passes for verified landscape spreads
OCR_ENGINES = {"tesseract": "Tesseract", "paddle": "PaddleOCR"}
DEFAULT_OCR_ENGINE = "tesseract"
PDF_CACHE_SCHEMA_VERSION = 2
NATIVE_MANUAL_SOURCE_TAG = "native-manual"  # user explicitly chose embedded PDF text for this page
PAGE_EDITED_SOURCE_TAG = NATIVE_MANUAL_SOURCE_TAG + "|edited"
AUTO_OCR_START_BUFFER_SECONDS = 5.5
AUTO_OCR_CRITICAL_BUFFER_SECONDS = 1.5
AUTO_OCR_SHUTDOWN_GRACE_SECONDS = 2.5
AUTO_OCR_CPU_THREADS = 1



# ---- extracted from Heshbil app.py: pdf_signature ----
def pdf_signature(path):
    """Return a robust, inexpensive signature for a PDF text/render cache.

    Nanosecond timestamps avoid the old whole-second collision. A small
    first/last-chunk digest also catches common same-size replacements when
    timestamps are preserved by file-copy or synchronization tools.
    """
    path = Path(path)
    st = path.stat()
    digest = hashlib.sha256()
    chunk_size = 64 * 1024
    with path.open("rb") as stream:
        first = stream.read(chunk_size)
        digest.update(first)
        if st.st_size > chunk_size:
            try:
                stream.seek(max(0, st.st_size - chunk_size))
                last = stream.read(chunk_size)
                digest.update(last)
            except OSError:
                pass
    return [int(st.st_size), int(getattr(st, "st_mtime_ns", int(st.st_mtime * 1e9))),
            int(getattr(st, "st_ctime_ns", int(st.st_ctime * 1e9))),
            int(getattr(st, "st_dev", 0)), int(getattr(st, "st_ino", 0)),
            digest.hexdigest(), EXTRACT_VERSION]



# ---- extracted from Heshbil app.py: OCR provenance tags, merge rules, quality, scheduling ----
def ocr_cache_tag(engine: str, language: str) -> str:
    """Versioned provenance tag so different OCR engines never share completion state."""
    if engine not in OCR_ENGINES:
        raise ValueError(f"Unknown OCR engine: {engine}")
    if language not in OCR_LANGUAGES:
        raise ValueError(f"Unknown OCR language: {language}")
    algorithm_version = (PADDLE_OCR_ALGORITHM_VERSION if engine == "paddle"
                         else OCR_ALGORITHM_VERSION)
    return f"{engine}|{language}|ocr-v{algorithm_version}"


def _legacy_compatible_ocr_tags(expected: str) -> list[str]:
    """Return previously completed Paddle versions that remain valid in cache.

    The v15 update recognizes verified landscape spreads as two independent
    page images. It must not queue every existing book for OCR again. Existing
    v14, v13 and v12 output remains usable until a user explicitly re-runs OCR.
    """
    if not expected.startswith("paddle|"):
        return []
    if expected.endswith("|ocr-v15"):
        return [expected[:-len("ocr-v15")] + "ocr-v14",
                expected[:-len("ocr-v15")] + "ocr-v13",
                expected[:-len("ocr-v15")] + "ocr-v12"]
    if expected.endswith("|ocr-v14"):
        return [expected[:-len("ocr-v14")] + "ocr-v13",
                expected[:-len("ocr-v14")] + "ocr-v12"]
    if expected.endswith("|ocr-v13"):
        return [expected[:-len("ocr-v13")] + "ocr-v12"]
    return []


def _legacy_compatible_ocr_tag(expected: str) -> str | None:
    """Compatibility wrapper returning the nearest prior Paddle version."""
    tags = _legacy_compatible_ocr_tags(expected)
    return tags[0] if tags else None


def _tag_parts(tag: str) -> set[str]:
    """Return non-empty provenance suffix/marker parts from a page tag."""
    return {part for part in str(tag or "").strip().split("|") if part}


def _tag_has_native_kept(tag: str) -> bool:
    """Whether a page's current text retains its embedded-PDF layer."""
    return "native-kept" in _tag_parts(tag)


def _ocr_tag_matches(tag: str, expected: str) -> bool:
    """Match this engine/version while tolerating non-partial provenance markers.

    `partial` is intentionally NOT accepted: partial pages must remain eligible
    for another OCR attempt. `mixed` and `native-kept` describe provenance, not
    a different OCR model/version.
    """
    parts = [part for part in str(tag or "").strip().split("|") if part]
    allowed_suffixes = {"native-kept", "mixed"}
    candidates = [str(expected or "").split("|")]
    candidates.extend(tag.split("|") for tag in _legacy_compatible_ocr_tags(expected))
    for prefix in candidates:
        if parts[:len(prefix)] == prefix:
            suffixes = parts[len(prefix):]
            return all(part in allowed_suffixes for part in suffixes)
    return False


def is_manual_native_source_tag(tag: str) -> bool:
    """True when the user explicitly chose the PDF's embedded text for a page."""
    return str(tag or "").strip().startswith(NATIVE_MANUAL_SOURCE_TAG)


def is_edited_page_tag(tag: str) -> bool:
    """True when the user typed this page text and chose to keep it."""
    return "edited" in _tag_parts(str(tag or ""))


def pdf_page_text_source_kind(tag: str) -> str:
    """Return the source that actually contributed to the active page text.

    A page marked `mixed` contains native PDF text plus newly recognized OCR
    content, so it must not be reported as Native-only. A `native-kept` page
    without `mixed` means OCR was checked but did not contribute to the saved
    text; the embedded PDF text remains active.
    """
    value = str(tag or "").strip()
    parts = _tag_parts(value)
    if is_manual_native_source_tag(value) or "native-manual" in parts:
        return "native"
    if "mixed" in parts:
        return "ocr"
    if (not value or "native-kept" in parts or
            value.endswith(("|error", "|no-text"))):
        return "native"
    return "ocr"


def pdf_page_text_source_label(tag: str) -> str:
    """Describe which text source currently feeds narration for one PDF page."""
    value = str(tag or "").strip()
    parts = _tag_parts(value)
    if pdf_page_text_source_kind(value) == "native":
        if "edited" in parts:
            return "Text edited by you"
        if "native-kept" in parts and len(value.split("|")) >= 3:
            return "Native PDF text · OCR checked"
        return "Native PDF text"
    engine = value.split("|", 1)[0]
    return f"OCR · {OCR_ENGINES.get(engine, engine.title())}"


def build_ocr_page_source_tag(expected_tag: str, is_partial: bool = False,
                              native_kept: bool = False,
                              ocr_contributed: bool = False) -> str:
    """Build a stable page-source tag after an OCR result is merged.

    `native-kept` preserves the embedded layer for cache/selection logic.
    `mixed` separately records that OCR added content to that retained layer,
    allowing the UI to report OCR as an active contributor instead of Native-only.
    """
    tag = str(expected_tag or "")
    if is_partial:
        tag += "|partial"
    if native_kept and ocr_contributed:
        tag += "|mixed"
    if native_kept:
        tag += "|native-kept"
    return tag


def pdf_page_text_source_badge(tag: str, has_text: bool = True):
    """Return (kind, user-facing status) without guessing on empty pages."""
    if not has_text:
        return "empty", "NO TEXT YET"
    kind = pdf_page_text_source_kind(tag)
    if kind == "native":
        return "native", pdf_page_text_source_label(tag).upper()
    value = str(tag or "").strip()
    engine = value.split("|", 1)[0]
    return "ocr", f"OCR · {OCR_ENGINES.get(engine, engine.title())}"


def page_has_native_text_to_confirm(page_number: int, page_texts, ocr_page_languages) -> bool:
    """True when a page has text that has not been replaced by an OCR result."""
    has_text = any(int(number) == int(page_number) and str(text).strip()
                   for number, text in (page_texts or []))
    tag = str((ocr_page_languages or {}).get(str(int(page_number)), ""))
    return has_text and (not tag or _tag_has_native_kept(tag) or
                         is_manual_native_source_tag(tag))


def should_preserve_existing_native_text(page_number: int, old_text: str, new_ocr_text: str,
                                         previous_ocr_pages) -> bool:
    """Protect genuine native text, but let a newly selected OCR engine replace old OCR."""
    if not str(old_text or "").strip() or not str(new_ocr_text or "").strip():
        return False
    tag = str((previous_ocr_pages or {}).get(str(int(page_number)), ""))
    if tag and not _tag_has_native_kept(tag) and not is_manual_native_source_tag(tag):
        return False  # The cached text came from an earlier OCR attempt, not native extraction.
    return ocr_text_score(old_text) > ocr_text_score(new_ocr_text) * 1.08


def previous_page_text_is_ocr_only(page_number: int, previous_ocr_pages) -> bool:
    """True when cached page text came from OCR rather than the PDF text layer.

    When the OCR algorithm version changes, replace prior OCR-only output with
    the fresh recognition result. Merging old and new OCR lines can preserve
    hallucinated fragments that the improved geometry-aware deduplicator fixes.
    Native-kept pages are deliberately excluded so their genuine PDF text stays.
    """
    tag = str((previous_ocr_pages or {}).get(str(int(page_number)), ""))
    return bool(tag) and not _tag_has_native_kept(tag) and not is_manual_native_source_tag(tag)


def restore_native_one_letter_confusions(native_text: str, ocr_text: str) -> str:
    """Restore high-confidence one-letter words that OCR fused or read as digits.

    This is intentionally narrow: when two page readings otherwise have the
    same token sequence, keep native ``I`` over OCR ``1``; when OCR fuses a
    native one-letter word plus the following word into one token (for example
    ``I raced`` -> ``Traced``), restore the native boundary. All other OCR
    corrections remain untouched.
    """
    native_lines = [line.strip() for line in str(native_text or "").splitlines() if line.strip()]
    ocr_lines = str(ocr_text or "").splitlines()
    if not native_lines or not ocr_lines:
        return str(ocr_text or "")

    def tokens(line):
        return re.findall(r"[A-Za-z0-9]+", line)

    def restore_line(native_line, ocr_line):
        n_tokens = tokens(native_line)
        o_tokens = tokens(ocr_line)
        if not n_tokens or not o_tokens:
            return ocr_line

        # Correct isolated capital-I vs numeral-one confusions only when every
        # other alphanumeric token in the line matches in the same position.
        if len(n_tokens) == len(o_tokens):
            mismatches = [index for index, (left, right) in enumerate(zip(n_tokens, o_tokens))
                          if left.casefold() != right.casefold()]
            if (len(mismatches) == 1 and n_tokens[mismatches[0]] == "I"
                    and o_tokens[mismatches[0]] == "1"):
                spans = list(re.finditer(r"[A-Za-z0-9]+", ocr_line))
                token_match = spans[mismatches[0]]
                return (ocr_line[:token_match.start()] + "I" +
                        ocr_line[token_match.end():])

        # Detect one native single-letter word absorbed into the next OCR word.
        if len(n_tokens) == len(o_tokens) + 1:
            for index in range(len(n_tokens) - 1):
                single = n_tokens[index]
                following = n_tokens[index + 1]
                if single not in {"I", "A", "a"} or len(following) < 3:
                    continue
                o_index = index
                if o_index >= len(o_tokens):
                    continue
                fused = o_tokens[o_index]
                if (len(fused) != len(following) + 1 or
                        not fused.casefold().endswith(following.casefold())):
                    continue
                if ([value.casefold() for value in n_tokens[:index]] !=
                        [value.casefold() for value in o_tokens[:o_index]]):
                    continue
                if ([value.casefold() for value in n_tokens[index + 2:]] !=
                        [value.casefold() for value in o_tokens[o_index + 1:]]):
                    continue
                pattern = re.compile(r"(?<!\w)" + re.escape(fused) + r"(?!\w)", re.IGNORECASE)
                return pattern.sub(single + " " + following, ocr_line, count=1)
        return ocr_line

    # Find the closest matching native line. A short local search keeps this
    # cheap even for long books and tolerates OCR line-wrap differences.
    from difflib import SequenceMatcher
    native_compact = [re.sub(r"[^\w]", "", line, flags=re.UNICODE).casefold()
                      for line in native_lines]
    repaired = []
    last_match = 0
    for line in ocr_lines:
        value = line.strip()
        compact = re.sub(r"[^\w]", "", value, flags=re.UNICODE).casefold()
        if not compact:
            repaired.append(line)
            continue
        best_index, best_ratio = None, 0.0
        start = max(0, last_match - 2)
        end = min(len(native_lines), last_match + 4)
        for index in range(start, end):
            candidate = native_compact[index]
            if not candidate:
                continue
            ratio = SequenceMatcher(None, compact, candidate, autojunk=False).ratio()
            if ratio > best_ratio:
                best_index, best_ratio = index, ratio
        if best_index is not None and best_ratio >= 0.78:
            line = restore_line(native_lines[best_index], line)
            last_match = best_index + 1
        repaired.append(line)
    return "\n".join(repaired)


def merge_page_ocr_update(page_number: int, old_text: str, new_ocr_text: str,
                          previous_ocr_pages,
                          spread_verified: bool = False,
                          force_replace: bool = False) -> tuple[str, bool]:
    """Merge a fresh OCR result safely; return (text, native_kept).

    Native PDF text is merged with new OCR when appropriate. Prior OCR-only
    output is replaced rather than line-merged, because stale false detections
    must not survive an improved OCR pass. spread_verified marks a page the
    fresh pass recognized as two facing pages, one prediction per page.
    """
    old_value = str(old_text or "").strip()
    tag = str((previous_ocr_pages or {}).get(str(int(page_number)), ""))
    if force_replace and str(new_ocr_text or "").strip():
        # The user reset this page to OCR text, so the fresh result replaces it.
        return str(new_ocr_text).strip(), False
    if is_edited_page_tag(tag):
        # The user typed this page text and chose to keep it, so OCR must not
        # change it until the page is reset or edited again.
        return old_value, True
    if spread_verified and str(new_ocr_text or "").strip():
        # For a verified facing-page spread the fresh two-page order is
        # authoritative. Cached native text for such a page can still carry the
        # old interleaved order, and merging it back would restore the defect.
        return str(new_ocr_text).strip(), False
    known_native = bool(old_value) and (not tag or _tag_has_native_kept(tag) or
                                        is_manual_native_source_tag(tag))
    if known_native:
        quality = native_text_quality_report(old_value)
        if quality.get("damage_suspected"):
            candidate = clean_ocr_margin_artifacts(new_ocr_text)
            candidate = restore_native_one_letter_confusions(old_value, candidate)
            # For a page already classified as damaged, prefer a readable fresh
            # OCR page instead of appending it to corrupt native lines. Requiring
            # a close character/word score protects against replacing a dense
            # page with a much sparser OCR hallucination.
            if candidate and ocr_text_score(candidate) >= ocr_text_score(old_value) * 0.90:
                return candidate, False
            return old_value, True
        if should_preserve_existing_native_text(page_number, old_value, new_ocr_text,
                                                previous_ocr_pages):
            return merge_distinct_ocr_lines(old_value, new_ocr_text), True
        # The new OCR may be more complete, but the untagged/native lines are
        # still valid source text. Merge them and keep their provenance marker.
        return merge_distinct_ocr_lines(new_ocr_text, old_value), True
    if previous_page_text_is_ocr_only(page_number, previous_ocr_pages):
        return str(new_ocr_text or "").strip(), False
    return merge_distinct_ocr_lines(new_ocr_text, old_value), False


def merge_distinct_ocr_lines(primary: str, secondary: str) -> str:
    """Keep the preferred text's paragraph spacing while adding unique fallback lines.

    OCR output often contains blank lines that represent real paragraph gaps. The
    previous implementation discarded those gaps by rebuilding the page from
    non-empty lines joined with a single newline, leaving Smart Pause with one
    continuous block. Keep the primary text exactly as recognized and append any
    unique fallback lines as a separate block.
    """
    from difflib import SequenceMatcher
    primary_text = str(primary or "").strip()
    secondary_text = str(secondary or "").strip()
    if not primary_text:
        return secondary_text

    primary_lines = [line.strip() for line in primary_text.splitlines() if line.strip()]
    normalized = [re.sub(r"\s+", "", unicodedata.normalize("NFKC", line)).casefold()
                  for line in primary_lines]
    extras = []
    for raw_line in secondary_text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        key = re.sub(r"\s+", "", unicodedata.normalize("NFKC", line)).casefold()
        if not key:
            continue
        duplicate = any(
            key == previous or (min(len(key), len(previous)) >= 8 and
            SequenceMatcher(None, key, previous).ratio() >= 0.90)
            for previous in normalized
        )
        if not duplicate:
            extras.append(line)
            normalized.append(key)

    if not extras:
        return primary_text
    return primary_text.rstrip() + "\n\n" + "\n".join(extras)


def _line_looks_garbled(line: str) -> bool:
    """Conservatively identify OCR-like noise lines without a full dictionary.

    This is deliberately not a general spelling checker. It targets lines with
    dense punctuation or implausible mixed-case fragments, which are common in
    broken hidden OCR layers and are usually not normal prose.
    """
    value = str(line or "").strip()
    if len(value) < 9:
        return False
    letters = sum(char.isalpha() for char in value)
    digits = sum(char.isdigit() for char in value)
    symbols = sum(not char.isalnum() and not char.isspace() for char in value)
    total = letters + digits + symbols
    if letters >= 5 and symbols >= 4 and symbols / max(1, total) >= 0.24:
        return True

    tokens = re.findall(r"[A-Za-z]+", value)
    if len(tokens) < 6 or letters < 16:
        return False
    mixed = sum(1 for token in tokens
                if len(token) >= 3 and token[0].islower() and any(c.isupper() for c in token[1:]))
    all_caps = sum(1 for token in tokens if len(token) >= 2 and token.isupper())
    title_case = sum(1 for token in tokens
                     if len(token) >= 2 and token[0].isupper() and token[1:].islower())
    short_ratio = sum(1 for token in tokens if len(token) <= 3) / max(1, len(tokens))
    return ((mixed >= 2 and all_caps >= 2 and short_ratio >= 0.65) or
            (all_caps >= 2 and title_case >= 2 and short_ratio >= 0.70 and letters >= 14))


def native_text_quality_report(text: str) -> dict:
    """Return conservative, explainable quality flags for a native PDF text page.

    This does not claim to spell-check arbitrary languages. It looks for high-
    confidence signs of a damaged OCR text layer: sparse text, replacement or
    control characters, punctuation-heavy garbage lines, repeated embedded
    English function-word joins (e.g. ``sortofcrime``), and suspicious mixed
    casing (e.g. ``feU`` / ``ofKennedy``). The latter signals are combined so a
    legitimate long word or a normal CamelCase name does not trigger OCR alone.
    """
    value = str(text or "").strip()
    tokens = re.findall(r"[A-Za-z]+(?:['’][A-Za-z]+)?", value)
    joined_tokens = []
    connectors = ("of", "and", "the")
    for token in tokens:
        lower = token.casefold()
        if len(lower) < 9:
            continue
        for connector in connectors:
            start = 3
            end = len(lower) - 3
            position = lower.find(connector, start, end + 1)
            if position >= 3 and len(lower) - (position + len(connector)) >= 3:
                joined_tokens.append(token)
                break

    mixed_case_tokens = [token for token in tokens
                         if len(token) >= 3 and token[0].islower()
                         and any(char.isupper() for char in token[1:])
                         and token.casefold() not in {
                             "iphone", "ipad", "ipod", "ios", "imac", "icloud",
                             "ebook", "epub", "ebay", "youtube",
                         }]
    short_mixed_case = [token for token in mixed_case_tokens if len(token) <= 4]
    garbled_lines = [line for line in value.splitlines() if _line_looks_garbled(line)]
    unusual_chars = sum(
        1 for char in value
        if char == "\ufffd" or (unicodedata.category(char).startswith("C") and not char.isspace())
    )
    word_count = len(re.findall(r"\w+", value, flags=re.UNICODE))
    readable_count = sum(1 for char in value if char.isalnum())
    sparse = bool(value) and (readable_count < 110 or word_count < 14)
    damaged_join_pattern = bool(joined_tokens) and bool(mixed_case_tokens)
    suspicious_short_token = bool(short_mixed_case) and readable_count >= 350 and word_count >= 30
    damage_suspected = bool(unusual_chars or garbled_lines or damaged_join_pattern
                             or suspicious_short_token)
    needs_ocr = bool(sparse or damage_suspected)
    reasons = []
    if sparse:
        reasons.append("sparse text")
    if unusual_chars:
        reasons.append("unusual control/replacement characters")
    if garbled_lines:
        reasons.append("garbled line")
    if damaged_join_pattern:
        reasons.append("joined-word / mixed-case pattern")
    if suspicious_short_token:
        reasons.append("suspicious mixed-case token")
    return {
        "needs_ocr": needs_ocr,
        "damage_suspected": damage_suspected,
        "reasons": reasons,
        "word_count": word_count,
        "readable_characters": readable_count,
        "joined_word_candidates": joined_tokens,
        "mixed_case_candidates": mixed_case_tokens,
        "suspicious_short_tokens": short_mixed_case,
        "garbled_lines": garbled_lines,
    }


def clean_ocr_margin_artifacts(text: str) -> str:
    """Remove obvious OCR noise around a damaged page's top margin.

    Body text is otherwise preserved. This runs only when a native page has
    already been classified as damaged and a fresh OCR candidate is considered.
    """
    lines = str(text or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    probe_indices = [index for index, line in enumerate(lines[:12]) if line.strip()]
    garbled_indices = [index for index in probe_indices if _line_looks_garbled(lines[index])]
    if not garbled_indices:
        return str(text or "").strip()

    first_garble = min(garbled_indices)
    # Identify the first substantial, ordinary prose line after the corrupted
    # header. Short symbols and isolated one-character detections before it are
    # discarded; a normal URL or running title before the garble is retained.
    body_start = None
    for index in range(first_garble + 1, min(len(lines), 16)):
        value = lines[index].strip()
        alpha_count = sum(char.isalpha() for char in value)
        if len(value) >= 18 and alpha_count >= 8 and not _line_looks_garbled(value):
            body_start = index
            break

    cleaned = []
    for index, line in enumerate(lines):
        value = line.strip()
        if index in garbled_indices:
            continue
        if body_start is not None and index < body_start:
            near_garble = index >= max(0, first_garble - 2)
            if near_garble and (not value or re.fullmatch(
                    r"[\W_]{1,4}|[A-Za-z0-9]", value, flags=re.UNICODE)):
                continue
        cleaned.append(line.rstrip())
    return "\n".join(cleaned).strip()


def page_text_looks_incomplete(text: str) -> bool:
    """Flag sparse *or demonstrably damaged* native text layers for OCR.

    A long text layer is not automatically a good one. Strong corruption signs
    also qualify, while ordinary long words and single CamelCase names do not.
    """
    return bool(native_text_quality_report(text).get("needs_ocr"))


def should_start_background_ocr(buffer_seconds: float, waiting_for_page: bool = False,
                                paused: bool = False) -> bool:
    """Start background OCR only with audio headroom, unless a missing page blocks playback."""
    if paused:
        return False
    return (float(buffer_seconds) >= AUTO_OCR_START_BUFFER_SECONDS) or bool(waiting_for_page)


def advance_background_ocr_target(current_target: int | None, completed_page: int,
                                  appended_segments: int) -> int | None:
    """Skip a completed page with no speakable segments instead of waiting on it forever."""
    page = int(completed_page)
    if current_target is not None and int(current_target) == page and int(appended_segments) <= 0:
        return page + 1
    return current_target


def auto_ocr_page_needs_processing(text: str, tag: str, attempted: bool,
                                   engine: str, language: str) -> bool:
    """Decide whether playback should OCR its single next page.

    Native text that is suspiciously sparse gets one OCR attempt. A complete
    result from the selected OCR engine is trusted; partial results get one
    retry per reading session, and prior same-engine no-text/error attempts do
    not create an endless loop.
    """
    expected = ocr_cache_tag(engine, language)
    tag = str(tag or "")
    value = str(text or "").strip()
    if is_manual_native_source_tag(tag):
        return False  # Respect the user's explicit Native choice; do not auto-run OCR again.
    if attempted:
        return False
    if "|partial" in tag:
        return True
    if tag:
        # Keep immediately previous Paddle layout results readable so this
        # patch does not silently queue the whole library for re-OCR. A page
        # gets the new layout when the user explicitly re-runs OCR; other engine
        # or language versions remain stale as before.
        return not (tag.startswith(expected) or _ocr_tag_matches(tag, expected))
    if not value:
        return True
    return page_text_looks_incomplete(value)


def select_pdf_ocr_pages(page_count: int, page_texts, previous_ocr_pages,
                         language: str, include_existing: bool = False,
                         engine: str = DEFAULT_OCR_ENGINE) -> list[int]:
    """Select missing, suspiciously partial, engine/language-stale, or all pages."""
    existing = {int(page): str(text or "") for page, text in (page_texts or [])}
    previous = dict(previous_ocr_pages or {})
    expected_tag = ocr_cache_tag(engine, language)
    selected = []
    for page_number in range(max(0, int(page_count))):
        text = existing.get(page_number, "").strip()
        page_tag = str(previous.get(str(page_number), ""))
        already_done_same_engine = _ocr_tag_matches(page_tag, expected_tag)
        manually_native = is_manual_native_source_tag(page_tag)
        never_or_sparse = ((not text) or page_text_looks_incomplete(text)) and not already_done_same_engine
        stale_engine_or_language = (str(page_number) in previous and
                                    not already_done_same_engine and not manually_native)
        if include_existing or (not manually_native and (never_or_sparse or stale_engine_or_language)):
            selected.append(page_number)
    return selected



# ---- extracted from Heshbil app.py: OCR layout / title grouping ----
def looks_rtl(text):
    """True when the first letter of the text belongs to a right-to-left script."""
    for ch in str(text or ""):
        if "\u0590" <= ch <= "\u08ff" or "\ufb1d" <= ch <= "\ufdff" or "\ufe70" <= ch <= "\ufeff":
            return True
        if ch.isalpha():
            return False
    return False


def layout_words_from_diagnostic(diagnostic):
    """OCR line boxes (saved by the Paddle engine) -> word boxes in PDF points, or None."""
    try:
        lines = diagnostic.get("layout_lines")
        size = diagnostic.get("layout_image_size")
        points = diagnostic.get("page_points")
        if not lines or not size or not points or not size[0] or not size[1]:
            return None
        blocks = [{"box": (l[0], l[1], l[2], l[3]), "text": l[4]} for l in lines]
        words = paddle_blocks_to_words(blocks, float(points[0]) / float(size[0]),
                                       float(points[1]) / float(size[1]), looks_rtl)
        if not words:
            return None
        return {"raw": words, "sorted": sorted(words, key=lambda w: (round(w[1] / 6), w[0])),
                "page_w": float(points[0]), "page_h": float(points[1])}
    except Exception:
        return None


def layout_title_groups(layout_data):
    """Titles (several lines of big type) of a page, from its saved OCR line boxes.
    -> [[tokens of line 1, tokens of line 2, ...], ...]"""
    try:
        words = layout_data.get("raw") or []
        by_line = {}
        for w in words:
            by_line.setdefault(w[5], []).append(w)
        lines = []
        for key in sorted(by_line):
            ws = sorted(by_line[key], key=lambda w: w[7])
            lines.append({"text": " ".join(str(w[4]) for w in ws),
                          "box": (min(w[0] for w in ws), min(w[1] for w in ws),
                                  max(w[2] for w in ws), max(w[3] for w in ws))})
        groups = title_line_groups(lines, (layout_data["page_w"], layout_data["page_h"]))
        return [[reading_tokens(lines[k]["text"]) for k in group] for group in groups]
    except Exception:
        return []


def apply_title_groups(text, groups):
    """Join the text lines that make up each title into ONE line with blank lines around it.
    Lines are matched by their words, so punctuation/spacing differences do not matter; a
    title that is already one line (new OCR) or was edited by hand is left alone."""
    if not text or not groups:
        return text
    lines = str(text).replace("\r\n", "\n").replace("\r", "\n").split("\n")
    tokens = [reading_tokens(line) for line in lines]
    found = []
    for group in groups:
        size = len(group)
        for start in range(0, len(lines) - size + 1):
            if all(tokens[start + k] and tokens[start + k] == group[k] for k in range(size)):
                found.append((start, size))
                break
    for start, size in sorted(found, reverse=True):
        joined = ""
        for part in (lines[start + k].strip() for k in range(size)):
            joined = (joined[:-1] + part) if joined.endswith("-") and part[:1].islower() else f"{joined} {part}".strip()
        lines[start:start + size] = ["", joined, ""]
    return "\n".join(lines)



# ---- extracted from Heshbil app.py: word boxes ----
def reading_tokens(text):
    """Comparable word tokens: case/punctuation/diacritics/zero-width insensitive."""
    out = []
    for raw in str(text or "").split():
        word = unicodedata.normalize("NFKC", raw).casefold()
        word = word.replace("\u064a", "\u06cc").replace("\u0643", "\u06a9")  # Arabic yeh/kaf -> Persian
        word = "".join(ch for ch in word if unicodedata.category(ch)[0] in "LN")
        if word:
            out.append(word)
    return out


def paddle_blocks_to_words(blocks, scale_x, scale_y, is_rtl=lambda text: False):
    """PaddleOCR text rows -> word boxes. Paddle gives one box per text row, so the row box
    is shared out between its words by character count (right to left for RTL rows)."""
    words = []
    for index, block in enumerate(blocks or []):
        box, text = block.get("box"), str(block.get("text") or "")
        tokens = text.split()
        if not box or not tokens:
            continue
        x0, y0, x1, y1 = (float(v) for v in box)
        width = x1 - x0
        total = sum(len(t) for t in tokens) + len(tokens) - 1
        rtl, cursor = bool(is_rtl(text)), 0
        for number, token in enumerate(tokens):
            a, b = cursor / total, (cursor + len(token)) / total
            cursor += len(token) + 1
            left, right = (x1 - b * width, x1 - a * width) if rtl else (x0 + a * width, x0 + b * width)
            words.append((left * scale_x, y0 * scale_y, right * scale_x, y1 * scale_y, token, index, index, number))
    return words


