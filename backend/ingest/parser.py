"""PDF -> blocks with Docling, on the CPU (DECISIONS D-003, D-017).

Text comes from the text layer where there is one. Pages that are just an image are read with
OCR as a whole; on other pages only the pictures are. The only module that needs the `ingest`
extra and the model files.
"""

import logging
import math
import os
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, replace
from itertools import dropwhile, groupby
from pathlib import Path
from typing import Any

# Before Docling is imported: never look for models on the network.
os.environ.setdefault("HF_HUB_OFFLINE", "1")
os.environ.setdefault("USE_HUB_KERNELS", "NO")

import numpy as np
import pypdfium2 as pdfium
from docling.backend.docling_parse_backend import ThreadedDoclingParseDocumentBackend
from docling.datamodel.accelerator_options import AcceleratorDevice, AcceleratorOptions
from docling.datamodel.base_models import InputFormat
from docling.datamodel.pipeline_options import OcrMode, PdfPipelineOptions, RapidOcrOptions
from docling.document_converter import DocumentConverter, PdfFormatOption
from docling_core.types.doc import CoordOrigin
from rapidocr import EngineType, RapidOCR

from app.models import PageProblem
from ingest.blocks import Block, Cell, Parsed, ParsedPage
from ingest.convert import PageSize, image_share
from ingest.docling_doc import blocks_of

log = logging.getLogger(__name__)

# What a font without a Unicode mapping leaves in the text.
UNREADABLE = "�"

# A page with less text than this that is mostly an image is a scan or a screenshot.
SCAN_MAX_CHARS = 20
SCAN_MIN_IMAGE_SHARE = 0.5

# Long documents go through in parts, so that memory stays bounded and one hanging part does not
# cost the rest. join.py puts paragraphs and tables back together where the parts meet.
PAGES_PER_PART = 50
SECONDS_PER_PART = 1800

# A single symbol is cut out with this margin, as a share of its size, at this many pixels per
# point. Anything recognised with less confidence stays unreadable.
SYMBOL_MARGIN = 0.1
SYMBOL_SCALE = 8
SYMBOL_MIN_SCORE = 0.5
# Alone in a table cell, these are the recogniser's words for a tick and a cross.
_MARKS = {"√": "✓", "✓": "✓", "✔": "✓", "X": "✗", "x": "✗", "×": "✗", "✘": "✗"}


@dataclass(frozen=True)
class _Part:
    """Consecutive pages that are read the same way."""

    first: int
    last: int
    scanned: bool


