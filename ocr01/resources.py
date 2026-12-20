"""Sample a process tree without loading the sampling library inside the OCR worker."""
import threading
import time
from contextlib import contextmanager

try:
    import psutil
except ImportError:
    psutil = None

PERIOD = .025
MIB = 1024**2


class Meter:
    def __init__(self, pid=None):
        self.reset()
        if psutil is None:
            return
        self.root = psutil.Process(pid)
        self.last = {}
        # Exclude existing helper processes (e.g. multiprocessing's resource tracker)
        # from a measurement on the controller.
        self.exclude = {p.pid for p in self.root.children(recursive=True)} if pid is None else set()

    def reset(self):
        self.rss = self.child_rss = self.tree_rss = self.child_cpu = self.samples = 0
        self.children = set()

    def sample(self):
        if psutil is None:
            return
        try:
            root = self.root.memory_info().rss
            processes = self.root.children(recursive=True)
        except psutil.Error:
            return
        rss = 0
        for proc in processes:
            if proc.pid in self.exclude:
                continue
            try:
                with proc.oneshot():
                    key = (proc.pid, proc.create_time())
                    cpu = sum(proc.cpu_times()[:2])
                    rss += proc.memory_info().rss
            except psutil.Error:
                continue
            self.child_cpu += max(0, cpu-self.last.get(key, 0))
            self.last[key] = cpu
            self.children.add(key)
        self.samples += 1
        self.rss = max(self.rss, root)
        self.child_rss = max(self.child_rss, rss)
        self.tree_rss = max(self.tree_rss, root+rss)

    def format(self, ms, cpu_ms):
        if not self.samples:
            return f"CPU root {cpu_ms:.1f} ms; RSS and child CPU unavailable (no samples)"
        child = self.child_cpu*1000
        avg = (cpu_ms + child)*100/max(.001, ms)
        return (f"CPU root {cpu_ms:.1f} + descendants ~{child:.1f} ms (~{avg:.1f}% of one core)"
                f" | peak RSS root {self.rss/MIB:.1f}, descendants {self.child_rss/MIB:.1f},"
                f" tree {self.tree_rss/MIB:.1f} MiB | {len(self.children)} child PID(s), {self.samples} samples")


@contextmanager
def stage(report, name):
    """Controller-side work, including any external Tesseract invoked by geometry readers."""
    meter = Meter()
    done = threading.Event()
    def monitor():
        while not done.wait(PERIOD):
            meter.sample()
    meter.sample()
    thread = threading.Thread(target=monitor, daemon=True)
    thread.start()
    start, cpu = time.perf_counter(), time.process_time()
    try:
        yield
    finally:
        elapsed = (time.perf_counter() - start)*1000
        used = (time.process_time() - cpu)*1000
        done.set()
        thread.join()
        meter.sample()
        report.line(f"  {name}: {elapsed:.3f} ms | " + meter.format(elapsed, used))


def stop_tree(process):
    """Only stop this run's own diagnostic process and its descendants after a timeout."""
    if not process.is_alive():
        return
    try:
        children = psutil.Process(process.pid).children(recursive=True) if psutil else []
    except psutil.Error:
        children = []
    process.terminate()
    for child in children:
        try:
            child.kill()
        except psutil.Error:
            pass
    process.join(3)
    if process.is_alive():
        process.kill()
        process.join(3)
