"""Blocks -> chunks, the units of search and citation.

- A table is one chunk, however long. A figure is one chunk: caption and inner text. What a vision
  model wrote about it stays apart, in `description`, and is never mixed into `text`.
- Text is cut at headings, at page ends and at MAX_CHARS, never inside a paragraph. A paragraph
  that runs over a page end stays whole, and the chunk then has regions on both pages.
- A heading stays with what follows it, also over a page end, but not from slide to slide.
"""

import re
from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass, field
from itertools import groupby
from typing import Any

from app.geometry import Region
from app.models import ChunkKind
from ingest.blocks import Block, BlockKind, Table

# Provisional: P3 compares sizes on the dev questions.
MAX_CHARS = 800

_PAGE_NUMBER = re.compile(
    r"(第\s*)?[-–—\s]*(\d+|[ivxlcdm]+)(\s*(/|of|共)\s*\d+)?[-–—\s]*(页)?",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class ChunkDraft:
    kind: ChunkKind
    text: str
    regions: tuple[Region, ...]
    # The heading it stands under, unless that is the start of `text`.
    heading: str | None = None
    table: dict[str, Any] | None = None
    # Figures only: generated, not words of the document.
    description: str | None = None


@dataclass
class _Open:
    """The text chunk being filled."""

    blocks: list[Block] = field(default_factory=list)
    heading: str | None = None

    @property
    def chars(self) -> int:
        return sum(len(block.text) + 1 for block in self.blocks)

    @property
    def only_headings(self) -> bool:
        return all(block.kind is BlockKind.HEADING for block in self.blocks)


def build_chunks(blocks: Sequence[Block], slides: Collection[int] = ()) -> list[ChunkDraft]:
    """`slides` are the pages that stand alone: wider than high."""
    chunks: list[ChunkDraft] = []
    current = _Open()
    heading: str | None = None  # the last one seen

    def close() -> None:
        nonlocal current
        if current.blocks:
            chunks.append(
                ChunkDraft(
                    kind=ChunkKind.TEXT,
                    text="\n".join(block.text for block in current.blocks),
                    regions=_regions(current.blocks),
                    heading=current.heading,
                )
            )
        current = _Open(heading=heading)

    for block in _without_repeated_margins(_titles_first(blocks, slides)):
        if current.blocks and current.blocks[-1].last_page != block.first_page:
            if block.first_page in slides:
                close()
        if block.kind in (BlockKind.TABLE, BlockKind.FIGURE):
            text = _text_of(block)
            if not text and not block.description:
                continue  # a picture without any words; its page says so
            # Headings directly above go into the chunk, otherwise they would stand alone.
            above = current.blocks if current.only_headings else []
            if above:
                current = _Open(heading=current.heading)
            else:
                close()
            chunks.append(
                ChunkDraft(
                    kind=ChunkKind.TABLE if block.table else ChunkKind.FIGURE,
                    text="\n".join(part for part in (*(b.text for b in above), text) if part),
                    regions=_regions([*above, block]),
                    heading=current.heading,
                    table=block.table.to_json() if block.table else None,
                    description=block.description or None,
                )
            )
            current.heading = heading
            continue

        is_heading = block.kind is BlockKind.HEADING
        if current.blocks and not current.only_headings:
            new_page = block.first_page != current.blocks[-1].last_page
            if is_heading or new_page or current.chars + len(block.text) > MAX_CHARS:
                close()
        if is_heading:
            if not current.blocks:
                current.heading = None  # it is in the text
            heading = block.text
        current.blocks.append(block)
    close()
    return chunks


def _titles_first(blocks: Sequence[Block], slides: Collection[int]) -> list[Block]:
    """The title of a slide, the heading above everything else, goes before the rest of it.

    The parser puts about one in fifteen somewhere else, often last.
    """
    result: list[Block] = []
    for page, group in groupby(blocks, key=lambda block: block.first_page):
        part = list(group)
        headings = [block for block in part if block.kind is BlockKind.HEADING]
        if page in slides and headings:
            title = max(headings, key=lambda block: block.regions[0].y1)
            rest = [block for block in part if block is not title]
            below = [b.regions[0].y1 for b in rest if b.kind is not BlockKind.MARGIN]
            bottom = title.regions[0].y0
            height = title.regions[0].y1 - bottom
            if all(top <= bottom + 0.5 * height for top in below):
                part = [title, *rest]
        result += part
    return result


def table_text(table: Table) -> str:
    """One line per row, cells separated by bars.

    A cell merged over several rows is repeated in each, so that every row makes sense alone. One
    merged over several columns is repeated only in header rows, where it names the columns.
    """
    starts = {(cell.row, cell.col): cell.colspan for cell in table.cells}
    lines = []
    for number, row in enumerate(table.grid()):
        texts, col = [], 0
        while col < table.cols:
            texts.append(row[col])
            col += 1 if number in table.header_rows else starts.get((number, col), 1)
        lines.append(" | ".join(texts))
    return "\n".join(lines)


def _text_of(block: Block) -> str:
    body = table_text(block.table) if block.table else block.text
    return "\n".join(part for part in (block.caption, body) if part)


def _regions(blocks: Iterable[Block]) -> tuple[Region, ...]:
    return tuple(region for block in blocks for region in (*block.regions, *block.caption_regions))


def _without_repeated_margins(blocks: Iterable[Block]) -> Iterable[Block]:
    """Drop page numbers, and headers and footers that were already there on an earlier page.

    The first one stays: the parser sometimes takes the last lines of a title page for a footer.
    """
    seen = set()
    for block in blocks:
        if block.kind is BlockKind.MARGIN:
            key = re.sub(r"[\d\s]+", "", block.text)
            if key in seen or _PAGE_NUMBER.fullmatch(block.text):
                continue
            seen.add(key)
        yield block
