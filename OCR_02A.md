# Heshmat OCR-02A

This update applies to main at 11b458e03c9699037f6abd2588911db7c495221b with the previous OCR-01 package installed. All paths below are relative to the Heshmat folder containing main.py.

## Install, validate and roll back on Windows

1. Close Heshmat. In Explorer, make a backup outside the application folder. Copy the existing ocr01 folder, RUN_OCR_01.bat and the five existing Python files in the first five rows of the table below. Leave your .venv, books, settings and model folders in place.
2. Extract Heshmat_OCR_02A.zip. Copy the **contents** of Heshmat_OCR_02A beside main.py. Merge ocr01 with the existing folder and replace matching files. The unchanged OCR-01 files are required.
3. Double-click **RUN_OCR_01.bat**. It finds Python, prepares any missing test-only packages in a private location and runs both suites on synthetic documents. Leave the console open. Keeping the laptop plugged in and other heavy workloads closed makes comparisons easier.
4. Send the **OCR02A_*.txt** file opened in Notepad, even if it reports failures. Look in OCR01_Reports or, if that folder is unwritable, %TEMP%\Heshmat_OCR01. Nothing is sent automatically.
5. To roll back, close Heshmat. Restore the backed-up originals, remove paddle_worker.py, ocr01/persistence.py, ocr01/test_persistent.py and this note. Keep your personal data and cached OCR. Older code ignores the extra revision fields. Rolling back code does not undo OCR edits or replacements performed during regular use.

**Use existing models.** The worker looks for the configured detector and recognizer in the Heshmat and Heshbil caches, the configured PaddleX cache and the home .paddlex folder. Missing or incomplete files produce an explicit error. The benchmark uses disposable copies. Avoid the existing Reset Models command during this trial. It deletes local models and this worker will not download replacements, even if an older UI message mentions a download.

## Changed files

| Path | Purpose |
| --- | --- |
| ocr_service.py | Connect current, batch and background jobs to one owner. Check cancellation, book and PDF identity before saving. Bind layouts to page revisions. |
| ocr_workers.py | Share the original 240 DPI, 3200-pixel maximum-edge renderer and prediction call. Preserve the reference workers and the Tesseract path. |
| paddle_ocr_engine.py | Accept explicit, validated local model paths without repairing or downloading a cache in the persistent process. |
| narrator_highlight.py | Reject stale saved geometry and invalidate the affected page's in-memory word selection. |
| smart_pause_geometry.py | Key paragraph layout by the saved revision and reject mismatched sidecars. |
| paddle_worker.py (new) | Own one spawned process, one pipeline and one outstanding request. Handle IPC, recovery, cancellation and release. |
| RUN_OCR_01.bat | Reuse the launcher and check that the update was merged. |
| ocr01/run.py | Include the new tests and give the report an OCR02A prefix. |
| ocr01/benchmark.py | Keep the cold current-page assertion and continue from that service. |
| ocr01/report.py | Explain reference values, measurement boundaries and test categories. |
| ocr01/persistence.py (new) | Compare separate requests, layouts, CPU, peak and idle RSS, model loads, reuse and shutdown. |
| ocr01/test_persistent.py (new) | Exercise process faults, concurrency, settings, book changes, rendering and geometry with controlled inputs. |
| OCR_02A.md (new) | Installation, rollback, behavior and reference results. |

## Lifecycle and interpretation

Previously, each manual job spawned its own process. Only pages in that job shared a model. Narrator kept a separate, book-bound process within a session. A manual run, a book change or session teardown stopped it.

Now a compatible model survives independent requests and completed narration sessions. Each request opens and releases its PDF. One live process avoids keeping two large pipelines in memory. A switch between manual work (up to four CPU threads) and low-priority narration (one thread) intentionally replaces the process. A change in model path, file metadata, language or engine also invalidates reuse. The idle grace period is 120 seconds. Closing the app releases the process immediately.

A manual job still rejects duplicate starts. It preempts active background work. Cancellation interrupts native work by retiring that process. The next request is cold. Completed pages remain committed. Startup and per-page safety timeouts are 180 and 300 seconds, respectively. A broken connection allows one retry of the uncommitted page. Model errors, timeouts and mismatched replies are not retried. The existing Narrator playback restrictions remain in effect.

The reference workers still measure stages in one batch and one background session. The new service series repeats the same page, processes different uncached pages, returns to the first page and switches to background work using clean cache namespaces. A reference comparison checks stored text in reading order and all available raw and sorted word coordinates. The original ground-truth checks remain separate. A match with a reference alone cannot establish recognition accuracy.

The report distinguishes cold starts, warm inference and disk or memory cache reads. A warm request still performs recognition. Idle working-set samples are taken 250 ms after work. Compare repeated samples and review any persistent growth. Short runs cannot establish long-term memory stability. The reported background switch includes retirement of the manual worker.

## Reference and remaining work

The Windows OCR-01 report from 16 December 2026 recorded **90 PASS, 8 FAIL, 0 ERROR, 0 SKIP**. English Paddle initialization took 6.35 s, the cold batch first page 18.94 s, the warm batch page 12.39 s, the standalone page 19.57 s and cold background 21.01 s. The warm background page took 14.51 s. These are historical figures. Only the new run on that laptop can measure the time saved.

The stale layout after replacing Paddle text is the directly related failure addressed here. The other seven Windows failures remain open.

| Future work | Unchanged failing cases |
| --- | --- |
| Native PDF ordering | Interleaved columns in the native two-column fixture |
| Tesseract recognition | English short, blank and hyphenated samples, Persian text accuracy |
| Paragraphs and speech | English two-paragraph detection and speech segmentation |

Linux validation used Python 3.12 and real English Tesseract. Spawn tests substitute the model and run the actual service and pipes. A controlled comparison of ten independent page jobs counted ten constructor calls before and one after. Each pair had identical rendered bytes, inference options and fixture boxes. These checks do not measure real Paddle throughput. The Windows run is still needed for native Paddle output, CPU, RAM and timing. Live sound, voice services, UI painting and long listening sessions are outside the automated suite. No changes were made to recognition thresholds, recovery passes, model selection, voice engines, seeking or interface assets.