class DoclingParser:
    def __init__(
        self, models: Path, threads: int, *, ocr: bool = True, tables: bool = True
    ) -> None:
        """`ocr` and `tables` are only ever off to measure what they are worth (P2 report)."""
        self._ocr, self._tables = ocr, tables
        self._ocr_models = models / "RapidOcr"
        layout = models / "docling-project--docling-layout-heron"
        for needed in (self._ocr_models, layout):
            if not needed.is_dir():
                raise FileNotFoundError(f"model files missing: {needed}")
        self._symbols: _SymbolReader | None = None
        self._converters = {
            scanned: self._converter(models, threads, scanned) for scanned in (False, True)
        }

    def parse(self, pdf: Path, sizes: Sequence[PageSize], is_image: bool) -> Parsed:
        """Read a PDF whose pages have these sizes. Pages that fail are marked, not left out."""
        scanned = {1} if is_image else _scanned_pages(pdf)
        pages: dict[int, ParsedPage] = {}
        blocks: list[Block] = []
        for part in _parts(len(sizes), scanned):
            found, read = self._read(pdf, part)
            for page in range(part.first, part.last + 1):
                if page not in read:  # once more, alone: another page may have caused it
                    again, retried = self._read(pdf, _Part(page, page, part.scanned))
                    found += again
                    read |= retried
            if part.first != part.last:
                found.sort(key=lambda block: block.first_page)  # stable: only moves retried pages
            blocks += found
            pages |= read

        unreadable = {
            region.page
            for block in blocks
            if UNREADABLE in _all_text(block)
            for region in block.regions
        }
        result = []
        for page, size in enumerate(sizes, start=1):
            problems = set()
            if page not in pages:
                problems.add(PageProblem.PARSE_FAILED)
            if page in unreadable:
                problems.add(PageProblem.UNREADABLE_SYMBOLS)
            known = pages.get(page) or ParsedPage(page, size.width, size.height)
            result.append(replace(known, problems=frozenset(problems)))
        return Parsed(pages=tuple(result), blocks=tuple(blocks))

    def _read(self, pdf: Path, part: _Part) -> tuple[list[Block], dict[int, ParsedPage]]:
        try:
            result = self._converters[part.scanned].convert(
                pdf, page_range=(part.first, part.last), raises_on_error=False
            )
        except Exception as exc:
            log.error("pages %d-%d: %s", part.first, part.last, type(exc).__name__)
            return [], {}
        for error in result.errors:
            # Not the message: it could quote the document.
            log.warning("page %s: %s in %s", error.page_no, error.category, error.module_name)
        failed = {error.page_no for error in result.errors}
        pages = {}
        for page in result.pages:
            if page.page_no not in failed and page.size is not None:
                score = result.confidence.pages[page.page_no].ocr_score
                pages[page.page_no] = ParsedPage(
                    page=page.page_no,
                    width=page.size.width,
                    height=page.size.height,
                    ocr=not math.isnan(score),
                )
        blocks = [_tidy_marks(b) for b in blocks_of(result.document) if b.first_page in pages]
        return blocks, pages

    def _converter(self, models: Path, threads: int, scanned: bool) -> DocumentConverter:
        options = PdfPipelineOptions(
            artifacts_path=models,
            do_ocr=self._ocr,
            ocr_options=RapidOcrOptions(
                lang=["ch"],
                backend="torch",
                mode=OcrMode.FULL_PAGE if scanned else OcrMode.DEFAULT,
                # A page whose text layer is broken throughout is read with OCR instead.
                replace_broken_text_layer=True,
            ),
            do_table_structure=self._tables,
            # 36-245 s per page on a CPU. The formula's characters are kept all the same.
            do_formula_enrichment=False,
            document_timeout=SECONDS_PER_PART,
            accelerator_options=AcceleratorOptions(
                device=AcceleratorDevice.CPU, num_threads=threads
            ),
        )
        backend = (
            _repairing_backend(self._read_symbols)
            if self._ocr
            else ThreadedDoclingParseDocumentBackend
        )
        return DocumentConverter(
            allowed_formats=[InputFormat.PDF],
            format_options={
                InputFormat.PDF: PdfFormatOption(pipeline_options=options, backend=backend)
            },
        )

    def _read_symbols(self, images: list[Any]) -> list[str]:
        if self._symbols is None:
            self._symbols = _SymbolReader(self._ocr_models)
        return self._symbols.read(images)


def _parts(pages: int, scanned: set[int]) -> Iterator[_Part]:
    for is_scan, group in groupby(range(1, pages + 1), key=lambda page: page in scanned):
        run = list(group)
        for start in range(0, len(run), PAGES_PER_PART):
            part = run[start : start + PAGES_PER_PART]
            yield _Part(first=part[0], last=part[-1], scanned=is_scan)


def _scanned_pages(pdf: Path) -> set[int]:
    document = pdfium.PdfDocument(pdf)
    try:
        scanned = set()
        for number, page in enumerate(document, start=1):
            text = page.get_textpage().get_text_range()
            if len("".join(text.split())) < SCAN_MAX_CHARS:
                if image_share(page) >= SCAN_MIN_IMAGE_SHARE:
                    scanned.add(number)
        return scanned
    finally:
        document.close()


def _all_text(block: Block) -> str:
    cells = [cell.text for cell in block.table.cells] if block.table else []
    return " ".join([block.text, block.caption, *cells])


# --- Symbols without a Unicode mapping ---------------------------------------------------------
#
# Some fonts do not say which characters their glyphs stand for, so the text layer has U+FFFD in
# their place: in P0, every tick and cross of a table. Reading the whole page with OCR does not
# bring them back, text detection overlooks single symbols (P2 report). Cutting out each symbol
# and recognising it alone does. This happens before layout and tables are worked out.


