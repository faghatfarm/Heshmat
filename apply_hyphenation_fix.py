from pathlib import Path
from datetime import datetime
import shutil
import sys
import re

ROOT = Path(__file__).resolve().parent
TARGET = ROOT / "smart_pause.py"

START = "_PDF_LINE_END_HYPHEN_RE = re.compile("
END = "\n\n# A small, conservative repair table for decorative drop-cap initials"

NEW_BLOCK = r'''_PDF_LINE_END_HYPHEN_RE = re.compile(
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
'''

def main():
    if not TARGET.is_file():
        print("ERROR: smart_pause.py was not found beside this installer.")
        print("Place this installer in the Heshmat project root (next to smart_pause.py).")
        return 2

    source = TARGET.read_text(encoding="utf-8")
    start = source.find(START)
    end = source.find(END, start + len(START)) if start >= 0 else -1
    if start < 0 or end < 0:
        print("ERROR: The expected hyphenation section was not found.")
        print("No files were changed. Check that this is the current Heshmat source.")
        return 3

    # Idempotence: don't replace an already patched section unnecessarily.
    if "flattened_caps_split" in source[start:end]:
        print("SUCCESS: The hyphenation fix is already installed.")
        return 0

    backup = TARGET.with_name(
        f"smart_pause.py.backup_hyphenation_{datetime.now():%Y%m%d_%H%M%S}"
    )
    shutil.copy2(TARGET, backup)
    updated = source[:start] + NEW_BLOCK + source[end:]
    compile(updated, str(TARGET), "exec")
    TARGET.write_text(updated, encoding="utf-8", newline="\n")
    print("SUCCESS: Updated smart_pause.py")
    print(f"Backup: {backup.name}")
    print("Only the local Heshmat source was changed. GitHub was not modified.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
