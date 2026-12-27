"""One lazy, CPU-only Paddle process per Heshmat OCR service.

The controller owns the only sending endpoint. A transaction covers startup, one
page and its reply. Never hold the service/UI lock while waiting for a transaction.
No document, result or page image is retained by the idle child.
"""
from __future__ import annotations

from dataclasses import dataclass
import multiprocessing as mp
from multiprocessing.connection import wait
import os
from pathlib import Path
import queue
import shutil
import tempfile
import threading
import time

from ocr_engine import OCRError
import ocr_workers as workers
from paddle_ocr_engine import _paddlex_model_dir_is_complete, paddle_model_kwargs


class Cancelled(Exception):
    """The owner no longer wants a result, including one already in transit."""


@dataclass(frozen=True)
class Profile:
    language: str
    cache: str
    background: bool
    threads: int
    models: tuple
    files: tuple


def profile(language, cache, background, extra_roots=()):
    """Resolve existing models only. A changed graph, weight or config retires the pipeline."""
    cache = Path(cache).expanduser().resolve()
    names = paddle_model_kwargs(language)
    roots = [cache, *extra_roots]
    if os.getenv("PADDLE_PDX_CACHE_HOME"):
        roots.append(Path(os.environ["PADDLE_PDX_CACHE_HOME"]).expanduser())
    roots.append(Path.home() / ".paddlex")
    models, files = [], []
    for role in ("detection", "recognition"):
        key = f"text_{role}_model_"
        name = names[key + "name"]
        for root in roots:
            folder = Path(root) / "official_models" / name
            if _paddlex_model_dir_is_complete(folder):
                break
        else:
            raise OCRError(f"No complete local {name} model. No model was downloaded.")
        models.append((key + "dir", str(folder.resolve())))
        for item in sorted(folder.iterdir()):
            if item.is_file() and item.suffix.lower() in (
                    ".yml", ".yaml", ".json", ".pdmodel", ".pdiparams", ".onnx", ".txt"):
                stat = item.stat()
                files.append((item.name, stat.st_size, stat.st_mtime_ns, stat.st_ino))
    threads = workers.AUTO_OCR_CPU_THREADS if background else max(1, min(4, os.cpu_count() or 4))
    return Profile(language, str(cache), background, threads, tuple(models), tuple(files))


def load_model(config):
    from paddle_ocr_engine import create_paddle_ocr
    return create_paddle_ocr(config.language, config.cache, cpu_threads=config.threads,
                             local_models=dict(config.models))


def _exit_with_parent(scratch):
    # Windows does not automatically end a native worker when the GUI crashes.
    parent = mp.parent_process()
    if parent is not None:
        wait([parent.sentinel])
        shutil.rmtree(scratch, ignore_errors=True)
        os._exit(1)


def _page(config, pipeline, path, number):
    import pymupdf as fitz
    start = time.monotonic()
    text, diagnostic, error = "", None, ""
    try:
        with fitz.open(path) as doc:
            if not 0 <= number < len(doc):
                raise OCRError(f"PDF page {number + 1} is outside the document.")
            text, diagnostic = workers.paddle_page(
                doc.load_page(number), number, pipeline, config.language, config.cache)
    except Exception as exc:
        error = str(exc) or type(exc).__name__
    return dict(page=number, text=text, diagnostic=diagnostic, error=error,
                elapsed_seconds=time.monotonic() - start)


def serve(conn, config, factory, scratch):
    """Spawn target. Only this process imports the native runtime."""
    threading.Thread(target=_exit_with_parent, args=(scratch,), daemon=True).start()
    try:
        workers.configure_image_threads()
        if config.background:
            workers._set_current_process_low_priority()
        start = time.perf_counter()
        try:
            pipeline = factory(config)
        except Exception as exc:
            conn.send(("error", str(exc) or type(exc).__name__))
            return
        # A forced stop can interrupt the engine's temporary PNG cleanup.
        # This folder is private to the child and owned by the controller.
        tempfile.tempdir = scratch
        conn.send(("ready", (time.perf_counter() - start) * 1000))
        while True:
            command = conn.recv()
            if command is None:
                return
            token, path, number = command
            conn.send((token, _page(config, pipeline, path, number)))
            del command, token, path
    except (EOFError, OSError):
        pass
    finally:
        conn.close()


def _read_replies(conn, replies):
    # A partial pipe frame must not defeat the caller's cancellation or timeout.
    try:
        while True:
            replies.put(conn.recv())
    except (EOFError, OSError, ValueError):
        replies.put(None)


