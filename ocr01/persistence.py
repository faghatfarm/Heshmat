"""OCR-02A extension to the existing, opt-in OCR-01 benchmark."""
import json
import multiprocessing as mp
import statistics
import time

import ocr_logic as logic
from ocr01.fixtures import NAMES
from ocr01.startup import log_startup
from ocr01.resources import Meter, MIB, PERIOD, psutil


def offline_factory(config):
    """Apply OCR-01's existing network guard in the actual persistent child."""
    import paddle_ocr_engine
    from ocr01.probe import offline_paddle
    from paddle_worker import load_model
    offline_paddle(paddle_ocr_engine, config.language, config.cache)
    return load_model(config)


def _idle(pid):
    if psutil and pid:
        try:
            return psutil.Process(pid).memory_info().rss / MIB
        except psutil.Error:
            pass
    return None


def _memory(value):
    return "unavailable" if value is None else f"{value:.1f} MiB"


def _compare(ocr, row, report, label):
    """Exact reading sequence + all raw and sorted boxes, including line and word IDs."""
    number = row["page"]
    text = ocr._book.texts.get(number, "")
    expected = row["text"].strip()
    layout = logic.layout_words_from_diagnostic(row.get("diagnostic") or {})
    path = ocr._layout_file(number)
    boxes_ok = not path.exists() if layout is None else False
    if layout is not None and path.is_file():
        saved = json.loads(path.read_text(encoding="utf-8"))
        boxes_ok = (saved.get("sig") == ocr._book.signature
                    and saved.get("layout_id") == ocr._book.layout_ids.get(str(number))
                    and all(saved.get(key) == value for key, value in json.loads(json.dumps(layout)).items()))
    report.check(not row.get("error") and text == expected, "REAL OCR 02A", label+" text and order",
                 "Reference error or changed text/reading sequence")
    report.check(boxes_ok, "REAL OCR 02A", label+" saved layout",
                 "Different geometry, stale revision, or missing/unexpected boxes")
    if layout is None:
        report.line(f"  {label} has no reference word boxes. Checked for unexpected residual geometry.")


def _one(ocr, row, background, label, report):
    owner = ocr._paddle
    before = owner.stats()
    number = row["page"]
    if background:
        # New disposable cache namespace for each attempt, same input PDF.
        backend = ocr.backend
        backend._open_book_id = f"background{before['requests']}"
        backend._open_book = dict(backend._open_book, id=backend._open_book_id)
        ocr.attach_book(backend._open_book)
        ocr.begin_session()
    meter = Meter()
    if psutil:
        # The OCR-01 meter excludes pre-existing children by default. Include our
        # warm child, retaining its starting CPU sample to avoid double counting.
        meter.exclude.discard(before["pid"])
        meter.sample()
        meter.reset()
    report.progress(label)
    started, cpu = time.perf_counter(), time.process_time()
    if background:
        ocr.background_tick(number, 10, True, False)
    else:
        status = ocr.start_job("current", number)
        if not status["ok"]:
            raise RuntimeError(status["error"])
    pending = (lambda: ocr.background_status()["active"]) if background else ocr.is_busy
    while pending():
        report.heartbeat(label, started)
        meter.sample()
        if time.perf_counter() - started > 510:
            ocr.shutdown()
            raise TimeoutError(label)
        time.sleep(PERIOD)
    ms = (time.perf_counter()-started)*1000
    used = (time.process_time()-cpu)*1000
    meter.sample()
    if background:
        state = ocr.background_status()
        ocr.end_session()
        if state["error"] or number not in ocr._bg_attempted:
            raise RuntimeError(state["error"] or "No background result")
    else:
        state = ocr.job_status()
        if state["state"] != "done" or state["errors"] or state["completed"] != 1:
            raise RuntimeError(state["message"])
    after = owner.stats()
    # Quiescent snapshot, outside the inference timer.
    time.sleep(.25)
    idle = _idle(after["pid"])
    loads = after["loads"] - before["loads"]
    report.line(f"  request to saved result {ms:.1f} ms | " + meter.format(ms, used))
    report.line(f"  PID {after['pid']} | new loads {loads} | init "
                f"{after['init_ms'] if loads else 0:.1f} ms | idle worker RSS {_memory(idle)}")
    report.check(after["requests"] == before["requests"]+1, "REAL OCR 02A", label+" inference",
                 "Expected one real page request. Check cache bypass or crash retries.")
    _compare(ocr, row, report, label)
    report.save()
    return ms, idle


