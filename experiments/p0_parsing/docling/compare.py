"""Run Docling on every P0 sample and save per-page Markdown and timings.

    uv run python compare.py --device cuda
    uv run python compare.py --device cpu --kinds scans
    uv run python compare.py --device cpu --kinds scans --no-formula   # saved as docling-noformula

Scans and images: full-page OCR (RapidOCR, Chinese). Text PDFs and slide PDFs: text layer,
OCR only for bitmaps. PPTX: Docling's native reader (no OCR, no conversion). Table structure
and formula enrichment are on. Model loading is excluded from timings by a warm-up run.
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path

os.environ.setdefault("USE_HUB_KERNELS", "NO")  # hub kernels need triton (no Windows build)
os.environ.setdefault("HF_HUB_OFFLINE", "1")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import torch  # noqa: E402
from docling.datamodel.accelerator_options import AcceleratorDevice, AcceleratorOptions  # noqa: E402
from docling.datamodel.base_models import InputFormat  # noqa: E402
from docling.datamodel.pipeline_options import PdfPipelineOptions, RapidOcrOptions  # noqa: E402
from docling.document_converter import (  # noqa: E402
    DocumentConverter,
    ImageFormatOption,
    PdfFormatOption,
)
from samples import SMOKE_PAGE, discover, write_page, write_timings  # noqa: E402

ARTIFACTS = os.environ.get("DOCMIND_DOCLING_MODELS", "E:/models/docling")


def converter(device: str, force_ocr: bool, formula: bool) -> DocumentConverter:
    options = PdfPipelineOptions(
        artifacts_path=ARTIFACTS,
        do_ocr=True,
        ocr_options=RapidOcrOptions(lang=["ch"], backend="torch", force_full_page_ocr=force_ocr),
        do_table_structure=True,
        do_formula_enrichment=formula,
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


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--device", choices=["cuda", "cpu"], required=True)
    parser.add_argument("--kinds", default="scans,tables,slides,images")
    parser.add_argument("--no-formula", action="store_true", help="skip formula recognition (CodeFormulaV2)")
    args = parser.parse_args()
    kinds = set(args.kinds.split(","))
    samples = [s for s in discover() if s.kind in kinds]
    if not samples:
        raise SystemExit("no samples found")

    method = "docling-noformula" if args.no_formula else "docling"
    formula = not args.no_formula
    converters = {True: converter(args.device, True, formula), False: converter(args.device, False, formula)}
    for conv in converters.values():
        conv.convert(SMOKE_PAGE)  # warm-up: load models outside the timings
    if args.device == "cuda":
        torch.cuda.reset_peak_memory_stats()

    rows: list[dict[str, object]] = []
    for sample in samples:
        conv = converters[sample.kind in ("scans", "images")]
        started = time.perf_counter()
        try:
            result = conv.convert(sample.path)
        except Exception as error:  # record and go on: one bad file must not stop the run
            rows.append({"sample": sample.key, "error": f"{type(error).__name__}: {error}"})
            print(f"FAILED {sample.key}: {error}", flush=True)
            continue
        seconds = time.perf_counter() - started
        doc = result.document
        pages = max(doc.num_pages(), 1)
        for page in range(1, pages + 1):
            markdown = doc.export_to_markdown(page_no=page) if doc.num_pages() else doc.export_to_markdown()
            write_page(method, args.device, sample, page, markdown)
        rows.append({"sample": sample.key, "pages": pages, "seconds": round(seconds, 2)})
        print(f"{sample.key}: {pages} pages, {seconds / pages:.2f} s/page", flush=True)

    extra: dict[str, object] = {"threads": torch.get_num_threads()}
    if args.device == "cuda":
        extra["gpu_peak_mb"] = round(torch.cuda.max_memory_allocated() / 2**20)
    write_timings(method, args.device, rows, extra)


if __name__ == "__main__":
    main()