class _SymbolReader:
    """RapidOCR's recognition model alone, without text detection."""

    def __init__(self, models: Path) -> None:
        self._ocr = RapidOCR(
            params={
                "Global.log_level": "error",
                "Det.engine_type": EngineType.TORCH,
                "Cls.engine_type": EngineType.TORCH,
                "Rec.engine_type": EngineType.TORCH,
                "Det.model_path": str(models / "PP-OCRv6_det_small.pth"),
                "Cls.model_path": str(models / "ch_ppocr_mobile_v2.0_cls_mobile.pth"),
                "Rec.model_path": str(models / "PP-OCRv6_rec_small.pth"),
                "Rec.rec_keys_path": str(models / "ppocrv6_dict.txt"),
            }
        )

    def read(self, images: list[Any]) -> list[str]:
        """The text on each image, or an empty string where the model is not sure."""
        texts = []
        for image in images:
            pixels = np.asarray(image.convert("RGB"))[:, :, ::-1]  # the model expects BGR
            result = self._ocr(pixels, use_det=False, use_cls=False, use_rec=True)
            sure = result.txts and result.scores[0] >= SYMBOL_MIN_SCORE
            texts.append(result.txts[0].strip() if sure else "")
        return texts


def _repairing_backend(read_symbols: Any) -> type[ThreadedDoclingParseDocumentBackend]:
    class Backend(ThreadedDoclingParseDocumentBackend):  # type: ignore[misc]
        def iter_pages(self) -> Iterator[Any]:
            for page in super().iter_pages():
                try:
                    _repair(page, read_symbols)
                except Exception as exc:  # the page is still good without it
                    log.warning("symbols of page %d: %s", page.page_no, type(exc).__name__)
                yield page

    return Backend


def _repair(page: Any, read_symbols: Any) -> None:
    content = page.get_segmented_page()
    if content is None:
        return
    words = [word for word in content.word_cells if word.text == UNREADABLE]
    if not words:
        return
    size = page.get_size()
    images = []
    for word in words:
        box = word.rect.to_bounding_box().to_top_left_origin(size.height)
        margin = SYMBOL_MARGIN * max(box.width, box.height)
        box.l, box.t = max(box.l - margin, 0), max(box.t - margin, 0)
        box.r, box.b = min(box.r + margin, size.width), min(box.b + margin, size.height)
        images.append(page.get_page_image(scale=SYMBOL_SCALE, cropbox=box))
    for word, text in zip(words, read_symbols(images), strict=True):
        if text:
            word.text = word.orig = text

    # The same symbols again, in the cells that hold whole lines. Their order is left to right.
    for line in content.textline_cells:
        if UNREADABLE not in line.text:
            continue
        inside = line.rect.to_bounding_box()
        parts = [w for w in words if _center_inside(w.rect.to_bounding_box(), inside)]
        if len(parts) == line.text.count(UNREADABLE):
            parts.sort(key=lambda word: word.rect.to_bounding_box().l)
            for word in parts:
                line.text = line.text.replace(UNREADABLE, word.text or UNREADABLE, 1)
            line.orig = line.text


def _center_inside(inner: Any, outer: Any) -> bool:
    if outer.coord_origin != inner.coord_origin or outer.coord_origin != CoordOrigin.TOPLEFT:
        raise ValueError("unexpected coordinate origin")
    x, y = (inner.l + inner.r) / 2, (inner.t + inner.b) / 2
    return bool(outer.l <= x <= outer.r and outer.t <= y <= outer.b)


def _tidy_marks(block: Block) -> Block:
    """Ticks and crosses in a table come out as the letters they look like. Name them properly.

    Only where a column, below its heading, holds nothing else and has at least one tick, so that
    a column of sizes or variables called X is left alone.
    """
    if block.table is None:
        return block
    columns: dict[int, list[Cell]] = {}
    for cell in sorted(block.table.cells, key=lambda c: c.row):
        if cell.text:
            columns.setdefault(cell.col, []).append(cell)
    marks: set[Cell] = set()
    for cells in columns.values():
        body = list(dropwhile(lambda cell: cell.text not in _MARKS, cells))
        texts = {cell.text for cell in body}
        if len(body) > 1 and texts <= _MARKS.keys() and "✓" in {_MARKS[text] for text in texts}:
            marks.update(body)
    cells_out = tuple(
        replace(cell, text=_MARKS[cell.text]) if cell in marks else cell
        for cell in block.table.cells
    )
    return replace(block, table=replace(block.table, cells=cells_out))
