"""Isolated CPU Kokoro engine.

Model files are read from the existing Heshbil voices folder, which is never
modified. Files that Heshbil does not have can be downloaded into Heshmat's own
voices folder.
"""
from __future__ import annotations

import base64
import json
import os
import queue
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

VOICE_CHOICES = [
    {"key": "edge_guy", "name": "Classic Guy", "label": "Classic · Guy (online)", "engine": "edge", "voice": "en-US-GuyNeural", "language": "English"},
    {"key": "heart", "name": "Heart", "label": "Heart · female, US", "engine": "kokoro", "voice": "af_heart", "lang": "en-us", "language": "English"},
    {"key": "bella", "name": "Bella", "label": "Bella · female, US", "engine": "kokoro", "voice": "af_bella", "lang": "en-us", "language": "English"},
    {"key": "nicole", "name": "Nicole", "label": "Nicole · female, US", "engine": "kokoro", "voice": "af_nicole", "lang": "en-us", "language": "English"},
    {"key": "liam", "name": "Liam", "label": "Liam · male, US", "engine": "kokoro", "voice": "am_liam", "lang": "en-us", "language": "English"},
    {"key": "michael", "name": "Michael", "label": "Michael · male, US", "engine": "kokoro", "voice": "am_michael", "lang": "en-us", "language": "English"},
    {"key": "onyx", "name": "Onyx", "label": "Onyx · male, US", "engine": "kokoro", "voice": "am_onyx", "lang": "en-us", "language": "English"},
    {"key": "puck", "name": "Puck", "label": "Puck · male, US", "engine": "kokoro", "voice": "am_puck", "lang": "en-us", "language": "English"},
    {"key": "fable", "name": "Fable", "label": "Fable · male, UK", "engine": "kokoro", "voice": "bm_fable", "lang": "en-gb", "language": "English"},
]
VOICE_BY_KEY = {v["key"]: v for v in VOICE_CHOICES}
CPU_PROFILES = {
    "Silent (1 CPU thread + power saving)": (1, True),
    "Quiet (2 CPU threads)": (2, False),
    "Balanced (4 CPU threads)": (4, False),
    "Fast (all CPU threads)": (0, False),
}
DEFAULT_CPU_PROFILE = "Quiet (2 CPU threads)"
# file name, smallest plausible size in bytes
MODELS = {"standard": ("kokoro-v1.0.onnx", 200_000_000), "light": ("kokoro-v1.0.int8.onnx", 50_000_000)}
VOICE_FILE = ("voices-v1.0.bin", 10_000_000)
DOWNLOAD_URL = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/"
DOWNLOAD_MB = {"kokoro-v1.0.onnx": 326, "kokoro-v1.0.int8.onnx": 92, "voices-v1.0.bin": 28}

IMPORT_CHECK = ("import kokoro_onnx, onnxruntime, numpy; "
                "print('timed' if hasattr(kokoro_onnx.Kokoro, 'create_timed') else 'legacy')")
_TIMED_PYTHONS = set()
CHECK_TIMEOUT = 90      # a first import on Windows (antivirus scan) can be very slow
NO_WINDOW = 0x08000000 if os.name == "nt" else 0
_WORKING_PYTHONS: set[str] = set()


def _python_candidates(project, heshbil):
    paths = [project / ".kokoro_env/Scripts/python.exe", heshbil / ".kokoro_env/Scripts/python.exe",
             Path.home() / ".kokoro_env/Scripts/python.exe", heshbil / ".venv/Scripts/python.exe",
             project / ".venv/Scripts/python.exe", Path(sys.executable)]
    seen = set()
    for path in paths:
        key = str(path).casefold()
        if key not in seen and path.is_file():
            seen.add(key)
            yield path


def _check_python(python):
    """'' when this interpreter can load Kokoro, otherwise the reason it cannot."""
    key = str(python)
    if key in _WORKING_PYTHONS:
        return ""
    try:
        result = subprocess.run([key, "-c", IMPORT_CHECK], capture_output=True,
                                timeout=CHECK_TIMEOUT, creationflags=NO_WINDOW)
    except subprocess.TimeoutExpired:
        return "loading the Kokoro packages took too long"
    except OSError as exc:
        return str(exc)
    if result.returncode == 0:
        if b"timed" in result.stdout.splitlines():
            _TIMED_PYTHONS.add(key)
        _WORKING_PYTHONS.add(key)      # only successes are remembered
        return ""
    lines = result.stderr.decode("utf-8", "replace").strip().splitlines()
    return lines[-1][-300:] if lines else f"exit code {result.returncode}"


