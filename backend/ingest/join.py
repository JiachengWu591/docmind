"""Paragraphs and tables that continue on the next page become one block with several regions.

Docling joins most English paragraphs itself. It joins neither Chinese ones nor tables.
"""

import re
from collections.abc import Mapping, Sequence
from dataclasses import replace

from ingest.blocks import CJK, Block, BlockKind, ParsedPage, Table

# Shares of the page width by which edges may differ and still count as the same column.
_SAME_EDGE = 0.05
_SENTENCE_END = re.compile(r"[.!?。！？:：;；…][\"'”’」』)）\]】]*$")
# What the rest of a sentence can start with. An upper case letter may as well start a new one.
_RUNS_ON = re.compile(rf"[a-z{CJK}”]")
_CONTINUED = re.compile(r"续|接上|continued|cont\.?['’]?d", re.IGNORECASE)
_TEXT_KINDS = {BlockKind.PARAGRAPH, BlockKind.LIST_ITEM}
_FLOATING = {BlockKind.MARGIN, BlockKind.FIGURE, BlockKind.TABLE}


def join_across_pages(blocks: Sequence[Block], pages: Mapping[int, ParsedPage]) -> list[Block]:
    right_edges: dict[int, float] = {}
    for block in blocks:
        if block.kind in _TEXT_KINDS:
            for region in block.regions:
                right_edges[region.page] = max(right_edges.get(region.page, 0), region.x1)

    joined: list[Block] = []
    for block in blocks:
        before = _previous(joined, block)
        if before is not None:
            previous = joined[before]
            if block.kind is BlockKind.TABLE:
                if (whole := _join_tables(previous, block, pages)) is not None:
                    joined[before] = whole
                    continue
            elif _runs_on(previous, block, pages, right_edges):
                joined[before] = replace(
                    previous,
                    text=_join_text(previous.text, block.text),
                    regions=previous.regions + block.regions,
                )
                continue
        joined.append(block)
    return joined


def _previous(blocks: Sequence[Block], block: Block) -> int | None:
    """The block that `block` would continue, if that one ends on the page before.

    Headers and footers in between do not matter. A figure or table may also stand between the
    halves of a paragraph, but nothing may stand between the halves of a table.
    """
    skip = {BlockKind.MARGIN} if block.kind is BlockKind.TABLE else _FLOATING
    for index in range(len(blocks) - 1, -1, -1):
        if blocks[index].kind not in skip:
            return index if blocks[index].last_page == block.first_page - 1 else None
    return None


def _runs_on(
    first: Block,
    second: Block,
    pages: Mapping[int, ParsedPage],
    right_edges: Mapping[int, float],
) -> bool:
    if first.kind not in _TEXT_KINDS or second.kind is not BlockKind.PARAGRAPH:
        return False
    end, start = first.regions[-1], second.regions[0]
    page, next_page = pages[end.page], pages[start.page]
    if page.width > page.height or next_page.width > next_page.height:
        return False  # slides
    tolerance = _SAME_EDGE * page.width
    return (
        not _SENTENCE_END.search(first.text)
        and _RUNS_ON.match(second.text) is not None
        and abs(end.x0 - start.x0) <= tolerance
        # The last line is full. A short line ends on purpose: a label, or an unmarked heading.
        and end.x1 >= right_edges[end.page] - tolerance
    )


def _join_text(first: str, second: str) -> str:
    if re.search(rf"[{CJK}]$", first) or re.match(rf"[{CJK}]", second):
        return first + second
    if re.search(r"[A-Za-z]-$", first):
        return first[:-1] + second
    return f"{first} {second}"


def _join_tables(first: Block, second: Block, pages: Mapping[int, ParsedPage]) -> Block | None:
    top, bottom = first.table, second.table
    if top is None or bottom is None or top.cols != bottom.cols:
        return None
    if second.caption and not _CONTINUED.search(second.caption):
        return None  # a table of its own
    end, start = first.regions[-1], second.regions[0]
    page, next_page = pages[end.page], pages[start.page]
    tolerance = _SAME_EDGE * page.width
    if (
        abs(end.x0 - start.x0) > tolerance
        or abs(end.x1 - start.x1) > tolerance
        or end.y0 > page.height * 0.3
        or start.y1 < next_page.height * 0.7
    ):
        return None

    # A header printed again on the second page is not a row of the table.
    repeated = 0
    for row, again in zip(top.grid(), bottom.grid(), strict=False):
        if row != again:
            break
        repeated += 1
    shift = top.rows - repeated
    rest = tuple(
        # The model takes the first row on a page for a header, whatever it is.
        replace(cell, row=cell.row + shift, header=False)
        for cell in bottom.cells
        if cell.row >= repeated
    )
    table = Table(rows=shift + bottom.rows, cols=top.cols, cells=top.cells + rest)
    return replace(first, table=table, regions=first.regions + second.regions)
