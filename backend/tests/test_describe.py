"""Descriptions of pictures, with a fake in place of the vision model."""

from io import BytesIO
from pathlib import Path

import pytest
from PIL import Image

from app.geometry import Region
from app.models import PageProblem
from ingest.blocks import Block, BlockKind, ParsedPage
from ingest.describe import describe_figures, render
from tests.files import Page, make_pdf


class FakeDescriber:
    def __init__(self, answer: str | Exception) -> None:
        self.answer = answer
        self.seen: list[tuple[Image.Image, str]] = []

    def describe(self, png: bytes, caption: str) -> str:
        self.seen.append((Image.open(BytesIO(png)), caption))
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


def is_black(image: Image.Image) -> bool:
    """Apart from the outermost pixels, which may be half covered."""
    inner = image.convert("L").crop((2, 2, image.width - 2, image.height - 2))
    _, brightest = inner.getextrema()
    return bool(brightest == 0)


# A black box on a page of 400 x 600, and where it is on the page as displayed. Docling reports
# positions on the displayed page as well; tests/test_parsing.py checks that.
@pytest.mark.parametrize(
    ("page", "size", "region"),
    [
        (Page((400, 600)), (400, 600), (100, 500, 180, 540)),
        (Page((400, 600), rotation=90), (600, 400), (500, 220, 540, 300)),
        (Page((400, 600), rotation=180), (400, 600), (220, 60, 300, 100)),
        (Page((400, 600), crop=(50, 40, 380, 560)), (330, 520), (50, 460, 130, 500)),
        (Page((400, 600), crop=(50, 40, 380, 560), rotation=270), (520, 330), (20, 50, 60, 130)),
    ],
    ids=["plain", "rotated 90", "rotated 180", "cropped", "cropped and rotated 270"],
)
def test_a_region_is_cut_out_where_it_is_seen(
    tmp_path: Path, page: Page, size: tuple[int, int], region: tuple[int, int, int, int]
) -> None:
    page.boxes = [(100, 500, 180, 540)]
    pdf = tmp_path / "page.pdf"
    pdf.write_bytes(make_pdf(page))
    x0, y0, x1, y1 = region
    place = Region(page=1, x0=x0, y0=y0, x1=x1, y1=y1)
    parsed = ParsedPage(1, *size)
    image = Image.open(BytesIO(render(pdf, place, parsed)))
    assert is_black(image)
    moved = Region(page=1, x0=x0 + 5, y0=y0, x1=x1 + 5, y1=y1)
    assert not is_black(Image.open(BytesIO(render(pdf, moved, parsed))))


def figure(x1: float, y1: float) -> Block:
    region = Region(page=1, x0=0, y0=0, x1=x1, y1=y1)
    return Block(BlockKind.FIGURE, "axis", (region,), caption="Figure 1")


def test_figures_get_a_description(tmp_path: Path) -> None:
    pdf = tmp_path / "page.pdf"
    pdf.write_bytes(make_pdf(Page((200, 100))))
    pages = {1: ParsedPage(1, 200, 100)}
    text = Block(BlockKind.PARAGRAPH, "text", (Region(page=1, x0=0, y0=0, x1=200, y1=100),))
    describer = FakeDescriber(" A tree. \n")
    blocks, missing = describe_figures(
        pdf, [text, figure(100, 100), figure(5, 5)], pages, describer
    )
    assert [block.description for block in blocks] == ["", "A tree.", ""]
    assert missing == {}
    [(image, caption)] = describer.seen  # not for the tiny one
    assert caption == "Figure 1"
    assert abs(image.width - image.height) <= 1


@pytest.mark.parametrize("describer", [None, FakeDescriber(TimeoutError()), FakeDescriber("  ")])
def test_a_missing_description_is_reported(tmp_path: Path, describer: FakeDescriber | None) -> None:
    pdf = tmp_path / "page.pdf"
    pdf.write_bytes(make_pdf(Page((200, 100))))
    pages = {1: ParsedPage(1, 200, 100)}
    blocks, missing = describe_figures(pdf, [figure(100, 100)], pages, describer)
    assert blocks == [figure(100, 100)], "the rest of the figure stays"
    assert missing == {1: PageProblem.FIGURE_NOT_DESCRIBED}
