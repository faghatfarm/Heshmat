# Existing Heshbil PDF regression fixtures

These notes come from the user's previously supplied Heshbil handoff and Library test PDFs. Keep them as acceptance criteria for Heshmat's PDF/OCR integration.

## `test page 2 columns.pdf`

This is not a normal portrait two-column page. It is a landscape sheet containing two facing English book pages from *Release Your Brakes* (PDF page 70).

- Approximate rendered size: 1347 × 1041 px.
- Central blank gutter: approximately x=616..728 (about 112 px).
- The left physical page has a large blank upper region. Its text begins lower down with `CHAPTER 11`, `How to use constructive imagination`, an introductory paragraph and numbered steps 1–6.
- The right physical page begins much higher with `First, identify some areas...`.
- Expected English reading order: the complete left physical page, top to bottom, then the complete right physical page, top to bottom. Sorting every block globally by y-coordinate is wrong for this fixture.
- For a Persian/Arabic facing-page scan, expected order is right physical page then left physical page.

The current Heshbil `paddle_ocr_engine.py` contains wide-spread detection/cropping helpers (`_detect_wide_spread_gutter`, `_crop_wide_spread_lanes`, `_recognize_wide_spread_independently`, `_wide_landscape_spread_lanes`). Preserve these rather than replacing them with a generic column heuristic.

## `Test Page 31.pdf`

A normal portrait page, not a facing-page spread. Its embedded text layer contains recognition defects including `feU`, `sortofcrime`, `finn`, `Bear Steams`, and `fonned`, plus a damaged header fragment.

- Native extraction should preserve the PDF's embedded text as it exists; it must not pretend to correct the embedded layer.
- OCR may improve the page, but a spread-specific change must not crop or reorder this portrait page.

## Current validation boundary

The Stage 0 automated tests use synthetic PDFs shaped to reproduce the critical geometry, including the right page beginning above the left page's content. The actual Library PDF bytes have not yet been run through Heshmat on Windows. The real PDF remains the acceptance test for the OCR stage.
