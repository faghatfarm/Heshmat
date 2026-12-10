import base64
import io
import json
import os
import tempfile
import unittest
import zipfile
from pathlib import Path

from PIL import Image

import book_covers
from book_covers import CoverStore, encode_cover_jpeg, extract_epub_cover_jpeg

try:  # the backend needs PyMuPDF; the cover module itself does not
    from backend import HeshmatApi, HeshmatBackend
    BACKEND_IMPORT_ERROR = None
except Exception as exc:  # pragma: no cover - depends on the environment
    HeshmatApi = HeshmatBackend = None
    BACKEND_IMPORT_ERROR = exc

RED, GREEN, BLUE = (200, 30, 30), (30, 170, 60), (30, 60, 200)


def image_bytes(color, size=(800, 1200), fmt="PNG", mode="RGB"):
    buffer = io.BytesIO()
    Image.new(mode, size, color).save(buffer, fmt)
    return buffer.getvalue()


def average_color(jpeg):
    with Image.open(io.BytesIO(jpeg)) as image:
        return image.convert("RGB").resize((1, 1)).getpixel((0, 0))


def is_color(jpeg, expected, tolerance=45):
    return all(abs(a - b) <= tolerance for a, b in zip(average_color(jpeg), expected))


CONTAINER = ('<?xml version="1.0"?><container version="1.0" '
             'xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles>'
             '<rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>'
             '</rootfiles></container>')


def opf(manifest, meta="", guide=""):
    return ('<?xml version="1.0" encoding="utf-8"?>'
            '<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="id">'
            '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>T</dc:title>'
            f'<dc:identifier id="id">x</dc:identifier>{meta}</metadata>'
            f'<manifest>{manifest}</manifest><spine></spine>{guide}</package>')


def build_epub(path, package, files):
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        archive.writestr("META-INF/container.xml", CONTAINER)
        archive.writestr("OEBPS/content.opf", package)
        for name, data in files.items():
            archive.writestr(name, data)
    return path


def epub3_with_cover(path, cover_color=RED):
    manifest = ('<item id="fig" href="Images/figure1.png" media-type="image/png"/>'
                '<item id="front" href="Images/front.png" media-type="image/png" properties="cover-image"/>')
    return build_epub(path, opf(manifest), {"OEBPS/Images/figure1.png": image_bytes(BLUE),
                                            "OEBPS/Images/front.png": image_bytes(cover_color)})


class ImageEncodingTests(unittest.TestCase):
    def test_large_cover_is_downscaled_keeping_its_proportions(self):
        jpeg = encode_cover_jpeg(image_bytes(RED, (1600, 2400)))
        with Image.open(io.BytesIO(jpeg)) as image:
            self.assertEqual(image.format, "JPEG")
            self.assertEqual(image.size, (400, 600))

    def test_wide_image_is_not_squeezed_into_portrait(self):
        with Image.open(io.BytesIO(encode_cover_jpeg(image_bytes(RED, (1000, 500))))) as image:
            self.assertEqual(image.size, (400, 200))

    def test_small_cover_is_not_upscaled(self):
        with Image.open(io.BytesIO(encode_cover_jpeg(image_bytes(RED, (100, 150))))) as image:
            self.assertEqual(image.size, (100, 150))

    def test_transparent_png_is_flattened_without_changing_size(self):
        jpeg = encode_cover_jpeg(image_bytes((200, 30, 30, 0), (300, 300), mode="RGBA"))
        with Image.open(io.BytesIO(jpeg)) as image:
            self.assertEqual(image.mode, "RGB")
            self.assertEqual(image.size, (300, 300))

    def test_unusable_data_gives_no_cover(self):
        self.assertIsNone(encode_cover_jpeg(b"not an image"))
        self.assertIsNone(encode_cover_jpeg(image_bytes(RED, (10, 10))))  # icon-sized


class EpubCoverTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def test_epub3_cover_image_property_wins_over_other_images(self):
        jpeg = extract_epub_cover_jpeg(epub3_with_cover(self.root / "a.epub"))
        self.assertTrue(is_color(jpeg, RED))

    def test_epub2_meta_cover(self):
        manifest = ('<item id="fig" href="Images/figure.png" media-type="image/png"/>'
                    '<item id="art" href="Images/art.jpg" media-type="image/jpeg"/>')
        path = build_epub(self.root / "b.epub", opf(manifest, '<meta name="cover" content="art"/>'),
                          {"OEBPS/Images/figure.png": image_bytes(BLUE),
                           "OEBPS/Images/art.jpg": image_bytes(GREEN, fmt="JPEG")})
        self.assertTrue(is_color(extract_epub_cover_jpeg(path), GREEN))

    def test_guide_cover_page_with_relative_and_encoded_image_path(self):
        manifest = ('<item id="fig" href="Images/figure.png" media-type="image/png"/>'
                    '<item id="art" href="Images/Front%20Art.png" media-type="image/png"/>'
                    '<item id="cp" href="Text/title.xhtml" media-type="application/xhtml+xml"/>')
        guide = '<guide><reference type="cover" title="Cover" href="Text/title.xhtml"/></guide>'
        page = '<html xmlns="http://www.w3.org/1999/xhtml"><body><div><img src="../Images/Front%20Art.png" alt=""/></div></body></html>'
        path = build_epub(self.root / "c.epub", opf(manifest, guide=guide),
                          {"OEBPS/Images/figure.png": image_bytes(BLUE),
                           "OEBPS/Images/Front Art.png": image_bytes(RED),
                           "OEBPS/Text/title.xhtml": page})
        self.assertTrue(is_color(extract_epub_cover_jpeg(path), RED))

    def test_svg_wrapped_cover_page_referenced_by_meta(self):
        manifest = ('<item id="cp" href="cover-page.xhtml" media-type="application/xhtml+xml"/>'
                    '<item id="art" href="art.png" media-type="image/png"/>')
        page = ('<html xmlns="http://www.w3.org/1999/xhtml"><body><svg xmlns="http://www.w3.org/2000/svg" '
                'xmlns:xlink="http://www.w3.org/1999/xlink" viewBox="0 0 600 900">'
                '<image width="600" height="900" xlink:href="art.png"/></svg></body></html>')
        path = build_epub(self.root / "d.epub", opf(manifest, '<meta name="cover" content="cp"/>'),
                          {"OEBPS/cover-page.xhtml": page, "OEBPS/art.png": image_bytes(GREEN)})
        self.assertTrue(is_color(extract_epub_cover_jpeg(path), GREEN))

    def test_image_named_cover_is_used_but_discover_is_not(self):
        manifest = ('<item id="i1" href="discover.png" media-type="image/png"/>'
                    '<item id="i2" href="recovered.png" media-type="image/png"/>'
                    '<item id="i3" href="Images/cover.jpg" media-type="image/jpeg"/>')
        path = build_epub(self.root / "e.epub", opf(manifest),
                          {"OEBPS/discover.png": image_bytes(BLUE), "OEBPS/recovered.png": image_bytes(BLUE),
                           "OEBPS/Images/cover.jpg": image_bytes(RED, fmt="JPEG")})
        self.assertTrue(is_color(extract_epub_cover_jpeg(path), RED))

    def test_unreadable_cover_entry_falls_through_to_the_next_candidate(self):
        manifest = ('<item id="bad" href="broken.png" media-type="image/png" properties="cover-image"/>'
                    '<item id="ok" href="Images/cover.png" media-type="image/png"/>')
        path = build_epub(self.root / "f.epub", opf(manifest),
                          {"OEBPS/broken.png": b"garbage", "OEBPS/Images/cover.png": image_bytes(RED)})
        self.assertTrue(is_color(extract_epub_cover_jpeg(path), RED))

    def test_epub_without_a_cover_has_none(self):
        manifest = '<item id="fig" href="Images/figure1.png" media-type="image/png"/>'
        path = build_epub(self.root / "g.epub", opf(manifest), {"OEBPS/Images/figure1.png": image_bytes(BLUE)})
        self.assertIsNone(extract_epub_cover_jpeg(path))

    def test_corrupt_files_do_not_raise(self):
        broken = self.root / "h.epub"
        broken.write_bytes(os.urandom(2048))
        self.assertIsNone(extract_epub_cover_jpeg(broken))
        empty = build_epub(self.root / "i.epub", "<<<not xml", {})
        self.assertIsNone(extract_epub_cover_jpeg(empty))


class CoverStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.covers = self.root / "covers"
        self.epub = epub3_with_cover(self.root / "book.epub")
        self.calls = 0
        self._real = book_covers.extract_epub_cover_jpeg

        def counting(path):
            self.calls += 1
            return self._real(path)

        book_covers.extract_epub_cover_jpeg = counting

    def tearDown(self):
        book_covers.extract_epub_cover_jpeg = self._real
        self.temp.cleanup()

    def files(self):
        return sorted(p.name for p in self.covers.iterdir())

    def test_cover_is_built_once_and_still_there_after_a_restart(self):
        first = CoverStore(self.covers).get(self.epub, "key-1")
        self.assertTrue(is_color(first, RED))
        self.assertEqual(self.calls, 1)
        restarted = CoverStore(self.covers)           # new process, same data folder
        self.assertEqual(restarted.get(self.epub, "key-1"), first)
        self.assertEqual(restarted.get(self.epub, "key-1"), first)
        self.assertEqual(self.calls, 1)               # nothing was extracted again
        self.assertEqual(len([n for n in self.files() if n.endswith(".jpg")]), 1)

    def test_changed_book_gets_a_fresh_cover_in_the_same_file(self):
        store = CoverStore(self.covers)
        self.assertTrue(is_color(store.get(self.epub, "key-1"), RED))
        epub3_with_cover(self.epub, GREEN)
        stat = self.epub.stat()
        os.utime(self.epub, ns=(stat.st_atime_ns, stat.st_mtime_ns + 5_000_000_000))
        self.assertTrue(is_color(store.get(self.epub, "key-1"), GREEN))
        self.assertEqual(len([n for n in self.files() if n.endswith(".jpg")]), 1)

    def test_a_book_with_no_cover_is_remembered_not_retried(self):
        plain = build_epub(self.root / "plain.epub", opf(""), {})
        store = CoverStore(self.covers)
        self.assertIsNone(store.get(plain, "plain"))
        self.assertIsNone(CoverStore(self.covers).get(plain, "plain"))
        self.assertEqual(self.calls, 1)
        self.assertFalse([n for n in self.files() if n.endswith(".jpg")])

    def test_cover_stays_available_if_the_book_file_is_temporarily_missing(self):
        store = CoverStore(self.covers)
        first = store.get(self.epub, "key-1")
        hidden = self.epub.with_name("moved.epub")
        self.epub.rename(hidden)
        self.assertEqual(store.get(self.epub, "key-1"), first)

    def test_temporary_failures_are_not_remembered(self):
        attempts = []

        def flaky(path):
            attempts.append(path)
            if len(attempts) == 1:
                raise OSError("file is locked")
            return image_bytes(BLUE, (420, 595))

        pdf = self.root / "x.pdf"
        pdf.write_bytes(b"%PDF-1.4 placeholder")
        store = CoverStore(self.covers, render_pdf=flaky)
        self.assertIsNone(store.get(pdf, "pdf-1"))
        self.assertTrue(is_color(store.get(pdf, "pdf-1"), BLUE))
        self.assertEqual(len(attempts), 2)

    def test_files_without_a_cover_mechanism_get_none(self):
        text = self.root / "notes.txt"
        text.write_text("hello", encoding="utf-8")
        self.assertIsNone(CoverStore(self.covers).get(text, "txt-1"))


