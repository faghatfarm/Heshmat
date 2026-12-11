"""Heshbil Reader - free voice engine, run as a SEPARATE process.

Why separate: if the speech engine ever crashes (native library problem, out of
memory, a DLL conflict), only this helper dies - the reader keeps running and
falls back to the Classic voice.

What this helper does to survive on Windows:
  * the ONNX runtime's worker threads are told NOT to busy-wait between sentences
    (by default they spin and burn CPU/fan even when there is nothing to do);
  * in "eco" mode Windows is asked to run this process in power-saving mode;
  * everything runs in a thread with a very large stack (the ONNX runtime can
    recurse deeply while loading the model; Windows' default stack is small and
    a "stack overflow" (exit code 3221225725) silently kills the process);
  * three start-up "modes" can be tried by the reader (see build_engine);
  * a short test sentence is spoken BEFORE saying "ready", so a crash is found
    while starting, not in the middle of your book;
  * progress is logged, and if the process crashes hard, Python's faulthandler
    writes where it happened into the log.

Protocol (one JSON object per line):
  reader -> worker:  {"id": 1, "parts": ["sentence", ...], "voice": "af_heart",
                      "speed": 1.0, "lang": "en-us"}
  worker -> reader:  {"ready": true}            once, after the model works
                     {"id": 1, "ok": true, "rate": 24000, "pcm": "<base64 16-bit audio>"}
                                                the speech, sent through memory (no files)
                     {"id": 1, "skip": true}    nothing to say
                     {"id": 1, "error": "..."}  this request failed
                     {"fatal": "..."}           could not start

Usage (done by the reader):  python kokoro_worker.py MODEL VOICES THREADS MODE [cpu|dml] [eco]
"""
import sys
import json
import time
import queue
import threading
import traceback
import faulthandler
import os
from pathlib import Path

from gpu_devices import directml_adapter_candidates, describe_adapter

STACK_SIZES_MB = (256, 64, 16)  # tried in this order


def log(message):
    sys.stderr.write(f"[{time.strftime('%H:%M:%S')}] {message}\n")
    sys.stderr.flush()


def _session_options(ort, threads, *, directml=False, light=False):
    """Build session settings for CPU or the conservative DirectML path."""
    options = ort.SessionOptions()
    for key in ("session.intra_op.allow_spinning", "session.inter_op.allow_spinning"):
        try:
            options.add_session_config_entry(key, "0")  # sleep instead of busy-waiting
        except Exception as exc:
            log(f"could not set {key}: {exc}")

    if directml:
        # DirectML requires sequential execution and memory-pattern allocation off.
        # A single host thread keeps CPU-side scheduling modest; this is NOT a GPU
        # percentage cap (DirectML has no per-session GPU-utilisation limiter).
        options.intra_op_num_threads = 1
        options.inter_op_num_threads = 1
        options.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
        options.enable_mem_pattern = False
        options.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
    elif light:
        options.intra_op_num_threads = 1
        options.inter_op_num_threads = 1
        options.graph_optimization_level = ort.GraphOptimizationLevel.ORT_DISABLE_ALL
        options.enable_mem_pattern = False
        options.enable_cpu_mem_arena = False
    else:
        options.intra_op_num_threads = threads
        options.inter_op_num_threads = 1
    return options


def _import_onnxruntime(provider):
    """Load the optional DirectML wheel from its isolated folder when requested.

    This keeps the app's existing CPU ONNX Runtime installation untouched.
    """
    if provider == "dml":
        gpu_dir = Path(os.environ.get(
            "HESHBIL_GPU_RUNTIME_DIR", Path(__file__).resolve().with_name("gpu_runtime")))
        if gpu_dir.is_dir():
            sys.path.insert(0, str(gpu_dir))
            log(f"optional GPU runtime search path: {gpu_dir}")
        else:
            log(f"optional GPU runtime folder not found: {gpu_dir}")
    import onnxruntime as ort
    return ort


