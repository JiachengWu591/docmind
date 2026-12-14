"""Images to PDF, and what is checked before a PDF is read. LibreOffice: test_parsing.py."""

from io import BytesIO
from pathlib import Path

import pypdfium2 as pdfium
import pytest
from PIL import Image

from app.models import FailureReason, FileKind
from ingest.convert import IngestError, count_slides, image_share, page_sizes, to_pdf
from tests.files import Page, make_pdf, make_pptx_shell


def convert(tmp_path: Path, image: Image.Image, kind: str, **options: object) -> Image.Image:
    """The image of the page made from an image, at the resolution OCR uses."""
    source, target = tmp_path / "in", tmp_path / "out.pdf"
    image.save(source, format=kind, **options)
    to_pdf(source, FileKind(kind.lower()), target, soffice="unused")
    page = pdfium.PdfDocument(target)[0]
    return page.render(scale=3).to_pil().convert("RGB")  # type: ignore[no-any-return]


@pytest.mark.parametrize(
    ("pixels", "points"),
    [
        ((4000, 3000), (4000 / 3, 1000)),  # a photo: OCR at 216 dpi sees every pixel
        ((1920, 1080), (842, 842 * 1080 / 1920)),  # a screenshot: as long as A4
        ((600, 400), (600, 400)),  # small: not enlarged
    ],
)
def test_page_size_of_an_image(
    tmp_path: Path, pixels: tuple[int, int], points: tuple[float, float]
) -> None:
    convert(tmp_path, Image.new("RGB", pixels, "white"), "PNG")
    [size] = page_sizes(tmp_path / "out.pdf", max_pages=1)
    assert (size.width, size.height) == pytest.approx(points, abs=0.01)


def test_no_pixel_is_lost(tmp_path: Path) -> None:
    noise = Image.effect_noise((3000, 2100), 120).convert("RGB")
    page = convert(tmp_path, noise, "PNG")
    assert page.size == noise.size
    assert page.tobytes() == noise.tobytes()


def test_a_photo_held_sideways_is_upright(tmp_path: Path) -> None:
    photo = Image.new("RGB", (3000, 2000), "white")
    photo.paste("black", (0, 0, 3000, 200))  # along the top edge of the stored image
    exif = Image.Exif()
    exif[0x0112] = 6  # to be shown turned by 90 degrees clockwise: the top becomes the right
    page = convert(tmp_path, photo, "JPEG", exif=exif)
    assert page.size == pytest.approx((2000, 3000), abs=1)
    assert page.getpixel((1950, 1500)) == (0, 0, 0)
    assert page.getpixel((50, 1500)) == (255, 255, 255)


@pytest.mark.parametrize("mode", ["RGBA", "LA", "P"])
def test_transparent_background_becomes_white(tmp_path: Path, mode: str) -> None:
    image = Image.new("RGBA", (600, 400), (0, 0, 0, 0)).convert(mode)
    options = {"transparency": image.getpixel((0, 0))} if mode == "P" else {}
    assert convert(tmp_path, image, "PNG", **options).getpixel((900, 600)) == (255, 255, 255)


def test_damaged_images(tmp_path: Path) -> None:
    buffer = BytesIO()
    Image.effect_noise((300, 300), 100).save(buffer, format="PNG")
    source = tmp_path / "in.png"
    source.write_bytes(buffer.getvalue()[:5000])
    with pytest.raises(IngestError, match=FailureReason.DAMAGED):
        to_pdf(source, FileKind.PNG, tmp_path / "out.pdf", soffice="unused")


def test_pages_as_displayed(tmp_path: Path) -> None:
    pdf = tmp_path / "x.pdf"
    pages = [Page(), Page(rotation=90), Page((400, 600), crop=(50, 40, 380, 560), rotation=270)]
    pdf.write_bytes(make_pdf(*pages))
    sizes = [(size.width, size.height) for size in page_sizes(pdf, max_pages=3)]
    assert sizes == [(595, 842), (842, 595), (520, 330)]
    with pytest.raises(IngestError, match=FailureReason.TOO_MANY_PAGES):
        page_sizes(pdf, max_pages=2)


def test_a_pdf_with_a_password() -> None:
    with pytest.raises(IngestError, match=FailureReason.ENCRYPTED):
        page_sizes(Path(__file__).parent / "data" / "password.pdf", max_pages=10)


def test_a_file_that_is_no_pdf(tmp_path: Path) -> None:
    pdf = tmp_path / "x.pdf"
    pdf.write_bytes(b"%PDF-1.7\nnothing")
    with pytest.raises(IngestError, match=FailureReason.DAMAGED):
        page_sizes(pdf, max_pages=10)


def test_count_slides(tmp_path: Path) -> None:
    pptx = tmp_path / "x.pptx"
    pptx.write_bytes(make_pptx_shell(slides=12))
    assert count_slides(pptx) == 12


def test_image_share(tmp_path: Path) -> None:
    to_pdf_input = tmp_path / "in.png"
    Image.new("RGB", (800, 600), "white").save(to_pdf_input)
    to_pdf(to_pdf_input, FileKind.PNG, tmp_path / "image.pdf", soffice="unused")
    (tmp_path / "text.pdf").write_bytes(make_pdf(Page(words=[("text", 50, 50, 12)])))
    assert image_share(pdfium.PdfDocument(tmp_path / "image.pdf")[0]) == pytest.approx(1)
    assert image_share(pdfium.PdfDocument(tmp_path / "text.pdf")[0]) == 0
