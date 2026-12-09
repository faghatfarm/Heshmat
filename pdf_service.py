"""PDF document lifecycle and page rendering service for Heshmat.

This service deliberately delegates native text ordering to the preserved
Heshbil-derived extractor in pdf_text.py. It does not perform OCR or mutate
PDF files.
"""
from __future__ import annotations

import base64
from pathlib import Path
from typing import Any

import pymupdf as fitz

from pdf_text import extract_native_page_text


class PdfDocumentService:
    """Own one open PDF and provide stable page metadata/render operations."""

    def __init__(self, render_scale: float = 1.45):
        self.render_scale = float(render_scale)
        self._document: fitz.Document | None = None
        self._path: Path | None = None

    @property
    def is_open(self) -> bool:
        return self._document is not None

    @property
    def page_count(self) -> int:
        return self._document.page_count if self._document is not None else 0

    @property
    def path(self) -> Path | None:
        return self._path

    def open(self, path: str | Path) -> int:
        candidate = Path(path)
        if not candidate.is_file():
            raise FileNotFoundError(f"PDF file not found: {candidate}")
        # Open the replacement first. If it fails, keep the current document
        # alive rather than leaving the reader in a half-open state.
        replacement = fitz.open(candidate)
        previous = self._document
        self._document = replacement
        self._path = candidate
        if previous is not None:
            previous.close()
        return replacement.page_count

    def render_page(self, page_number: int) -> dict[str, Any]:
        document = self._document
        if document is None:
            return {"ok": False, "error": "No PDF is open."}
        if document.page_count < 1:
            return {"ok": False, "error": "The PDF contains no pages."}

        index = max(0, min(int(page_number), document.page_count - 1))
        page = document.load_page(index)
        pixmap = page.get_pixmap(matrix=fitz.Matrix(self.render_scale, self.render_scale), alpha=False)
        image_b64 = base64.b64encode(pixmap.tobytes("png")).decode("ascii")
        # Keep the existing Heshbil-derived geometry/reading-order logic intact.
        text, layout = extract_native_page_text(page, return_layout=True)
        return {
            "ok": True,
            "page": index,
            "page_count": document.page_count,
            "image": image_b64,
            "text": text,
            "layout": layout,
            "source": "Native" if text.strip() else "Scanned / OCR needed",
        }

    def close(self) -> None:
        document, self._document = self._document, None
        self._path = None
        if document is not None:
            try:
                document.close()
            except Exception:
                pass
