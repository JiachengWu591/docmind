"""Docling's document type -> blocks. Built by hand here; the real parser is in test_parsing.py."""

from docling_core.types.doc import BoundingBox, CoordOrigin, Size
from docling_core.types.doc.document import (
    ContentLayer,
    DoclingDocument,
    ProvenanceItem,
    TableCell,
    TableData,
)
from docling_core.types.doc.labels import DocItemLabel

from app.geometry import Region
from ingest.blocks import Block, BlockKind, Cell
from ingest.docling_doc import blocks_of

PORTRAIT, SLIDE = Size(width=595, height=842), Size(width=720, height=405)


def document(*pages: Size) -> DoclingDocument:
    doc = DoclingDocument(name="test")
    for number, size in enumerate(pages or (PORTRAIT,), start=1):
        doc.add_page(page_no=number, size=size)
    return doc


def place(page: int = 1, chars: tuple[int, int] = (0, 0), lower: float = 0) -> ProvenanceItem:
    """The box (10, 20) to (110, 50), from the bottom left, or `lower` than that."""
    box = BoundingBox(l=10, b=20 - lower, r=110, t=50 - lower, coord_origin=CoordOrigin.BOTTOMLEFT)
    return ProvenanceItem(page_no=page, bbox=box, charspan=chars)


def region(page: int = 1) -> Region:
    return Region(page=page, x0=10, y0=20, x1=110, y1=50)


def brief(blocks: list[Block]) -> list[tuple[BlockKind, str]]:
    return [(block.kind, block.text) for block in blocks]


def test_kinds_of_text() -> None:
    doc = document()
    doc.add_title("Title", prov=place())
    doc.add_heading("Heading", prov=place())
    doc.add_text(DocItemLabel.TEXT, "Some\n  text", prov=place())
    items = doc.add_list_group()
    doc.add_list_item("first", enumerated=True, marker="1.", parent=items, prov=place())
    doc.add_list_item("second", enumerated=False, parent=items, prov=place())
    doc.add_code("if x:\n    y()", prov=place())
    doc.add_text(DocItemLabel.PAGE_FOOTER, "3", prov=place(), content_layer=ContentLayer.FURNITURE)
    doc.add_text(DocItemLabel.CHECKBOX_SELECTED, "done", prov=place())
    doc.add_text(DocItemLabel.TEXT, "  ", prov=place())
    blocks = blocks_of(doc)
    assert brief(blocks) == [
        (BlockKind.HEADING, "Title"),
        (BlockKind.HEADING, "Heading"),
        (BlockKind.PARAGRAPH, "Some text"),
        (BlockKind.LIST_ITEM, "1. first"),
        (BlockKind.LIST_ITEM, "- second"),
        (BlockKind.CODE, "if x:\n    y()"),
        (BlockKind.MARGIN, "3"),
        (BlockKind.PARAGRAPH, "☑ done"),
    ]
    assert {block.regions for block in blocks} == {(region(),)}


def test_formulas_keep_what_is_printed() -> None:
    """Without formula recognition `text` is empty, and Docling's own export drops them."""
    doc = document()
    doc.add_formula(text="", orig="𝑤 = (𝑋ᵀ𝑋)⁻¹ 𝑋ᵀ𝑦", prov=place())
    assert brief(blocks_of(doc)) == [(BlockKind.FORMULA, "𝑤 = (𝑋ᵀ𝑋)⁻¹ 𝑋ᵀ𝑦")]
    assert "𝑤" not in doc.export_to_markdown()


def test_no_spaces_where_a_chinese_line_was_broken() -> None:
    doc = document()
    broken = "模型会迁 就噪声， 参数取 L2 范数。 See the Appendix"
    doc.add_text(DocItemLabel.TEXT, broken, prov=place())
    doc.add_heading("第 7 讲 正则化", prov=place())  # fits on a line: the space is meant
    assert brief(blocks_of(doc)) == [
        (BlockKind.PARAGRAPH, "模型会迁就噪声，参数取 L2 范数。 See the Appendix"),
        (BlockKind.HEADING, "第 7 讲 正则化"),
    ]


def test_a_top_left_origin_is_converted() -> None:
    doc = document()
    box = BoundingBox(l=10, t=792, r=110, b=822, coord_origin=CoordOrigin.TOPLEFT)
    item = ProvenanceItem(page_no=1, bbox=box, charspan=(0, 1))
    doc.add_text(DocItemLabel.TEXT, "x", prov=item)
    assert blocks_of(doc)[0].regions == (region(),)


