"""Child entry point. Imported only in the diagnostic process tree, never by Heshmat."""
import os
import sys
import time
from functools import wraps
from pathlib import Path


def offline_paddle(engine, language, cache):
    """Pass explicit, validated local directories. The app repair code sees a scratch cache only."""
    os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1",
                      PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK="True")
    def deny_network(event, args):
        if event in {"socket.connect", "socket.getaddrinfo", "socket.sendto"}:
            raise OSError("OCR-01 disabled network access in the Paddle worker")
    sys.addaudithook(deny_network)
    original = engine.paddle_model_kwargs
    def local_options(lang):
        options = original(lang).copy()
        for role in ("detection", "recognition"):
            key = "text_" + role + "_model_"
            folder = Path(cache) / "official_models" / options[key+"name"]
            if not engine._paddlex_model_dir_is_complete(folder):
                raise FileNotFoundError("Offline model incomplete: " + folder.name)
            options[key+"dir"] = str(folder)
        return options
    local_options(language)
    engine.paddle_model_kwargs = local_options
    if hasattr(engine, "create_paddle_ocr"):
        from ocr01.startup import Startup
        factory = engine.create_paddle_ocr
        @wraps(factory)
        def timed_factory(*args, **kwargs):
            with Startup(cache) as timing:
                return factory(*args, **kwargs, startup_step=timing.step)
        engine.create_paddle_ocr = timed_factory


class Timings:
    def __init__(self):
        self.events = []
        self.preprocess = ""
        self.predictors = {}
        self.instrumented = set()

    def observe(self, owner, name, label, after=None):
        """Delegate with original arguments and return value; never swallow product exceptions."""
        original = getattr(owner, name)
        @wraps(original)
        def timed(*args, **kwargs):
            key = label if isinstance(label, str) else label(*args, **kwargs)
            started = time.perf_counter()
            success = False
            try:
                result = original(*args, **kwargs)
                success = True
            finally:
                if key:
                    self.events.append((key, 1000*(time.perf_counter()-started), success))
            if after:
                after(result)
            return result
        setattr(owner, name, timed)

    def observe_bands(self, engine):
        # _split_horizontal_bands is lazy. Count time inside next(), excluding
        # the caller's two Tesseract passes between yields.
        original = engine._split_horizontal_bands
        @wraps(original)
        def bands(*args, **kwargs):
            items = iter(original(*args, **kwargs))
            while True:
                stamp = time.perf_counter()
                try:
                    item = next(items)
                except StopIteration:
                    return
                self.events.append(("band crop", (time.perf_counter()-stamp)*1000, True))
                yield item
        engine._split_horizontal_bands = bands

    def bind_predictors(self, pipeline):
        # Optional PaddleX 3 internals vary. Only time identified synchronous process()
        # calls. Never time the construction of a lazy generator as inference.
        import inspect
        try:
            current = getattr(pipeline, "paddlex_pipeline", None)
            for _ in range(4):
                if current is None:
                    break
                for attr, label in (("text_det_model", "detection"), ("text_rec_model", "recognition")):
                    predictor = getattr(current, attr, None)
                    if predictor is None:
                        continue
                    self.predictors[id(predictor)] = label
                    cls = type(predictor)
                    fn = getattr(cls, "process", None)
                    if (cls not in self.instrumented and inspect.isfunction(fn)
                            and not inspect.isgeneratorfunction(fn) and not inspect.iscoroutinefunction(fn)):
                        self.observe(cls, "process", lambda obj, *a, **k: self.predictors.get(id(obj)))
                        self.instrumented.add(cls)
                current = getattr(current, "_pipeline", None)
        except Exception:
            # Unsupported runtimes still report combined inference, never an estimated split.
            return

    def install(self, config):
        import pymupdf as fitz
        import ocr_engine as tess
        def note_preprocessing(result):
            self.preprocess = str(result[1].get("status", "unknown")).split(":")[0]
        if config["engine"] == "tesseract":
            self.observe(tess, "render_page_png", "render+PNG")
            self.observe(tess, "_print_rows", "ink rows")
            self.observe(tess, "_enhance_png_for_ocr", "enhance")
            self.observe(tess, "remove_horizontal_underlines_png", "underline", note_preprocessing)
            self.observe_bands(tess)
            self.observe(tess, "_recognize_sparse_bands", "band recovery incl. OCR")
            self.observe(tess, "_run_tesseract_pass",
                         lambda *a, **kw: "PSM " + str(kw["psm"] if "psm" in kw else a[4]))
        else:
            import paddle_ocr_engine as engine
            offline_paddle(engine, config["language"], config["cache"])
            self.observe(fitz.Page, "get_pixmap", "render")
            self.observe(fitz.Pixmap, "tobytes", "PNG")
            self.observe(engine, "create_paddle_ocr", "model init", self.bind_predictors)
            self.observe(engine, "prepare_paddle_fast_input", "preprocess")
            self.observe(engine, "_detect_wide_spread_gutter", "spread check")
            self.observe(engine, "_layout_paddle_blocks", "layout")
            self.observe(engine, "_find_ink_content_bounds", "coverage")
            self.observe(engine, "_make_recovery_tiles", "recovery crops")
            self.observe(engine, "_run_predict_many", lambda pipeline, images, detection_side=1280:
                         ("recovery inference" if detection_side == engine.PADDLE_RECOVERY_DETECT_SIDE
                          else "primary inference") + f" x{len(images)}")

    def take(self):
        events, self.events = self.events, []
        return events


