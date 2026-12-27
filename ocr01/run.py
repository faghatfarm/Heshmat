"""Opt-in entry point. Run from RUN_OCR_01.bat. No imports from Heshmat at startup."""
import hashlib
import importlib.metadata
import importlib.util
import json
import multiprocessing
import os
from pathlib import Path
import platform
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from ocr01.report import Report, Results, problem


def dependencies(report):
    """Reuse the app environment. If needed, add only missing wheels to a private test path."""
    requirements = {"numpy": "numpy>=1.26", "pymupdf": "PyMuPDF>=1.24.4",
                    "PIL": "Pillow>=10", "psutil": "psutil>=5.9"}
    target = (Path(os.environ.get("LOCALAPPDATA") or Path.home()/".cache")/"HeshmatDiagnostics"/
              (sys.implementation.cache_tag+"-"+platform.machine()))
    for module, requirement in requirements.items():
        if importlib.util.find_spec(module) is not None:
            continue
        folder = target/module
        sys.path.append(str(folder))
        if importlib.util.find_spec(module) is not None:
            report.line(f"Reused diagnostic dependency {module}")
            continue
        report.progress("Preparing a private copy of "+requirement)
        if importlib.util.find_spec("pip") is None:
            # Use Python's bundled pip without installing it into Heshmat.
            import ensurepip
            wheel = next((Path(ensurepip.__file__).parent/"_bundled").glob("pip-*.whl"))
            launch = [sys.executable, "-c",
                      "import runpy,sys;sys.path.insert(0,sys.argv.pop(1));runpy.run_module('pip',run_name='__main__')",
                      str(wheel)]
        else:
            launch = [sys.executable, "-m", "pip"]
        cmd = launch + ["--disable-pip-version-check", "install", "--no-input", "--only-binary=:all:",
                        "--no-deps", "--target", str(folder), "--retries", "2", "--timeout", "25", requirement]
        try:
            result = subprocess.run(cmd, timeout=240, capture_output=True)
        except subprocess.TimeoutExpired:
            if module == "psutil":
                report.line("Automatic psutil installation timed out.")
                continue
            raise
        importlib.invalidate_caches()
        if result.returncode or not importlib.util.find_spec(module):
            if module == "psutil":
                report.line(f"Automatic psutil installation failed (pip exit {result.returncode}).")
                continue
            raise RuntimeError(f"Unable to prepare {module} automatically (pip exit {result.returncode}). "
                               "Check network availability. No app packages changed.")


def system_info(report):
    from ocr01.resources import psutil
    report.line(f"OS {platform.system()} {platform.release()} {platform.version()} / {platform.machine()}")
    report.line(f"Python {platform.python_version()}, {sys.maxsize.bit_length()+1}-bit, "
                f"environment {'project .venv' if Path(sys.prefix) == ROOT/'.venv' else 'other'}")
    cpu = platform.processor()
    if os.name == "nt":
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as key:
                cpu = winreg.QueryValueEx(key, "ProcessorNameString")[0].strip()
        except OSError:
            pass
    if psutil:
        report.line(f"CPU {cpu}, physical cores {psutil.cpu_count(False)}, logical {psutil.cpu_count()}")
        ram = psutil.virtual_memory()
        report.line(f"RAM {ram.total/2**30:.1f} GiB total, {ram.available/2**30:.1f} GiB available")
    else:
        report.line(f"CPU {cpu}, logical {os.cpu_count()}")
        report.add("ERROR", "RUNNER", "Resource sampling", "psutil unavailable. "
                   "Wall time and Python process CPU still measured; no RSS or child CPU.")
    for package in ("PyMuPDF", "Pillow", "numpy", "psutil", "paddleocr", "paddlepaddle", "paddlex"):
        try:
            version = importlib.metadata.version(package)
        except importlib.metadata.PackageNotFoundError:
            version = "not installed"
        report.line(f"  {package} {version}")
    try:
        import cv2
        report.line("OpenCV "+cv2.__version__)
    except Exception:
        report.add("SKIP", "REAL OCR", "OpenCV underline-removal path",
                   "OpenCV unavailable. Underlined scan is still checked using the installed app fallback.")
    report.line("OCR-03 on the Windows-validated OCR-02B baseline. Actual project source SHA256 prefixes (LF normalized):")
    for stem in ("ocr_engine", "paddle_ocr_engine", "paddle_worker", "ocr_service", "ocr_workers", "ocr_logic", "pdf_text",
                 "smart_pause", "smart_pause_geometry", "narrator", "narrator_service", "narrator_highlight",
                 "page_text_service", "page_edits", "backend"):
        data = (ROOT/(stem+".py")).read_bytes().replace(b"\r\n", b"\n")
        report.line(f"  {stem}  {hashlib.sha256(data).hexdigest()[:12]}")


