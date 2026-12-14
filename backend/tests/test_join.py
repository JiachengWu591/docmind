"""Paragraphs and tables that continue on the next page."""

from dataclasses import replace

import pytest

from app.geometry import Region
from ingest.blocks import Block, BlockKind, Cell, ParsedPage, Table
from ingest.join import join_across_pages

A4 = {page: ParsedPage(page, 600, 800) for page in (1, 2, 3)}
SLIDES = {page: ParsedPage(page, 800, 600) for page in (1, 2, 3)}

BOTTOM = (60, 70, 540, 130)
TOP = (60, 700, 540, 740)


type Box = tuple[float, float, float, float]


def region(page: int, box: Box) -> Region:
    x0, y0, x1, y1 = box
    return Region(page=page, x0=x0, y0=y0, x1=x1, y1=y1)


def block(text: str, page: int, kind: BlockKind = BlockKind.PARAGRAPH, box: Box = BOTTOM) -> Block:
    return Block(kind, text, (region(page, box),))


def footer(page: int) -> Block:
    return block(str(page), page, BlockKind.MARGIN, box=(290, 20, 310, 30))


def texts(blocks: list[Block]) -> list[str]:
    return [b.text for b in blocks if b.kind is not BlockKind.MARGIN]


@pytest.mark.parametrize(
    ("first", "second", "joined"),
    [
        ("在训练集上表现好,", "在新数据上表现差。", "在训练集上表现好,在新数据上表现差。"),
        ("没有写完就到了页", "末,接着写。", "没有写完就到了页末,接着写。"),
        ("the images", "are normalised.", "the images are normalised."),
        ("a regu-", "larised model", "a regularised model"),
    ],
)
def test_a_paragraph_that_runs_on(first: str, second: str, joined: str) -> None:
    blocks = [block(first, 1), footer(1), block(second, 2, box=TOP), footer(2)]
    result = join_across_pages(blocks, A4)
    assert texts(result) == [joined]
    assert [region.page for region in result[0].regions] == [1, 2]


def test_three_pages() -> None:
    blocks = [block("甲", 1), block("乙", 2), block("丙", 3)]
    [whole] = join_across_pages(blocks, A4)
    assert whole.text == "甲乙丙"
    assert [region.page for region in whole.regions] == [1, 2, 3]


def test_a_figure_may_stand_in_between() -> None:
    figure = block("", 2, BlockKind.FIGURE, box=TOP)
    result = join_across_pages([block("甲", 1), figure, block("乙", 2)], A4)
    assert texts(result) == ["甲乙", ""]


@pytest.mark.parametrize(
    ("first", "second"),
    [
        (block("写完了。", 1), block("新的一段", 2, box=TOP)),
        (block("it ended here.\"", 1), block("next", 2, box=TOP)),
        (block("no stop", 1), block("Another sentence", 2, box=TOP)),
        (block("没有句号", 1), block("标题", 2, BlockKind.HEADING, box=TOP)),
        (block("没有句号", 1), block("- 一条", 2, BlockKind.LIST_ITEM, box=TOP)),
        (block("短行", 1, box=(60, 70, 200, 80)), block("下一段", 2, box=TOP)),
        (block("左栏", 1), block("右边", 2, box=(300, 700, 540, 740))),
        (block("隔了一页", 1), block("不是接着的", 3, box=TOP)),
    ],
    ids=["stop", "stop and quote", "capital", "heading", "list", "short line", "column", "gap"],
)  # fmt: skip
def test_paragraphs_that_stay_apart(first: Block, second: Block) -> None:
    full_line = block("这一行写满了。", 1, box=(60, 300, 540, 320))
    blocks = [full_line, first, second]
    assert join_across_pages(blocks, A4) == blocks


def test_slides_do_not_run_on() -> None:
    blocks = [block("没有句号", 1), block("下一张", 2, box=TOP)]
    assert join_across_pages(blocks, SLIDES) == blocks


def table(page: int, *rows: list[str], box: Box, caption: str = "") -> Block:
    cells = tuple(
        Cell(r, c, text, header=r == 0) for r, row in enumerate(rows) for c, text in enumerate(row)
    )
    content = Table(len(rows), len(rows[0]), cells)
    return Block(BlockKind.TABLE, "", (region(page, box),), caption=caption, table=content)


LOWER = (60, 70, 540, 400)
UPPER = (60, 500, 540, 740)


@pytest.mark.parametrize("repeated_header", [False, True])
def test_a_table_over_two_pages(repeated_header: bool) -> None:
    header = [["模型", "分数"]] if repeated_header else []
    first = table(1, ["模型", "分数"], ["A", "1"], ["B", "2"], caption="表 1", box=LOWER)
    second = table(2, *header, ["C", "3"], ["D", "4"], box=UPPER)
    [whole] = [
        b for b in join_across_pages([first, footer(1), second], A4) if b.kind is BlockKind.TABLE
    ]
    assert whole.table is not None
    assert whole.table.grid() == [["模型", "分数"], ["A", "1"], ["B", "2"], ["C", "3"], ["D", "4"]]
    assert whole.table.header_rows == {0}
    assert whole.caption == "表 1"
    assert [region.page for region in whole.regions] == [1, 2]


def test_merged_cells_move_along() -> None:
    first = table(1, ["a", "b"], ["1", "2"], box=LOWER)
    second = table(2, ["", ""], ["", ""], box=UPPER)
    merged = Table(2, 2, (Cell(0, 0, "x", rowspan=2), Cell(0, 1, "y"), Cell(1, 1, "z")))
    [whole] = join_across_pages([first, replace(second, table=merged)], A4)
    assert whole.table is not None
    assert whole.table.grid()[2:] == [["x", "y"], ["x", "z"]]


@pytest.mark.parametrize(
    "second",
    [
        table(2, ["x", "y", "z"], box=UPPER),
        table(2, ["x", "y"], caption="表 2", box=UPPER),
        table(2, ["x", "y"], box=(60, 500, 300, 740)),
        table(2, ["x", "y"], box=(60, 100, 540, 300)),
        table(3, ["x", "y"], box=UPPER),
    ],
    ids=["other columns", "own caption", "other width", "not at the top", "gap"],
)
def test_tables_that_stay_apart(second: Block) -> None:
    blocks = [table(1, ["a", "b"], ["1", "2"], box=LOWER), second]
    assert join_across_pages(blocks, A4) == blocks


def test_text_between_two_tables_keeps_them_apart() -> None:
    blocks = [
        table(1, ["a", "b"], box=LOWER),
        block("写完了。", 1),
        table(2, ["x", "y"], box=UPPER),
    ]
    assert join_across_pages(blocks, A4) == blocks
