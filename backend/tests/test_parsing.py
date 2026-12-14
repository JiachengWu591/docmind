"""The real parser, the real LibreOffice and the model files, on small made-up documents.

Not part of the normal run. Needs the `ingest` extra, and on the development machine:

    MODELS_DIR=E:/models/docling SOFFICE=E:/LibreOffice/program/soffice.exe \
        uv run --extra ingest pytest -m parsing

In the worker's image both are where the defaults say.
"""

import os
import re
import shutil
import threading
import zipfile
from collections.abc import Callable, Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer
from io import BytesIO
from pathlib import Path
from typing import Any

import pypdfium2 as pdfium
import pytest
from PIL import Image, ImageDraw, ImageFont

from app.geometry import Region
from app.models import ChunkKind, FailureReason, FileKind, PageProblem, PageStatus
from ingest.convert import IngestError, page_sizes, to_pdf
from ingest.pipeline import Ingested, Pipeline
from tests.files import A4, SLIDE, Page, make_pdf

pytestmark = pytest.mark.parsing

DATA = Path(__file__).parent / "data"
SOFFICE = os.environ.get("SOFFICE", "soffice")


@pytest.fixture(scope="session")
def parser() -> Any:
    from ingest.parser import DoclingParser

    return DoclingParser(Path(os.environ.get("MODELS_DIR", "/models")), threads=4)


type Ingest = Callable[[bytes, FileKind], Ingested]


@pytest.fixture
def ingest(parser: Any, tmp_path: Path) -> Ingest:
    def run(content: bytes, kind: FileKind) -> Ingested:
        source = tmp_path / f"original.{kind.value}"
        source.write_bytes(content)
        pipeline = Pipeline(parser, describer=None, soffice=SOFFICE, max_pages=100)
        return pipeline.run(source, kind, tmp_path / "converted.pdf")

    return run


def all_text(result: Ingested) -> str:
    return "\n".join(chunk.text for chunk in result.chunks)


def dark_pixels(pdf: Path, region: Region, height: float) -> tuple[int, int]:
    """How many dark pixels of the page are inside a region, and how many there are."""
    image = pdfium.PdfDocument(pdf)[region.page - 1].render(scale=2).to_pil().convert("L")
    box = region.in_view(height, scale=2)
    inside = image.crop(
        (
            int(box.left) - 2,
            int(box.top) - 2,
            int(box.left + box.width) + 3,
            int(box.top + box.height) + 3,
        )
    )
    return sum(inside.histogram()[:128]), sum(image.histogram()[:128])


SENTENCE = "The quick brown fox jumps over the lazy dog"


@pytest.mark.parametrize(
    "page",
    [
        Page(A4),
        Page(A4, rotation=90),
        Page(A4, rotation=270, crop=(40, 60, 560, 800)),
        Page(A4, crop=(40, 60, 560, 800)),
        Page(SLIDE),
    ],
    ids=["plain", "rotated 90", "cropped and rotated 270", "cropped", "slide"],
)
def test_regions_are_where_the_text_is_seen(ingest: Ingest, tmp_path: Path, page: Page) -> None:
    page.words = [(SENTENCE, 60, 300, 18)]
    result = ingest(make_pdf(page), FileKind.PDF)
    [size] = page_sizes(tmp_path / "original.pdf", max_pages=1)
    [parsed] = [item.page for item in result.pages]
    assert (parsed.width, parsed.height) == pytest.approx((size.width, size.height), abs=1)
    regions = [region for chunk in result.chunks for region in chunk.regions]
    inside = sum(dark_pixels(tmp_path / "original.pdf", r, size.height)[0] for r in regions)
    _, everything = dark_pixels(tmp_path / "original.pdf", regions[0], size.height)
    assert inside >= 0.98 * everything
    # And not simply because a region covers the whole page.
    area = sum((r.x1 - r.x0) * (r.y1 - r.y0) for r in regions)
    assert area < 0.1 * size.width * size.height


def picture_of(text: str, size: tuple[int, int] = (1600, 1000)) -> Image.Image:
    image = Image.new("RGB", size, "white")
    font = ImageFont.load_default(size=44)
    ImageDraw.Draw(image).text((120, 400), text, fill="black", font=font)
    return image


def test_text_in_an_image_is_read(ingest: Ingest, tmp_path: Path) -> None:
    buffer = BytesIO()
    picture_of(SENTENCE).save(buffer, format="PNG")
    result = ingest(buffer.getvalue(), FileKind.PNG)
    assert SENTENCE in all_text(result)
    [page] = result.pages
    assert page.page.ocr is True
    [region] = [region for chunk in result.chunks for region in chunk.regions]
    inside, everything = dark_pixels(tmp_path / "converted.pdf", region, page.page.height)
    assert inside >= 0.98 * everything