def _cpu_engine(Kokoro, ort, model, voices, threads, mode, reason=""):
    options = _session_options(ort, threads, light=(mode == "light"))
    log(f"creating CPU ONNX session (mode {mode}, {options.intra_op_num_threads} thread(s)) ...")
    started = time.time()
    session = ort.InferenceSession(model, sess_options=options, providers=["CPUExecutionProvider"])
    log(f"CPU ONNX session ready after {time.time() - started:.1f} s")
    if reason:
        log(f"GPU fallback: {reason}")
        active = "CPUExecutionProvider (GPU fallback)"
    else:
        active = "CPUExecutionProvider"
    return Kokoro.from_session(session, voices), active


def build_engine(mode, model, voices, threads, provider="cpu"):
    """Create Kokoro with CPU or optional DirectML GPU execution.

    DirectML's device_id is a DXGI adapter index. We enumerate adapters rather
    than assuming index 0 is the useful GPU, prefer a discrete adapter, and
    validate each candidate with a real Kokoro inference before accepting it.
    If every candidate fails, the known-good CPU engine is used.
    """
    if provider == "dml":
        try:
            ort = _import_onnxruntime(provider)
        except Exception as exc:
            log(f"DirectML runtime could not be imported: {exc}")
            for name in tuple(sys.modules):
                if name == "onnxruntime" or name.startswith("onnxruntime."):
                    sys.modules.pop(name, None)
            gpu_dir = str(Path(os.environ.get(
                "HESHBIL_GPU_RUNTIME_DIR", Path(__file__).resolve().with_name("gpu_runtime"))))
            try:
                sys.path.remove(gpu_dir)
            except ValueError:
                pass
            import onnxruntime as ort
            from kokoro_onnx import Kokoro
            return _cpu_engine(Kokoro, ort, model, voices, threads, "tuned",
                               "DirectML runtime failed to load")

        from kokoro_onnx import Kokoro
        log(f"onnxruntime {getattr(ort, '__version__', 'unknown')} (GPU selection)")
        available = list(getattr(ort, "get_available_providers", lambda: [])())
        log(f"available ONNX providers: {available}")
        if "DmlExecutionProvider" not in available:
            return _cpu_engine(Kokoro, ort, model, voices, threads, "tuned",
                               "DmlExecutionProvider is not available")

        options = _session_options(ort, threads, directml=True)
        candidates = directml_adapter_candidates()
        log("DirectML adapter candidates (discrete-first): " +
            "; ".join(describe_adapter(item) for item in candidates))
        last_error = "no DirectML adapter candidates were available"
        for adapter in candidates:
            device_id = int(adapter.get("index", 0))
            adapter_label = describe_adapter(adapter)
            try:
                log(f"creating DirectML session on {adapter_label}; one host thread; sequential ...")
                started = time.time()
                session = ort.InferenceSession(
                    model,
                    sess_options=options,
                    providers=[("DmlExecutionProvider", {"device_id": str(device_id)}),
                               "CPUExecutionProvider"],
                )
                session_providers = getattr(
                    session, "get_providers",
                    lambda: ["DmlExecutionProvider", "CPUExecutionProvider"])()
                log(f"DirectML session created in {time.time() - started:.1f} s; "
                    f"registered providers: {session_providers}")
                engine = Kokoro.from_session(session, voices)

                # Session creation alone can succeed while first inference fails
                # on a driver/adapter. Test the actual Kokoro graph on each GPU.
                warm_started = time.time()
                engine.create("Hello.", voice="af_heart", speed=1.0, lang="en-us")
                warm_seconds = time.time() - warm_started
                log(f"DirectML inference validation passed on {adapter_label} "
                    f"in {warm_seconds:.1f} s")
                return engine, (f"DmlExecutionProvider ({adapter_label}; validated) "
                                "+ CPUExecutionProvider for unsupported operators")
            except Exception as exc:
                last_error = f"{adapter_label}: {exc.__class__.__name__}: {exc}"
                log(f"DirectML candidate failed on {last_error}; trying the next adapter")

        return _cpu_engine(Kokoro, ort, model, voices, threads, "tuned",
                           "all DirectML adapters failed validation: " + last_error)

    from kokoro_onnx import Kokoro
    if mode == "default":
        log("creating Kokoro with the library's default CPU loader")
        return Kokoro(model, voices), "CPUExecutionProvider (library default)"
    import onnxruntime as ort
    log(f"onnxruntime {ort.__version__}")
    options = _session_options(ort, threads, light=(mode == "light"))
    log(f"creating the ONNX session (mode {mode}, {options.intra_op_num_threads} thread(s)) ...")
    started = time.time()
    session = ort.InferenceSession(model, sess_options=options, providers=["CPUExecutionProvider"])
    log(f"ONNX session ready after {time.time() - started:.1f} s")
    return Kokoro.from_session(session, voices), "CPUExecutionProvider"


