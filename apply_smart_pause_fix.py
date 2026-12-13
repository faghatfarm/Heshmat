from __future__ import annotations

import ast
import re
import shutil
import sys
from datetime import datetime
from pathlib import Path

SEGMENTER_PATTERN = re.compile(
    r"(?m)^(?P<indent>[ \t]*)self\._segmenter = PdfPageSegmenter\("
    r"self\._page_count, self\.ocr\.page_text, title,\n"
    r"[ \t]*self\._smart_settings\(\)\)"
)

MERGE_PATTERN = re.compile(
    r"(?ms)^def merge_distinct_ocr_lines\(primary: str, secondary: str\) -> str:\n"
    r".*?(?=^def _line_looks_garbled\()"
)

NEW_MERGE_FUNCTION = '''def merge_distinct_ocr_lines(primary: str, secondary: str) -> str:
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
    normalized = [re.sub(r"\\s+", "", unicodedata.normalize("NFKC", line)).casefold()
                  for line in primary_lines]
    extras = []
    for raw_line in secondary_text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        key = re.sub(r"\\s+", "", unicodedata.normalize("NFKC", line)).casefold()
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
    return primary_text.rstrip() + "\\n\\n" + "\\n".join(extras)


'''


def find_project_root(script_dir: Path) -> Path:
    for candidate in (script_dir, script_dir.parent, script_dir.parent.parent):
        if ((candidate / "narrator_service.py").is_file() and
                (candidate / "smart_pause.py").is_file() and
                (candidate / "ocr_logic.py").is_file()):
            return candidate
    raise FileNotFoundError(
        "Could not find narrator_service.py, smart_pause.py and ocr_logic.py. "
        "Extract this patch into the Heshmat project folder or one folder inside it."
    )


def replace_segmenter_block(source: str) -> str:
    def replacement(match):
        indent = match.group("indent")
        return "\n".join((
            indent + "from smart_pause_geometry import narration_page_text",
            indent + "self._segmenter = PdfPageSegmenter(",
            indent + "    self._page_count,",
            indent + "    lambda index: narration_page_text(",
            indent + "        self.ocr, index, focus_page=self._next_page",
            indent + "    ),",
            indent + "    title,",
            indent + "    self._smart_settings(),",
            indent + ")",
        ))

    updated, count = SEGMENTER_PATTERN.subn(replacement, source, count=1)
    if count != 1:
        raise RuntimeError(
            "The expected narrator code block was not found exactly once. "
            "No source file was changed. Make sure this is the current Heshmat version."
        )
    return updated


def main() -> int:
    script_dir = Path(__file__).resolve().parent
    root = find_project_root(script_dir)
    source_module = script_dir / "smart_pause_geometry.py"
    if not source_module.is_file():
        source_module = root / "smart_pause_geometry.py"
    if not source_module.is_file():
        raise FileNotFoundError("smart_pause_geometry.py is missing from the patch folder.")

    target_service = root / "narrator_service.py"
    target_logic = root / "ocr_logic.py"
    module_target = root / "smart_pause_geometry.py"

    service_original = target_service.read_bytes().decode("utf-8-sig")
    service_newline = "\r\n" if "\r\n" in service_original else "\n"
    service_text = service_original.replace("\r\n", "\n")

    logic_original = target_logic.read_bytes().decode("utf-8-sig")
    logic_newline = "\r\n" if "\r\n" in logic_original else "\n"
    logic_text = logic_original.replace("\r\n", "\n")

    narrator_already_patched = "from smart_pause_geometry import narration_page_text" in service_text
    logic_already_patched = "Keep the preferred text's paragraph spacing" in logic_text

    module_text = source_module.read_text(encoding="utf-8")
    ast.parse(module_text, filename=str(module_target))

    updated_service = service_text if narrator_already_patched else replace_segmenter_block(service_text)
    ast.parse(updated_service, filename=str(target_service))

    if logic_already_patched:
        updated_logic = logic_text
    else:
        updated_logic, count = MERGE_PATTERN.subn(lambda _match: NEW_MERGE_FUNCTION, logic_text, count=1)
        if count != 1:
            raise RuntimeError(
                "The OCR paragraph-spacing merge function was not found exactly once. "
                "No source file was changed. Make sure this is the current Heshmat version."
            )
    ast.parse(updated_logic, filename=str(target_logic))

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    backup_service = target_service.with_name(f"narrator_service.py.backup_smart_pause_{stamp}")
    backup_logic = target_logic.with_name(f"ocr_logic.py.backup_smart_pause_{stamp}")

    # All checks are complete before the first source file is changed.
    if not narrator_already_patched:
        shutil.copy2(target_service, backup_service)
    if not logic_already_patched:
        shutil.copy2(target_logic, backup_logic)
    if source_module.resolve() != module_target.resolve():
        shutil.copy2(source_module, module_target)

    if not narrator_already_patched:
        target_service.write_text(updated_service.replace("\n", service_newline),
                                  encoding="utf-8", newline="")
    if not logic_already_patched:
        target_logic.write_text(updated_logic.replace("\n", logic_newline),
                                 encoding="utf-8", newline="")

    print("SUCCESS: Smart Pause paragraph-boundary detection is installed.")
    print(f"Added:   {module_target}")
    if not narrator_already_patched:
        print(f"Updated: {target_service}")
        print(f"Backup:  {backup_service}")
    if not logic_already_patched:
        print(f"Updated: {target_logic}")
        print(f"Backup:  {backup_logic}")
    print("Only the local Heshmat project was changed. GitHub was not modified.")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(1)
