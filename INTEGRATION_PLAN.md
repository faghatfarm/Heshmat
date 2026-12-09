# Heshmat — Heshbil feature integration plan

The selected source baseline is `A - Claude.zip` / `app.py` V2.11.59 plus its real engine modules. Patch notes, `app_patch.py`, README/Markdown files and unrelated helper scripts from that mixed archive are not runtime source for Heshmat.

## Separation boundary

- Heshbil `library.json` is read-only while Heshmat is in the shared-library trial.
- Heshmat's own imports, progress, preferences, OCR cache, TTS cache and annotations belong under `.heshmat`.
- Heshmat must never import `app.py` as its UI entry point: importing it creates Heshbil data directories and its `Reader` class constructs a Tk UI.
- Do not run both applications against a writable shared JSON file. Any future migration to Heshmat's own library must be explicit and reversible.

## Reusable engines identified in the selected source

| Existing source | Reuse approach |
|---|---|
| `narrator.py` | Reuse as the audio stream/player engine; adapt lifecycle events to the new controller. |
| `ocr_engine.py` | Reuse with an explicit Heshmat OCR/tessdata directory and executable setting. |
| `paddle_ocr_engine.py` | Reuse with an explicit Heshmat Paddle cache and diagnostics directory. Preserve its wide-spread gutter detection and independent left/right crop inference helpers. |
| `audiobook_export.py` | Reuse export planning/writer/job logic; replace only the Tk export form. |
| `book_annotations.py` | Reuse validation/normalization; implement persistence under Heshmat data. |
| `pronunciation_dictionary.py` | Reuse rule cleanup and pronunciation transforms; persist entries under Heshmat data. |
| `gpu_devices.py`, `kokoro_worker.py` | Reuse after audio lifecycle and optional runtime checks are covered. |

## Logic that still lives inside `Reader`

The large `Reader` class combines UI callbacks and application logic. Important areas to extract into testable services before wiring the new UI:

- Library/import: `import_book`, `_import_book_paths`, `open_book`, `persist_view`, `update_progress`.
- PDF extraction/rendering: `_open_pdf_book`, `_start_pdf_extraction`, `extract_pdf_page_texts`, `render_pdf_page`, `goto_page`.
- OCR: `set_ocr_engine`, `set_ocr_language`, `start_cancellable_process`, OCR workers, per-page source tags, cancellation and status polling.
- Reading order: `spread_page_text`, `spread_word_order`, `build_pdf_narration_segments`, and the helpers used to keep two-column books in correct order.
- Narration: `build_pdf_narration_segments`, `play_from_here`, `play_from_start`, `resume_saved`, voice selection, sentence highlighting and sleep timer.
- Search/navigation/marks: TOC, find, bookmarks, highlights, notes and annotation export.

Do not rewrite the OCR ordering or sentence grouping from scratch. Extract and regression-test the existing logic, especially on two-column English books, before connecting it to the new UI.

## Known PDF acceptance fixtures

See `TEST_FIXTURE_NOTES.md`. In particular, `test page 2 columns.pdf` is a landscape facing-page spread with a high-starting right page and lower-starting left page. The real acceptance order for English is the full left page before the full right page; a portrait regression fixture must remain on the normal block path. The current Stage 0 tests approximate these geometries synthetically only.

## Integration order

1. Lock down the Base44 layout and desktop window behavior.
2. Preserve Heshbil native PDF extraction: the 15 helper functions required by `_extract_native_page_text` were copied verbatim into `pdf_text.py`; only the public wrapper is new.
3. Add a controller/service layer around the existing PDF extraction and page-render workers.
4. Run native-text reading-order regression tests using the user's real two-column test PDF and other representative books. Synthetic portrait-column and wide-spread tests already pass, but the user's actual PDF has not yet been run in the Windows app.
5. Connect Tesseract/PaddleOCR with cancellation, per-page Native/OCR labels and isolated Heshmat caches.
6. Connect narration, voice selection, playback controls and sentence highlighting.
7. Connect TOC, search, bookmarks, highlights, notes and audiobook export.
8. Complete theme behavior, including the per-book PDF appearance choice.

Each step needs automated tests where possible and a real Windows test before being called complete.