def enable_power_saving():
    """Ask Windows to run this process in efficiency ('eco') mode: lower clock speed, cooler, quieter."""
    try:
        import ctypes
        from ctypes import wintypes

        class PowerThrottling(ctypes.Structure):
            _fields_ = [("Version", wintypes.ULONG), ("ControlMask", wintypes.ULONG), ("StateMask", wintypes.ULONG)]
        state = PowerThrottling(1, 1, 1)   # current version; control + enable "execution speed" throttling
        kernel32 = ctypes.windll.kernel32
        ok = kernel32.SetProcessInformation(kernel32.GetCurrentProcess(), 4, ctypes.byref(state),
                                            ctypes.sizeof(state))   # 4 = ProcessPowerThrottling
        log("power saving mode: " + ("on" if ok else "refused by Windows"))
    except Exception as exc:
        log(f"power saving mode: not available ({exc.__class__.__name__})")


def serve(model, voices, threads, mode, provider, proto, result):
    def send(obj):
        proto.write(json.dumps(obj) + "\n")
        proto.flush()

    try:
        log("stage 1/3: loading libraries")
        import base64
        import numpy as np
        log("stage 2/3: loading the voice model")
        provider = os.environ.get("HESHBIL_KOKORO_PROVIDER", provider)
        engine, active_provider = build_engine(mode, model, voices, threads, provider)
        log(f"active ONNX execution path: {active_provider}")
        log("stage 3/3: test sentence")
        started = time.time()
        if provider == "dml" and active_provider.startswith("DmlExecutionProvider"):
            # build_engine already ran a real inference on the chosen adapter.
            log(f"DirectML adapter passed inference validation in {time.time() - started:.1f} s")
        else:
            engine.create("Hello.", voice="af_heart", speed=1.0, lang="en-us")
            log(f"test sentence spoken in {time.time() - started:.1f} s - engine is ready")
        send({"ready": True, "provider": active_provider})
    except BaseException:
        traceback.print_exc()
        send({"fatal": traceback.format_exc()[-900:]})
        result[0] = 2
        return

    # Read commands on a separate thread so Stop can cancel a stream while
    # ONNX is finishing its current batch. Native inference itself is not
    # interrupted; create_stream will not start another batch after cancel.
    incoming = queue.Queue()
    cancelled = set()
    cancel_lock = threading.Lock()

    def read_commands():
        try:
            for raw in sys.stdin:
                try:
                    req = json.loads(raw.strip())
                except (ValueError, TypeError):
                    continue
                if req.get("op") == "cancel":
                    with cancel_lock:
                        cancelled.add(req.get("id"))
                else:
                    incoming.put(req)
                    if req.get("op") == "quit":
                        return
        finally:
            incoming.put(None)

    def is_cancelled(rid):
        with cancel_lock:
            return rid in cancelled

    threading.Thread(target=read_commands, name="kokoro-command-reader", daemon=True).start()

    def stream_one_request(req):
        """Run Kokoro's async stream and forward each PCM batch over the pipe."""
        import asyncio
        rid = req["id"]

        async def run_stream():
            try:
                if not callable(getattr(engine, "create_stream", None)):
                    raise RuntimeError(
                        "This Kokoro installation does not provide create_stream(). "
                        "Install kokoro-onnx 0.6.1 or newer."
                    )
                for part in req.get("parts", []):
                    if is_cancelled(rid):
                        break
                    stream = engine.create_stream(
                        part,
                        voice=req["voice"],
                        speed=float(req["speed"]),
                        lang=req["lang"],
                    )
                    try:
                        async for samples, rate in stream:
                            if is_cancelled(rid):
                                break
                            audio = np.asarray(samples, dtype="float32").reshape(-1)
                            if audio.size:
                                pcm = (np.clip(audio, -1.0, 1.0) * 32767.0).astype("<i2").tobytes()
                                send({"id": rid, "chunk": True, "rate": int(rate),
                                      "pcm": base64.b64encode(pcm).decode("ascii")})
                    finally:
                        try:
                            await stream.aclose()
                        except (AttributeError, RuntimeError):
                            pass
                if is_cancelled(rid):
                    send({"id": rid, "cancelled": True})
                else:
                    send({"id": rid, "done": True})
            except Exception:
                traceback.print_exc()
                send({"id": rid, "error": traceback.format_exc()[-600:]})

        asyncio.run(run_stream())
        with cancel_lock:
            cancelled.discard(rid)

    while True:
        req = incoming.get()
        if req is None or req.get("op") == "quit":
            break
        rid = req.get("id")
        try:
            if req.get("stream"):
                stream_one_request(req)
                continue

            pieces, rate = [], 24000
            for part in req["parts"]:
                samples, rate = engine.create(part, voice=req["voice"], speed=float(req["speed"]),
                                              lang=req["lang"])
                if len(samples):
                    pieces.append(np.asarray(samples, dtype="float32"))
            if not pieces:
                send({"id": rid, "skip": True})
                continue
            if len(pieces) == 1:
                audio = pieces[0]
            else:
                gap = np.zeros(int(rate * 0.12), dtype="float32")  # short pause between pieces
                joined = [pieces[0]]
                for piece in pieces[1:]:
                    joined.extend((gap, piece))
                audio = np.concatenate(joined)  # allocate/copy once, not once per piece
            pcm = (np.clip(audio, -1.0, 1.0) * 32767.0).astype("<i2").tobytes()
            send({"id": rid, "ok": True, "rate": int(rate), "pcm": base64.b64encode(pcm).decode("ascii")})
        except Exception:
            traceback.print_exc()
            send({"id": rid, "error": traceback.format_exc()[-600:]})
    result[0] = 0