class PaddleWorker:
    def __init__(self, *, idle_seconds=120, init_timeout=180, page_timeout=300,
                 factory=load_model, target=serve):
        self._idle_seconds = idle_seconds
        self._init_timeout, self._page_timeout = init_timeout, page_timeout
        self._factory, self._target = factory, target
        self._io = threading.Lock()
        self._closed = threading.Event()
        self._process = self._config = self._conn = self._reader = self._timer = None
        self._active = None
        self._serial = 0
        self._counts = dict(starts=0, loads=0, requests=0, reuses=0, crashes=0,
                            retries=0, timeouts=0, idle_exits=0, forced=0, init_ms=0.0)

    def stats(self):
        """Nonblocking snapshot for opt-in diagnostics. No sampling in normal use."""
        process = self._process
        try:
            pid = process.pid if process else None
        except ValueError:
            pid = None
        return dict(self._counts, pid=pid)

    def priority(self, cancel, idle):
        if self._active is cancel:
            workers.set_process_priority(self._process, idle=idle)

    def _check(self, cancel):
        if self._closed.is_set() or cancel.is_set():
            raise Cancelled()

    def _receive(self, cancel, seconds, stage):
        end = time.monotonic() + seconds
        while True:
            self._check(cancel)
            left = end - time.monotonic()
            if left <= 0:
                self._counts["timeouts"] += 1
                raise OCRError(f"PaddleOCR {stage} timed out after {seconds:g} seconds.")
            try:
                reply = self._replies.get(timeout=min(.05, left))
            except queue.Empty:
                if not self._process.is_alive() and self._replies.empty():
                    raise EOFError
                continue
            if reply is None:
                raise EOFError
            self._check(cancel)
            return reply

    def _start(self, config, cancel):
        ctx = mp.get_context("spawn")
        parent, child = ctx.Pipe()
        scratch = tempfile.TemporaryDirectory(prefix="heshmat_ocr_", ignore_cleanup_errors=True)
        process = ctx.Process(target=self._target, args=(child, config, self._factory, scratch.name),
                              name="Heshmat-PaddleOCR", daemon=True)
        try:
            process.start()
        except BaseException:
            parent.close()
            scratch.cleanup()
            raise
        finally:
            child.close()
        self._process, self._conn, self._config = process, parent, config
        self._scratch = scratch
        self._counts["starts"] += 1
        self._replies = queue.Queue()
        self._reader = threading.Thread(target=_read_replies, args=(parent, self._replies),
                                        name="Heshmat-Paddle-replies", daemon=True)
        self._reader.start()
        kind, data = self._receive(cancel, self._init_timeout, "initialization")
        if kind != "ready":
            raise OCRError(data if kind == "error" else "Invalid PaddleOCR startup reply.")
        self._counts["init_ms"] = data
        self._counts["loads"] += 1

    def _stop(self, graceful=False):
        if self._timer:
            self._timer.cancel()
            self._timer = None
        proc = self._process
        if proc is None:
            return
        if graceful and proc.is_alive():
            try:
                self._conn.send(None)
            except (OSError, EOFError):
                pass
            # Allow native libraries to unwind on normal exit only.
            proc.join(2.5)
        if proc.is_alive():
            self._counts["forced"] += 1
            proc.terminate()
            proc.join(.8)
        if proc.is_alive():
            proc.kill()
            proc.join(1)
        if proc.is_alive():
            # Never overlap a replacement with an unconfirmed exit.
            raise OCRError("The previous PaddleOCR process did not exit.")
        proc.join()
        if self._reader and self._reader.ident is not None:
            self._reader.join(.3)
        self._conn.close()
        proc.close()
        self._scratch.cleanup()
        self._process = self._config = self._conn = self._reader = self._replies = None

    def _expire(self):
        with self._io:
            if self._timer is threading.current_thread():
                self._stop(graceful=True)
                self._counts["idle_exits"] += 1

    def retire_idle(self):
        """Settings changed. Active calls already have their cancellation flag set."""
        if self._io.acquire(blocking=False):
            try:
                if self._timer:
                    self._timer.cancel()
                    self._timer = threading.Timer(0, self._expire)
                    self._timer.daemon = True
                    self._timer.start()
            finally:
                self._io.release()

    def release(self):
        """Retire the current process after its owner has signalled cancellation."""
        with self._io:
            self._stop(graceful=True)

    def shutdown(self):
        self._closed.set()
        self.release()

    def recognize(self, config, path, page, book_key, cancel, on_ready=None):
        """Serialize calls, reject mismatched replies and retry one broken child at most."""
        while not self._io.acquire(timeout=.05):
            self._check(cancel)
        try:
            self._check(cancel)
            if self._timer:
                self._timer.cancel()
                self._timer = None
            if self._process and self._config != config:
                self._stop(graceful=True)
            self._active = cancel
            for attempt in range(2):
                try:
                    self._check(cancel)
                    if self._process and not self._process.is_alive():
                        self._counts["crashes"] += 1
                        self._stop()
                    warm = self._process is not None
                    if not warm:
                        self._start(config, cancel)
                    self._check(cancel)
                    if on_ready:
                        on_ready()
                    self._serial += 1
                    token = (self._serial, book_key, page)
                    self._conn.send((token, str(path), page))
                    self._counts["requests"] += 1
                    self._counts["reuses"] += int(warm)
                    received, result = self._receive(cancel, self._page_timeout, "page")
                    if received != token or not isinstance(result, dict) or result.get("page") != page:
                        raise OCRError("Discarded a mismatched PaddleOCR reply.")
                    self._timer = threading.Timer(self._idle_seconds, self._expire)
                    self._timer.daemon = True
                    self._timer.start()
                    return result
                except (EOFError, OSError) as exc:
                    self._stop()
                    self._check(cancel)
                    self._counts["crashes"] += 1
                    if attempt:
                        raise OCRError("PaddleOCR worker stopped twice on the same request.") from exc
                    self._counts["retries"] += 1
                except BaseException:
                    self._stop()
                    raise
        finally:
            self._active = None
            self._io.release()