def local_tests(report):
    report.progress("Regression tests    |    local logic, PDF, fixtures and simulated audio")
    loader = unittest.TestLoader()
    from ocr01 import test_regression, test_diagnostics, test_ocr03
    def run_group(module):
        suite = loader.loadTestsFromModule(module)
        suite.run(Results(report, group=module.__name__, total=suite.countTestCases()))

    for mod in (test_regression, test_diagnostics, test_ocr03):
        run_group(mod)
    # Also run targeted checks that ship in the reviewed project, when present.
    for name, classes in [
            ("test_highlight_ocr_lines", [("OCRLineTests", "MOCK OCR"), ("SavedEditRecoveryTests", "MOCK OCR")]),
            ("test_narrator_seek", [("QueueSeekTests", "REAL LOGIC"), ("ServiceSeekTests", "MOCK AUDIO")])]:
        path = ROOT/"tests"/(name+".py")
        if not path.is_file():
            report.add("SKIP", "PROJECT", name, "Optional project test module not found")
            continue
        try:
            spec = importlib.util.spec_from_file_location(name, path)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            for cls, kind in classes:
                loader.loadTestsFromTestCase(getattr(module, cls)).run(Results(report, kind))
        except Exception as exc:
            report.add("ERROR", "PROJECT", name, problem(exc))
    report.progress("OCR-02A    |    real processes and PDF files, simulated Paddle model")
    from ocr01 import test_persistent
    run_group(test_persistent)
    report.save()


