# Heshmat OCR-01

Extract the ZIP. Copy **RUN_OCR_01.bat** and the **ocr01** folder together into the Heshmat folder containing main.py. Double-click the BAT. Leave the console open while tests run. To reduce noise, avoid other heavy workloads during the run.

Notepad opens one timestamped UTF-8 report in **OCR01_Reports**. If the application folder cannot be written to, the report goes in **%TEMP%\Heshmat_OCR01**. The console prints the path. Send the TXT file even if some checks fail. An interrupted report is marked incomplete.

## Scope

- No changes to the desktop application or its startup. No personal books, changes to user settings or uploads. The runner reads the OCR engine, language and Tesseract location from local settings when available.
- The launcher prefers Heshmat's .venv and supports Python 3.10+ with 3.12 recommended. Tests use unittest. Missing psutil, PyMuPDF, NumPy or Pillow wheels can be fetched by pip automatically into a separate per-user HeshmatDiagnostics directory. Existing app packages are never upgraded.
- OCR engine software, optional OpenCV and recognition models are left as installed. The runner checks local model availability, uses temporary copies and prevents network access via Python sockets in Paddle workers. No model installer is called. Missing coverage is reported.
- Generated print masters and raster-only PDFs live in temporary folders. The report includes synthetic text differences, machine and software details, source fingerprints, timings, test results and error messages. Review it before sharing.
- The English baseline runs when its local models are present. The configured language is also attempted. The Persian page requires an available Persian profile. Results apply to these controlled samples. Performance on a particular book can differ.

## Interpreting results

The single-page measurement uses the real current-page service through completion. Separate worker runs measure a fresh process, repeated recognition inside the same batch, and a live background session. The cache test checks the actual saved page and source tag on five fresh service instances, followed by 100 existing-service reads. OS caches remain intact.

Time in a Tesseract CLI invocation includes model loading, detection, layout and recognition. Paddle timings show the combined prediction and, where accessible, nested predictor process calls. Stage times may overlap. Resource readings sample the worker and its descendants. Very short subprocesses can be missed. Monitoring itself introduces some overhead only during this run.

Text checks compare the result with authored text after normalizing whitespace and Unicode NFC. Punctuation, capitalization and extra text on a blank page count. Column checks use distinct anchors. Box checks compare all four normalized edges against the pre-raster print master with a tolerance of 1.5% of each page dimension. Speech checks distinguish line-end hyphens from lexical compounds.

Audio tests use generated samples and word timestamps with the real queue, narrator service and highlight tracker. They do not contact a voice provider, use speakers, or test the visual paint loop. The report distinguishes real recognition, supplied fixtures and mocks. A failure is an observed discrepancy, not proof it was introduced by a recent change.

Exit codes are 0 for success, 1 for unmet quality checks, 2 for execution errors and 3 for skipped coverage alone. You can run the same BAT again after a later update. Removing the BAT and the ocr01 folder removes the runner.