def run_series(ocr, rows, background_refs, cold_ms, report):
    """Continue the real cold current-page job with independent service requests."""
    title = f"Paddle/{ocr.settings()['language']} 02A"
    first, worker = rows[0], ocr._paddle
    start = worker.stats()
    time.sleep(.25)
    cold_idle = _idle(start["pid"])
    report.progress(title+"   INDEPENDENT REQUESTS / full inference, cache reads excluded")
    report.line(f"  cold current PID {start['pid']} | model init {start['init_ms']:.1f} ms"
                f" | request {cold_ms:.1f} ms | idle worker RSS {_memory(cold_idle)}")
    log_startup(report, ocr.paddle_cache_dir, start["pid"])
    _compare(ocr, first, report, title+" cold current")
    series = [first, first] + [r for r in rows if r["page"] != first["page"]] + [first]
    times, repeated_idle = [], []
    for index, row in enumerate(series, 1):
        repeat = row["page"] == first["page"]
        label = f"{title} current #{index+1} {NAMES[row['page']]} " + ("repeat" if repeat else "uncached")
        elapsed, idle = _one(ocr, row, False, label, report)
        report.bar("Independent page requests", index, len(series))
        if repeat:
            times.append(elapsed)
            if idle is not None:
                repeated_idle.append(idle)
    manual = worker.stats()
    report.check(manual["pid"] == start["pid"] and manual["loads"] == manual["starts"] == 1
                 and manual["reuses"] == len(series) and manual["requests"] == len(series)+1,
                 "REAL OCR 02A", title+" manual worker reuse", str(manual))
    report.summary.append(f"{title} current | cold {cold_ms:.1f} ms (model {start['init_ms']:.1f})"
                          f" | repeat median {statistics.median(times):.1f} ms (n={len(times)})"
                          f" | {manual['loads']} loads, {manual['reuses']} reuses")
    if len(repeated_idle) == len(times) and cold_idle is not None:
        report.summary.append(f"{title} idle RSS | cold {cold_idle:.1f} MiB | same-page repeats "
                              + ", ".join(f"{r:.1f}" for r in repeated_idle)
                              + f" MiB | first warm to last {repeated_idle[-1]-repeated_idle[0]:+.1f} MiB")
    else:
        report.add("SKIP", "REAL OCR 02A", title+" idle memory", "Worker RSS unavailable")
    report.line("  Manual counters "+str(manual))
    if psutil and manual["pid"]:
        report.progress("Idle worker    |    sampling CPU and memory for 2 seconds")
        try:
            proc = psutil.Process(manual["pid"])
            cpu = proc.cpu_percent(interval=2.0)
            report.summary.append(f"{title} idle CPU {cpu:.1f}% of one core over 2 s"
                                  f" | RSS {proc.memory_info().rss/MIB:.1f} MiB")
        except psutil.Error as exc:
            report.add("ERROR", "REAL OCR 03", title+" idle worker sample", str(exc))
    pids = {manual["pid"]}
    try:
        if background_refs:
            ocr.set_setting("auto_ocr", True)
            bg = []
            for index, row in enumerate(background_refs, 1):
                label = f"{title} background #{index} {NAMES[row['page']]}"
                ms, _ = _one(ocr, row, True, label, report)
                pids.add(worker.stats()["pid"])
                bg.append(ms)
                report.bar("Background requests", index, len(background_refs))
            end = worker.stats()
            log_startup(report, ocr.paddle_cache_dir, end["pid"])
            report.line("  Cumulative counters "+str(end))
            report.check(end["loads"]-manual["loads"] == 1 and end["starts"]-manual["starts"] == 1
                         and end["reuses"]-manual["reuses"] == len(bg)-1,
                         "REAL OCR 02A", title+" single-thread background reuse", str(end))
            report.summary.append(f"{title} background | switch + cold {bg[0]:.1f} ms"
                                  f" (model {end['init_ms']:.1f}) | warm {bg[-1]:.1f} ms"
                                  f" | total loads {end['loads']}, reuses {end['reuses']}")
        else:
            report.add("SKIP", "REAL OCR 02A", title+" background comparison", "No reference results")
    finally:
        started = time.perf_counter()
        ocr.shutdown()
        ms = (time.perf_counter()-started)*1000
        alive = pids.intersection(p.pid for p in mp.active_children())
        if psutil:
            alive.update(pid for pid in pids if pid and psutil.pid_exists(pid))
        final = worker.stats()
        report.line(f"  Shutdown {ms:.1f} ms | live worker PIDs {sorted(alive)} | counters {final}")
        report.check(not alive and final["pid"] is None, "REAL OCR 02A", title+" cleanup",
                     "Worker still present after service shutdown")
        report.summary.append(f"{title} shutdown {ms:.1f} ms | live {len(alive)}"
                              f" | forced exits {final['forced']} | retries {final['retries']}")
