"""Isolated OCR worker processes for Heshmat (extracted from Heshbil Reader V2.11.59).

Heshbil runs recognition in spawn-based child processes so a slow or hung
native inference call can never freeze the window or the audio. That design is
kept unchanged:

* ``pdf_ocr_process_worker``  - one cancellable OCR run over a list of pages.
* ``pdf_ocr_background_worker`` - a persistent, low-priority worker that loads
  its engine once and OCRs one page at a time (used while Narrator is reading).

The functions are module-level and import only light modules, so Windows'
``spawn`` start method can import them cheaply in the child process.
"""
from __future__ import annotations

import multiprocessing
import os
import time
from pathlib import Path

from ocr_engine import OCRError, check_ocr_support, recognize_pdf_page
from ocr_logic import AUTO_OCR_CPU_THREADS

def _send_worker_message(connection, kind, payload):
    try:
        connection.send((kind, payload))
        return True
    except (BrokenPipeError, EOFError, OSError):
        return False


def pdf_ocr_process_worker(path, page_numbers, language, engine, tesseract_cmd,
                           tessdata_dir, paddle_cache_dir, connection, cancel_event):
    """Run the selected OCR backend in a child process with an isolated PDF handle."""
    recognized, page_errors, page_diagnostics = [], [], []
    completed = 0
    cancelled = False
    fatal_error = ""
    try:
        import pymupdf as fitz
        paddle_pipeline = None
        if engine == "paddle":
            if cancel_event.is_set():
                cancelled = True
            else:
                _send_worker_message(connection, "progress", {
                    "phase": "loading_model", "completed": 0,
                    "total": len(page_numbers), "recognized": 0, "page": 0,
                })
                from paddle_ocr_engine import create_paddle_ocr, recognize_image_png_detailed
                paddle_pipeline = create_paddle_ocr(language, paddle_cache_dir, cpu_threads=max(1, min(4, os.cpu_count() or 4)))
        elif engine != "tesseract":
            raise OCRError(f"Unknown OCR engine: {engine}")

        with fitz.open(path) as doc:
            for position, page_number in enumerate(page_numbers, 1):
                if cancel_event.is_set():
                    cancelled = True
                    break
                page_text = ""
                page_diagnostic = None
                page_error = ""
                _send_worker_message(connection, "progress", {
                    "phase": "recognizing_page", "completed": completed,
                    "total": len(page_numbers), "recognized": len(recognized),
                    "page": int(page_number),
                })
                try:
                    page = doc.load_page(int(page_number))
                    if engine == "paddle":
                        # Fast profile: 240 DPI and a 3200px edge cap reduce PNG
                        # rendering/encoding cost. Paddle's detector then downsizes
                        # to 1024px (one pass for normal pages).
                        rect = page.rect
                        scale = 240.0 / 72.0
                        longest = max(float(rect.width), float(rect.height), 1.0)
                        if longest * scale > 3200:
                            scale = 3200.0 / longest
                        pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale),
                                              colorspace=fitz.csRGB, alpha=False, annots=False)
                        page_png = pix.tobytes("png")
                        page_text, page_diagnostic = recognize_image_png_detailed(
                            page_png, paddle_pipeline, language,
                            diagnostics_dir=str(Path(paddle_cache_dir).parent / "paddle_diagnostics"),
                            page_number=int(page_number) + 1,
                        )
                        if page_diagnostic is not None:
                            page_diagnostic["page_points"] = [float(rect.width), float(rect.height)]
                            page_diagnostics.append(page_diagnostic)
                    else:
                        page_text = recognize_pdf_page(page, language, tesseract_cmd,
                                                       tessdata_dir, dpi=300)
                    if page_text and len(page_text.strip()) >= 2:
                        recognized.append((int(page_number), page_text))
                except Exception as exc:
                    page_error = str(exc)
                    page_errors.append((int(page_number), page_error))
                completed = position
                # Send each finished page immediately. If a native Paddle call
                # hangs and the parent must terminate the child, completed
                # pages have already crossed the pipe and can still be cached.
                _send_worker_message(connection, "page_result", {
                    "page": int(page_number), "text": page_text,
                    "diagnostic": page_diagnostic, "error": page_error,
                    "completed": completed, "total": len(page_numbers),
                    "recognized": len(recognized),
                })
                _send_worker_message(connection, "progress", {
                    "phase": "recognizing", "completed": completed,
                    "total": len(page_numbers), "recognized": len(recognized),
                    "page": int(page_number),
                })
            cancelled = cancelled or cancel_event.is_set()
    except BaseException as exc:
        fatal_error = str(exc)
    _send_worker_message(connection, "result", {
        "recognized": recognized, "page_errors": page_errors,
        "page_diagnostics": page_diagnostics,
        "completed": completed, "total": len(page_numbers),
        "cancelled": cancelled, "fatal_error": fatal_error,
    })
    try:
        connection.close()
    except Exception:
        pass


def _set_current_process_low_priority():
    """Keep background OCR below interactive audio work without extra dependencies."""
    try:
        os.environ.setdefault("OMP_NUM_THREADS", "1")
        os.environ.setdefault("OMP_THREAD_LIMIT", "1")
        if os.name == "nt":
            import ctypes
            # BELOW_NORMAL_PRIORITY_CLASS: lower scheduling priority than the GUI/audio process.
            ctypes.windll.kernel32.SetPriorityClass(ctypes.windll.kernel32.GetCurrentProcess(), 0x00004000)
        else:
            try:
                os.nice(10)
            except (AttributeError, OSError):
                pass
    except Exception:
        pass


