from __future__ import annotations

import ast
import re
import shutil
import sys
from datetime import datetime
from pathlib import Path

SEGMENTER_PATTERN = re.compile(
    r"(?ms)^(?P<indent>[ \t]*)self\._segmenter = PdfPageSegmenter\(\s*"
    r"self\._page_count,\s*self\.ocr\.page_text,\s*title,\s*"
    r"self\._smart_settings\(\)\)"
)
MERGE_PATTERN = re.compile(
    r"(?ms)^def merge_distinct_ocr_lines\(primary: str, secondary: str\) -> str:\n"
    r".*?(?=^def _line_looks_garbled\()"
)
SPREAD_PATTERN = re.compile(
    r"(?ms)^def spread_page_text\(words, page_w, page_h\):\n"
    r".*?(?=^def _pdf_words_for_line\()"
)

GEOMETRY_HELPERS = r'''
# ---- Smart Pause paragraph indentation support (shared by native PDF layout) ----
def _sp_line_is_rtl(text):
    for char in str(text or ""):
        if "\u0590" <= char <= "\u08ff" or "\ufb1d" <= char <= "\ufdff" or "\ufe70" <= char <= "\ufeff":
            return True
        if char.isalpha():
            return False
    return False


def _sp_line_starts_lowercase(text):
    for char in str(text or ""):
        if char.isalpha():
            return char.islower()
        if char.isdigit():
            return False
    return False


def _sp_line_is_dangling(text):
    words = re.findall(r"[^\W_]+", str(text or ""), flags=re.UNICODE)
    if not words:
        return False
    return words[-1].casefold() in {
        "a", "an", "the", "of", "to", "in", "on", "at", "by", "for", "with", "from",
        "and", "or", "but", "as", "into", "upon", "about", "your", "my", "our", "his",
        "her", "its", "their", "this", "that", "than", "between", "through", "over", "under",
    }


def _sp_line_indent_boundary(lines, index, median_height, page_width, page_height):
    """Detect an indented first line only when the adjacent rows share one margin."""
    if index <= 0 or index + 1 >= len(lines):
        return False
    previous, current, following = lines[index - 1:index + 2]
    try:
        pbox = previous.get("bbox", previous.get("box"))
        cbox = current.get("bbox", current.get("box"))
        nbox = following.get("bbox", following.get("box"))
        px0, py0, px1, py1 = (float(v) for v in pbox)
        cx0, cy0, cx1, cy1 = (float(v) for v in cbox)
        nx0, ny0, nx1, ny1 = (float(v) for v in nbox)
    except (TypeError, ValueError, KeyError):
        return False
    ptext, ctext, ntext = (str(previous.get("text") or ""),
                           str(current.get("text") or ""),
                           str(following.get("text") or ""))
    rtl = _sp_line_is_rtl(ctext)
    if _sp_line_is_rtl(ptext) != rtl or _sp_line_is_rtl(ntext) != rtl:
        return False
    p_edge, c_edge, n_edge = ((-px1, -cx1, -nx1) if rtl else (px0, cx0, nx0))
    baseline_tolerance = max(2.0, median_height * 0.48, page_width * 0.003)
    indent_threshold = max(2.0, median_height * 0.28, page_width * 0.002)
    if abs(p_edge - n_edge) > baseline_tolerance:
        return False
    if c_edge - max(p_edge, n_edge) < indent_threshold:
        return False
    max_gap = max(2.2 * median_height, page_height * 0.018)
    if cy0 - py1 > max_gap or ny0 - cy1 > max_gap:
        return False
    if not ctext.strip() or _sp_line_starts_lowercase(ctext):
        return False
    if re.match(r"^\s*(?:[-*+•●▪◦○]|\d{1,3}[.)]|\[[ xX✓✔]?\])\s+", ctext):
        return False
    if _sp_line_is_dangling(ptext):
        return False
    return True


def _sp_words_to_line_records(words):
    """Group positioned PDF word tuples into line text and physical boxes."""
    clean = [(float(w[0]), float(w[1]), float(w[2]), float(w[3]), str(w[4]))
             for w in words if len(w) >= 5 and str(w[4]).strip()]
    if not clean:
        return []
    heights = sorted(max(1.0, w[3] - w[1]) for w in clean)
    median_h = heights[len(heights) // 2]
    tolerance = 0.55 * median_h
    ordered = sorted(clean, key=lambda w: (w[1] + w[3]) / 2)
    rows, current, current_mean = [], [], 0.0
    for word in ordered:
        center = (word[1] + word[3]) / 2
        if current and abs(center - current_mean) <= tolerance:
            current.append(word)
            current_mean = sum((item[1] + item[3]) / 2 for item in current) / len(current)
        else:
            if current:
                rows.append(current)
            current, current_mean = [word], center
    if current:
        rows.append(current)

    records = []
    for row in rows:
        rtl = _sp_line_is_rtl(" ".join(item[4] for item in row))
        row.sort(key=lambda item: item[0], reverse=rtl)
        records.append({
            "text": " ".join(item[4] for item in row),
            "bbox": (min(item[0] for item in row), min(item[1] for item in row),
                     max(item[2] for item in row), max(item[3] for item in row)),
            "center_y": sum((item[1] + item[3]) / 2 for item in row) / len(row),
        })
    return records
'''