def benchmark(report, folder):
    from backend import default_heshmat_data_dir
    from ocr_service import DEFAULT_LANGUAGE
    from ocr_logic import DEFAULT_OCR_ENGINE
    import paddle_ocr_engine as paddle
    from ocr01.benchmark import local_tesseract, prepare_paddle, run_worker, current_job
    from ocr01.fixtures import make_books
    from ocr01.quality import accuracy, cache_and_geometry

    try:
        settings = json.loads((default_heshmat_data_dir()/"settings.json").read_text(encoding="utf-8"))
        if not isinstance(settings, dict):
            settings = {}
    except (OSError, ValueError):
        settings = {}
    language = settings.get("ocr_language", DEFAULT_LANGUAGE)
    if language not in ("eng", "fas", "fas+eng"):
        language = DEFAULT_LANGUAGE
    chosen = settings.get("ocr_engine", DEFAULT_OCR_ENGINE)
    if chosen not in ("tesseract", "paddle"):
        chosen = DEFAULT_OCR_ENGINE
    report.progress(f"Installed engines    |    Heshmat setting/default {chosen}/{language}")
    report.line("Print masters at 216 dpi rasterized into image-only PDFs. Synthetic, no personal documents.")
    report.line("Tesseract PSM calls include process launch, model, layout and recognition (no per-part CLI timer).")
    report.line("Paddle prediction time includes temp file work; detector/recognizer process() times, if visible, nest inside.")
    report.line("Recovery is after the first CLI pass or a Paddle tile batch. Stages are wall milliseconds.")
    native, scan = make_books(folder)
    try:
        command, codes = local_tesseract(settings, folder, report)
    except Exception as exc:
        command, codes = "", set()
        report.add("ERROR", "REAL OCR", "Tesseract preflight", problem(exc))
    paddle_installed = all(importlib.util.find_spec(m) is not None for m in ("paddle", "paddleocr"))
    for engine in ("tesseract", "paddle"):
        if (engine == "tesseract" and not command) or (engine == "paddle" and not paddle_installed):
            report.add("SKIP", "REAL OCR", engine, "Runtime not available in this environment")
            continue
        primary_done = False
        languages = list(dict.fromkeys(["eng", language]))
        if engine == "tesseract" and "fas" in codes and "fas" not in languages:
            if language == "eng" or "eng" not in codes:
                languages.append("fas")
        for lang in languages:
            cache = folder/"paddlex_cache"
            title = f"{engine}/{lang}"
            try:
                if engine == "paddle":
                    report.progress(title+"   Checking and staging installed local models")
                    staged = time.perf_counter()
                    reason = prepare_paddle(lang, cache, report)
                    report.line(f"  Local staging {(time.perf_counter()-staged)*1000:.1f} ms, excluded from cold start")
                else:
                    missing = set(lang.split("+"))-codes
                    reason = ("Missing local traineddata: " + ",".join(sorted(missing))) if missing else ""
                if reason:
                    report.add("SKIP", "REAL OCR", title, reason)
                    continue
                config = dict(engine=engine, language=lang, command=command, cache=str(cache),
                              tessdata=str(folder/"tessdata"), pdf=str(scan))
                first = 7 if lang == "fas" else 0
                pages = [first]*3
                if first == 0 and not primary_done:
                    pages += [1, 2, 3, 4, 5, 6]
                if lang == "fas+eng":
                    pages.append(7)
                if engine == "paddle":
                    report.line("OCR-01 reference workers below use the original batch/session lifetimes.")
                rows = run_worker(config, pages, False, report)
                accuracy(report, title, rows)
                try:
                    cache_and_geometry(report, config, rows[0], native)
                except AssertionError as exc:
                    report.add("FAIL", "REAL OCR", title+" cache", problem(exc))
                except Exception as exc:
                    report.add("ERROR", "REAL OCR", title+" post-processing", problem(exc))
                if not primary_done or lang == language:
                    bg = None
                    try:
                        bg = run_worker(config, [first, first], True, report)
                        accuracy(report, title+" background", bg)
                        report.check(bool(rows[0]["text"]) and rows[0]["text"] == bg[0]["text"], "REAL OCR",
                                     title+" foreground vs background", "Different or empty worker output")
                    except Exception as exc:
                        report.add("ERROR", "REAL OCR", title+" background reference", problem(exc))
                    try:
                        current_job(config, rows[0], report, reference=rows if engine == "paddle" else None,
                                    background=bg)
                    except Exception as exc:
                        report.add("ERROR", "REAL OCR", title+" current page service", problem(exc))
                primary_done = True
            except Exception as exc:
                report.add("ERROR", "REAL OCR", title, problem(exc))
                report.save()


def main():
    name = "OCR03_"+time.strftime("%Y%m%d_%H%M%S")+f"_{os.getpid()}.txt"
    for folder in (ROOT/"OCR01_Reports", Path(tempfile.gettempdir())/"Heshmat_OCR01"):
        try:
            folder.mkdir(parents=True, exist_ok=True)
            report = Report(folder/name)
            break
        except OSError:
            continue
    else:
        raise OSError("No writable report folder, including TEMP")
    print("Heshmat OCR-03  |  report:", report.path)
    try:
        if not (ROOT/"ocr_service.py").is_file() or not (ROOT/"main.py").is_file():
            raise FileNotFoundError("Place RUN_OCR_01.bat and ocr01 together beside Heshmat main.py.")
        dependencies(report)
        system_info(report)
        for label, func in (("Regression tests", local_tests), ("Benchmark", benchmark)):
            try:
                if func is benchmark:
                    with tempfile.TemporaryDirectory(prefix="ocr01_") as tmp:
                        func(report, Path(tmp))
                else:
                    func(report)
            except Exception as exc:
                report.add("ERROR", "RUNNER", label, problem(exc))
    except (Exception, KeyboardInterrupt) as exc:
        report.add("ERROR", "RUNNER", "Run incomplete", problem(exc))
    status = report.save(final=True)
    print("\n"+{0:"Completed", 1:"Quality failures detected", 2:"Errors or incomplete run",
                3:"Completed with coverage gaps"}[status])
    print("Please send this single report:", report.path, flush=True)
    if os.name == "nt" and "--open" in sys.argv:
        try:
            subprocess.Popen(["notepad.exe", str(report.path)])
        except OSError:
            os.startfile(str(report.path))
    return status


if __name__ == "__main__":
    multiprocessing.freeze_support()
    sys.exit(main())
