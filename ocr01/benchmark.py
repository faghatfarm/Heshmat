"""Exercise Heshmat's two real OCR workers. No engine simulation in these measurements."""
from collections import defaultdict
import hashlib
import multiprocessing as mp
import os
from pathlib import Path
import shutil
import statistics
import subprocess
import time

from backend import default_heshbil_data_dir, default_heshmat_data_dir
import ocr_engine
import paddle_ocr_engine as paddle
from ocr01.fixtures import NAMES, open_book
from ocr01.probe import worker
from ocr01.resources import Meter, PERIOD, stop_tree, stage


def model_fingerprint(path):
    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        for chunk in iter(lambda: stream.read(1024*1024), b""):
            digest.update(chunk)
    return digest.hexdigest()[:12]


def local_tesseract(settings, base, report):
    exe = ocr_engine.find_tesseract(settings.get("tesseract_cmd") or None)
    if not exe:
        return "", set()
    destination = base/"tessdata"
    destination.mkdir()
    roots = [default_heshmat_data_dir()/"ocr"/"tessdata",
             default_heshbil_data_dir()/"ocr"/"tessdata", Path(exe).parent/"tessdata"]
    if os.getenv("TESSDATA_PREFIX"):
        root = Path(os.environ["TESSDATA_PREFIX"])
        roots.extend([root, root/"tessdata"])
    if os.name != "nt":
        roots += sorted(Path("/usr/share/tesseract-ocr").glob("*/tessdata"))
        roots += [Path("/usr/share/tessdata"), Path("/usr/local/share/tessdata")]
    codes = set()
    for code in ("eng", "fas"):
        for root in roots:
            file = root/(code+".traineddata")
            if file.is_file() and file.stat().st_size:
                copy = shutil.copyfile(file, destination/file.name)
                report.line(f"Tesseract {code} model SHA256 prefix {model_fingerprint(copy)}")
                codes.add(code)
                break
    result = subprocess.run([exe, "--version"], capture_output=True, timeout=15, check=True,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    report.line((result.stdout or result.stderr).decode("utf-8", "replace").splitlines()[0])
    if codes:
        ocr_engine.check_ocr_support("fas+eng" if len(codes) == 2 else next(iter(codes)), destination, exe)
    return exe, codes


def prepare_paddle(language, folder, report):
    """Use only the exact models named by this version of Heshmat. Never repair its real cache."""
    roots = [default_heshmat_data_dir()/"ocr"/"paddlex_cache",
             default_heshbil_data_dir()/"ocr"/"paddlex_cache"]
    if os.getenv("PADDLE_PDX_CACHE_HOME"):
        roots.append(Path(os.environ["PADDLE_PDX_CACHE_HOME"]))
    roots.append(Path.home()/".paddlex")
    found = {}
    for model in paddle.paddle_model_kwargs(language).values():
        for root in roots:
            item = root/"official_models"/model
            if paddle._paddlex_model_dir_is_complete(item):
                found[model] = item
                break
        if model not in found:
            return f"No complete local {model}. No download attempted."
    for name, source in found.items():
        dest = folder/"official_models"/name
        if not dest.exists():
            shutil.copytree(source, dest)
        report.line(f"Paddle {language} {name} (offline copy, config SHA256 prefix "
                    f"{model_fingerprint(dest/'inference.yml')})")
    return ""


def log_stages(report, row, engine):
    stages = defaultdict(float)
    passes = []
    for key, ms, ok in row["events"]:
        stages[key] += ms
        if key.startswith("PSM ") or "inference" in key:
            passes.append(f"{key} {ms:.1f}" + ("" if ok else " ERROR"))
    if engine == "tesseract":
        initial = next((ms for key, ms, _ in row["events"] if key.startswith("PSM ")), None)
        recognition = sum(ms for key, ms in stages.items() if key.startswith("PSM "))
        prep = sum(stages.get(k, 0) for k in ("enhance", "underline", "band crop", "ink rows"))
        if initial is not None:
            report.line(f"    preprocess {prep:.1f} ms | CLI incl. model load + detection + recognition"
                        f" {recognition:.1f} ms | first {initial:.1f}, recovery {recognition-initial:.1f}"
                        f" ms ({len(passes)-1} retries)")
        report.line("    underline preprocessing: " + (row["preprocess"] or "not observed"))
    else:
        info = row.get("diagnostic") or {}
        report.line(f"    status {info.get('status','n/a')} | layout {info.get('layout_strategy','n/a')}"
                    f" | preprocess {info.get('preprocess_status','n/a')} | threads {info.get('cpu_threads','n/a')}")
        if not {"detection", "recognition"} <= stages.keys():
            report.line("    Individual predictor timings unavailable or no regions; use combined inference.")
        for attempt in info.get("attempts", []):
            if attempt.get("error"):
                report.add("ERROR", "REAL OCR", "Paddle prediction "+str(attempt.get("variant")), attempt["error"])
    report.line("    stages (ms): " + " | ".join(f"{key} {val:.1f}" for key, val in stages.items()
                if not key.startswith("PSM ") and "inference" not in key))
    report.line(f"    {len(passes)} prediction calls (ms): " + " | ".join(passes))


def run_worker(config, pages, background, report):
    """Time the real IPC and return page results. Every call starts a separate process."""
    engine = config["engine"]
    mode = "background" if background else "manual batch"
    title = f"{engine}/{config['language']} {mode}"
    report.progress("REAL OCR   "+title)
    ctx = mp.get_context("spawn")
    parent, child = ctx.Pipe()
    cancel = ctx.Event()
    proc = ctx.Process(target=worker, args=(child, config, pages, background, cancel), daemon=True)
    rows = []
    stage = "spawn"
    done = False
    stage_start = started = time.perf_counter()
    proc.start()
    child.close()
    try:
        meter = Meter(proc.pid)
        deadline = started + 300
        while not done:
            if time.perf_counter() >= deadline:
                raise TimeoutError(f"Worker timeout during {stage} (300 s without a completed stage)")
            meter.sample()
            if not parent.poll(PERIOD):
                report.heartbeat(stage, stage_start)
                if not proc.is_alive() and not parent.poll():
                    raise RuntimeError(f"Worker exited during {stage} (code {proc.exitcode})")
                continue
            try:
                kind, data = parent.recv()
            except EOFError:
                proc.join(1)
                raise RuntimeError(f"Worker closed the pipe during {stage} (exit {proc.exitcode})") from None
            now = time.perf_counter()
            if kind == "entered":
                entered = data
                stage = "imports"
                report.line(f"  process startup {(entered-started)*1000:.1f} ms")
            elif kind == "installed":
                stage = "engine initialization / open PDF"
                report.line(f"  project imports + instrumentation {(data-entered)*1000:.1f} ms")
            elif kind == "ready":
                report.line(f"  worker-reported engine setup {data['model_initialization_seconds']*1000:.1f} ms"
                            " (Tesseract checks availability only)")
                parent.send({"op": "ocr_page", "page": pages[0]})
            elif kind == "begin":
                if not rows:
                    if engine == "paddle":
                        from ocr01.startup import log_startup
                        log_startup(report, config["cache"], proc.pid)
                    init = (data["start"]-started)*1000
                    report.line(f"  startup to page begin {init:.1f} ms | " + meter.format(init, data["cpu"]*1000))
                    for key, ms, ok in data["events"]:
                        report.line(f"    {key} {ms:.1f} ms")
                meter.reset()
                stage = NAMES[data["page"]]
                stage_start = now
                report.bar("Reading "+stage, len(rows), len(pages))
                deadline = now + 300
            elif kind == "page_result":
                if len(rows) >= len(pages) or data["page"] != pages[len(rows)]:
                    raise RuntimeError("Unexpected worker page order")
                meter.sample()
                data["to_result"] = (now-started)*1000
                state = "cold" if not rows else "warm" if data["page"] == pages[0] else "additional"
                report.line(f"  {stage} [{state}] {data['ms']:.1f} ms | " + meter.format(data["ms"], data["cpu_ms"]))
                log_stages(report, data, engine)
                if data["error"]:
                    report.add("ERROR", "REAL OCR", f"{title} {stage}", data["error"])
                rows.append(data)
                if len(rows) == len(pages):
                    report.bar(title, len(rows), len(pages))
                stage = "next page or shutdown"
                if background:
                    done = len(rows) == len(pages)
                    parent.send({"op": "shutdown"} if done else {"op": "ocr_page", "page": pages[len(rows)]})
                report.save()
            elif kind == "fatal":
                raise RuntimeError(data["error"])
            elif kind == "result":
                if data.get("fatal_error") or data.get("cancelled"):
                    raise RuntimeError(data.get("fatal_error") or "Cancelled")
                done = True
        proc.join(15)
        if proc.exitcode != 0 or len(rows) != len(pages):
            raise RuntimeError(f"Exit {proc.exitcode}; {len(rows)}/{len(pages)} results")
    finally:
        parent.close()
        if proc.is_alive():
            cancel.set()
            stop_tree(proc)
        proc.close()
    if engine == "paddle":
        # Only the existing opt-in probe records these events. A single
        # recovery call can contain multiple tile images.
        primary_ms = recovery_ms = retries = tiles = verified = 0
        for row in rows:
            verified += bool((row.get("diagnostic") or {}).get("verified_paragraph_gap"))
            for key, ms, _ in row["events"]:
                if key.startswith("primary inference"):
                    primary_ms += ms
                elif key.startswith("recovery inference"):
                    recovery_ms += ms
                    retries += 1
                    tiles += int(key.rsplit("x", 1)[1])
        report.summary.append(f"OCR-02B {title} | {len(rows)} requests | {retries} recovery calls"
                              f" | {tiles} tiles | {verified} verified gaps"
                              f" | primary {primary_ms:.1f} ms | recovery {recovery_ms:.1f} ms (totals)")
    first = rows[0]
    warm = [r for r in rows[1:] if r["page"] == first["page"] and not r["error"]]
    if warm and not first["error"]:
        mean = statistics.median(r["ms"] for r in warm)
        report.summary.append(f"{title} [{NAMES[first['page']]}] | cold {first['to_result']:.1f} ms"
                              f" (page {first['ms']:.1f}) | warm median {mean:.1f} ms (n={len(warm)})")
        report.check(all(row["text"] == first["text"] for row in warm) and bool(first["text"]),
                     "REAL OCR", title+" repeatability", "Cold/warm output differs or is empty")
    return rows


def current_job(config, row, report, *, reference=None, background=None):
    """Measure the current-page action separately from the multi-page instrumented worker."""
    title = config["engine"] + "/" + config["language"]
    report.progress(title+"   SINGLE PAGE / Heshmat service")
    with open_book(config["pdf"], config["engine"], config["language"],
                   config["command"], config["tessdata"]) as (backend, ocr):
        if config["engine"] == "paddle":
            ocr.paddle_cache_dir = Path(config["cache"])
            from ocr01.persistence import offline_factory
            ocr._paddle._factory = offline_factory
        with stage(report, "start_job to completion (root = controller, descendants = worker tree)"):
            start = time.perf_counter()
            result = ocr.start_job("current", row["page"])
            if not result.get("ok"):
                raise RuntimeError(result.get("error", "Could not start current page"))
            while ocr.is_busy():
                report.heartbeat(title+" current page", start)
                if time.perf_counter()-start > 300:
                    ocr.cancel_job()
                    until = time.perf_counter()+10
                    while ocr.is_busy() and time.perf_counter() < until:
                        time.sleep(.05)
                    raise TimeoutError("Current page service timeout")
                time.sleep(.01)
            elapsed = (time.perf_counter()-start)*1000
        job = ocr.job_status()
        if job["state"] != "done" or job["errors"]:
            raise RuntimeError(job["message"] or job["summary"])
        report.summary.append(f"{title} current page | request to completion incl. startup + save {elapsed:.1f} ms")
        ocr.attach_book(backend._open_book)
        report.check(job["completed"] == job["recognized"] == 1
                     and bool(row["text"]) and ocr._book.texts.get(row["page"]) == row["text"].strip(),
                     "REAL OCR", title+" current page saved vs batch", "Missing or inconsistent saved OCR text")
        if reference:
            from ocr01.persistence import run_series
            run_series(ocr, reference, background, elapsed, report)