def test_tables() -> None:
    doc = document()
    caption = doc.add_text(DocItemLabel.CAPTION, "Table 1: Scores", prov=place(lower=15))
    head = {"column_header": True}
    cells = [
        TableCell(text="Model", start_row_offset_idx=0, end_row_offset_idx=2, row_span=2,
                  start_col_offset_idx=0, end_col_offset_idx=1, **head),
        TableCell(text="Test", start_row_offset_idx=0, end_row_offset_idx=1, col_span=2,
                  start_col_offset_idx=1, end_col_offset_idx=3, **head),
        TableCell(text="0.91", start_row_offset_idx=2, end_row_offset_idx=3,
                  start_col_offset_idx=2, end_col_offset_idx=3),
    ]  # fmt: skip
    table = doc.add_table(
        TableData(num_rows=3, num_cols=3, table_cells=cells), caption=caption, prov=place()
    )
    caption.parent = table.get_ref()
    table.children.append(caption.get_ref())
    doc.body.children = [ref for ref in doc.body.children if ref.cref != caption.self_ref]

    [block] = blocks_of(doc)
    assert (block.kind, block.caption) == (BlockKind.TABLE, "Table 1: Scores")
    assert block.regions == (region(),)
    assert block.caption_regions == (Region(page=1, x0=10, y0=5, x1=110, y1=35),)
    assert block.table is not None
    assert (block.table.rows, block.table.cols) == (3, 3)
    assert block.table.cells == (
        Cell(0, 0, "Model", rowspan=2, header=True),
        Cell(0, 1, "Test", colspan=2, header=True),
        Cell(2, 2, "0.91"),
    )


def test_a_table_without_rows_is_kept_as_text() -> None:
    doc = document()
    table = doc.add_table(TableData(num_rows=0, num_cols=0, table_cells=[]), prov=place())
    doc.add_text(DocItemLabel.TEXT, "what it says", prov=place(), parent=table)
    assert brief(blocks_of(doc)) == [(BlockKind.PARAGRAPH, "what it says")]


def test_figures_keep_the_text_inside() -> None:
    doc = document()
    picture = doc.add_picture(prov=place())
    caption = doc.add_text(DocItemLabel.CAPTION, "Figure 1", prov=place(), parent=picture)
    picture.captions.append(caption.get_ref())
    doc.add_text(DocItemLabel.TEXT, "x axis", prov=place(), parent=picture)
    doc.add_text(DocItemLabel.TEXT, "y axis", prov=place(), parent=picture)
    note = doc.add_text(DocItemLabel.FOOTNOTE, "Source: own data", prov=place(), parent=picture)
    picture.footnotes.append(note.get_ref())
    [block] = blocks_of(doc)
    assert block.kind is BlockKind.FIGURE
    assert (block.caption, block.text) == ("Figure 1\nSource: own data", "x axis\ny axis")


def test_an_area_taken_for_both_a_table_and_a_figure() -> None:
    doc = document()
    cell = TableCell(
        text="x",
        start_row_offset_idx=0,
        end_row_offset_idx=1,
        start_col_offset_idx=0,
        end_col_offset_idx=1,
    )
    doc.add_picture(prov=place(lower=1))
    doc.add_table(TableData(num_rows=1, num_cols=1, table_cells=[cell]), prov=place())
    doc.add_picture(prov=place(lower=15))  # overlaps, but is something else
    assert [block.kind for block in blocks_of(doc)] == [BlockKind.TABLE, BlockKind.FIGURE]


def two_pages(size: Size) -> list[Block]:
    doc = document(size, size)
    item = doc.add_text(
        DocItemLabel.TEXT, "ends without a stop and goes on", prov=place(1, (0, 19))
    )
    item.prov.append(place(2, (20, 31)))
    return blocks_of(doc)


def test_docling_joins_paragraphs_across_pages() -> None:
    [block] = two_pages(PORTRAIT)
    assert block.regions == (region(1), region(2))


def test_text_does_not_run_on_from_slide_to_slide() -> None:
    first, second = two_pages(SLIDE)
    assert (first.text, first.regions) == ("ends without a stop", (region(1),))
    assert (second.text, second.regions) == ("and goes on", (region(2),))
