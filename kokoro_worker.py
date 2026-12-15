"""CPU-only Kokoro worker process; JSON-line control, in-memory PCM audio."""
import base64
import json
import os
import queue
import re
import sys
import threading
import traceback

STACK_SIZES_MB = (256, 64, 16)      # ONNX can overflow Windows' small default stack
PART_CHARS = 110                    # Streaming: target size of one audio part


def split_parts(text, limit=PART_CHARS):
    """Sentence or clause sized parts, so Streaming can play before the segment is finished."""
    from narrator import split_complete_sentences    # knows "Mr.", "3.14", "e.g." ...
    parts = []
    for sentence in split_complete_sentences(text) or [text]:
        current = ""
        for clause in re.split(r"(?<=[,;:—–])\s+", sentence):
            if len(current) >= 25 and len(current) + 1 + len(clause) > limit:
                parts.append(current)
                current = clause
            else:
                current = f"{current} {clause}".strip()
        if current:
            parts.append(current)
    return parts


def pause_after(part):
    """Silence that Kokoro's trimming removes at the end of a part."""
    end = part.rstrip("\"'”’»)]} ")[-1:]
    return 0.25 if end in ".!?…؟۔" else 0.1


def enable_power_saving():
    """Windows efficiency mode for this process. True when Windows accepted it."""
    if os.name != "nt":
        return False
    try:
        import ctypes
        from ctypes import wintypes

        class Throttling(ctypes.Structure):
            _fields_ = [("Version", wintypes.ULONG), ("ControlMask", wintypes.ULONG), ("StateMask", wintypes.ULONG)]

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.GetCurrentProcess.restype = wintypes.HANDLE
        kernel32.SetProcessInformation.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
        kernel32.SetProcessInformation.restype = wintypes.BOOL
        state = Throttling(1, 1, 1)
        return bool(kernel32.SetProcessInformation(kernel32.GetCurrentProcess(), 4,
                                                   ctypes.byref(state), ctypes.sizeof(state)))
    except Exception:
        return False


def serve(model, voices, threads, eco, protocol, result):
    def send(obj):
        protocol.write(json.dumps(obj) + "\n")
        protocol.flush()

    try:
        power_saving = enable_power_saving() if eco else False
        import numpy as np
        import onnxruntime as ort
        from kokoro_onnx import Kokoro
        options = ort.SessionOptions()
        options.intra_op_num_threads = threads
        options.inter_op_num_threads = 1
        for key in ("session.intra_op.allow_spinning", "session.inter_op.allow_spinning"):
            try:
                options.add_session_config_entry(key, "0")
            except Exception:
                pass
        from kokoro_timing import load_engine, boundaries
        session, engine = load_engine(ort, Kokoro, model, voices, options)
        engine.create("Hello.", voice="af_heart", speed=1.0, lang="en-us")
        send({"ready": True, "model": os.path.basename(model),
              "threads": session.get_session_options().intra_op_num_threads,
              "power_saving": power_saving})
    except BaseException:
        traceback.print_exc()
        send({"fatal": traceback.format_exc()[-1200:]})
        result[0] = 2
        return

    incoming, cancelled, guard = queue.Queue(), set(), threading.Lock()

    def read():
        try:
            for line in sys.stdin:
                try:
                    request = json.loads(line.strip())
                except ValueError:
                    continue
                if request.get("op") == "cancel":
                    with guard:
                        cancelled.add(request.get("id"))
                else:
                    incoming.put(request)
                    if request.get("op") == "quit":
                        return
        finally:
            incoming.put(None)      # the worker must never be left waiting

    def is_cancelled(request_id):
        with guard:
            return request_id in cancelled

    def pcm(samples):
        return base64.b64encode((np.clip(samples, -1, 1) * 32767).astype("<i2").tobytes()).decode("ascii")

    def create(text, request):
        kwargs = dict(voice=request["voice"], speed=float(request["speed"]), lang=request["lang"])
        words = []
        if getattr(engine, "has_timings", False) and hasattr(engine, "create_timed"):
            samples, rate, phones = engine.create_timed(text, **kwargs)
            try:
                words = boundaries(text, phones, len(samples)/rate, engine.tokenizer, request["lang"])
            except Exception:
                traceback.print_exc()  # a mapping problem must not interrupt playback
        else:
            samples, rate = engine.create(text, **kwargs)
        return np.asarray(samples, dtype=np.float32).reshape(-1), int(rate), words

    threading.stack_size(0)
    threading.Thread(target=read, daemon=True).start()
    while True:
        request = incoming.get()
        if request is None or request.get("op") == "quit":
            result[0] = 0
            return
        request_id = request.get("id")
        try:
            if request.get("stream"):
                parts = split_parts(request["text"])
                for number, part in enumerate(parts):
                    if is_cancelled(request_id):
                        break
                    audio, rate, words = create(part, request)
                    if number + 1 < len(parts):
                        audio = np.concatenate([audio, np.zeros(int(rate * pause_after(part)), np.float32)])
                    if audio.size:
                        send({"id": request_id, "chunk": True, "part": part, "rate": rate, "pcm": pcm(audio), "words": words})
                send({"id": request_id, "cancelled" if is_cancelled(request_id) else "done": True})
            else:
                audio, rate, words = create(request["text"], request)
                if audio.size:
                    send({"id": request_id, "rate": rate, "pcm": pcm(audio), "words": words})
                else:
                    send({"id": request_id, "skip": True})
        except Exception:
            traceback.print_exc()
            send({"id": request_id, "error": traceback.format_exc()[-900:]})
        finally:
            with guard:
                cancelled.discard(request_id)


def main():
    if len(sys.argv) < 4:
        print(json.dumps({"fatal": "Missing worker arguments"}), flush=True)
        return 2
    model, voices, threads = sys.argv[1], sys.argv[2], max(1, int(sys.argv[3]))
    eco = len(sys.argv) > 4 and sys.argv[4] == "eco"
    protocol = sys.stdout
    sys.stdout = sys.stderr             # library print() calls must not corrupt the protocol
    for stream in (sys.stdin, protocol, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    result = [3]
    for size in STACK_SIZES_MB:
        try:
            threading.stack_size(size * 1024 * 1024)
            worker = threading.Thread(target=serve, args=(model, voices, threads, eco, protocol, result))
            worker.start()
            worker.join()
            return result[0]
        except (ValueError, RuntimeError, MemoryError):
            continue
    threading.stack_size(0)
    serve(model, voices, threads, eco, protocol, result)
    return result[0]


if __name__ == "__main__":
    sys.exit(main())