class ObservedPipe:
    """Observe the worker's existing IPC boundaries, including repeated page numbers."""
    def __init__(self, conn, timings):
        self.conn = conn
        self.timings = timings

    def __getattr__(self, key):
        return getattr(self.conn, key)

    def send(self, message):
        kind, payload = message
        if kind == "page_started" or (kind == "progress" and payload.get("phase") == "recognizing_page"):
            self.timings.preprocess = ""
            self.start = time.perf_counter()
            self.cpu = time.process_time()
            self.conn.send(("begin", {"page": payload["page"], "start": self.start,
                                      "cpu": self.cpu, "events": self.timings.take()}))
        elif kind == "page_result":
            stop = time.perf_counter()
            data = dict(payload, stop=stop, ms=(stop-self.start)*1000,
                        cpu_ms=(time.process_time()-self.cpu)*1000, events=self.timings.take(),
                        preprocess=self.timings.preprocess)
            self.conn.send((kind, data))
        else:
            self.conn.send(message)


def worker(conn, config, pages, background, cancel):
    """Spawn a fresh interpreter, then call the original, unmodified worker function."""
    conn.send(("entered", time.perf_counter()))
    try:
        import ocr_workers
        probe = Timings()
        probe.install(config)
        conn.send(("installed", time.perf_counter()))
        channel = ObservedPipe(conn, probe)
        common = (config["command"], config["tessdata"], config["cache"], channel)
        if background:
            ocr_workers.pdf_ocr_background_worker(config["pdf"], config["engine"],
                                                   config["language"], *common)
        else:
            ocr_workers.pdf_ocr_process_worker(config["pdf"], pages, config["language"],
                                               config["engine"], *common, cancel)
    except Exception as exc:
        if not conn.closed:
            conn.send(("fatal", {"error": f"{type(exc).__name__}: {exc}"}))
    finally:
        conn.close()


def offline_single_page(path, pages, language, engine, command, tessdata, cache, pipe, cancel):
    """Entry for the separate service-level run. No timing hooks inside this worker."""
    import ocr_workers
    import paddle_ocr_engine
    try:
        offline_paddle(paddle_ocr_engine, language, cache)
    except Exception as exc:
        pipe.send(("result", {"fatal_error": str(exc)}))
        pipe.close()
        return
    ocr_workers.pdf_ocr_process_worker(path, pages, language, engine, command, tessdata, cache, pipe, cancel)