def pdf_ocr_background_worker(path, engine, language, tesseract_cmd,
                              tessdata_dir, paddle_cache_dir, connection):
    """Persistent, low-priority OCR worker. Loads its engine once and accepts one page at a time."""
    doc = None
    try:
        _set_current_process_low_priority()
        import pymupdf as fitz
        doc = fitz.open(path)
        pipeline = None
        started = time.monotonic()
        if engine == "paddle":
            from paddle_ocr_engine import create_paddle_ocr, recognize_image_png_detailed
            pipeline = create_paddle_ocr(
                language, paddle_cache_dir, cpu_threads=AUTO_OCR_CPU_THREADS
            )
        elif engine == "tesseract":
            check_ocr_support(language, tessdata_dir, tesseract_cmd)
        else:
            raise OCRError(f"Unknown OCR engine: {engine}")
        _send_worker_message(connection, "ready", {
            "engine": engine, "language": language,
            "model_initialization_seconds": round(time.monotonic() - started, 3),
        })

        while True:
            try:
                if not connection.poll(0.25):
                    continue
                command = connection.recv()
            except (EOFError, OSError):
                break
            if not isinstance(command, dict):
                continue
            operation = command.get("op")
            if operation == "shutdown":
                break
            if operation != "ocr_page":
                continue
            page_number = int(command.get("page", -1))
            started = time.monotonic()
            text, diagnostic, error = "", None, ""
            _send_worker_message(connection, "page_started", {"page": page_number})
            try:
                if page_number < 0 or page_number >= len(doc):
                    raise OCRError(f"PDF page {page_number + 1} is outside the document.")
                page = doc.load_page(page_number)
                if engine == "paddle":
                    rect = page.rect
                    scale = 240.0 / 72.0
                    longest = max(float(rect.width), float(rect.height), 1.0)
                    if longest * scale > 3200:
                        scale = 3200.0 / longest
                    pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale),
                                          colorspace=fitz.csRGB, alpha=False, annots=False)
                    page_png = pix.tobytes("png")
                    text, diagnostic = recognize_image_png_detailed(
                        page_png, pipeline, language,
                        diagnostics_dir=str(Path(paddle_cache_dir).parent / "paddle_diagnostics"),
                        page_number=page_number + 1,
                    )
                    if diagnostic is not None:
                        diagnostic["page_points"] = [float(rect.width), float(rect.height)]
                else:
                    text = recognize_pdf_page(page, language, tesseract_cmd, tessdata_dir, dpi=300)
            except Exception as exc:
                error = str(exc)
            _send_worker_message(connection, "page_result", {
                "page": page_number, "text": text, "diagnostic": diagnostic,
                "error": error, "elapsed_seconds": round(time.monotonic() - started, 3),
            })
    except BaseException as exc:
        _send_worker_message(connection, "fatal", {"error": str(exc)})
    finally:
        try:
            if doc is not None:
                doc.close()
        except Exception:
            pass
        try:
            connection.close()
        except Exception:
            pass


def start_persistent_ocr_worker(path, engine, language, tesseract_cmd,
                                tessdata_dir, paddle_cache_dir):
    """Start one spawn-safe OCR process and keep its model alive for the reading session."""
    context = multiprocessing.get_context("spawn")
    parent, child = context.Pipe(duplex=True)
    process = context.Process(
        target=pdf_ocr_background_worker,
        args=(str(path), str(engine), str(language), str(tesseract_cmd or ""),
              str(tessdata_dir), str(paddle_cache_dir), child),
        name="Heshmat-Background-OCR", daemon=True,
    )
    process.start()
    child.close()
    task = {
        "process": process, "connection": parent, "engine": engine,
        "language": language, "ready": False, "busy_page": None,
        "last_message": time.monotonic(), "shutdown_requested_at": None,
        "terminate_sent_at": None, "fatal_error": None,
    }
    return task


def set_process_priority(process, idle=False):
    """Adjust a live OCR process between BELOW_NORMAL and IDLE priority on Windows."""
    try:
        if os.name == "nt" and process is not None and process.pid:
            import ctypes
            handle = ctypes.windll.kernel32.OpenProcess(0x0200 | 0x0400, False, int(process.pid))
            if handle:
                try:
                    priority = 0x00000040 if idle else 0x00004000  # IDLE / BELOW_NORMAL
                    ctypes.windll.kernel32.SetPriorityClass(handle, priority)
                finally:
                    ctypes.windll.kernel32.CloseHandle(handle)
    except Exception:
        pass


OCR_CANCEL_GRACE_SECONDS = 2.5
OCR_TERMINATE_GRACE_SECONDS = 1.0


def ocr_worker_cancel_action(task, now=None):
    """Return terminate/kill when an OCR worker ignores a graceful cancel request."""
    requested_at = task.get("cancel_requested_at")
    if requested_at is None:
        return None
    now = time.monotonic() if now is None else float(now)
    if not task.get("terminate_sent"):
        return "terminate" if now - float(requested_at) >= OCR_CANCEL_GRACE_SECONDS else None
    if not task.get("kill_sent"):
        sent_at = float(task.get("terminate_sent_at", now))
        return "kill" if now - sent_at >= OCR_TERMINATE_GRACE_SECONDS else None
    return None


def start_cancellable_process(target, args=(), name="Heshmat-PDF-task"):
    """Launch a spawn-safe child process with an event and one-way result pipe."""
    context = multiprocessing.get_context("spawn")
    receive, send = context.Pipe(duplex=False)
    cancel_event = context.Event()
    process = context.Process(target=target, args=tuple(args) + (send, cancel_event),
                              name=name, daemon=True)
    process.start()
    send.close()
    return {"process": process, "connection": receive, "cancel_event": cancel_event,
            "result": None, "error": None}
