"""Words for pictures (DECISIONS D-014). Which service writes them can be exchanged."""

import logging
from collections.abc import Mapping, Sequence
from dataclasses import replace
from io import BytesIO
from pathlib import Path
from typing import Protocol

import pypdfium2 as pdfium

from app.geometry import Region
from app.models import PageProblem
from ingest.blocks import Block, BlockKind, ParsedPage

log = logging.getLogger(__name__)

# Smaller pictures are icons and logos: share of the page area. Provisional, see P2 part 3.
MIN_PAGE_SHARE = 0.02
MAX_PIXELS = 1536
MAX_SCALE = 3.0  # 216 dpi


class Describer(Protocol):
    """A vision model. Implementations raise any exception when they have no description."""

    def describe(self, png: bytes, caption: str) -> str: ...


def describe_figures(
    pdf: Path,
    blocks: Sequence[Block],
    pages: Mapping[int, ParsedPage],
    describer: Describer | None,
) -> tuple[list[Block], dict[int, PageProblem]]:
    """Add descriptions to the figures. Also returns the pages on which one is missing."""
    described, missing = [], {}
    for block in blocks:
        if block.kind is BlockKind.FIGURE and _is_large(block.regions[0], pages):
            region = block.regions[0]
            description = ""
            if describer is not None:
                try:
                    png = render(pdf, region, pages[region.page])
                    description = describer.describe(png, block.caption).strip()
                except Exception as exc:  # one picture must not cost the whole document
                    log.warning("no description for a figure: %s", type(exc).__name__)
            if description:
                block = replace(block, description=description)
            else:
                missing[region.page] = PageProblem.FIGURE_NOT_DESCRIBED
        described.append(block)
    return described, missing


def render(pdf: Path, region: Region, page: ParsedPage) -> bytes:
    """A region of a page as a PNG image."""
    width, height = region.x1 - region.x0, region.y1 - region.y0
    scale = min(MAX_SCALE, MAX_PIXELS / max(width, height))
    box = region.in_view(page.height, scale)
    document = pdfium.PdfDocument(pdf)
    try:
        image = document[region.page - 1].render(scale=scale).to_pil()
    finally:
        document.close()
    crop = image.crop(
        (
            int(box.left),
            int(box.top),
            min(round(box.left + box.width) + 1, image.width),
            min(round(box.top + box.height) + 1, image.height),
        )
    )
    buffer = BytesIO()
    crop.convert("RGB").save(buffer, format="PNG")
    return buffer.getvalue()


def _is_large(region: Region, pages: Mapping[int, ParsedPage]) -> bool:
    page = pages[region.page]
    area = (region.x1 - region.x0) * (region.y1 - region.y0)
    return area >= MIN_PAGE_SHARE * page.width * page.height
