"""What parsing produces and chunking consumes: the parts of a document in reading order.

These types do not depend on the parser, so everything after parsing is tested without it.
"""

import enum
from dataclasses import dataclass, field
from typing import Any

from app.geometry import Region
from app.models import PageProblem

# Characters that are written without spaces in between, for use inside [...] in a pattern:
# Chinese characters, Chinese punctuation, full-width forms.
CJK = r"\u3001-\u303f\u3400-\u9fff\uf900-\ufaff\uff00-\uff65"


class BlockKind(enum.Enum):
    HEADING = enum.auto()
    PARAGRAPH = enum.auto()
    LIST_ITEM = enum.auto()
    FORMULA = enum.auto()
    CODE = enum.auto()
    TABLE = enum.auto()
    FIGURE = enum.auto()
    MARGIN = enum.auto()  # page headers and footers


@dataclass(frozen=True)
class Cell:
    """A table cell. A merged cell appears once, at its top left position."""

    row: int
    col: int
    text: str
    rowspan: int = 1
    colspan: int = 1
    header: bool = False


@dataclass(frozen=True)
class Table:
    rows: int
    cols: int
    cells: tuple[Cell, ...]

    @property
    def header_rows(self) -> set[int]:
        return {cell.row for cell in self.cells if cell.header}

    def grid(self) -> list[list[str]]:
        """All rows in full: the text of a merged cell is repeated in every place it covers."""
        grid = [[""] * self.cols for _ in range(self.rows)]
        for cell in self.cells:
            for row in range(cell.row, min(cell.row + cell.rowspan, self.rows)):
                for col in range(cell.col, min(cell.col + cell.colspan, self.cols)):
                    grid[row][col] = cell.text
        return grid

    def to_json(self) -> dict[str, Any]:
        """What is stored with the chunk. Spans and the header flag are left out when trivial."""
        cells = []
        for cell in sorted(self.cells, key=lambda c: (c.row, c.col)):
            item: dict[str, Any] = {"row": cell.row, "col": cell.col, "text": cell.text}
            if cell.rowspan > 1:
                item["rowspan"] = cell.rowspan
            if cell.colspan > 1:
                item["colspan"] = cell.colspan
            if cell.header:
                item["header"] = True
            cells.append(item)
        return {"rows": self.rows, "cols": self.cols, "cells": cells}


@dataclass(frozen=True)
class Block:
    kind: BlockKind
    # For a figure: the text inside it, its axis labels for example. Empty for a table.
    text: str
    # More than one if the block continues in another column or on another page.
    regions: tuple[Region, ...]
    # Tables and figures. The caption has places of its own, above or below.
    caption: str = ""
    caption_regions: tuple[Region, ...] = ()
    table: Table | None = None
    # Figures: a description by a vision model, not words of the document.
    description: str = ""

    @property
    def first_page(self) -> int:
        return self.regions[0].page

    @property
    def last_page(self) -> int:
        return self.regions[-1].page


@dataclass(frozen=True)
class ParsedPage:
    page: int
    width: float
    height: float
    # Some of its text was read from the image.
    ocr: bool = False
    problems: frozenset[PageProblem] = frozenset()


@dataclass(frozen=True)
class Parsed:
    pages: tuple[ParsedPage, ...]
    blocks: tuple[Block, ...] = field(repr=False)  # document text: keep it out of any log
