from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent
TARGET = ROOT / "narrator_service.py"

OLD_POSITION_BLOCK = '''        try:
            word = session.current_word()
            if word is None:
                return result
            segment, start, end = word
            if start is None:                 # this voice sent no word timing: never guess
                result["untimed"] = True
                if segment < len(self._pages):
                    result["page"] = self._pages[segment]
                return result
            found = tracker.locate(segment, start, end)
            if found:
                result.update(found, key=f"{segment}:{start}")
        except Exception:
            traceback.print_exc()
'''

NEW_POSITION_BLOCK = '''        try:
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
'''


def fail(message):
    print(f"ERROR: {message}")
    return 1


def main():
    if not TARGET.is_file() or not (ROOT / "narrator.py").is_file():
        return fail("Heshmat source files were not found. Copy this installer's contents into the Heshmat project root.")
    if not (ROOT / "ui" / "narrator_highlight.js").is_file():
        return fail("ui/narrator_highlight.js was not found. Copy the complete contents of the fix folder into the Heshmat project root.")

    source = TARGET.read_text(encoding="utf-8")
    if 'result["char_count"]' in source or "char_count=max(1, int(end)" in source:
        print("Already applied: narrator_service.py already reports smooth word progress.")
        return 0

    if source.count(OLD_POSITION_BLOCK) != 1:
        return fail(
            "The expected narrator position code was not found exactly once. "
            "No source file was changed. Make sure this is the current Heshmat repository version."
        )

    updated = source.replace(OLD_POSITION_BLOCK, NEW_POSITION_BLOCK, 1)
    if "import bisect\n" not in updated:
        if updated.count("import asyncio\n") != 1:
            return fail("Could not safely locate the import section. No source file was changed.")
        updated = updated.replace("import asyncio\n", "import asyncio\nimport bisect\n", 1)
    if "import unicodedata\n" not in updated:
        if updated.count("import traceback\n") != 1:
            return fail("Could not safely locate the Unicode import position. No source file was changed.")
        updated = updated.replace("import traceback\n", "import traceback\nimport unicodedata\n", 1)

    # Compile before writing, so a failed syntax check never replaces the source.
    try:
        compile(updated, str(TARGET), "exec")
    except SyntaxError as exc:
        return fail(f"The patched source did not pass syntax validation: {exc}")

    TARGET.write_text(updated, encoding="utf-8", newline="")
    print("SUCCESS: narrator_service.py updated.")
    print("SUCCESS: Python syntax validation passed.")
    print("The GitHub repository was not changed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