NEW_SPREAD_FUNCTION = r'''def spread_page_text(words, page_w, page_h):
    """Extract a two-page landscape spread without flattening paragraph layout.

    Each physical half is ordered independently. Wrapped rows stay in one spoken
    paragraph; a real vertical gap or a first-line indent starts a new paragraph.
    The left half remains before the right half, matching the existing reader order.
    """
    words = [(float(w[0]), float(w[1]), float(w[2]), float(w[3]), str(w[4]))
             for w in words if len(w) >= 5 and str(w[4]).strip()]
    if not words:
        return ""
    mid = float(page_w) / 2.0
    crossing = sum(1 for w in words if w[0] < mid - 3 and w[2] > mid + 3)
    if crossing > 0.08 * len(words):
        return None

    parts = []
    halves = ([w for w in words if (w[0] + w[2]) / 2 < mid],
              [w for w in words if (w[0] + w[2]) / 2 >= mid])
    for half in halves:
        lines = _sp_words_to_line_records(half)
        lines = [line for line in lines
                 if not (re.fullmatch(r"[0-9ivxlcdmIVXLCDM]{1,4}", line["text"].strip()) and
                         (line["center_y"] < page_h * 0.08 or line["center_y"] > page_h * 0.85))]
        if not lines:
            continue
        heights = sorted(max(1.0, line["bbox"][3] - line["bbox"][1]) for line in lines)
        median_h = heights[len(heights) // 2]
        paragraphs, current = [], []
        for index, line in enumerate(lines):
            boundary = False
            if current and index > 0:
                previous = lines[index - 1]
                vertical_gap = line["bbox"][1] - previous["bbox"][3]
                boundary = vertical_gap >= max(2.5, median_h * 0.58)
                if not boundary:
                    boundary = _sp_line_indent_boundary(lines, index, median_h,
                                                         float(page_w), float(page_h))
            if boundary and current:
                paragraphs.append(" ".join(current).strip())
                current = []
            current.append(line["text"].strip())
        if current:
            paragraphs.append(" ".join(current).strip())
        if paragraphs:
            parts.append("\n\n".join(value for value in paragraphs if value))
    return "\n\n".join(parts)


'''

NEW_MERGE_FUNCTION = r'''def merge_distinct_ocr_lines(primary: str, secondary: str) -> str:
    """Preserve paragraph separators in the preferred OCR/native text."""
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


'''

BLOCK_OLD = '''        paragraph_gap_threshold = max(2.5, median_line_height * 0.58)

        blocks = []
        for bbox, lines in structured_blocks:
            parts = []
            previous_line = None
            previous_was_heading = False
            for line in lines:  # retain PyMuPDF's content order within a block
'''
BLOCK_NEW = '''        paragraph_gap_threshold = max(2.5, median_line_height * 0.58)

        blocks = []
        for bbox, lines in structured_blocks:
            parts = []
            previous_line = None
            previous_was_heading = False
            local_heights = sorted(max(1.0, float(line["bbox"][3]) - float(line["bbox"][1]))
                                   for line in lines if line.get("bbox"))
            local_median_height = local_heights[len(local_heights) // 2] if local_heights else median_line_height
            indent_starts = {index for index in range(1, len(lines) - 1)
                             if _sp_line_indent_boundary(lines, index, local_median_height,
                                                         page_width, vis_h)}
            for line_index, line in enumerate(lines):  # retain PyMuPDF's content order within a block
'''
BLOCK_SEPARATOR_OLD = '''                    separator = "\\n\\n" if (
                        vertical_gap >= paragraph_gap_threshold or
                        heading_style or previous_was_heading
                    ) else "\\n"
'''
BLOCK_SEPARATOR_NEW = '''                    separator = "\\n\\n" if (
                        vertical_gap >= paragraph_gap_threshold or
                        line_index in indent_starts or
                        heading_style or previous_was_heading
                    ) else "\\n"
'''


def find_project_root(script_dir: Path) -> Path:
    for candidate in (script_dir, script_dir.parent, script_dir.parent.parent):
        if all((candidate / name).is_file() for name in
               ("narrator_service.py", "smart_pause.py", "ocr_logic.py", "pdf_text.py")):
            return candidate
    raise FileNotFoundError(
        "Could not find narrator_service.py, smart_pause.py, ocr_logic.py and pdf_text.py. "
        "Extract this patch into the Heshmat project folder or one folder inside it."
    )