@unittest.skipIf(BACKEND_IMPORT_ERROR is not None, f"backend not importable: {BACKEND_IMPORT_ERROR}")
class BackendCoverTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        self.shared, self.own = root / "heshbil", root / "heshmat"
        self.shared.mkdir()
        self.own.mkdir()
        self.red_epub = epub3_with_cover(root / "red.epub", RED)
        manifest = '<item id="art" href="art.png" media-type="image/png"/>'
        self.green_epub = build_epub(root / "green.epub", opf(manifest, '<meta name="cover" content="art"/>'),
                                     {"OEBPS/art.png": image_bytes(GREEN)})
        self.pdf = root / "blue.pdf"
        Image.new("RGB", (600, 900), BLUE).save(self.pdf, "PDF", resolution=72.0)
        self.two_page_pdf = root / "two.pdf"
        first, second = Image.new("RGB", (600, 900), RED), Image.new("RGB", (600, 900), GREEN)
        first.save(self.two_page_pdf, "PDF", resolution=72.0, save_all=True, append_images=[second])
        self.text = root / "notes.txt"
        self.text.write_text("plain text", encoding="utf-8")
        self.recorded = root / "stored-cover.png"
        self.recorded.write_bytes(image_bytes(GREEN, (500, 750)))

        def entry(book_id, path, fmt, **extra):
            return {"id": book_id, "title": book_id, "author": "A", "path": str(path), "format": fmt,
                    "page_count": 1, "page": 0, "progress": 0, **extra}

        self.library = [
            entry("red-epub", self.red_epub, ".epub"),
            entry("green-epub", self.green_epub, ".epub"),
            entry("blue-pdf", self.pdf, ".pdf"),
            entry("two-pdf", self.two_page_pdf, ".pdf"),
            entry("plain-txt", self.text, ".txt"),
            entry("ghost", root / "missing.epub", ".epub"),
            entry("recorded", self.text, ".txt", cover=str(self.recorded)),
        ]
        self.library_file = self.shared / "library.json"
        self.library_file.write_text(json.dumps(self.library), encoding="utf-8")
        self.shared_bytes = self.library_file.read_bytes()
        self.backend = HeshmatBackend(self.shared, self.own)

    def tearDown(self):
        self.backend.shutdown()
        self.temp.cleanup()

    def cover(self, book_id, backend=None):
        result = (backend or self.backend).get_cover(book_id)
        self.assertTrue(result["ok"], result)
        if result["cover"] is None:
            return None
        prefix = "data:image/jpeg;base64,"
        self.assertTrue(result["cover"].startswith(prefix))
        return base64.b64decode(result["cover"][len(prefix):])

    def test_every_book_gets_its_own_real_cover(self):
        red, green, blue = self.cover("red-epub"), self.cover("green-epub"), self.cover("blue-pdf")
        self.assertTrue(is_color(red, RED))
        self.assertTrue(is_color(green, GREEN))
        self.assertTrue(is_color(blue, BLUE))
        self.assertEqual(len({red, green, blue}), 3)

    def test_pdf_cover_is_page_one_and_keeps_the_page_proportions(self):
        jpeg = self.cover("two-pdf")
        self.assertTrue(is_color(jpeg, RED), "page 1 (red) expected, not page 2 (green)")
        with Image.open(io.BytesIO(jpeg)) as image:
            self.assertAlmostEqual(image.width / image.height, 600 / 900, places=2)
            self.assertLessEqual(image.width, 400)
            self.assertLessEqual(image.height, 600)

    def test_books_without_a_cover_or_file_get_none(self):
        self.assertIsNone(self.cover("plain-txt"))
        self.assertIsNone(self.cover("ghost"))
        self.assertFalse(self.backend.get_cover("nope")["ok"])

    def test_a_cover_already_stored_on_the_library_entry_is_used(self):
        self.assertTrue(is_color(self.cover("recorded"), GREEN))

    def test_library_data_is_not_modified(self):
        for book_id in ("red-epub", "blue-pdf", "plain-txt", "ghost"):
            self.cover(book_id)
        self.assertEqual(self.library_file.read_bytes(), self.shared_bytes)
        self.assertFalse((self.own / "library.json").exists())
        self.assertFalse((self.own / "state.json").exists())
        stored = [p for p in (self.own / "covers").iterdir() if p.suffix == ".jpg"]
        self.assertEqual(len(stored), 2)   # only the EPUB and the PDF have covers to store

    def test_cover_cache_survives_a_restart_without_new_files(self):
        first = self.cover("red-epub")
        before = sorted(p.name for p in (self.own / "covers").iterdir())
        restarted = HeshmatBackend(self.shared, self.own)
        try:
            real = book_covers.extract_epub_cover_jpeg
            book_covers.extract_epub_cover_jpeg = lambda path: self.fail("cover was extracted again")
            try:
                self.assertEqual(self.cover("red-epub", restarted), first)
            finally:
                book_covers.extract_epub_cover_jpeg = real
        finally:
            restarted.shutdown()
        self.assertEqual(sorted(p.name for p in (self.own / "covers").iterdir()), before)

    def test_api_exposes_get_cover_to_the_ui(self):
        api = HeshmatApi(self.backend)
        self.assertTrue(api.get_cover("green-epub")["cover"].startswith("data:image/jpeg;base64,"))


if __name__ == "__main__":
    unittest.main()