def test_a_scanned_page_between_pages_of_text(ingest: Ingest, tmp_path: Path) -> None:
    """Read in three parts, and still one document with the pages in order."""
    text = make_pdf(Page(A4, [(SENTENCE, 60, 700, 14)]))
    image = tmp_path / "scan.png"
    picture_of("This page is only a picture", (1240, 1754)).save(image)
    to_pdf(image, FileKind.PNG, tmp_path / "scan.pdf", SOFFICE)
    document = pdfium.PdfDocument.new()
    for part in (text, tmp_path / "scan.pdf", text):
        document.import_pages(pdfium.PdfDocument(part))
    buffer = BytesIO()
    document.save(buffer)

    result = ingest(buffer.getvalue(), FileKind.PDF)
    assert [item.page.page for item in result.pages] == [1, 2, 3]
    assert [item.page.ocr for item in result.pages] == [False, True, False]
    assert [(chunk.text, chunk.regions[0].page) for chunk in result.chunks] == [
        (SENTENCE, 1),
        ("This page is only a picture", 2),
        (SENTENCE, 3),
    ]


def test_a_paragraph_and_a_table_over_several_pages(ingest: Ingest) -> None:
    """Chinese, which Docling does not join, and a table with its header printed on each page."""
    result = ingest((DATA / "continued.pdf").read_bytes(), FileKind.PDF)
    [paragraph] = [chunk for chunk in result.chunks if "岭回归在损失函数中" in chunk.text]
    assert "于是模型不会为了迁就训练集里的噪声而取很大的系数" in paragraph.text
    assert "这是本段的最后一句。" in paragraph.text
    assert {region.page for region in paragraph.regions} == {1, 2}

    [table] = [chunk for chunk in result.chunks if chunk.kind is ChunkKind.TABLE]
    assert {region.page for region in table.regions} == {2, 3, 4}
    rows = [line.split(" | ") for line in table.text.splitlines()[-31:]]
    assert rows == [
        ["名称", "误差", "得分"],
        *([f"方法 {n}", f"{n}.5", f"{90 - n}.0"] for n in range(1, 31)),
    ]


def test_an_empty_page_is_marked(ingest: Ingest) -> None:
    result = ingest(make_pdf(Page(A4), Page(A4, [(SENTENCE, 60, 700, 14)])), FileKind.PDF)
    assert [item.status for item in result.pages] == [PageStatus.EMPTY, PageStatus.OK]


def test_symbols_without_a_meaning_are_read_one_by_one(ingest: Ingest) -> None:
    """Ticks and crosses from a font that does not say what they are (DECISIONS D-017)."""
    result = ingest((DATA / "unmapped_symbols.pdf").read_bytes(), FileKind.PDF)
    [table] = [chunk for chunk in result.chunks if chunk.kind is ChunkKind.TABLE]
    # Not checked: that the caption is part of the table. The layout model decides that, and it
    # differs between Windows and Linux, which draw this PDF with different fonts.
    assert "Table 1: Which method needs which model." in all_text(result)
    rows = [line.split(" | ") for line in table.text.splitlines()[-4:]]
    assert rows == [
        ["Method", "Layout", "Tables", "Score"],
        ["First", "✓", "✗", "71.4"],
        ["Second", "✗", "✓", "78.9"],
        ["Third", "✓", "✓", "83.2"],
    ]
    assert result.pages[0].page.problems == frozenset()