def patch_service(source: str) -> str:
    if "from smart_pause_geometry import narration_page_text" in source:
        return source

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
        raise RuntimeError("The expected PdfPageSegmenter setup was not found. No files were changed.")
    return updated


def patch_merge(source: str) -> str:
    if "Preserve paragraph separators in the preferred OCR/native text" in source:
        return source
    updated, count = MERGE_PATTERN.subn(lambda _m: NEW_MERGE_FUNCTION, source, count=1)
    if count != 1:
        raise RuntimeError("The expected OCR text merge function was not found. No files were changed.")
    return updated


def patch_pdf_text(source: str) -> str:
    if "def _sp_line_indent_boundary(" not in source:
        marker = "def _words_to_lines(words):"
        if source.count(marker) != 1:
            raise RuntimeError("Could not find the native PDF line-layout section. No files were changed.")
        source = source.replace(marker, GEOMETRY_HELPERS + "\n\n" + marker, 1)

    # Replace the old landscape-spread flattening routine with layout-preserving logic.
    if 'Extract a two-page landscape spread without flattening paragraph layout.' not in source:
        updated, count = SPREAD_PATTERN.subn(lambda _m: NEW_SPREAD_FUNCTION, source, count=1)
        if count != 1:
            raise RuntimeError("Could not safely update native landscape-spread extraction. No files were changed.")
        source = updated

    if "line_index in indent_starts" not in source:
        if source.count(BLOCK_OLD) != 1 or source.count(BLOCK_SEPARATOR_OLD) != 1:
            raise RuntimeError("Could not safely update native paragraph indentation detection. No files were changed.")
        source = source.replace(BLOCK_OLD, BLOCK_NEW, 1)
        source = source.replace(BLOCK_SEPARATOR_OLD, BLOCK_SEPARATOR_NEW, 1)
    return source


def write_with_backup(path: Path, new_text: str, backups: list[Path]):
    old = path.read_text(encoding="utf-8-sig")
    if old == new_text:
        return False
    newline = "\r\n" if "\r\n" in old else "\n"
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    backup = path.with_name(f"{path.name}.backup_smart_pause_v2_{stamp}")
    shutil.copy2(path, backup)
    backups.append(backup)
    temp = path.with_name(path.name + ".smart_pause_v2.tmp")
    temp.write_text(new_text.replace("\r\n", "\n").replace("\n", newline),
                    encoding="utf-8", newline="")
    temp.replace(path)
    return True


def main() -> int:
    script_dir = Path(__file__).resolve().parent
    root = find_project_root(script_dir)
    module_source = script_dir / "smart_pause_geometry.py"
    if not module_source.is_file():
        raise FileNotFoundError("The new smart_pause_geometry.py module is missing from this patch folder.")

    targets = {
        "narrator_service.py": patch_service,
        "ocr_logic.py": patch_merge,
        "pdf_text.py": patch_pdf_text,
    }
    updated = {}
    for name, patcher in targets.items():
        path = root / name
        original = path.read_text(encoding="utf-8-sig")
        normalized = original.replace("\r\n", "\n")
        modified = patcher(normalized)
        ast.parse(modified, filename=str(path))
        updated[name] = (path, original, modified)

    module_text = module_source.read_text(encoding="utf-8")
    ast.parse(module_text, filename="smart_pause_geometry.py")
    module_target = root / "smart_pause_geometry.py"
    if module_target.exists():
        existing_module = module_target.read_text(encoding="utf-8-sig")
    else:
        existing_module = ""

    # Do not touch the project until every source transformation has validated.
    backups = []
    changed = []
    for name, (path, original, modified) in updated.items():
        if original.replace("\r\n", "\n") != modified:
            write_with_backup(path, modified, backups)
            changed.append(name)
    if existing_module != module_text:
        if module_target.exists():
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            backup = module_target.with_name(f"smart_pause_geometry.py.backup_smart_pause_v2_{stamp}")
            shutil.copy2(module_target, backup)
            backups.append(backup)
        temp = module_target.with_name("smart_pause_geometry.py.smart_pause_v2.tmp")
        temp.write_text(module_text, encoding="utf-8", newline="")
        temp.replace(module_target)
        changed.append("smart_pause_geometry.py")

    print("SUCCESS: paragraph-boundary detection v2 is installed.")
    print("Updated: " + (", ".join(changed) if changed else "already up to date"))
    for backup in backups:
        print(f"Backup: {backup.name}")
    print("This updates only the local Heshmat project. GitHub was not changed.")
    print("Restart Heshmat before testing Smart Pause.")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        print("No source file was intentionally changed before validation completed.", file=sys.stderr)
        raise SystemExit(1)
