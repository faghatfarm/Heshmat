# Heshmat Design System — Base44 Reference

The Base44 HTML proposal is the visual source of truth. Do not redesign, reinterpret, or import the previous Heshbil Tkinter visual style.

## Visual constants
- Warm background: `#f7f3ec`
- Sidebar / rail: `#efe8dd`
- Surface / paper: `#fffdfa` / `#fffefa`
- Primary ink: `#25231f`
- Muted text: `#887f73`
- Borders: `#e4dbce`, `#d8cdbd`
- Primary green: `#185c4b`
- Soft green: `#e8f0eb`
- Amber: `#c18a32`
- Typography: Segoe UI for interface; Georgia for editorial page headings and book-page preview.

## Layout
- 40px desktop top bar.
- 90px left rail, 74px navigation controls.
- 68px page header for library/audio/OCR/settings.
- Reading workspace: compact reading toolbar, central page canvas, 268px right-side panel, 78px transport bar.
- Rounded corners are restrained (4–8px); borders are subtle; shadows are low contrast.

## Page map
1. Library
2. Reading
3. Voice & playback
4. Text & OCR
5. Settings

## Rules for future work
- Reuse the existing CSS tokens and components; do not introduce a second visual language.
- Do not use sample books or fake progress in the real library.
- Disabled/integration-pending features must be labelled honestly, never presented as working.
- Any new major screen must first be compared against the Base44 reference before implementation.
- Keep keyboard focus, readable contrast and responsive minimum widths without changing the visual identity.