def test_pages_the_parser_cannot_read(
    parser: Any, ingest: Ingest, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One page fails for good, another one only when it is read together with others."""
    read, asked = parser._read, []

    def broken(pdf: Path, part: Any) -> Any:
        asked.append((part.first, part.last))
        blocks, pages = read(pdf, part)
        bad = {2} if part.first == part.last else {2, 3}
        good = [block for block in blocks if block.first_page not in bad]
        return good, {page: value for page, value in pages.items() if page not in bad}

    monkeypatch.setattr(parser, "_read", broken)
    pages = [Page(A4, [(f"Words on page {number}", 60, 700, 14)]) for number in (1, 2, 3, 4)]
    result = ingest(make_pdf(*pages), FileKind.PDF)
    assert asked == [(1, 4), (2, 2), (3, 3)]
    assert [item.status.value for item in result.pages] == ["ok", "failed", "ok", "ok"]
    assert result.pages[1].page.problems == {PageProblem.PARSE_FAILED}
    assert [chunk.text for chunk in result.chunks] == [f"Words on page {n}" for n in (1, 3, 4)]


def test_everything_fails(parser: Any, ingest: Ingest, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(parser, "_read", lambda pdf, part: ([], {}))
    with pytest.raises(IngestError, match=FailureReason.NO_PAGE_READABLE):
        ingest(make_pdf(Page(), Page()), FileKind.PDF)


# --- PPTX ---------------------------------------------------------------------------------------


def edit_pptx(source: Path, edit: Callable[[str, bytes], bytes]) -> bytes:
    buffer = BytesIO()
    with zipfile.ZipFile(source) as old, zipfile.ZipFile(buffer, "w") as new:
        for name in old.namelist():
            new.writestr(name, edit(name, old.read(name)))
    return buffer.getvalue()


def test_slides(ingest: Ingest, tmp_path: Path) -> None:
    """Chinese text and a table. The text layer has the characters, and the glyphs exist."""
    result = ingest((DATA / "slides.pptx").read_bytes(), FileKind.PPTX)
    assert len(result.pages) == 2
    assert not any(item.page.ocr for item in result.pages)
    text = all_text(result)
    assert "正则化系数 λ 越大，模型越简单" in text
    [table] = [chunk for chunk in result.chunks if chunk.kind is ChunkKind.TABLE]
    assert table.table is not None
    assert (table.table["rows"], table.table["cols"]) == (4, 3)
    # Where a font lacks a character, all such characters look the same: an empty box.
    page = pdfium.PdfDocument(tmp_path / "converted.pdf")[0]
    textpage = page.get_textpage()
    image = page.render(scale=4).to_pil().convert("L")
    shapes = set()
    title = textpage.get_text_range().index("正则化")
    for index in range(title, title + 3):
        left, bottom, right, top = (value * 4 for value in textpage.get_charbox(index))
        shapes.add(image.crop((left, image.height - top, right, image.height - bottom)).tobytes())
    assert len(shapes) == 3


def test_hidden_slides_keep_their_number(ingest: Ingest) -> None:
    def hide_first(name: str, content: bytes) -> bytes:
        if name != "ppt/slides/slide1.xml":
            return content
        return re.sub(rb"<p:sld ", b'<p:sld show="0" ', content, count=1)

    result = ingest(edit_pptx(DATA / "slides.pptx", hide_first), FileKind.PPTX)
    assert len(result.pages) == 2
    assert "第 7 讲 正则化" in result.chunks[0].text
    assert result.chunks[0].regions[0].page == 1


@pytest.fixture
def web_server() -> Iterator[tuple[int, list[str]]]:
    requests: list[str] = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            requests.append(self.path)
            self.send_response(404)
            self.end_headers()

        do_HEAD = do_OPTIONS = do_PROPFIND = do_GET

        def log_message(self, *args: object) -> None:
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server.server_port, requests
    server.shutdown()


def test_slides_cannot_make_the_server_fetch_anything(
    web_server: tuple[int, list[str]], tmp_path: Path
) -> None:
    """A picture that is only a link, for example to a service inside the server's network."""
    port, requests = web_server
    link = (
        f'<Relationship Id="rId99" TargetMode="External" '
        f'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/image" '
        f'Target="http://127.0.0.1:{port}/secret.png"/>'
    ).encode()
    picture = (
        b'<p:pic><p:nvPicPr><p:cNvPr id="99" name="x"/><p:cNvPicPr/><p:nvPr/></p:nvPicPr>'
        b'<p:blipFill><a:blip r:link="rId99"/><a:stretch><a:fillRect/></a:stretch></p:blipFill>'
        b'<p:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="900000" cy="900000"/></a:xfrm>'
        b'<a:prstGeom prst="rect"><a:avLst/></a:prstGeom></p:spPr></p:pic>'
    )

    def add_link(name: str, content: bytes) -> bytes:
        if name == "ppt/slides/slide1.xml":
            return content.replace(b"</p:spTree>", picture + b"</p:spTree>")
        if name == "ppt/slides/_rels/slide1.xml.rels":
            return content.replace(b"</Relationships>", link + b"</Relationships>")
        return content

    source = tmp_path / "linked.pptx"
    source.write_bytes(edit_pptx(DATA / "slides.pptx", add_link))
    to_pdf(source, FileKind.PPTX, tmp_path / "out.pdf", SOFFICE)
    assert len(pdfium.PdfDocument(tmp_path / "out.pdf")) == 2
    assert requests == []


def test_a_pptx_that_libreoffice_cannot_open(ingest: Ingest) -> None:
    def break_slides(name: str, content: bytes) -> bytes:
        return content if name == "ppt/presentation.xml" else b"broken"

    with pytest.raises(IngestError, match=FailureReason.CONVERSION_FAILED):
        ingest(edit_pptx(DATA / "slides.pptx", break_slides), FileKind.PPTX)


def test_a_conversion_that_hangs_is_ended(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr("ingest.convert.SOFFICE_TIMEOUT_SECONDS", 0.2)
    source = tmp_path / "x.pptx"
    shutil.copy(DATA / "slides.pptx", source)
    with pytest.raises(IngestError, match=FailureReason.TIMEOUT):
        to_pdf(source, FileKind.PPTX, tmp_path / "out.pdf", SOFFICE)
