"""Persistent bookmarks and visual/text highlights for Heshbil Reader.

PDF highlight rectangles are stored in PDF page points (never screen pixels),
so they remain anchored when zoom, window size, or display theme changes.
Text-view highlights and bookmarks use stable character offsets in the rendered
Text widget content. All records live inside the matching library book record.
"""
from __future__ import annotations

import time
import uuid
import math

MAX_ANNOTATIONS = 2000
MAX_TEXT = 2000
MAX_NOTE = 2000
COLORS = {
    "Yellow": "#ffe66d",
    "Green": "#9be7a5",
    "Blue": "#91c9ff",
    "Pink": "#ffb3cf",
    "Purple": "#cbb6ff",
    "Orange": "#ffc078",
}


def clean_annotation(raw):
    if not isinstance(raw, dict):
        return None
    kind = str(raw.get("kind", "")).lower()
    if kind not in {"bookmark", "highlight"}:
        return None
    try:
        page = max(0, int(raw.get("page", 0)))
    except (TypeError, ValueError):
        return None
    color_name = str(raw.get("color_name", "Yellow"))
    if color_name not in COLORS:
        color_name = "Yellow"
    item = {
        "id": str(raw.get("id") or uuid.uuid4().hex),
        "kind": kind,
        "page": page,
        "title": str(raw.get("title", ""))[:160].strip(),
        "note": str(raw.get("note", ""))[:MAX_NOTE],
        "color_name": color_name,
        "color": COLORS[color_name],
        "created": time.time(),
    }
    try:
        created = float(raw.get("created", time.time()) or time.time())
        if math.isfinite(created):
            item["created"] = created
    except (TypeError, ValueError, OverflowError):
        pass
    if kind == "bookmark":
        for key in ("scroll_x", "scroll_y"):
            try:
                item[key] = max(0.0, min(1.0, float(raw.get(key, 0.0))))
            except (TypeError, ValueError):
                item[key] = 0.0
        for key in ("page_x", "page_y"):
            try:
                value = float(raw.get(key, 0.0))
                item[key] = max(0.0, min(100000.0, value)) if math.isfinite(value) else 0.0
            except (TypeError, ValueError, OverflowError):
                item[key] = 0.0
        item["anchor_text"] = str(raw.get("anchor_text", ""))[:240]
        try:
            item["char_offset"] = max(0, int(raw.get("char_offset", 0)))
        except (TypeError, ValueError):
            item["char_offset"] = 0
    else:
        item["text"] = str(raw.get("text", ""))[:MAX_TEXT]
        try:
            item["start_offset"] = max(0, int(raw.get("start_offset", 0)))
            item["end_offset"] = max(item["start_offset"], int(raw.get("end_offset", 0)))
        except (TypeError, ValueError):
            item["start_offset"] = item["end_offset"] = 0
        rects = []
        for rect in raw.get("rects", [])[:100] if isinstance(raw.get("rects", []), list) else []:
            if not isinstance(rect, (list, tuple)) or len(rect) != 4:
                continue
            try:
                x0, y0, x1, y1 = map(float, rect)
            except (TypeError, ValueError):
                continue
            if x1 > x0 and y1 > y0 and all(abs(v) < 100000 for v in (x0, y0, x1, y1)):
                rects.append([x0, y0, x1, y1])
        item["rects"] = rects
        if not rects and item["end_offset"] <= item["start_offset"]:
            return None
    return item


def clean_annotations(raw):
    if not isinstance(raw, (list, tuple)):
        return []
    result = []
    seen = set()
    for value in raw[:MAX_ANNOTATIONS]:
        item = clean_annotation(value)
        if item is None or item["id"] in seen:
            continue
        seen.add(item["id"])
        result.append(item)
    return result


def new_id():
    return uuid.uuid4().hex
