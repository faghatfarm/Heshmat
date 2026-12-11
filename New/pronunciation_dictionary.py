"""Per-book pronunciation rules shared by live narration and audiobook export.

Rules are applied only to the text sent to a speech engine. The book text,
search index, PDF/OCR cache, visible text and reading highlights stay untouched.
"""
from __future__ import annotations

import re
import unicodedata
from functools import lru_cache

MAX_ENTRIES = 500
MAX_SOURCE_LENGTH = 120
MAX_SPOKEN_LENGTH = 240
VALID_LANGUAGES = {"any", "english", "persian"}
VALID_VOICES = {
    "all", "english", "persian", "edge_guy",
    "heart", "bella", "nicole", "liam", "michael", "onyx", "puck", "fable",
}


def clean_entry(raw):
    """Validate one saved or newly entered dictionary item."""
    if not isinstance(raw, dict):
        raise ValueError("The pronunciation rule is not valid.")
    source = unicodedata.normalize("NFC", str(raw.get("source", ""))).strip()
    spoken = unicodedata.normalize("NFC", str(raw.get("spoken", ""))).strip()
    language = str(raw.get("language", "any")).strip().lower()
    voice = str(raw.get("voice", "all")).strip().lower()
    if not source or not spoken:
        raise ValueError("Both the original word / phrase and its pronunciation are required.")
    if len(source) > MAX_SOURCE_LENGTH:
        raise ValueError(f"The word / phrase is too long (maximum {MAX_SOURCE_LENGTH} characters).")
    if len(spoken) > MAX_SPOKEN_LENGTH:
        raise ValueError(f"The pronunciation text is too long (maximum {MAX_SPOKEN_LENGTH} characters).")
    if any(ord(ch) < 32 and ch not in "\t" for ch in source + spoken):
        raise ValueError("Line breaks and control characters are not allowed in a rule.")
    if source.casefold() == spoken.casefold():
        raise ValueError("The pronunciation must be different from the original word / phrase.")
    if language not in VALID_LANGUAGES:
        language = "any"
    if voice not in VALID_VOICES:
        voice = "all"
    voice_language = ("persian" if voice == "persian" else
                      "english" if voice in VALID_VOICES - {"all", "persian"} else None)
    if voice_language and language not in ("any", voice_language):
        raise ValueError("The selected language does not match the selected voice. Choose a matching language or Any language.")
    return {"source": source, "spoken": spoken, "language": language, "voice": voice}


def clean_entries(raw):
    """Return a safe, bounded list; ignore malformed legacy entries without crashing."""
    if not isinstance(raw, (list, tuple)):
        return []
    cleaned = []
    seen = set()
    for value in raw[:MAX_ENTRIES]:
        try:
            item = clean_entry(value)
        except (TypeError, ValueError):
            continue
        key = (item["source"].casefold(), item["language"], item["voice"])
        if key in seen:
            continue
        seen.add(key)
        cleaned.append(item)
    return cleaned


def _voice_language(voice_id):
    return "persian" if "fa-ir" in str(voice_id).lower() or str(voice_id).lower().startswith("fa-") else "english"


def _voice_matches(scope, voice_id):
    voice = str(voice_id or "").lower()
    if scope == "all":
        return True
    if scope == "english":
        return _voice_language(voice) == "english"
    if scope == "persian":
        return _voice_language(voice) == "persian"
    if scope == "edge_guy":
        return voice == "en-us-guyneural"
    kokoro_voice_ids = {
        "heart": "af_heart", "bella": "af_bella", "nicole": "af_nicole",
        "liam": "am_liam", "michael": "am_michael", "onyx": "am_onyx",
        "puck": "am_puck", "fable": "bm_fable",
    }
    token = kokoro_voice_ids.get(scope)
    return bool(token and f":{token}:" in voice)


@lru_cache(maxsize=96)
def _compiled_rules(entry_key, voice_id):
    """Compile a stable rule set once per dictionary/voice combination."""
    voice_language = _voice_language(voice_id)
    candidates = []
    for source, spoken, language, voice in entry_key:
        if language not in ("any", voice_language) or not _voice_matches(voice, voice_id):
            continue
        voice_priority = (0 if voice not in {"all", "english", "persian"}
                          else 1 if voice in {"english", "persian"} else 2)
        language_priority = 0 if language != "any" else 1
        candidates.append((voice_priority, language_priority, source, spoken))
    if not candidates:
        return None, {}

    chosen = {}
    for _vp, _lp, source, spoken in sorted(
            candidates, key=lambda x: (x[0], x[1], -len(x[2]))):
        chosen.setdefault(source.casefold(), (source, spoken))

    rules = sorted(chosen.values(), key=lambda item: (-len(item[0]), item[0].casefold()))
    alternatives = []
    replacements = {}
    for source, spoken in rules:
        left = r"(?<!\w)" if source[0].isalnum() or source[0] == "_" else ""
        right = r"(?!\w)" if source[-1].isalnum() or source[-1] == "_" else ""
        alternatives.append(left + re.escape(source) + right)
        replacements[source.casefold()] = spoken
    return re.compile("(?:" + "|".join(alternatives) + ")", re.IGNORECASE), replacements


def apply_pronunciations(text, entries, voice_id):
    """Replace matching source phrases for TTS only; return the input unchanged if none match.

    Matching is case-insensitive, Unicode-normalized and whole-word/whole-phrase
    bounded. Longer phrases are tested before shorter ones, and more specific
    voice/language rules win when the same source has multiple definitions.
    Replacements are performed in one regex pass, so a spoken replacement is
    never re-processed by another dictionary rule. Compiled patterns are cached.
    """
    original = str(text or "")
    if not original:
        return original
    cleaned = clean_entries(entries)
    if not cleaned:
        return original
    entry_key = tuple((item["source"], item["spoken"], item["language"], item["voice"])
                      for item in cleaned)
    pattern, replacements = _compiled_rules(entry_key, str(voice_id or ""))
    if pattern is None:
        return original

    def replace(match):
        return replacements.get(match.group(0).casefold(), match.group(0))

    return pattern.sub(replace, original)
