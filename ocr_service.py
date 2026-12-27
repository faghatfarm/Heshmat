"""Heshmat OCR service: native text first, OCR where needed, cached per book.

This connects Heshbil's existing OCR code to Heshmat without rewriting it:

* ``ocr_engine.py`` / ``paddle_ocr_engine.py`` - the Tesseract and PaddleOCR engines.
* ``paddle_worker.py`` - one lazy model owner shared by manual and background Paddle requests.
* ``ocr_logic.py``  - Heshbil's page-source tags, merge / fallback rules and scheduling decisions.
* ``ocr_workers.py`` - Heshbil's isolated worker processes (one-shot run + persistent background worker).

What this module adds is the Heshmat side: where results are stored (under
``.heshmat``, never in Heshbil's data), the per-page text the Narrator reads, a
cancellable "Run OCR" job for the OCR page, the one-page-ahead background OCR used
while Narrator is reading, and the pywebview API methods for the UI.

Heshbil's library and caches are only ever READ (to reuse OCR a book already has).
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import threading
import time
import uuid
from pathlib import Path
from typing import Any

import pymupdf as fitz

import ocr_logic as L
import ocr_workers as W
import paddle_worker as P
from backend import atomic_json_write
from ocr_engine import LANGUAGES as OCR_LANGUAGES, OCRError, check_ocr_support, find_tesseract
from page_edits import PageEditStore
from paddle_ocr_engine import (check_paddleocr_support, repair_incomplete_paddlex_cache,
                               reset_paddlex_ocr_cache)
from pdf_text import extract_native_page_text

CACHE_SCHEMA = 1
NATIVE_CACHE_PAGES = 240          # bounded in-memory cache of native page text
ENGINE_CHECK_TTL = 15.0           # seconds a "tesseract/paddle is ready" answer is reused
ACTIVE_JOB_STATES = {"checking", "scanning", "loading_model", "running", "cancelling"}
DEFAULT_LANGUAGE = "fas+eng"


def friendly_error(message: Any) -> str:
    """Heshbil's engine messages mention Heshbil's installers; say it for Heshmat."""
    text = str(message or "").strip()
    for old, new in (("Close Heshbil Reader and run INSTALL_PADDLEOCR.bat in the application folder.",
                      "Close Heshmat and run INSTALL_OCR_HESHMAT.bat in the application folder."),
                     ("INSTALL_PADDLEOCR.bat", "INSTALL_OCR_HESHMAT.bat"),
                     ("INSTALL_OCR.bat", "INSTALL_OCR_HESHMAT.bat"),
                     ("Heshbil Reader", "Heshmat"), ("Heshbil requires", "Heshmat requires")):
        text = text.replace(old, new)
    return text


def _signature_matches(stored: Any, current: list) -> bool:
    """Same PDF? Size, modification time and the content digest must agree."""
    try:
        return (isinstance(stored, list) and len(stored) >= 6 and
                [stored[0], stored[1], stored[5]] == [current[0], current[1], current[5]])
    except (IndexError, TypeError):
        return False


class _BookText:
    """OCR-derived text and provenance for the open PDF (native text is re-read on demand)."""

    def __init__(self, book_id: str, path: str, title: str, signature: list, page_count: int):
        self.book_id, self.path, self.title = str(book_id), str(path), str(title or "")
        self.signature, self.page_count = list(signature), int(page_count)
        self.layout_ids: dict[str, str] = {}  # bind each saved geometry to its text replacement
        self.texts: dict[int, str] = {}      # pages whose text is NOT plain native text
        self.tags: dict[str, str] = {}       # page -> provenance tag (see ocr_logic)


class OcrService:
    def __init__(self, backend):
        self.backend = backend
        root = Path(backend.heshmat_data_dir)
        self.ocr_dir = root / "ocr"
        self.tessdata_dir = self.ocr_dir / "tessdata"
        self.paddle_cache_dir = self.ocr_dir / "paddlex_cache"
        self.diagnostics_dir = self.ocr_dir / "paddle_diagnostics"
        self.texts_dir = root / "texts"
        self.edits = PageEditStore(self.texts_dir)   # text the user corrected, per book and page
        self.text_revision = 0                       # changes whenever some page's text changes
        self._lock = threading.RLock()
        self._settings_lock = threading.Lock()
        self._settings_cache: tuple[float, dict] | None = None
        self._book: _BookText | None = None
        self._native: dict[int, str] = {}
        self._title_cache: dict[tuple, list] = {}
        self._engine_checks: dict[tuple, tuple[float, str]] = {}
        # background (one page ahead of Narrator)
        self._bg_task: dict | None = None
        self._bg_attempted: set[int] = set()
        self._bg_status = ""
        self._bg_error = ""
        self._bg_unavailable: tuple | None = None
        self._session_active = False
        # manual job
        self._job: dict | None = None
        self._paddle = P.PaddleWorker()
        self._closed = False
        self._resetting = False

    # ------------------------------------------------------------------ settings
    def settings(self) -> dict[str, Any]:
        cached = self._settings_cache
        if cached and time.monotonic() - cached[0] < 0.5:
            return dict(cached[1])
        raw = self.backend.get_settings()
        engine = raw.get("ocr_engine", L.DEFAULT_OCR_ENGINE)
        language = raw.get("ocr_language", DEFAULT_LANGUAGE)
        value = {
            "engine": engine if engine in L.OCR_ENGINES else L.DEFAULT_OCR_ENGINE,
            "language": language if language in OCR_LANGUAGES else DEFAULT_LANGUAGE,
            "tesseract_cmd": str(raw.get("tesseract_cmd", "") or ""),
            "auto_ocr": bool(raw.get("auto_ocr", True)),
        }
        self._settings_cache = (time.monotonic(), value)
        return dict(value)

    def write_settings(self, updates: dict[str, Any]) -> None:
        with self._settings_lock:
            data = self.backend.get_settings()
            data.update(updates)
            atomic_json_write(self.backend.settings_file, data)
            self._settings_cache = None

    def set_setting(self, key: str, value: Any) -> dict[str, Any]:
        if key == "ocr_engine":
            if value not in L.OCR_ENGINES:
                return {"ok": False, "error": "Unknown OCR engine."}
            stored = value
        elif key == "ocr_language":
            if value not in OCR_LANGUAGES:
                return {"ok": False, "error": "Unknown OCR language."}
            stored = value
        elif key == "auto_ocr":
            stored = bool(value)
        elif key == "tesseract_cmd":
            stored = str(value or "").strip()
        else:
            return {"ok": False, "error": "Unsupported OCR setting."}
        with self._lock:
            before = self.settings()
            self.write_settings({key: stored})
            after = self.settings()
            changed = any(before[k] != after[k] for k in ("engine", "language"))
            if changed:
                self._cancel_job_locked()
                self._bg_attempted.clear()
            self._engine_checks.clear()
            self._bg_unavailable = None
            self._bg_error = ""
            if changed or key == "tesseract_cmd" or (key == "auto_ocr" and not stored):
                self._stop_background(force=True)
            if changed:
                self._paddle.retire_idle()
        return {"ok": True, "settings": self.settings()}

    # ------------------------------------------------------------------ engine checks
    def _ensure_tessdata(self, language: str) -> None:
        """Make the private model folder usable: reuse models Heshbil or Tesseract already have."""
        self.tessdata_dir.mkdir(parents=True, exist_ok=True)
        sources = [Path(self.backend.heshbil_data_dir) / "ocr" / "tessdata"]
        exe = find_tesseract(self.settings()["tesseract_cmd"] or None)
        if exe:
            sources.append(Path(exe).parent / "tessdata")
        prefix = os.environ.get("TESSDATA_PREFIX")
        if prefix:
            sources.extend([Path(prefix), Path(prefix) / "tessdata"])
        for code in language.split("+"):
            target = self.tessdata_dir / f"{code}.traineddata"
            if target.is_file():
                continue
            for folder in sources:
                candidate = folder / f"{code}.traineddata"
                if candidate.is_file():
                    try:
                        shutil.copy2(candidate, target)   # a copy: Heshbil's own files are never touched
                        break
                    except OSError:
                        continue

    def check_engine(self, engine: str, language: str, force: bool = False) -> str:
        """'' when the engine can run, otherwise a plain-language reason. Cached briefly."""
        cmd = self.settings()["tesseract_cmd"]
        key = (engine, language, cmd)
        now = time.monotonic()
        with self._lock:
            known = self._engine_checks.get(key)
        if known and not force and now - known[0] < ENGINE_CHECK_TTL:
            return known[1]
        try:
            if engine == "paddle":
                check_paddleocr_support()
            else:
                self._ensure_tessdata(language)
                check_ocr_support(language, self.tessdata_dir, cmd or None)
            reason = ""
        except OCRError as exc:
            reason = friendly_error(exc)
        except Exception as exc:  # defensive: a check must never crash the UI
            reason = friendly_error(f"OCR check failed: {exc}")
        with self._lock:
            self._engine_checks[key] = (now, reason)
        return reason

    def engines_status(self, force: bool = False) -> dict[str, Any]:
        language = self.settings()["language"]
        result = {}
        for engine in L.OCR_ENGINES:
            reason = self.check_engine(engine, language, force=force)
            result[engine] = {"ready": not reason, "message": reason or "Ready"}
        return result

    # ------------------------------------------------------------------ the open book
    def _cache_file(self, book_id: str) -> Path:
        return self.texts_dir / f"{book_id}.pages.json"

    def attach_book(self, book: dict[str, Any] | None) -> None:
        """Called whenever the backend opens a book. Loads (or seeds) its OCR cache."""
        with self._lock:
            self._stop_background(force=True)
            self._cancel_job_locked()
            self._book = None
            self._native.clear()
            self._title_cache.clear()
            self._bg_attempted.clear()
            self._bg_status = self._bg_error = ""
            if not book:
                self._paddle.retire_idle()
                return
            path = Path(str(book.get("path") or ""))
            if path.suffix.lower() != ".pdf" or not path.is_file():
                self._paddle.retire_idle()
                return
            try:
                signature = L.pdf_signature(path)
            except OSError:
                self._paddle.retire_idle()
                return
            page_count = int(self.backend._pdf_service.page_count or book.get("page_count") or 0)
            state = _BookText(book.get("id", ""), str(path), book.get("title", ""), signature, page_count)
            if not self._load_cache(state):
                self._seed_from_heshbil(state, book)
            self._book = state

    def has_book(self) -> bool:
        return self._book is not None

    def _load_cache(self, state: _BookText) -> bool:
        try:
            data = json.loads(self._cache_file(state.book_id).read_text(encoding="utf-8"))
            if not _signature_matches(data.get("sig"), state.signature):
                return False
            state.layout_ids = dict(data.get("layout_ids", {}))
            state.tags = {str(k): str(v) for k, v in dict(data.get("tags", {})).items()}
            state.texts = {int(k): str(v) for k, v in dict(data.get("pages", {})).items()}
            return True
        except (OSError, ValueError, TypeError, AttributeError):
            return False

    def _seed_from_heshbil(self, state: _BookText, book: dict[str, Any]) -> None:
        """Reuse OCR Heshbil already did for this exact PDF (read-only; nothing in Heshbil is changed)."""
        try:
            tags = book.get("ocr_pages")
            if not isinstance(tags, dict) or not tags:
                return
            cache = Path(self.backend.heshbil_data_dir) / "texts" / f"{state.book_id}.pages.json"
            data = json.loads(cache.read_text(encoding="utf-8"))
            if not _signature_matches(data.get("sig"), state.signature):
                return
            pages = {int(n): str(t) for n, t in data.get("pages", [])}
            seeded = 0
            for key, tag in tags.items():
                number = int(key)
                if str(tag).strip() and pages.get(number, "").strip():
                    state.texts[number] = pages[number]
                    state.tags[str(number)] = str(tag)
                    seeded += 1
            if seeded:
                self._save_cache()
        except (OSError, ValueError, TypeError, AttributeError):
            return

    def _save_cache(self) -> bool:
        book = self._book
        if book is None:
            return False
        try:
            atomic_json_write(self._cache_file(book.book_id), {
                "schema": CACHE_SCHEMA, "sig": book.signature, "tags": book.tags,
                "layout_ids": book.layout_ids,
                "pages": {str(k): v for k, v in sorted(book.texts.items())}})
            return True
        except OSError:
            return False

    # ------------------------------------------------------------------ page text
    def _extract_native(self, pages: list[int]) -> dict[int, str]:
        book = self._book
        found: dict[int, str] = {}
        if book is None:
            return found
        with self.backend._lock:          # PyMuPDF is shared with page rendering: take the same lock
            if str(self.backend._open_book_id or "") != book.book_id:
                return found
            service = self.backend._pdf_service
            shared = service._document if (service.is_open and str(service.path) == book.path) else None
            document = shared or fitz.open(book.path)
            try:
                for index in pages:
                    if 0 <= index < document.page_count:
                        try:
                            found[index] = extract_native_page_text(document.load_page(index))
                        except Exception:
                            found[index] = ""
            finally:
                if shared is None:
                    document.close()
        return found

    def native_text(self, page: int) -> str:
        page = int(page)
        with self._lock:
            original = self._book
            cached = self._native.get(page)
        if cached is not None:
            return cached
        text = self._extract_native([page]).get(page, "")
        with self._lock:
            if self._book is original and original is not None:
                self._native[page] = text
                while len(self._native) > NATIVE_CACHE_PAGES:
                    self._native.pop(next(iter(self._native)))
        return text

    def _raw_text(self, page: int) -> str:
        with self._lock:
            book = self._book
            stored = book.texts.get(page) if book else None
        return stored if stored is not None else self.native_text(page)

    # ---- text corrected by the user ("Check This Page's Text")
    def edit_text(self, page: int) -> str | None:
        with self._lock:
            book = self._book
            return None if book is None else self.edits.get(book.book_id, book.signature, int(page))

    def _stored_tag(self, page: int) -> str:
        with self._lock:
            return self._book.tags.get(str(int(page)), "") if self._book else ""

    def is_page_edited(self, page: int) -> bool:
        # The second test covers pages typed in Heshbil and reused from its cache.
        return self.edit_text(page) is not None or L.is_edited_page_tag(self._stored_tag(page))

    def edited_pages(self) -> set[int]:
        with self._lock:
            book = self._book
            if book is None:
                return set()
            reused = {int(n) for n, tag in book.tags.items() if L.is_edited_page_tag(tag)}
            return reused | self.edits.pages(book.book_id, book.signature)

    def restore_original(self, page: int) -> bool:
        """Remove the user's correction: the page shows its OCR text again, or else the PDF's own."""
        page = int(page)
        with self._lock:
            book = self._book
            if book is None:
                return False
            removed = self.edits.remove(book.book_id, book.signature, page)
            if L.is_edited_page_tag(book.tags.get(str(page), "")):
                self._undo_heshbil_edit(book, page)
                removed = True
            if removed:
                self.text_revision += 1
                self._title_cache.clear()
            return removed

    def _undo_heshbil_edit(self, book: _BookText, page: int) -> None:
        """A page typed in Heshbil: use the copy Heshbil kept of the text before that (read-only)."""
        record = {}
        try:
            path = Path(self.backend.heshbil_data_dir) / "texts" / f"{book.book_id}.originals.json"
            record = dict(json.loads(path.read_text(encoding="utf-8")).get(str(page)) or {})
        except (OSError, ValueError, TypeError, AttributeError):
            pass
        text, tag = str(record.get("text") or ""), str(record.get("tag") or "")
        if text.strip():
            book.texts[page] = text
        else:
            book.texts.pop(page, None)        # nothing kept: read the PDF's own text again
        if tag:
            book.tags[str(page)] = tag
        else:
            book.tags.pop(str(page), None)
        self._save_cache()

    def page_text(self, page: int) -> str:
        """The text Narrator reads: the user's correction, else OCR / merged text, else native."""
        page = int(page)
        edit = self.edit_text(page)
        if edit is not None:
            return edit
        with self._lock:
            book = self._book
            if book is None:
                return ""
            stored = book.texts.get(page)
            tag = book.tags.get(str(page), "")
        if stored is None:
            return self.native_text(page)
        if tag and L.pdf_page_text_source_label(tag).startswith("OCR"):
            return self._retitled(page, stored)
        return stored

    def page_tag(self, page: int) -> str:
        # A corrected page carries Heshbil's "edited" tag: no automatic OCR, no layout reshaping.
        if self.edit_text(page) is not None:
            return L.PAGE_EDITED_SOURCE_TAG
        return self._stored_tag(page)

    def page_source(self, page: int) -> dict[str, str]:
        """{'kind': native|ocr|empty, 'label': ..., 'tag': ...} for one page."""
        tag = self.page_tag(page)
        has_text = bool(self.page_text(page).strip())
        kind, label = L.pdf_page_text_source_badge(tag, has_text)
        if has_text and L.is_edited_page_tag(tag):
            kind = "edited"
        return {"kind": kind, "label": L.pdf_page_text_source_label(tag) if has_text else "No text yet",
                "badge": label, "tag": tag}

    def render_source(self, page: int, default: str) -> str:
        """Source name for the reading header; pages without OCR keep Heshmat's original wording."""
        tag = self.page_tag(page)
        return L.pdf_page_text_source_label(tag) if tag else default

    # ---- title grouping from saved OCR line boxes
    def _layout_file(self, page: int) -> Path:
        return self.texts_dir / f"{self._book.book_id}.ocrwords.layout.{int(page)}.json"

    def _remember_layout(self, page: int, diagnostic: dict | None) -> None:
        book = self._book
        data = L.layout_words_from_diagnostic(diagnostic or {})
        if book is None:
            return
        # The text cache and the sidecar are separate atomic writes. Reject a
        # mismatched pair even after a crash, failed write or same-tag replacement.
        revision = book.layout_ids[str(page)] = uuid.uuid4().hex
        path = self._layout_file(page)
        if data is not None:
            try:
                atomic_json_write(path, {"sig": book.signature, "layout_id": revision, **data})
                return
            except (OSError, ValueError, TypeError):
                pass
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass  # readers also check the revision

    def _retitled(self, page: int, text: str) -> str:
        """Read a title printed over several lines of big type as ONE sentence (OCR pages only)."""
        book = self._book
        if book is None:
            return text
        try:
            stamp = self._layout_file(page).stat().st_mtime_ns
        except OSError:
            return text
        key = (book.book_id, page, stamp)
        groups = self._title_cache.get(key)
        if groups is None:
            groups = []
            try:
                data = json.loads(self._layout_file(page).read_text(encoding="utf-8"))
                if (data.get("sig") == book.signature
                        and data.get("layout_id") == book.layout_ids.get(str(page))):
                    layout = {"raw": [tuple(w) for w in data["raw"]], "page_w": data["page_w"],
                              "page_h": data["page_h"]}
                    groups = L.layout_title_groups(layout)
            except (OSError, ValueError, KeyError, TypeError):
                groups = []
            if len(self._title_cache) > 2000:
                self._title_cache.pop(next(iter(self._title_cache)))
            self._title_cache[key] = groups
        return L.apply_title_groups(text, groups) if groups else text

    # ------------------------------------------------------------------ applying OCR results
    def _apply_page_result(self, page: int, text: str, diagnostic: dict | None, error: str,
                           engine: str, language: str, background: bool,
                           edits_before: float | None = None) -> bool:
        """Store one recognized page in the cache. Returns True if text changed.

        A run the user asked for replaces the page's text, including a correction saved
        before that run started (edits_before). Background OCR, and partial results,
        keep Heshbil's cautious merge and never remove a correction.
        """
        book = self._book
        if book is None:
            return False
        page = int(page)
        text = str(text or "").strip()
        diagnostic = diagnostic or {}
        expected = L.ocr_cache_tag(engine, language)
        old_text = self._raw_text(page)
        changed = False
        if text:
            replace = not background and (diagnostic.get("status") != "partial_text"
                                          or L.is_edited_page_tag(book.tags.get(str(page), "")))
            merged, native_kept = L.merge_page_ocr_update(
                page, old_text, text, dict(book.tags),
                spread_verified=(str(diagnostic.get("layout_strategy") or "") == "wide_spread_independent_passes"),
                force_replace=replace)
            book.texts[page] = merged
            book.tags[str(page)] = L.build_ocr_page_source_tag(
                expected, is_partial=diagnostic.get("status") == "partial_text",
                native_kept=native_kept,
                ocr_contributed=(native_kept and str(merged).strip() != str(old_text).strip()))
            self._remember_layout(page, diagnostic)
            changed = True
            self.text_revision += 1
            if not background:
                try:
                    self.edits.remove(book.book_id, book.signature, page, saved_before=edits_before)
                except OSError as exc:
                    print(f"Could not clear the edited text of page {page + 1}: {exc}", file=sys.stderr)
        elif background:
            # Remember the attempt so a blank / unreadable page is not retried in a loop.
            suffix = "|error" if error else "|no-text"
            if old_text and "|partial" in book.tags.get(str(page), ""):
                suffix = "|partial" + suffix
            book.tags[str(page)] = expected + suffix
        self._title_cache.clear()
        self._save_cache()
        return changed

    # ------------------------------------------------------------------ Narrator integration
    def begin_session(self) -> None:
        """A narration session started: every page may get one background OCR attempt again."""
        with self._lock:
            if self._bg_task and "stop" in self._bg_task:
                self._stop_background(force=True)
            self._session_active = True
            self._bg_attempted.clear()
            if self._bg_unavailable and self._bg_unavailable[0] == "paddle":
                self._bg_unavailable = None
            self._bg_status = ""

    def end_session(self) -> None:
        with self._lock:
            self._session_active = False
            self._stop_background(force=False)

    def prefetch_state(self, page: int) -> str:
        """'ready' (text can be queued now), 'pending' (OCR still needed) or 'empty' (nothing readable)."""
        page = int(page)
        with self._lock:
            if self._book is None:
                return "ready"
            s = self.settings()
            text = self.page_text(page)
            needs = False
            key = (s["engine"], s["language"], s["tesseract_cmd"])
            if s["auto_ocr"] and self._bg_unavailable != key and self._job_state() not in ACTIVE_JOB_STATES:
                needs = L.auto_ocr_page_needs_processing(
                    text, self.page_tag(page), page in self._bg_attempted, s["engine"], s["language"])
                task = self._bg_task
                if needs and task is not None and task.get("fatal_error"):
                    needs = False
            if needs:
                return "pending"
            return "ready" if text.strip() else "empty"

    def background_tick(self, page: int, buffered_seconds: float, waiting: bool, paused: bool) -> None:
        """Keep exactly one page prepared ahead of Narrator (port of Heshbil's _auto_ocr_tick)."""
        page = int(page)
        with self._lock:
            book = self._book
            if self._closed or self._resetting or book is None or page in self._bg_attempted:
                return
            s = self.settings()
            if not s["auto_ocr"] or self._job_state() in ACTIVE_JOB_STATES:
                return
            if s["engine"] == "paddle" and not self._session_active:
                return
            if not L.auto_ocr_page_needs_processing(self.page_text(page), self.page_tag(page), False,
                                                    s["engine"], s["language"]):
                return
            task = self._bg_task
            if not L.should_start_background_ocr(buffered_seconds, waiting_for_page=waiting, paused=paused):
                if task and "stop" in task:
                    task["idle"] = True
                    self._paddle.priority(task["stop"], idle=True)
                elif task is not None:
                    W.set_process_priority(task.get("process"), idle=True)
                self._bg_status = "Paused with narration" if paused else "Waiting for the audio buffer"
                return
            if s["engine"] == "paddle":
                if task is None:
                    self._start_paddle_background(s, book, page)
                elif "stop" in task:
                    task["idle"] = buffered_seconds < L.AUTO_OCR_CRITICAL_BUFFER_SECONDS and not waiting
                    self._paddle.priority(task["stop"], idle=task["idle"])
                return
            if task is None:
                task = self._start_background_worker(s)
                if task is None:
                    return
            W.set_process_priority(task.get("process"), idle=(
                buffered_seconds < L.AUTO_OCR_CRITICAL_BUFFER_SECONDS and not waiting))
            if task.get("shutdown_requested_at") is not None or task.get("fatal_error"):
                return
            if not task.get("ready"):
                self._bg_status = "Loading the OCR engine (once per reading session)…"
                return
            if task.get("busy_page") is None:
                try:
                    task["connection"].send({"op": "ocr_page", "page": page})
                    task["busy_page"] = page
                    self._bg_status = f"Preparing page {page + 1}…"
                except (BrokenPipeError, EOFError, OSError) as exc:
                    task["fatal_error"] = str(exc)

    def _paddle_profile(self, language, background):
        old = Path(self.backend.heshbil_data_dir) / "ocr" / "paddlex_cache"
        return P.profile(language, self.paddle_cache_dir, background, (old,))

    def _paddle_page(self, owner, book, page, background):
        language, stop = owner["language"], owner["stop"]
        config = self._paddle_profile(language, background)

        def ready():
            with self._lock:
                if stop.is_set():
                    raise P.Cancelled()
                if background:
                    owner["ready"] = True
                    self._paddle.priority(stop, idle=owner.get("idle", False))
                    self._bg_status = f"Preparing page {page + 1}…"
                else:
                    self._job_progress(owner, {"phase": "recognizing_page", "page": page})

        key = (book.book_id, tuple(book.signature))
        result = self._paddle.recognize(config, book.path, page, key, stop, ready)
        if stop.is_set():
            raise P.Cancelled()
        if config != self._paddle_profile(language, background):
            raise OCRError("PaddleOCR model files changed during recognition. Run OCR again.")
        if not _signature_matches(book.signature, L.pdf_signature(book.path)):
            raise OCRError("The PDF changed during recognition. Reopen the book.")
        return result

    def _start_paddle_background(self, s, book, page):
        key = (s["engine"], s["language"], s["tesseract_cmd"])
        if self._bg_unavailable == key:
            return
        task = dict(stop=threading.Event(), book_id=book.book_id, engine="paddle",
                    language=s["language"], ready=False, busy_page=page)
        self._bg_task = task
        self._bg_error = ""
        self._bg_status = "Starting the OCR engine…"

        def run():
            try:
                reason = self.check_engine("paddle", task["language"])
                if reason:
                    raise OCRError(reason)
                result = self._paddle_page(task, book, page, True)
                with self._lock:
                    if self._bg_task is task and self._book is book and not task["stop"].is_set():
                        self._on_background_result(task, result)
            except P.Cancelled:
                pass
            except Exception as exc:
                with self._lock:
                    if self._bg_task is task:
                        self._bg_error = friendly_error(exc)
                        self._bg_status = "OCR stopped"
                        self._bg_attempted.add(page)
                        if not task["ready"]:
                            self._bg_unavailable = key
            finally:
                with self._lock:
                    if self._bg_task is task:
                        self._bg_task = None

        threading.Thread(target=run, daemon=True, name="Heshmat-Paddle-background").start()

    def _start_background_worker(self, s: dict[str, Any]) -> dict | None:
        book = self._book
        key = (s["engine"], s["language"], s["tesseract_cmd"])
        if book is None or self._bg_unavailable == key:
            return None
        reason = self.check_engine(s["engine"], s["language"])
        if reason:
            self._bg_unavailable, self._bg_error = key, reason
            self._bg_status = "OCR unavailable"
            return None
        try:
            task = W.start_persistent_ocr_worker(
                book.path, s["engine"], s["language"], find_tesseract(s["tesseract_cmd"] or None) or "",
                str(self.tessdata_dir), str(self.paddle_cache_dir))
        except Exception as exc:
            self._bg_unavailable, self._bg_error = key, friendly_error(exc)
            self._bg_status = "OCR unavailable"
            return None
        task.update(book_id=book.book_id, engine=s["engine"], language=s["language"])
        self._bg_task = task
        self._bg_status = "Starting the OCR engine…"
        threading.Thread(target=self._background_poll_loop, args=(task,), daemon=True,
                         name="Heshmat-OCR-poll").start()
        return task

    def _stop_background(self, force: bool) -> None:
        task = self._bg_task
        if task is None:
            self._bg_status = ""
            return
        if "stop" in task:
            task["stop"].set()
            self._bg_task = None
            self._bg_status = ""
            return
        process, connection = task.get("process"), task.get("connection")
        if force:
            try:
                if process is not None and process.is_alive():
                    process.terminate()
                    process.join(timeout=0.8)
                    if process.is_alive() and hasattr(process, "kill"):
                        process.kill()
                        process.join(timeout=0.8)
            except Exception:
                pass
            try:
                if connection is not None:
                    connection.close()
            except Exception:
                pass
            self._bg_task = None
            self._bg_status = ""
            return
        if task.get("shutdown_requested_at") is None:
            task["shutdown_requested_at"] = time.monotonic()
            try:
                if connection is not None and process is not None and process.is_alive():
                    connection.send({"op": "shutdown"})
            except (BrokenPipeError, EOFError, OSError):
                pass

    def _background_poll_loop(self, task: dict) -> None:
        while True:
            with self._lock:
                if self._bg_task is not task:
                    return
                alive = self._poll_background_once(task)
            if not alive:
                return
            time.sleep(0.1)

    def _poll_background_once(self, task: dict) -> bool:
        """Port of Heshbil's _poll_auto_ocr_worker. Returns False once the worker is gone."""
        process, connection = task.get("process"), task.get("connection")
        try:
            while connection is not None and connection.poll():
                kind, payload = connection.recv()
                task["last_message"] = time.monotonic()
                if kind == "ready":
                    task["ready"] = True
                    self._bg_status = "OCR engine ready"
                elif kind == "page_started":
                    task["busy_page"] = int(payload.get("page", -1))
                    self._bg_status = f"Preparing page {task['busy_page'] + 1}…"
                elif kind == "page_result":
                    task["busy_page"] = None
                    self._on_background_result(task, payload)
                elif kind == "fatal":
                    task["fatal_error"] = str(payload.get("error", "OCR worker failed"))
        except (EOFError, OSError) as exc:
            task["fatal_error"] = str(exc)

        if process is not None and process.is_alive():
            shutdown_at = task.get("shutdown_requested_at")
            now = time.monotonic()
            if shutdown_at is not None:
                if task.get("terminate_sent_at") is None and now - float(shutdown_at) >= L.AUTO_OCR_SHUTDOWN_GRACE_SECONDS:
                    try:
                        process.terminate()
                    except Exception:
                        pass
                    task["terminate_sent_at"] = now
                elif task.get("terminate_sent_at") is not None and now - float(task["terminate_sent_at"]) >= 1.0:
                    try:
                        process.kill()
                    except Exception:
                        pass
            return True
        if process is not None:
            try:
                process.join(timeout=0.1)
            except Exception:
                pass
        try:
            if connection is not None:
                connection.close()
        except Exception:
            pass
        fatal = task.get("fatal_error")
        self._bg_task = None
        if fatal:
            self._bg_error = friendly_error(fatal)
            self._bg_status = "OCR stopped"
        else:
            self._bg_status = ""
        return False

    def _on_background_result(self, task: dict, payload: dict) -> None:
        page = int(payload.get("page", -1))
        book = self._book
        if page < 0 or book is None or task.get("book_id") != book.book_id:
            return
        try:
            if _signature_matches(book.signature, L.pdf_signature(book.path)) is False:
                return
        except OSError:
            return
        self._bg_attempted.add(page)
        text, error = str(payload.get("text", "") or ""), str(payload.get("error", "") or "")
        self._apply_page_result(page, text, payload.get("diagnostic"), error,
                                task["engine"], task["language"], background=True)
        elapsed = payload.get("elapsed_seconds")
        if error:
            self._bg_error = f"Background OCR failed on page {page + 1}: {friendly_error(error)[:160]}"
            self._bg_status = f"Page {page + 1}: OCR failed"
        elif text.strip():
            timing = f" in {float(elapsed):.1f}s" if isinstance(elapsed, (int, float)) else ""
            self._bg_status = f"Page {page + 1} ready{timing}"
        else:
            self._bg_status = f"Page {page + 1} had no readable text"

    def background_status(self) -> dict[str, Any]:
        with self._lock:
            task = self._bg_task
            return {"active": task is not None, "ready": bool(task and task.get("ready")),
                    "busy_page": (task.get("busy_page") + 1) if task and task.get("busy_page") is not None else None,
                    "message": self._bg_status, "error": self._bg_error}

    # ------------------------------------------------------------------ manual OCR job
    def _job_state(self) -> str:
        job = self._job
        return job["state"] if job else ""

    def start_job(self, scope: str, page: int | None = None) -> dict[str, Any]:
        """scope: 'current' (the shown page), 'missing' (scanned / incomplete pages) or 'all'."""
        if scope not in ("current", "missing", "all"):
            return {"ok": False, "error": "Unknown OCR scope."}
        with self._lock:
            book = self._book
            if self._closed or self._resetting:
                return {"ok": False, "error": "OCR is shutting down or resetting."}
            if book is None:
                return {"ok": False, "error": "Open a PDF book first, then run OCR."}
            if self._job_state() in ACTIVE_JOB_STATES:
                return {"ok": False, "error": "OCR is already running. You can cancel it first."}
            s = self.settings()
            current = int(page) if page is not None else self._current_page()
            self._stop_background(force=True)
            job = {"state": "checking", "scope": scope, "engine": s["engine"], "language": s["language"],
                   "completed": 0, "total": 0, "recognized": 0, "page": None, "message": "Checking the OCR engine…",
                   "summary": "", "errors": 0, "started": time.time(), "cancel_event": None,
                   "cancel_requested_at": None, "book_id": book.book_id, "stop": threading.Event()}
            self._job = job
        threading.Thread(target=self._run_job, args=(job, s, current), daemon=True, name="Heshmat-OCR-job").start()
        return {"ok": True, "job": self.job_status()}

    def _current_page(self) -> int:
        try:
            state = self.backend._read_state()
            book = self._book
            return int(state.get("progress", {}).get(book.book_id, {}).get("page", 0))
        except Exception:
            return 0

    def _run_job(self, job: dict, s: dict[str, Any], current_page: int) -> None:
        engine, language = s["engine"], s["language"]
        task = None
        try:
            reason = self.check_engine(engine, language, force=True)
            if job["stop"].is_set():
                raise P.Cancelled()
            if reason:
                raise OCRError(reason)
            book = self._book
            if book is None or book.book_id != job["book_id"]:
                raise OCRError("The book was closed before OCR could start.")
            if job["scope"] == "current":
                pages = [min(max(0, current_page), book.page_count - 1)]
            else:
                pages = self._select_pages(job, book, engine, language, include_existing=(job["scope"] == "all"))
            if job["stop"].is_set():
                raise P.Cancelled()
            if not pages:
                job.update(state="done", message="Every page already has sufficient text for this OCR engine and language.",
                           summary="Nothing to do.")
                self._finish_job(job)
                return
            if engine == "paddle":
                self._run_paddle_pages(job, book, pages)
                return
            job.update(state="running", total=len(pages), message=f"Recognizing page {pages[0] + 1}…")
            task = W.start_cancellable_process(
                W.pdf_ocr_process_worker,
                args=(book.path, list(pages), language, engine, find_tesseract(s["tesseract_cmd"] or None) or "",
                      str(self.tessdata_dir), str(self.paddle_cache_dir)),
                name="Heshmat-PDF-OCR")
            job["cancel_event"] = task["cancel_event"]
            self._poll_job_process(job, task, engine, language)
        except P.Cancelled:
            self._summarize(job, [], [], True, "")
        except Exception as exc:
            job.update(state="error", message=friendly_error(exc), summary="OCR failed. No new OCR text was saved.")
            self._finish_job(job)
            if task is not None:
                try:
                    task["process"].terminate()
                except Exception:
                    pass

    def _run_paddle_pages(self, job, book, pages):
        job.update(state="loading_model", total=len(pages), message="Preparing PaddleOCR…")
        errors, diagnostics, fatal = [], [], ""
        try:
            for page in pages:
                result = self._paddle_page(job, book, page, False)
                diagnostic, error = result["diagnostic"], result["error"]
                with self._lock:
                    if self._job is not job or self._book is not book or job["stop"].is_set():
                        raise P.Cancelled()
                    if self._apply_page_result(page, result["text"], diagnostic, error,
                                               "paddle", job["language"], background=False,
                                               edits_before=job["started"]):
                        job["recognized"] += 1
                    job["completed"] += 1
                if error:
                    errors.append((page, error))
                if diagnostic:
                    diagnostics.append({"status": diagnostic.get("status")})
        except P.Cancelled:
            pass
        except Exception as exc:
            fatal = friendly_error(exc) or type(exc).__name__
        self._summarize(job, diagnostics, errors, job["stop"].is_set(), fatal)

    def _select_pages(self, job: dict, book: _BookText, engine: str, language: str,
                      include_existing: bool) -> list[int]:
        """Find pages with no text, sparse or damaged text, or text from another engine/language."""
        job.update(state="scanning", message="Checking which pages need OCR…", total=book.page_count)
        page_items = []
        batch = 25
        for start in range(0, book.page_count, batch):
            if job["stop"].is_set():
                return []
            wanted = [p for p in range(start, min(book.page_count, start + batch)) if p not in book.texts]
            native = self._extract_native([p for p in wanted if p not in self._native])
            with self._lock:
                if self._book is not book or job["stop"].is_set():
                    return []
                self._native.update(native)
            for p in range(start, min(book.page_count, start + batch)):
                text = book.texts.get(p)
                if text is None:
                    text = self._native.get(p, "")
                if text.strip():
                    page_items.append((p, text))
            job["completed"] = min(book.page_count, start + batch)
        job["completed"] = 0
        with self._lock:
            selected = L.select_pdf_ocr_pages(book.page_count, page_items, dict(book.tags), language,
                                              include_existing=include_existing, engine=engine)
            if include_existing:
                return selected
            corrected = self.edits.pages(book.book_id, book.signature)
            return [page for page in selected if page not in corrected]

    def _poll_job_process(self, job: dict, task: dict, engine: str, language: str) -> None:
        """Port of Heshbil's _poll_ocr_process / _finish_pdf_ocr (results are merged page by page)."""
        process, connection = task["process"], task["connection"]
        diagnostics, errors, final = [], [], None
        while True:
            try:
                while connection.poll():
                    kind, payload = connection.recv()
                    if kind == "progress":
                        self._job_progress(job, payload)
                    elif kind == "page_result":
                        with self._lock:
                            if (self._job is job and not job["stop"].is_set()
                                    and self._book is not None and self._book.book_id == job["book_id"]):
                                if self._apply_page_result(payload["page"], payload.get("text", ""),
                                                           payload.get("diagnostic"), payload.get("error", ""),
                                                           engine, language, background=False,
                                                           edits_before=job["started"]):
                                    job["recognized"] += 1
                        if payload.get("diagnostic"):
                            diagnostics.append(payload["diagnostic"])
                        if payload.get("error"):
                            errors.append((int(payload["page"]), str(payload["error"])))
                        job["completed"] = int(payload.get("completed", job["completed"]))
                    elif kind == "result":
                        final = payload
            except (EOFError, OSError):
                pass
            action = W.ocr_worker_cancel_action(task, time.monotonic())
            if process.is_alive() and action == "terminate":
                try:
                    process.terminate()
                except Exception:
                    pass
                task["terminate_sent"], task["terminate_sent_at"] = True, time.monotonic()
            elif process.is_alive() and action == "kill":
                try:
                    process.kill()
                except Exception:
                    pass
                task["kill_sent"] = True
            if job["cancel_requested_at"] is not None and task.get("cancel_requested_at") is None:
                task["cancel_requested_at"] = job["cancel_requested_at"]
                try:
                    task["cancel_event"].set()
                except Exception:
                    pass
            if not process.is_alive():
                break
            time.sleep(0.08)
        process.join(timeout=0.2)
        try:
            connection.close()
        except Exception:
            pass
        cancelled = job["cancel_requested_at"] is not None or bool(final and final.get("cancelled"))
        fatal = (final or {}).get("fatal_error") or ("" if final else f"OCR worker stopped unexpectedly (exit code {process.exitcode}).")
        self._summarize(job, diagnostics, errors, cancelled, fatal)

    def _summarize(self, job, diagnostics, errors, cancelled, fatal):
        engine = job["engine"]
        if cancelled:
            fatal = ""
        recognized = job["recognized"]
        label = L.OCR_ENGINES.get(engine, engine)
        summary = f"{label} OCR processed {job['completed']}/{job['total']} page(s); recognized text on {recognized}."
        if errors:
            summary += f" {len(errors)} page(s) had errors. First error: {friendly_error(errors[0][1])[:240]}"
        partial = [d for d in diagnostics if d.get("status") in ("partial_text", "no_readable_text")]
        if engine == "paddle" and partial:
            summary += f" {len(partial)} page(s) had partial or no OCR; they stay eligible for another pass."
        if cancelled:
            summary += " Cancelled; completed pages were kept."
        if fatal:
            job.update(state="error", message=friendly_error(fatal), summary=summary)
            job["errors"] = len(errors) or 1
        else:
            job.update(state="cancelled" if cancelled else "done", message=summary, summary=summary)
            job["errors"] = len(errors)
        self._finish_job(job)

    def _job_progress(self, job: dict, payload: dict) -> None:
        phase = payload.get("phase", "recognizing")
        job["completed"] = int(payload.get("completed", job["completed"]))
        job["total"] = int(payload.get("total", job["total"]))
        if job["state"] != "cancelling":
            job["state"] = "loading_model" if phase == "loading_model" else "running"
        page = payload.get("page")
        if phase == "loading_model":
            job["message"] = "Loading local PaddleOCR models…"
        elif phase == "recognizing_page":
            job["page"] = int(page) + 1
            job["message"] = f"Recognizing page {int(page) + 1}…"
        else:
            job["message"] = f"Processed {job['completed']} of {job['total']} page(s)."

    def _finish_job(self, job: dict) -> None:
        with self._lock:
            job["finished"] = time.time()
            job["cancel_event"] = None

    def _cancel_job_locked(self) -> None:
        job = self._job
        if job and job["state"] in ACTIVE_JOB_STATES and job["cancel_requested_at"] is None:
            job["stop"].set()
            job["cancel_requested_at"] = time.monotonic()
            job["state"] = "cancelling"
            job["message"] = "Cancelling… completed pages are kept."
            event = job.get("cancel_event")
            if event is not None:
                try:
                    event.set()
                except Exception:
                    pass

    def cancel_job(self) -> dict[str, Any]:
        with self._lock:
            self._cancel_job_locked()
        return {"ok": True, "job": self.job_status()}

    def job_status(self) -> dict[str, Any] | None:
        with self._lock:
            job = self._job
            if job is None:
                return None
            keys = ("state", "scope", "engine", "language", "completed", "total", "recognized", "page",
                    "message", "summary", "errors")
            data = {k: job.get(k) for k in keys}
            data["active"] = job["state"] in ACTIVE_JOB_STATES
            data["engine_label"] = L.OCR_ENGINES.get(job["engine"], job["engine"])
            return data

    def is_busy(self) -> bool:
        return self._job_state() in ACTIVE_JOB_STATES

    # ------------------------------------------------------------------ per-page actions and info
    def use_native_text(self, page: int) -> dict[str, Any]:
        """Port of 'Use Native PDF text': this page only; background OCR will not replace the choice."""
        with self._lock:
            book = self._book
            if book is None:
                return {"ok": False, "error": "Open a PDF first."}
            if self.is_busy():
                return {"ok": False, "error": "Wait for the running OCR to finish first."}
            page = int(page)
            native = self._extract_native([page]).get(page, "").strip()
            if not native:
                return {"ok": False, "error": f"Page {page + 1} has no selectable embedded text, so Native text "
                                               "cannot be used. Use OCR for this image-only page."}
            try:
                self.edits.remove(book.book_id, book.signature, page)
            except OSError as exc:
                return {"ok": False, "error": f"Could not remove your edited text: {exc}"}
            if self._bg_task and self._bg_task.get("busy_page") == page:
                self._stop_background(force=True)
            self._remember_layout(page, None)
            book.texts[page] = native
            book.tags[str(page)] = L.NATIVE_MANUAL_SOURCE_TAG
            self._native[page] = native
            self._title_cache.clear()
            self._save_cache()
            self.text_revision += 1
        return {"ok": True, "source": self.page_source(page)}

    def page_info(self, page: int) -> dict[str, Any]:
        with self._lock:
            if self._book is None:
                return {"ok": False, "error": "Open a PDF first."}
        page = int(page)
        text = self.page_text(page)
        source = self.page_source(page)
        has_native_text = L.page_has_native_text_to_confirm(
            page, [(page, text)], dict(self._book.tags)) if self._book else False
        return {"ok": True, "page": page, "source": source, "chars": len(text.strip()),
                "edited": self.is_page_edited(page),
                "header_source": self.render_source(page, "Native" if text.strip() else "Scanned / OCR needed"),
                "lines": sum(1 for line in text.splitlines() if line.strip()),
                "text": text.strip()[:6000], "truncated": len(text.strip()) > 6000,
                "has_native_text": bool(has_native_text)}

    def overview(self) -> dict[str, Any]:
        """Pages that have OCR-derived text (the list on the OCR page)."""
        with self._lock:
            book = self._book
            if book is None:
                return {"is_pdf": False, "pages": [], "page_count": 0, "ocr_pages": 0, "edited_count": 0}
            corrected = self.edited_pages()
            rows, ocr_pages = [], 0
            for key in sorted(book.tags, key=lambda k: int(k)):
                tag = book.tags[key]
                has_text = int(key) in book.texts
                kind = L.pdf_page_text_source_kind(tag) if has_text else "empty"
                if kind == "empty":
                    label = "OCR found no text" if tag.endswith("|no-text") else "OCR failed"
                else:
                    label = L.pdf_page_text_source_label(tag)
                ocr_pages += kind == "ocr"          # correcting a page does not undo its OCR
                if int(key) in corrected:
                    kind, label = "edited", "Text edited by you"
                rows.append({"page": int(key) + 1, "kind": kind, "label": label,
                             "partial": "|partial" in tag})
            return {"is_pdf": True, "pages": rows, "page_count": book.page_count, "ocr_pages": ocr_pages,
                    "edited_count": len(corrected)}

    def reset_paddle_models(self) -> dict[str, Any]:
        with self._lock:
            if self.is_busy() or self._resetting or self._closed:
                return {"ok": False, "error": "Wait for OCR to finish before resetting models."}
            self._resetting = True
            self._stop_background(force=True)
        try:
            self._paddle.release()
            removed = reset_paddlex_ocr_cache(self.paddle_cache_dir)
            repaired = [] if removed else repair_incomplete_paddlex_cache(self.paddle_cache_dir)
            with self._lock:
                self._engine_checks.clear()
                self._bg_unavailable = None
                self._bg_attempted.clear()
            return {"ok": True, "removed": list(removed or []), "repaired": list(repaired or [])}
        except Exception as exc:
            return {"ok": False, "error": f"Could not reset the PaddleOCR model cache: {exc}"}
        finally:
            with self._lock:
                self._resetting = False

    def diagnostics_folder(self) -> Path:
        self.diagnostics_dir.mkdir(parents=True, exist_ok=True)
        return self.diagnostics_dir

    def shutdown(self) -> None:
        with self._lock:
            self._closed = True
            self._cancel_job_locked()
            self._stop_background(force=True)
        self._paddle.shutdown()