def main():
    model, voices = sys.argv[1], sys.argv[2]
    threads = max(1, int(sys.argv[3]))
    mode = sys.argv[4] if len(sys.argv) > 4 else "tuned"
    provider = sys.argv[5] if len(sys.argv) > 5 and sys.argv[5] in ("cpu", "dml") else "cpu"
    eco = len(sys.argv) > 6 and sys.argv[6] == "eco"
    faulthandler.enable(file=sys.stderr, all_threads=True)  # a hard crash leaves a trace in the log
    proto = sys.stdout
    sys.stdout = sys.stderr  # stray print() calls from libraries must not corrupt the protocol
    for stream in (sys.stdin, proto):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:
            pass
    log(f"voice engine starting, mode={mode}, provider={provider}, threads={threads}, eco={eco}")
    if eco:
        enable_power_saving()

    result = [3]
    worker = None
    for size_mb in STACK_SIZES_MB:
        try:
            threading.stack_size(size_mb * 1024 * 1024)
            worker = threading.Thread(target=serve, args=(model, voices, threads, mode, provider, proto, result))
            worker.start()
            log(f"engine thread started with a {size_mb} MB stack")
            break
        except (ValueError, RuntimeError, MemoryError):
            worker = None
    if worker is None:
        threading.stack_size(0)
        log("could not enlarge the stack; running in the main thread")
        serve(model, voices, threads, mode, provider, proto, result)
    else:
        worker.join()
    return result[0]


if __name__ == "__main__":
    sys.exit(main())
