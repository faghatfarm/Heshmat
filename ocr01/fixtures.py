"""Small, deterministic print masters. Raster copies contain NO text layer."""
from contextlib import contextmanager
from pathlib import Path
import tempfile

import pymupdf as fitz

BODY = [
    "One Million readers visit the town library every year.",
    "They come early to find a quiet place near the windows.",
    "People bring their friends to share a good story.",
    "The morning light makes every page easy to read.",
    "After lunch the children gather in the garden.",
    "Several families sit together under the old trees.",
    "Everyone listens as the teacher opens a new book.",
    "Before sunset they walk home along the river.",
]
LEFT = ["Amber birds fly over the lake.", "Bright stars shine at night.",
        "Copper leaves cover the road.", "Deep water moves slowly.",
        "Early trains leave the city.", "Forest paths lead north."]
RIGHT = ["Garden lamps light the path.", "Happy children play outside.",
         "Island boats return at noon.", "Jasmine grows near the gate.",
         "Kind people share their food.", "Little dogs run in the park."]
SHORT = "One Million readers enjoy a good book every day."
SPLIT = ["After a long journey we felt an emo-", "tional connection to this well-",
         "known village beside the river.", "Our friends soon came to visit us."]
PERSIAN = ["امروز برای خواندن کتاب به کتابخانه رفتم.", "کنار پنجره نشستم و چند صفحه خواندم.",
           "دوستم یک داستان تازه برای من آورد.", "بعد از ظهر با هم به خانه برگشتیم."]
NAMES = ["body", "short", "blank", "columns", "hyphens", "underline", "dark", "persian"]
EXPECTED = [" ".join(BODY), SHORT, "", " ".join(LEFT + RIGHT),
            " ".join(SPLIT), " ".join(BODY), " ".join(BODY), " ".join(PERSIAN)]


def make_books(folder):
    folder = Path(folder)
    native, scan = folder / "print.pdf", folder / "scan.pdf"
    with fitz.open() as master, fitz.open() as raster:
        for index, name in enumerate(NAMES):
            w, h = (540, 648) if name == "columns" else (432, 576)
            page = master.new_page(width=w, height=h)
            if name == "dark":
                page.draw_rect(page.rect, fill=(0, 0, 0))
            if name == "persian":
                for i, line in enumerate(PERSIAN):
                    spare, scale = page.insert_htmlbox(
                        fitz.Rect(24, 40 + i * 44, w - 24, 82 + i * 44),
                        '<div dir="rtl" style="text-align:right;font-size:16pt">' + line + '</div>')
                    if spare < 0 or scale < .99:
                        raise ValueError("Persian print master did not fit")
            elif name == "columns":
                for i, pair in enumerate(zip(LEFT, RIGHT)):
                    for x, line in zip((25, 300), pair):
                        page.insert_text((x, 65 + 19*i), line, fontsize=13)
            elif name != "blank":
                lines = [SHORT] if name == "short" else SPLIT if name == "hyphens" else BODY
                for i, line in enumerate(lines):
                    y = 54 + i*18 + (25 if i >= 4 else 0)
                    page.insert_text((32, y), line, fontsize=13, color=(1, 1, 1) if name == "dark" else (0, 0, 0))
                    if name == "underline" and i < 2:
                        page.draw_line((32, y+1.5), (32+fitz.get_text_length(line, fontsize=13), y+1.5), width=.65)
            pix = page.get_pixmap(matrix=fitz.Matrix(3, 3), colorspace=fitz.csGRAY)
            target = raster.new_page(width=w, height=h)
            target.insert_image(target.rect, pixmap=pix)
        master.save(native, deflate=True)
        raster.save(scan, deflate=True)
    with fitz.open(scan) as doc:
        if any(page.get_text().strip() for page in doc):
            raise ValueError("Unexpected text layer in the OCR fixtures")
    return native, scan


def reference_box(native, token, index=0):
    """Independent expected location in PDF coordinates before rasterization."""
    with fitz.open(native) as doc:
        p = doc[index]
        item, = [word for word in p.get_text("words") if word[4] == token]
        return tuple(v / size for v, size in zip(item[:4], [p.rect.width, p.rect.height]*2))


def close_box(actual, expected, tolerance=.015):
    return (len(actual) == 4 and 0 <= actual[0] < actual[2] <= 1 and
            0 <= actual[1] < actual[3] <= 1 and
            all(abs(a-b) <= tolerance for a, b in zip(actual, expected)))


@contextmanager
def open_book(path, engine="tesseract", language="eng", command="", tessdata=None):
    """Real services backed by disposable files, with no user library or state."""
    from backend import HeshmatBackend
    from ocr_service import OcrService
    with tempfile.TemporaryDirectory(prefix="ocr01_book_") as tmp:
        base = Path(tmp)
        backend = HeshmatBackend(base/"old", base/"new")
        service = OcrService(backend)
        try:
            backend._pdf_service.open(path)
            backend._open_book_id = "fixture"
            backend._open_book = {"id": "fixture", "title": "Sample", "path": str(path)}
            service.write_settings({"auto_ocr": False, "ocr_language": language, "ocr_engine": engine,
                                    "tesseract_cmd": command})
            if tessdata:
                service.tessdata_dir = Path(tessdata)
            service.attach_book(backend._open_book)
            yield backend, service
        finally:
            service.shutdown()
            backend.close_book()
