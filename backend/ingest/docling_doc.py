"""Docling's document -> blocks. Needs only docling-core, the document types, not the parser."""

import re
from collections.abc import Iterator

from docling_core.types.doc.document import (
    CodeItem,
    ContentLayer,
    DoclingDocument,
    FormulaItem,
    ListItem,
    NodeItem,
    PictureItem,
    ProvenanceItem,
    SectionHeaderItem,
    TableItem,
    TextItem,
    TitleItem,
)

from app.geometry import Region
from ingest.blocks import CJK, Block, BlockKind, Cell, Table

_CHECKBOXES = {"checkbox_selected": "☑ ", "checkbox_unselected": "☐ "}


def blocks_of(document: DoclingDocument) -> list[Block]:
    """Everything with content, in reading order."""
    blocks = list(_walk(document.body, document))
    # The layout model sometimes takes the same area for a table and for a picture. The table
    # says more.
    tables = [block.regions[0] for block in blocks if block.kind is BlockKind.TABLE]
    return [
        block
        for block in blocks
        if block.kind is not BlockKind.FIGURE
        or not any(_covers(table, block.regions[0]) for table in tables)
    ]


def _covers(outer: Region, inner: Region) -> bool:
    """Whether a region is nearly all inside another one, and not just a small part of it."""
    if outer.page != inner.page:
        return False
    width = min(outer.x1, inner.x1) - max(outer.x0, inner.x0)
    height = min(outer.y1, inner.y1) - max(outer.y0, inner.y0)
    if width <= 0 or height <= 0:
        return False
    areas = [(r.x1 - r.x0) * (r.y1 - r.y0) for r in (outer, inner)]
    return width * height >= 0.8 * max(areas)


def _walk(node: NodeItem, document: DoclingDocument) -> Iterator[Block]:
    if isinstance(node, TableItem):
        yield from _table(node, document)
        return
    if isinstance(node, PictureItem):
        yield from _figure(node, document)
        return
    if isinstance(node, TextItem):
        yield from _text(node, document)
    for child in node.children:
        yield from _walk(child.resolve(document), document)


def _text(item: TextItem, document: DoclingDocument) -> Iterator[Block]:
    # With formula recognition off, `text` of a formula is empty. `orig` has what is printed
    # there, from the text layer or from OCR (DECISIONS D-003).
    text = _clean(item.text or item.orig, keep_lines=isinstance(item, CodeItem))
    regions = _regions(item.prov, document)
    if not text or not regions:
        return
    if item.content_layer == ContentLayer.FURNITURE:
        kind = BlockKind.MARGIN
    elif isinstance(item, (SectionHeaderItem, TitleItem)):
        kind = BlockKind.HEADING
    elif isinstance(item, FormulaItem):
        kind = BlockKind.FORMULA
    elif isinstance(item, CodeItem):
        kind = BlockKind.CODE
    elif isinstance(item, ListItem):
        kind = BlockKind.LIST_ITEM
        text = f"{item.marker if item.enumerated else '-'} {_unbreak(text)}"
    else:
        kind = BlockKind.PARAGRAPH
        text = _CHECKBOXES.get(item.label.value, "") + _unbreak(text)
    if len(item.prov) > 1 and _is_slide(regions[0], document):
        # Docling joins a paragraph to the next page when the words seem to run on. Text on a
        # slide does not continue on the next one, so take them apart again.
        for page in dict.fromkeys(region.page for region in regions):
            parts = [place for place in item.prov if place.page_no == page]
            text = _clean(" ".join(item.text[slice(*place.charspan)] for place in parts))
            if text:
                yield Block(kind=kind, text=_unbreak(text), regions=_regions(parts, document))
        return
    yield Block(kind=kind, text=text, regions=regions)


def _is_slide(region: Region, document: DoclingDocument) -> bool:
    size = document.pages[region.page].size
    return size.width > size.height


def _table(item: TableItem, document: DoclingDocument) -> Iterator[Block]:
    regions = _regions(item.prov, document)
    cells = tuple(
        Cell(
            row=cell.start_row_offset_idx,
            col=cell.start_col_offset_idx,
            text=_unbreak(_clean(cell.text)),
            rowspan=max(cell.end_row_offset_idx - cell.start_row_offset_idx, 1),
            colspan=max(cell.end_col_offset_idx - cell.start_col_offset_idx, 1),
            header=cell.column_header,
        )
        for cell in item.data.table_cells
    )
    if regions and any(cell.text for cell in cells):
        caption, caption_regions = _caption(item, document)
        yield Block(
            kind=BlockKind.TABLE,
            text="",
            regions=regions,
            caption=caption,
            caption_regions=caption_regions,
            table=Table(rows=item.data.num_rows, cols=item.data.num_cols, cells=cells),
        )
        # The text of pictures inside cells is in the cells already, the pictures are not.
        for node in _descendants(item, document):
            if isinstance(node, PictureItem):
                yield from _figure(node, document)
        return
    # The model saw a table but found no rows in it: keep what is there as plain text.
    for node in _descendants(item, document):
        if isinstance(node, TextItem):
            yield from _text(node, document)


def _figure(item: PictureItem, document: DoclingDocument) -> Iterator[Block]:
    regions = _regions(item.prov, document)
    if not regions:
        return
    captions = {reference.cref for reference in [*item.captions, *item.footnotes]}
    inside = [
        _clean(node.text or node.orig)
        for node in _descendants(item, document)
        if isinstance(node, TextItem) and node.self_ref not in captions
    ]
    caption, caption_regions = _caption(item, document)
    yield Block(
        kind=BlockKind.FIGURE,
        text="\n".join(text for text in inside if text),
        regions=regions,
        caption=caption,
        caption_regions=caption_regions,
    )


def _caption(
    item: TableItem | PictureItem, document: DoclingDocument
) -> tuple[str, tuple[Region, ...]]:
    """Captions and footnotes, and where they are."""
    texts: list[str] = []
    regions: list[Region] = []
    for reference in [*item.captions, *item.footnotes]:
        node = reference.resolve(document)
        if isinstance(node, TextItem) and (text := _clean(node.text or node.orig)):
            texts.append(_unbreak(text))
            regions += _regions(node.prov, document)
    return "\n".join(texts), tuple(regions)


def _descendants(node: NodeItem, document: DoclingDocument) -> Iterator[NodeItem]:
    for reference in node.children:
        child = reference.resolve(document)
        yield child
        yield from _descendants(child, document)


def _regions(provenance: list[ProvenanceItem], document: DoclingDocument) -> tuple[Region, ...]:
    """Docling places items on the displayed page too, with either corner as the origin."""
    regions = []
    for place in provenance:
        page = document.pages[place.page_no]
        box = place.bbox.to_bottom_left_origin(page.size.height)
        regions.append(
            Region(
                page=place.page_no,
                x0=round(min(box.l, box.r), 2),
                y0=round(min(box.b, box.t), 2),
                x1=round(max(box.l, box.r), 2),
                y1=round(max(box.b, box.t), 2),
            )
        )
    return tuple(regions)


def _clean(text: str, keep_lines: bool = False) -> str:
    if keep_lines:
        return "\n".join(line.rstrip() for line in text.strip("\n").splitlines())
    return re.sub(r"\s+", " ", text).strip()


def _unbreak(text: str) -> str:
    """Docling joins lines with a space, which does not belong between Chinese characters.

    With it, a word that was broken over two lines could not be found.
    """
    return re.sub(rf"(?<=[{CJK}]) (?=[{CJK}])", "", text)
