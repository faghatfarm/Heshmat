"""Book cover extraction and cache for Heshmat.

Where a cover comes from
------------------------
* A cover image already recorded on the library entry (if the entry has one).
* EPUB  - the cover image declared in the package file (EPUB 3 ``cover-image``
          property, EPUB 2 ``<meta name="cover">``, the ``<guide>`` cover page,
          or a manifest image that is clearly named "cover").
* PDF   - a PDF has no standard embedded cover resource, so the cover is page 1
          (the cover page of a book), rendered once at thumbnail size.

Anything without a usable image gets no cover and the UI shows its normal
fallback.  Nothing here ever modifies a book file or a Heshbil library file.

Storage
-------
Covers are small JPEG thumbnails (at most 400x600) stored one-per-book in
``<heshmat data dir>/covers/<hash>.jpg`` plus a tiny ``index.json`` that remembers
the source file's modified time and size.  A cover is therefore built once, is
still there after a restart, is rebuilt only if the book file changes, and the
library database (library.json / state.json) is not touched at all.

This module depends only on the standard library and Pillow, so it can be
tested without PyMuPDF.  PDF rendering is injected by the backend.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import posixpath
import re
import threading
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Callable, Optional
from urllib.parse import unquote, urldefrag

COVER_MAX_SIZE = (400, 600)          # stored thumbnails are at most this big (2:3 portrait)
COVER_MIN_SIDE = 24                  # anything smaller is an icon, not a cover
JPEG_QUALITY = 86
MAX_SOURCE_BYTES = 32 * 1024 * 1024  # never read more than this for one image
MAX_XML_BYTES = 4 * 1024 * 1024      # package / page files are tiny; refuse huge ones
MAX_CANDIDATES = 8                   # images tried per EPUB before giving up
IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp"}

_COVER_NAME = re.compile(r"(?<![a-z])(?:front|book|ebook)?cover(?:image|page|art)?(?![a-z])")
_PAGE_IMG = re.compile(r"""<img\b[^>]*?\bsrc\s*=\s*["']([^"']+)["']""", re.IGNORECASE | re.DOTALL)
_PAGE_SVG_IMAGE = re.compile(
    r"""<image\b[^>]*?\b(?:xlink:)?href\s*=\s*["']([^"']+)["']""", re.IGNORECASE | re.DOTALL
)


# --------------------------------------------------------------------------- images

def encode_cover_jpeg(data: bytes) -> Optional[bytes]:
    """Decode an image and return a downscaled JPEG, or None when it is unusable.

    ImportError (Pillow missing) is deliberately not swallowed so callers do not
    remember "no cover" just because a dependency is absent.
    """
    from PIL import Image, ImageOps  # noqa: WPS433 - imported lazily on purpose

    try:
        with Image.open(io.BytesIO(data)) as source:
            source.load()
            image = ImageOps.exif_transpose(source)
            if image.mode in ("RGBA", "LA") or (image.mode == "P" and "transparency" in image.info):
                rgba = image.convert("RGBA")
                flat = Image.new("RGB", rgba.size, (255, 255, 255))
                flat.paste(rgba, mask=rgba.getchannel("A"))
                image = flat
            else:
                image = image.convert("RGB")
            if image.width < COVER_MIN_SIDE or image.height < COVER_MIN_SIDE:
                return None
            resample = getattr(getattr(Image, "Resampling", Image), "LANCZOS")
            image.thumbnail(COVER_MAX_SIZE, resample)  # keeps the aspect ratio, never upscales
            buffer = io.BytesIO()
            image.save(buffer, "JPEG", quality=JPEG_QUALITY, optimize=True)
            return buffer.getvalue()
    except ImportError:
        raise
    except Exception:  # corrupt / unsupported image, decompression bomb, ...
        return None


# --------------------------------------------------------------------------- EPUB

def _local(tag: object) -> str:
    return str(tag).rsplit("}", 1)[-1].lower()


class _Package:
    """Read-only view of an EPUB zip with case-insensitive member lookup."""

    def __init__(self, archive: zipfile.ZipFile):
        self.archive = archive
        self._by_lower = {info.filename.lower(): info for info in archive.infolist()}

    def read(self, name: str, limit: int) -> Optional[bytes]:
        info = self._by_lower.get(name.lower())
        if info is None or info.is_dir() or info.file_size > limit:
            return None
        with self.archive.open(info) as handle:
            data = handle.read(limit + 1)
        return data if len(data) <= limit else None

    def names(self) -> list[str]:
        return [info.filename for info in self.archive.infolist()]


def _resolve(base_dir: str, href: Optional[str]) -> Optional[str]:
    """Turn a package-relative href into a zip member name (or None)."""
    if not href:
        return None
    href = unquote(urldefrag(href.strip())[0]).strip()
    if not href or "://" in href or href.lower().startswith("data:"):
        return None
    if href.startswith("/"):
        joined = posixpath.normpath(href.lstrip("/"))
    else:
        joined = posixpath.normpath(posixpath.join(base_dir, href))
    if joined in ("", ".", "..") or joined.startswith("../"):
        return None
    return joined


def _is_image(media_type: str, name: str) -> bool:
    media_type = (media_type or "").lower()
    if media_type == "image/svg+xml" or name.lower().endswith(".svg"):
        return False  # Pillow cannot decode SVG; the UI shows its fallback instead
    return media_type.startswith("image/") or posixpath.splitext(name.lower())[1] in IMAGE_SUFFIXES


def _images_in_page(markup: bytes, page_name: str) -> list[str]:
    """Image members referenced by an XHTML cover page, in document order."""
    text = markup.decode("utf-8", "ignore")
    found = [(m.start(), m.group(1)) for m in _PAGE_IMG.finditer(text)]
    found += [(m.start(), m.group(1)) for m in _PAGE_SVG_IMAGE.finditer(text)]
    base = posixpath.dirname(page_name)
    result: list[str] = []
    for _, href in sorted(found):
        name = _resolve(base, href)
        if name and _is_image("", name) and name not in result:
            result.append(name)
    return result


def _epub_candidates(package: _Package) -> list[str]:
    """Image member names that may be the cover, most trustworthy first."""
    container = package.read("META-INF/container.xml", MAX_XML_BYTES)
    opf_name: Optional[str] = None
    if container:
        try:
            rootfile = ET.fromstring(container.lstrip()).find(".//{*}rootfile")
            opf_name = (rootfile.get("full-path") or "").strip() if rootfile is not None else None
        except ET.ParseError:
            opf_name = None
    if not opf_name:
        opf_name = next((n for n in package.names() if n.lower().endswith(".opf")), None)
    opf_data = package.read(opf_name, MAX_XML_BYTES) if opf_name else None
    if not opf_name or not opf_data:
        return []

    opf = ET.fromstring(opf_data.lstrip())
    base = posixpath.dirname(opf_name)

    items: dict[str, dict] = {}
    for element in opf.iter():
        if _local(element.tag) != "item":
            continue
        path = _resolve(base, element.get("href"))
        if not path:
            continue
        items[element.get("id") or path] = {
            "id": element.get("id") or "",
            "path": path,
            "type": element.get("media-type") or "",
            "props": set((element.get("properties") or "").lower().split()),
        }

    candidates: list[str] = []

    def add_image(path: Optional[str]) -> None:
        if path and path not in candidates:
            candidates.append(path)

    def add_page(path: Optional[str]) -> None:
        markup = package.read(path, MAX_XML_BYTES) if path else None
        if markup:
            for image in _images_in_page(markup, path):
                add_image(image)

    def add_any(path: Optional[str], media_type: str = "") -> None:
        if not path:
            return
        (add_image if _is_image(media_type, path) else add_page)(path)

    # 1. EPUB 3: <item properties="cover-image">
    for item in items.values():
        if "cover-image" in item["props"]:
            add_any(item["path"], item["type"])
    # 2. EPUB 2: <meta name="cover" content="manifest-id">
    for element in opf.iter():
        if _local(element.tag) == "meta" and (element.get("name") or "").lower() == "cover":
            target = items.get(element.get("content") or "")
            if target:
                add_any(target["path"], target["type"])
    # 3. <guide><reference type="cover" href="cover.xhtml">
    for element in opf.iter():
        if _local(element.tag) == "reference" and (element.get("type") or "").lower() in ("cover", "cover-page"):
            add_any(_resolve(base, element.get("href")))
    # 4. a manifest image (or XHTML page) that is plainly named "cover"
    for item in items.values():
        label = f"{item['id']} {posixpath.basename(item['path'])}".lower()
        if _COVER_NAME.search(label):
            add_any(item["path"], item["type"])
    return candidates


def extract_epub_cover_jpeg(path: Path) -> Optional[bytes]:
    """Return the EPUB's own cover as a thumbnail JPEG, or None if it has none.

    Unreadable/corrupt packages give None; real I/O errors (OSError) propagate so
    the caller does not remember a transient failure as "no cover".
    """
    try:
        with zipfile.ZipFile(path) as archive:
            package = _Package(archive)
            for name in _epub_candidates(package)[:MAX_CANDIDATES]:
                data = package.read(name, MAX_SOURCE_BYTES)
                if not data:
                    continue
                jpeg = encode_cover_jpeg(data)
                if jpeg:
                    return jpeg
    except (zipfile.BadZipFile, ET.ParseError, KeyError, ValueError, NotImplementedError, RuntimeError, EOFError):
        return None
    return None


# --------------------------------------------------------------------------- cache

def _signature(path: Optional[Path]) -> Optional[list[int]]:
    if path is None:
        return None
    try:
        stat = path.stat()
    except OSError:
        return None
    return [int(stat.st_mtime_ns), int(stat.st_size)]


def _atomic_write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + f".{os.getpid()}.tmp")
    temp.write_bytes(data)
    os.replace(temp, path)


class CoverStore:
    """Builds a book's cover once and serves it from disk afterwards."""

    def __init__(self, directory: Path, render_pdf: Optional[Callable[[Path], Optional[bytes]]] = None):
        self.directory = Path(directory)
        self._index_file = self.directory / "index.json"
        self._render_pdf = render_pdf   # path -> PNG bytes of page 1, or None
        self._lock = threading.Lock()

    # -- public ---------------------------------------------------------------

    def get(self, path: Path, key: str, recorded: Optional[Path] = None) -> Optional[bytes]:
        """JPEG bytes of the book's cover, or None when it has no usable cover.

        ``key`` identifies the book file (the backend's canonical path key), so the
        same file always maps to the same cached cover and never to a second copy.
        """
        path = Path(path)
        digest = hashlib.sha1(key.encode("utf-8", "surrogatepass")).hexdigest()[:24]
        filename = digest + ".jpg"
        with self._lock:
            items = self._read_index()
            entry = items.get(digest)
            book_sig = _signature(path)
            if book_sig is None:
                # The book file is missing right now: keep showing what we already have.
                return self._read_cached(entry)
            wanted = [book_sig, _signature(recorded)]
            if isinstance(entry, dict) and entry.get("sig") == wanted:
                if not entry.get("file"):
                    return None                      # remembered: this book has no cover
                cached = self._read_cached(entry)
                if cached:
                    return cached                    # normal case after the first time
            data, definitive = self._generate(path, recorded)
            if data:
                _atomic_write_bytes(self.directory / filename, data)
                items[digest] = {"sig": wanted, "file": filename}
                self._write_index(items)
                return data
            if definitive:
                items[digest] = {"sig": wanted, "file": None}
                self._write_index(items)
                try:
                    (self.directory / filename).unlink()
                except OSError:
                    pass
            return None

    # -- internals ------------------------------------------------------------

    def _generate(self, path: Path, recorded: Optional[Path]) -> tuple[Optional[bytes], bool]:
        """(jpeg or None, True when "no cover" is a settled answer worth remembering)."""
        try:
            if recorded is not None:
                data = self._read_source(recorded)
                jpeg = encode_cover_jpeg(data) if data else None
                if jpeg:
                    return jpeg, True
            suffix = path.suffix.lower()
            if suffix == ".epub":
                return extract_epub_cover_jpeg(path), True
            if suffix == ".pdf" and self._render_pdf is not None:
                png = self._render_pdf(path)
                return (encode_cover_jpeg(png) if png else None), True
            return None, True
        except Exception:  # I/O trouble, missing dependency, renderer failure: try again later
            return None, False

    @staticmethod
    def _read_source(path: Path) -> Optional[bytes]:
        try:
            if path.stat().st_size > MAX_SOURCE_BYTES:
                return None
            return path.read_bytes()
        except OSError:
            return None

    def _read_cached(self, entry: object) -> Optional[bytes]:
        if not isinstance(entry, dict) or not entry.get("file"):
            return None
        try:
            return (self.directory / os.path.basename(str(entry["file"]))).read_bytes() or None
        except OSError:
            return None

    def _read_index(self) -> dict:
        try:
            payload = json.loads(self._index_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        items = payload.get("items") if isinstance(payload, dict) else None
        return dict(items) if isinstance(items, dict) else {}

    def _write_index(self, items: dict) -> None:
        payload = json.dumps({"version": 1, "items": items}, ensure_ascii=False)
        _atomic_write_bytes(self._index_file, payload.encode("utf-8"))