# ======================================================================
# pywebview API
# ======================================================================
def _open_folder(path: Path) -> dict[str, Any]:
    try:
        if sys.platform == "win32":
            os.startfile(str(path))
        elif sys.platform == "darwin":
            import subprocess
            subprocess.Popen(["open", str(path)])
        else:
            import subprocess
            subprocess.Popen(["xdg-open", str(path)])
        return {"ok": True}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


class OcrApiMixin:
    """OCR methods for the UI. Page renders report the real text source (Native / OCR · engine)."""

    def __init__(self, backend):
        super().__init__(backend)
        self._ocr = OcrService(backend)

    # ---- book lifecycle: keep the OCR cache in step with the open book and the shown page
    def _ocr_decorate(self, render):
        if isinstance(render, dict) and render.get("ok") and render.get("image") is not None and self._ocr.has_book():
            page = int(render.get("page", 0))
            render["source"] = self._ocr.render_source(page, render.get("source", "Native"))
            render["source_tag"] = self._ocr.page_tag(page)
        return render

    def open_book(self, book_id):
        result = super().open_book(book_id)
        if isinstance(result, dict) and result.get("ok"):
            self._ocr.attach_book(self._backend._open_book)
            self._ocr_decorate(result.get("render"))
        return result

    def set_page(self, page):
        return self._ocr_decorate(super().set_page(page))

    def ocr_shutdown(self):
        self._ocr.shutdown()
        return {"ok": True}

    def close_window(self):
        self._ocr.shutdown()
        return super().close_window()

    # ---- state for the OCR page
    def ocr_state(self, force_check=False):
        try:
            return {"ok": True, "settings": self._ocr.settings(),
                    "languages": [{"id": k, "label": v} for k, v in OCR_LANGUAGES.items()],
                    "engines": self._ocr.engines_status(force=bool(force_check)),
                    "engine_names": dict(L.OCR_ENGINES),
                    "book": self._ocr.overview(), "job": self._ocr.job_status(),
                    "background": self._ocr.background_status(),
                    "paths": {"tessdata": str(self._ocr.tessdata_dir), "paddle_cache": str(self._ocr.paddle_cache_dir)}}
        except Exception as exc:
            return {"ok": False, "error": friendly_error(exc)}

    def ocr_status(self):
        """Light poll: running job, background OCR and the shown page's text source."""
        return {"ok": True, "job": self._ocr.job_status(), "background": self._ocr.background_status(),
                "has_book": self._ocr.has_book(), "text_revision": self._ocr.text_revision}

    def ocr_set(self, key, value):
        return self._ocr.set_setting(str(key), value)

    def ocr_choose_tesseract(self):
        try:
            import webview
            if not webview.windows:
                return {"ok": False, "error": "The application window is not ready."}
            picked = webview.windows[0].create_file_dialog(
                webview.OPEN_DIALOG, allow_multiple=False,
                file_types=("Tesseract (tesseract.exe)", "Programs (*.exe)"))
        except Exception as exc:
            return {"ok": False, "error": f"Could not open the file picker: {exc}"}
        if not picked:
            return {"ok": True, "cancelled": True}
        return self._ocr.set_setting("tesseract_cmd", str(picked[0]))

    def ocr_run(self, scope, page=None):
        narrator = getattr(self, "_narrator", None)
        if narrator is not None and narrator.is_active():
            return {"ok": False, "error": "Stop narration before starting OCR. Your reading position is kept."}
        return self._ocr.start_job(str(scope), None if page is None else int(page))

    def ocr_cancel(self):
        return self._ocr.cancel_job()

    def ocr_use_native(self, page):
        narrator = getattr(self, "_narrator", None)
        if narrator is not None and narrator.is_active():
            return {"ok": False, "error": "Stop narration before changing this page's text source."}
        return self._ocr.use_native_text(page)

    def ocr_page_info(self, page):
        return self._ocr.page_info(page)

    def ocr_reset_paddle(self):
        return self._ocr.reset_paddle_models()

    def ocr_open_diagnostics(self):
        return _open_folder(self._ocr.diagnostics_folder())