class KokoroEngine:
    def __init__(self, heshbil_data_dir, heshmat_data_dir):
        self.heshbil = Path(heshbil_data_dir)
        self.data = Path(heshmat_data_dir)
        self.root = Path(__file__).resolve().parent
        self.voices = self.heshbil / "voices"          # shared with Heshbil, read only
        self.local_voices = self.data / "voices"       # Heshmat's own downloads
        self.worker = self.root / "kokoro_worker.py"
        self.quality = "standard"
        self.profile = DEFAULT_CPU_PROFILE
        self.python = None
        self.proc = None
        self.messages = None
        self.lock = threading.RLock()
        self.next_id = 1
        self.running = None                            # what the live worker was started with
        self._running_key = None
        self.download = {"active": False, "file": "", "percent": 0, "error": ""}
        self._download_lock = threading.Lock()

    # ---- files and packages
    def _file(self, name, minimum):
        for folder in (self.voices, self.local_voices):
            path = folder / name
            try:
                if path.is_file() and path.stat().st_size >= minimum:
                    return path
            except OSError:
                pass
        return None

    def missing_files(self, quality=None):
        needed = (MODELS[quality or self.quality], VOICE_FILE)
        return [(name, minimum) for name, minimum in needed if self._file(name, minimum) is None]

    def _locate_python(self):
        """(interpreter, '') or (None, why the most relevant interpreter failed)."""
        if self.python and self.python.is_file() and not _check_python(self.python):
            return self.python, ""
        own = str(self.root / ".venv/Scripts/python.exe").casefold()
        reason = ""
        legacy = None
        for path in _python_candidates(self.root, self.heshbil):
            error = _check_python(path)
            if not error:
                if str(path) not in _TIMED_PYTHONS:
                    legacy = legacy or path
                    continue
                self.python = path
                return path, ""
            if not reason or str(path).casefold() == own:
                reason = error
        if legacy:
            self.python = legacy
            return legacy, ""
        return None, reason or "no Python interpreter was found"

    def status(self):
        model_name = MODELS[self.quality][0]
        missing = [name for name, _ in self.missing_files()]
        python, error = self._locate_python()
        problems = []
        if python is None:
            problems.append("Kokoro is not installed. Close Heshmat, run SETUP_HESHMAT.bat, "
                            f"then start it again. ({error})")
        if missing:
            problems.append(f"Missing voice file(s): {', '.join(missing)}.")
        if not self.worker.is_file():
            problems.append("kokoro_worker.py is missing from the Heshmat folder.")
        model = self._file(*MODELS[self.quality])
        return {"ready": not problems, "model_ready": not missing, "python_ready": python is not None,
                "model": model_name, "model_folder": str(model.parent) if model else "",
                "voices_path": str(self.voices), "missing": missing,
                "download_mb": sum(DOWNLOAD_MB[name] for name in missing),
                "download": dict(self.download), "reason": " ".join(problems),
                "running": self.running if self._alive() else None}

    # ---- download of missing files
    def start_download(self):
        with self._download_lock:
            if self.download["active"]:
                return
            missing = self.missing_files()
            if not missing:
                return
            self.download = {"active": True, "file": missing[0][0], "percent": 0, "error": ""}
            threading.Thread(target=self._download, args=(missing,), daemon=True).start()

    def _download(self, files):
        part = None
        try:
            self.local_voices.mkdir(parents=True, exist_ok=True)
            for name, minimum in files:
                part = self.local_voices / (name + ".part")
                self.download.update(file=name, percent=0)
                with urllib.request.urlopen(DOWNLOAD_URL + name, timeout=60) as response, open(part, "wb") as out:
                    total, done = int(response.headers.get("Content-Length") or 0), 0
                    while True:
                        block = response.read(1 << 18)
                        if not block:
                            break
                        out.write(block)
                        done += len(block)
                        if total:
                            self.download["percent"] = int(done * 100 / total)
                if (total and done != total) or done < minimum:
                    raise RuntimeError(f"The download of {name} was incomplete.")
                os.replace(part, self.local_voices / name)
        except Exception as exc:
            self.download["error"] = f"Download failed: {exc}"
            try:
                if part is not None:
                    part.unlink(missing_ok=True)
            except OSError:
                pass
        finally:
            self.download["active"] = False

    # ---- worker process
    def configure(self, quality=None, profile=None):
        """Only records the choice. The worker is restarted before the next request, under
        the lock, so a request that is still running is never pulled out from under itself."""
        if quality in MODELS:
            self.quality = quality
        if profile in CPU_PROFILES:
            self.profile = profile

    def _alive(self):
        return self.proc is not None and self.proc.poll() is None

    def _reader(self, proc, messages):
        try:
            for line in proc.stdout:
                try:
                    if line.lstrip().startswith("{"):
                        messages.put(json.loads(line))
                except ValueError:
                    pass
        except (OSError, ValueError):
            pass
        finally:
            messages.put(None)

    def _start(self):
        model = self._file(*MODELS[self.quality])
        key = (str(model), self.profile)
        if self._alive() and self._running_key == key:
            return
        self.shutdown()
        voices = self._file(*VOICE_FILE)
        if model is None:
            raise RuntimeError(f"The {self.quality} voice model ({MODELS[self.quality][0]}) is missing.")
        if voices is None:
            raise RuntimeError(f"The voice data file ({VOICE_FILE[0]}) is missing.")
        python, error = self._locate_python()
        if python is None:
            raise RuntimeError(f"Kokoro is not installed. Run SETUP_HESHMAT.bat. ({error})")
        threads, eco = CPU_PROFILES[self.profile]
        threads = threads or os.cpu_count() or 4
        self.data.mkdir(parents=True, exist_ok=True)
        environment = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
        with open(self.data / "kokoro_worker.log", "a", encoding="utf-8") as log:
            log.write(f"\n=== {time.ctime()} Kokoro start: {model.name}, {threads} thread(s) ===\n")
            log.flush()
            proc = subprocess.Popen(
                [str(python), str(self.worker), str(model), str(voices), str(threads), "eco" if eco else "normal"],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=log, text=True, encoding="utf-8",
                bufsize=1, env=environment, creationflags=NO_WINDOW)
        messages = queue.Queue()
        self.proc, self.messages = proc, messages
        threading.Thread(target=self._reader, args=(proc, messages), daemon=True).start()
        try:
            message = messages.get(timeout=240)
        except queue.Empty:
            self.shutdown()
            raise RuntimeError("Kokoro startup timed out. See .heshmat/kokoro_worker.log.")
        if not message or not message.get("ready"):
            detail = (message or {}).get("fatal") or f"the voice process stopped (exit code {proc.poll()})"
            self.shutdown()
            lines = str(detail).strip().splitlines()
            raise RuntimeError(f"Kokoro could not start: {lines[-1][-300:]}")
        self._running_key = key
        self.running = {"model": message.get("model"), "threads": message.get("threads"),
                        "power_saving": message.get("power_saving"), "python": str(python)}

    def _request(self, text, voice, speed, lang, stream):
        """Send one request and yield its messages. Caller holds the lock."""
        self._start()
        proc, messages = self.proc, self.messages
        request_id = self.next_id
        self.next_id += 1
        finished = False
        try:
            # ASCII-only JSON: book punctuation and non-English text survive any pipe encoding.
            proc.stdin.write(json.dumps({"id": request_id, "text": str(text), "voice": voice,
                                         "speed": float(speed), "lang": lang, "stream": stream}) + "\n")
            proc.stdin.flush()
            deadline = time.monotonic() + 300
            while True:
                if time.monotonic() >= deadline:
                    self.shutdown()
                    raise RuntimeError("Kokoro speech generation timed out.")
                try:
                    message = messages.get(timeout=1)
                except queue.Empty:
                    if proc.poll() is not None:
                        message = None
                    else:
                        continue
                if message is None:
                    self.shutdown()
                    raise RuntimeError("The Kokoro voice process stopped unexpectedly.")
                if message.get("id") != request_id:
                    continue
                if message.get("error"):
                    finished = True
                    lines = str(message["error"]).strip().splitlines()
                    raise RuntimeError(lines[-1][-300:])
                if not stream or message.get("done") or message.get("cancelled"):
                    finished = True
                yield message
                if finished:
                    return
        finally:
            if not finished and proc.poll() is None:
                try:
                    proc.stdin.write(json.dumps({"op": "cancel", "id": request_id}) + "\n")
                    proc.stdin.flush()
                except (OSError, ValueError):
                    pass

    @staticmethod
    def _audio(message):
        import numpy as np
        samples = np.frombuffer(base64.b64decode(message["pcm"]), dtype="<i2").astype(np.float32) / 32768.0
        return samples, int(message.get("rate", 24000))

    def synthesize(self, text, voice, speed, lang, *, timed=False):
        with self.lock:
            for message in list(self._request(text, voice, speed, lang, False)):
                if message.get("skip"):
                    break
                audio = self._audio(message)
                return (*audio, message.get("words", [])) if timed else audio
        raise RuntimeError("Kokoro returned no audio.")

    def synthesize_stream(self, text, voice, speed, lang, *, timed=False):
        with self.lock:
            replies = self._request(text, voice, speed, lang, True)
            try:
                for message in replies:
                    if message.get("chunk"):
                        samples, rate = self._audio(message)
                        if samples.size:
                            yield (samples, rate, message.get("words", []), message.get("part", "")) if timed else (samples, rate)
            finally:
                replies.close()

    def shutdown(self):
        proc, self.proc = self.proc, None
        self.messages = None
        self.running = self._running_key = None
        if proc is None:
            return
        try:
            if proc.poll() is None:
                proc.stdin.write('{"op":"quit"}\n')
                proc.stdin.flush()
                proc.wait(timeout=2)
        except Exception:
            try:
                proc.kill()
                proc.wait(timeout=2)
            except Exception:
                pass
        for pipe in (proc.stdin, proc.stdout):
            try:
                pipe.close()
            except Exception:
                pass
