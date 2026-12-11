"""Docling prefill for OCR and table annotation (eval/FORMAT.md §5, §6; DECISIONS D-003).

Runs Docling on every registered document of a set and writes, per document,
<set>/prefill/docling/<doc id>.json: the tables found on each page (cells with row and column
spans) and, for screenshots, photos and scanned PDFs, the page text in reading order. The
annotation tool (python -m evalset annotate) shows these as a starting point; the annotator then
corrects them against the page image. Nothing here sees questions or answers.

Docling is not a dependency of eval/: run this with the P0 Docling environment, from the repo root:

    uv run --project experiments/p0_parsing/docling \
        python eval/tools/docling_prefill.py data/eval_private

Documents whose prefill file already matches their sha256 are skipped (--force redoes them).
Same pipeline as D-003, minus formula recognition: formulas only become "[公式]" in OCR text.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import importlib.metadata as metadata
import json
import os
import sys
import time
from pathlib import Path
from typing import Any

os.environ.setdefault("USE_HUB_KERNELS", "NO")  # hub kernels need triton (no Windows build)
os.environ.setdefault("HF_HUB_OFFLINE", "1")

from docling.datamodel.accelerator_options import AcceleratorDevice, AcceleratorOptions  # noqa: E402
from docling.datamodel.base_models import InputFormat  # noqa: E402
from docling.datamodel.pipeline_options import PdfPipelineOptions, RapidOcrOptions  # noqa: E402
from docling.document_converter import (  # noqa: E402
    DocumentConverter,
    ImageFormatOption,
    PdfFormatOption,
)
from docling_core.types.doc.document import (  # noqa: E402
    ContentLayer,
    DoclingDocument,
    FormulaItem,
    PictureItem,
    TableItem,
    TextItem,
)

ARTIFACTS = os.environ.get("DOCMIND_DOCLING_MODELS", "E:/models/docling")
OCR_KINDS = {"photo", "screenshot", "scan_pdf"}
ALL_LAYERS = {ContentLayer.BODY, ContentLayer.FURNITURE}  # page headers, footers, page numbers too


def converter(device: str, full_page_ocr: bool) -> DocumentConverter:
    options = PdfPipelineOptions(
        artifacts_path=ARTIFACTS,
        do_ocr=True,
        ocr_options=RapidOcrOptions(
            lang=["ch"], backend="torch", force_full_page_ocr=full_page_ocr
        ),
        do_table_structure=True,
        do_formula_enrichment=False,
        accelerator_options=AcceleratorOptions(
            device=AcceleratorDevice.CUDA if device == "cuda" else AcceleratorDevice.CPU
        ),
    )
    return DocumentConverter(
        format_options={
            InputFormat.PDF: PdfFormatOption(pipeline_options=options),
            InputFormat.IMAGE: ImageFormatOption(pipeline_options=options),
        }
    )


def tool_name() -> str:
    return (
        f"docling {metadata.version('docling')} + rapidocr {metadata.version('rapidocr')}"
        " (torch) + tableformer"
    )


def table_json(table: TableItem, doc: DoclingDocument) -> dict[str, Any]:
    cells = [
        {
            "row": cell.start_row_offset_idx,
            "col": cell.start_col_offset_idx,
            "rowspan": max(cell.end_row_offset_idx - cell.start_row_offset_idx, 1),
            "colspan": max(cell.end_col_offset_idx - cell.start_col_offset_idx, 1),
            "text": cell.text,
            "column_header": bool(cell.column_header),
            "row_header": bool(cell.row_header),
        }
        for cell in table.data.table_cells
    ]
    cells.sort(key=lambda c: (c["row"], c["col"]))
    return {
        "caption": table.caption_text(doc),
        "num_rows": table.data.num_rows,
        "num_cols": table.data.num_cols,
        "cells": cells,
    }


def table_lines(table: TableItem) -> list[str]:
    """A table read row by row; a merged cell is read in the first row it covers (FORMAT §5)."""
    rows: dict[int, list[tuple[int, str]]] = {}
    for cell in table.data.table_cells:
        if cell.text.strip():
            rows.setdefault(cell.start_row_offset_idx, []).append(
                (cell.start_col_offset_idx, cell.text.strip())
            )
    return [" ".join(text for _, text in sorted(rows[r])) for r in sorted(rows)]


def page_text(doc: DoclingDocument, page: int) -> str:
    lines: list[str] = []
    for item, _level in doc.iterate_items(page_no=page, included_content_layers=ALL_LAYERS):
        if isinstance(item, PictureItem):
            continue  # text inside figures is not transcribed (FORMAT §5 rule 4)
        if isinstance(item, TableItem):
            lines.extend(table_lines(item))
        elif isinstance(item, FormulaItem):
            lines.append("[公式]")
        elif isinstance(item, TextItem) and item.text.strip():
            lines.append(item.text.strip())
    return "\n".join(lines)


def pages_of(item: TableItem) -> set[int]:
    return {prov.page_no for prov in item.prov}


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("dir", type=Path, help="the evaluation set folder")
    parser.add_argument("--docs", help="only these document ids, comma separated")
    parser.add_argument("--device", choices=["cuda", "cpu"], default="cuda")
    parser.add_argument("--force", action="store_true", help="redo documents already prefilled")
    args = parser.parse_args()

    root: Path = args.dir.resolve()
    out_dir = root / "prefill" / "docling"
    out_dir.mkdir(parents=True, exist_ok=True)
    records = [
        json.loads(line)
        for line in (root / "docs.jsonl").read_text(encoding="utf-8-sig").splitlines()
        if line.strip()
    ]
    wanted = set(args.docs.split(",")) if args.docs else None
    todo = []
    for record in records:
        if wanted is not None and record["id"] not in wanted:
            continue
        out = out_dir / f"{record['id']}.json"
        if out.exists() and not args.force:
            old = json.loads(out.read_text(encoding="utf-8"))
            if old.get("sha256") == record["sha256"]:
                continue
        todo.append(record)
    if not todo:
        print("nothing to do: every document already has a prefill matching its sha256")
        return 0

    converters = {True: converter(args.device, True), False: converter(args.device, False)}
    tool = tool_name()
    failed = 0
    for record in todo:
        path = root / record["file"]
        if sha256(path) != record["sha256"]:
            print(f"{record['id']}: file does not match docs.jsonl, skipped", file=sys.stderr)
            failed += 1
            continue
        ocr_kind = record["kind"] in OCR_KINDS
        started = time.perf_counter()
        try:
            doc = converters[ocr_kind].convert(path).document
        except Exception as error:  # one bad file must not stop the run
            print(f"{record['id']}: FAILED {type(error).__name__}", file=sys.stderr)
            failed += 1
            continue
        pages: dict[str, dict[str, Any]] = {
            str(page): {"tables": []} for page in range(1, record["pages"] + 1)
        }
        for item, _level in doc.iterate_items(included_content_layers=ALL_LAYERS):
            if isinstance(item, TableItem):
                for page in sorted(pages_of(item)):
                    if str(page) in pages:
                        pages[str(page)]["tables"].append(table_json(item, doc))
        if ocr_kind:
            for page in range(1, record["pages"] + 1):
                pages[str(page)]["text"] = page_text(doc, page)
        result = {
            "tool": tool,
            "doc": record["id"],
            "sha256": record["sha256"],
            "created": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
            "pages": pages,
        }
        out = out_dir / f"{record['id']}.json"
        out.write_text(
            json.dumps(result, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n"
        )
        tables = sum(len(p["tables"]) for p in pages.values())
        seconds = time.perf_counter() - started
        print(
            f"{record['id']}: {record['pages']} pages, {tables} tables, {seconds:.1f} s", flush=True
        )
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
