"""Small files made on the spot, so that no real document is needed in the tests."""

import ctypes
import zipfile
from dataclasses import dataclass, field
from io import BytesIO

import pypdfium2 as pdfium
import pypdfium2.raw as pdfium_c
from PIL import Image

A4 = (595.0, 842.0)
SLIDE = (720.0, 405.0)


@dataclass
class Page:
    """A page with words at given places, in the coordinates of the unrotated media box."""

    size: tuple[float, float] = A4
    # text, x, y of the baseline, font size
    words: list[tuple[str, float, float, float]] = field(default_factory=list)
    # x0, y0, x1, y1, filled black
    boxes: list[tuple[float, float, float, float]] = field(default_factory=list)
    rotation: int = 0
    crop: tuple[float, float, float, float] | None = None


def make_pdf(*pages: Page) -> bytes:
    pdf = pdfium.PdfDocument.new()
    for spec in pages or (Page(),):
        page = pdf.new_page(*spec.size)
        for text, x, y, size in spec.words:
            word = pdfium_c.FPDFPageObj_NewTextObj(pdf, b"Helvetica", ctypes.c_float(size))
            encoded = (text + "\0").encode("utf-16-le")
            units = (ctypes.c_ushort * (len(encoded) // 2)).from_buffer_copy(encoded)
            pdfium_c.FPDFText_SetText(word, units)
            pdfium_c.FPDFPageObj_Transform(word, 1, 0, 0, 1, x, y)
            pdfium_c.FPDFPage_InsertObject(page, word)
        for x0, y0, x1, y1 in spec.boxes:
            box = pdfium_c.FPDFPageObj_CreateNewRect(x0, y0, x1 - x0, y1 - y0)
            pdfium_c.FPDFPageObj_SetFillColor(box, 0, 0, 0, 255)
            pdfium_c.FPDFPath_SetDrawMode(box, pdfium_c.FPDF_FILLMODE_WINDING, False)
            pdfium_c.FPDFPage_InsertObject(page, box)
        page.gen_content()
        if spec.crop:
            page.set_cropbox(*spec.crop)
        if spec.rotation:
            page.set_rotation(spec.rotation)
    buffer = BytesIO()
    pdf.save(buffer)
    pdf.close()
    return buffer.getvalue()


def make_image(kind: str = "PNG", size: tuple[int, int] = (40, 30), mark: str = "") -> bytes:
    """A white image. `mark` makes two of them different files."""
    buffer = BytesIO()
    image = Image.new("RGB", size, "white")
    for index, letter in enumerate(mark.encode()):
        image.putpixel((index, 0), (letter, 0, 0))
    image.save(buffer, format=kind)
    return buffer.getvalue()


def make_pptx_shell(slides: int = 1) -> bytes:
    """Enough of a PPTX to be recognised as one. LibreOffice could not open it."""
    buffer = BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        ids = "".join(f'<p:sldId id="{256 + n}" r:id="rId{n}"/>' for n in range(slides))
        archive.writestr(
            "ppt/presentation.xml",
            f'<p:presentation><p:sldMasterIdLst><p:sldMasterId id="1"/></p:sldMasterIdLst>'
            f"<p:sldIdLst>{ids}</p:sldIdLst></p:presentation>",
        )
    return buffer.getvalue()
