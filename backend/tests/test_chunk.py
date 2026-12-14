"""How blocks become chunks."""

import pytest

from app.geometry import Region
from app.models import ChunkKind
from ingest.blocks import Block, BlockKind, Cell, Table
from ingest.chunk import MAX_CHARS, ChunkDraft, build_chunks, table_text


def region(page: int, line: int = 0) -> Region:
    return Region(page=page, x0=0, y0=line, x1=100, y1=line + 1)


def block(text: str, page: int = 1, kind: BlockKind = BlockKind.PARAGRAPH, line: int = 0) -> Block:
    return Block(kind, text, (region(page, line),))


def heading(text: str, page: int = 1) -> Block:
    return block(text, page, BlockKind.HEADING)


def brief(chunks: list[ChunkDraft]) -> list[tuple[str, str | None]]:
    return [(chunk.text, chunk.heading) for chunk in chunks]


def test_headings_start_a_chunk() -> None:
    blocks = [
        block("前言"),
        heading("1 方法"),
        block("一"),
        block("二"),
        heading("2 结果"),
        block("三"),
    ]
    assert brief(build_chunks(blocks)) == [
        ("前言", None),
        ("1 方法\n一\n二", None),
        ("2 结果\n三", None),
    ]


def test_headings_in_a_row_stay_together() -> None:
    blocks = [heading("第一章"), heading("1.1 定义", page=2), block("正文", page=2)]
    [chunk] = build_chunks(blocks)
    assert chunk.text == "第一章\n1.1 定义\n正文"
    assert [r.page for r in chunk.regions] == [1, 2, 2]


def test_a_new_page_starts_a_chunk_and_keeps_the_heading() -> None:
    blocks = [heading("标题"), block("第一页"), block("第二页", page=2)]
    assert brief(build_chunks(blocks)) == [("标题\n第一页", None), ("第二页", "标题")]


def test_a_paragraph_over_two_pages_is_not_cut() -> None:
    whole = Block(BlockKind.PARAGRAPH, "跨页的一段", (region(1), region(2)))
    chunks = build_chunks([block("前一段"), whole, block("同一页的下一段", page=2)])
    assert brief(chunks) == [("前一段\n跨页的一段\n同一页的下一段", None)]
    assert [r.page for r in chunks[0].regions] == [1, 1, 2, 2]


def test_long_sections_are_cut_between_paragraphs() -> None:
    part = "字" * (MAX_CHARS // 2)
    chunks = build_chunks([heading("标题"), block(part), block(part), block(part)])
    assert [len(c.text) for c in chunks] == [3 + len(part), len(part), len(part)]
    assert [c.heading for c in chunks] == [None, "标题", "标题"]
    # Never inside a paragraph, however long.
    [long] = build_chunks([block("字" * 5 * MAX_CHARS)])
    assert len(long.text) == 5 * MAX_CHARS


TABLE = Table(
    2, 2, (Cell(0, 0, "a", header=True), Cell(0, 1, "b"), Cell(1, 0, "1"), Cell(1, 1, "2"))
)


def test_a_table_is_one_chunk_with_its_structure() -> None:
    table = Block(BlockKind.TABLE, "", (region(1), region(2)), caption="表 1", table=TABLE)
    chunks = build_chunks([heading("结果"), block("见下表"), table, block("之后", page=2)])
    assert [chunk.kind for chunk in chunks] == [ChunkKind.TEXT, ChunkKind.TABLE, ChunkKind.TEXT]
    assert brief(chunks) == [
        ("结果\n见下表", None),
        ("表 1\na | b\n1 | 2", "结果"),
        ("之后", "结果"),
    ]
    assert chunks[1].regions == (region(1), region(2))
    assert chunks[1].table == {
        "rows": 2,
        "cols": 2,
        "cells": [
            {"row": 0, "col": 0, "text": "a", "header": True},
            {"row": 0, "col": 1, "text": "b"},
            {"row": 1, "col": 0, "text": "1"},
            {"row": 1, "col": 1, "text": "2"},
        ],
    }


def test_a_heading_goes_with_the_figure_below_it() -> None:
    figure = Block(
        BlockKind.FIGURE,
        "轴",
        (region(1, 5),),
        caption="图 1",
        caption_regions=(region(1, 9),),
        description="一棵树",
    )
    [chunk] = build_chunks([heading("决策树"), figure])
    assert chunk.kind is ChunkKind.FIGURE
    assert (chunk.text, chunk.heading) == ("决策树\n图 1\n一棵树\n轴", None)
    assert chunk.regions == (region(1), region(1, 5), region(1, 9))


def test_a_figure_without_words_makes_no_chunk() -> None:
    silent = Block(BlockKind.FIGURE, "", (region(1),))
    assert brief(build_chunks([heading("标题"), silent, block("正文")])) == [("标题\n正文", None)]
    assert build_chunks([silent]) == []


def test_merged_cells_in_the_text_of_a_table() -> None:
    cells = (
        Cell(0, 0, "模型", rowspan=2, header=True),
        Cell(0, 1, "测试集", colspan=2, header=True),
        Cell(1, 1, "MAE", header=True),
        Cell(1, 2, "RMSE", header=True),
        Cell(2, 0, "合计", colspan=2),
        Cell(2, 2, "3"),
    )
    assert table_text(Table(3, 3, cells)) == ("模型 | 测试集 | 测试集\n模型 | MAE | RMSE\n合计 | 3")


@pytest.mark.parametrize(
    "text", ["7", "- 7 -", "xii", "3 / 20", "3 of 20", "第 7 页", "第7页", "共 20"]
)
def test_page_numbers_are_dropped(text: str) -> None:
    margin = block(text, kind=BlockKind.MARGIN)
    assert build_chunks([margin]) == ([] if text != "共 20" else build_chunks([block(text)]))


def test_headers_and_footers_are_kept_once() -> None:
    blocks = [
        part
        for page in (1, 2, 3)
        for part in (
            block("第 3 讲 监督学习", page, BlockKind.MARGIN),
            block(f"正文 {page}", page),
            block(f"机器学习导论 {page}", page, BlockKind.MARGIN),
        )
    ]
    assert [chunk.text for chunk in build_chunks(blocks)] == [
        "第 3 讲 监督学习\n正文 1\n机器学习导论 1",
        "正文 2",
        "正文 3",
    ]
