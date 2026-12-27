"""Opt-in startup telemetry for the isolated diagnostic worker only."""
from collections import Counter
import os
from pathlib import Path
import sys
import threading
import time


class Startup:
    """Track time outside Python CPU and sample the waiting frame without paths or locals."""

    def __init__(self, folder):
        self.target = Path(folder) / f"init-{os.getpid()}.log"
        self.owner = threading.get_ident()
        self.stop = threading.Event()
        self.samples = Counter()
        self.stage = None

    def _watch(self):
        while not self.stop.wait(1):
            frame = sys._current_frames().get(self.owner)
            stack = []
            while frame and len(stack) < 3:
                code = frame.f_code
                stack.append(f"{Path(code.co_filename).name}:{frame.f_lineno}/{code.co_name}")
                frame = frame.f_back
            self.samples[(self.stage, " <- ".join(stack))] += 1

    def step(self, label):
        wall, cpu = time.perf_counter(), time.process_time()
        if self.stage:
            elapsed, used = wall-self.wall, cpu-self.cpu
            line = f"    {self.stage}: {elapsed*1000:.1f} ms wall, {used*1000:.1f} ms process CPU"
            if elapsed >= 2:
                for (stage, stack), count in self.samples.copy().most_common():
                    if stage == self.stage:
                        line += f"\n      {count} x sampled at {stack}"
            if label is None and hasattr(sys.modules.get("cv2"), "getNumThreads"):
                line += f"\n    OpenCV threads {sys.modules['cv2'].getNumThreads()}"
            try:
                with self.target.open("a", encoding="utf-8") as output:
                    print(line, file=output)
            except OSError:
                pass  # A telemetry failure must not invalidate an OCR result.
        self.stage, self.wall, self.cpu = label, wall, cpu
        if label:
            print(f"    Loading  |  {label}", flush=True)

    def __enter__(self):
        self.step("local checks and settings")
        self.thread = threading.Thread(target=self._watch, daemon=True)
        self.thread.start()
        return self

    def __exit__(self, *_):
        self.stop.set()
        self.thread.join(.2)
        self.step(None)


def log_startup(report, folder, pid):
    try:
        log = (Path(folder)/f"init-{pid}.log").read_text(encoding="utf-8")
    except OSError:
        report.line("    Startup sub-stages unavailable")
    else:
        report.line(f"  Pipeline setup, PID {pid} (stacks sampled at 1 s intervals)\n" + log.rstrip())
