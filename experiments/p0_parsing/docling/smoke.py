"""Smoke test: run Docling on the synthetic image-only PDF (see ../make_smoke_page.py).

Full-page OCR with RapidOCR (Chinese), table structure and formula enrichment, on the GPU.
Models come from E:/models/docling (downloaded with scripts/download_models.py --dash-dirs).
Writes ../smoke/out/docling/smoke_page.md and prints the time of a second run.
"""

import os
import time
from pathlib import Path

# CodeFormulaV2 (formula enrichment) would otherwise pull GPU kernels from the Hugging Face
# Hub at load time; they need triton, which has no official Windows build.
os.environ.setdefault("USE_HUB_KERNELS", "NO")
os.environ.setdefault("HF_HUB_OFFLINE", "1")

from docling.datamodel.accelerator_options import AcceleratorDevice, AcceleratorOptions
from docling.datamodel.base_models import InputFormat
from docling.datamodel.pipeline_options import PdfPipelineOptions, RapidOcrOptions
from docling.document_converter import DocumentConverter, PdfFormatOption

SMOKE = Path(__file__).resolve().parent.parent / "smoke"
PDF = SMOKE / "smoke_page.pdf"

options = PdfPipelineOptions(
    artifacts_path="E:/models/docling",
    do_ocr=True,
    # torch backend: runs on the GPU and needs no onnxruntime.
    ocr_options=RapidOcrOptions(lang=["ch"], backend="torch", force_full_page_ocr=True),
    do_table_structure=True,
    do_formula_enrichment=True,
    accelerator_options=AcceleratorOptions(device=AcceleratorDevice.CUDA),
)
converter = DocumentConverter(
    format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=options)}
)
converter.convert(PDF)
started = time.perf_counter()
result = converter.convert(PDF)
seconds = time.perf_counter() - started
out = SMOKE / "out" / "docling"
out.mkdir(parents=True, exist_ok=True)
(out / "smoke_page.md").write_text(result.document.export_to_markdown(), encoding="utf-8")
print(f"docling: {seconds:.2f}s per page -> {out}", flush=True)
