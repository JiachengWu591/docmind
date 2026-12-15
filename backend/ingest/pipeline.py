"""One document from its uploaded file to the pages and chunks that get stored."""

from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Protocol

from app.models import FailureReason, FileKind, PageProblem, PageStatus
from ingest.blocks import Block, Parsed, ParsedPage
from ingest.chunk import ChunkDraft, build_chunks
from ingest.convert import IngestError, PageSize, page_sizes, to_pdf
from ingest.describe import Describer, describe_figures
from ingest.join import join_across_pages


class Parser(Protocol):
    def parse(self, pdf: Path, sizes: Sequence[PageSize], is_image: bool) -> Parsed: ...


@dataclass(frozen=True)
class PageResult:
    page: ParsedPage
    status: PageStatus


@dataclass(frozen=True)
class Ingested:
    pages: tuple[PageResult, ...]
    chunks: tuple[ChunkDraft, ...]
    # What the chunks were made of. Not stored; the metrics compare this with the annotations.
    blocks: tuple[Block, ...] = field(repr=False)


@dataclass(frozen=True)
class Pipeline:
    parser: Parser
    # None: figures keep their captions and inner text, and are marked as not described.
    describer: Describer | None
    soffice: str
    max_pages: int

    def run(self, source: Path, kind: FileKind, converted: Path) -> Ingested:
        """Read a file. For PPTX and images, the PDF made from it is written to `converted`.

        Raises IngestError when nothing can be read. Single pages that fail are in the result.
        """
        pdf = source
        if kind is not FileKind.PDF:
            to_pdf(source, kind, converted, self.soffice)
            pdf = converted
        sizes = page_sizes(pdf, self.max_pages)
        parsed = self.parser.parse(pdf, sizes, is_image=kind in (FileKind.PNG, FileKind.JPEG))
        if all(PageProblem.PARSE_FAILED in page.problems for page in parsed.pages):
            raise IngestError(FailureReason.NO_PAGE_READABLE)

        pages = {page.page: page for page in parsed.pages}
        blocks = join_across_pages(parsed.blocks, pages)
        blocks, not_described = describe_figures(pdf, blocks, pages, self.describer)
        for number, problem in not_described.items():
            page = pages[number]
            pages[number] = replace(page, problems=page.problems | {problem})
        slides = {page.page for page in pages.values() if page.width > page.height}
        chunks = tuple(build_chunks(blocks, slides))

        with_text = {region.page for chunk in chunks for region in chunk.regions}
        results = tuple(
            PageResult(page=page, status=_status(page, with_text)) for page in pages.values()
        )
        return Ingested(pages=results, chunks=chunks, blocks=tuple(blocks))


def _status(page: ParsedPage, with_text: set[int]) -> PageStatus:
    if PageProblem.PARSE_FAILED in page.problems:
        return PageStatus.FAILED
    return PageStatus.OK if page.page in with_text else PageStatus.EMPTY
