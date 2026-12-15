"""A scanned document of 100 pages, for measuring how long ingestion takes (METRICS section 5).

    uv run --project backend --extra ingest python eval/tools/make_scan.py

Draws 100 of the pages of the private PDFs, renders them at 200 dpi in grey, and puts the JPEG
images into one PDF without a text layer: data/reports/p2/scan100.pdf (private, not committed).
"""

from __future__ import annotations

import json
import random
from collections import Counter
from io import BytesIO
from pathlib import Path

import pypdfium2 as pdfium

SEED = 20261214
PAGES = 100
DPI = 200
QUALITY = 80

REPO = Path(__file__).resolve().parents[2]
ROOT = REPO / "data/eval_private"
OUT = REPO / "data/reports/p2/scan100.pdf"


def main() -> None:
    lines = (ROOT / "docs.jsonl").read_text(encoding="utf-8").splitlines()
    documents = [d for d in map(json.loads, lines) if d["file"].endswith(".pdf")]
    every = [(d["id"], page) for d in documents for page in range(1, d["pages"] + 1)]
    drawn = sorted(random.Random(SEED).sample(every, PAGES))  # noqa: S311 - a sample
    files = {d["id"]: pdfium.PdfDocument(ROOT / d["file"]) for d in documents}

    scan = pdfium.PdfDocument.new()
    for doc, number in drawn:
        source = files[doc][number - 1]
        width, height = source.get_size()
        picture = source.render(scale=DPI / 72).to_pil().convert("L")
        buffer = BytesIO()
        picture.save(buffer, format="JPEG", quality=QUALITY)
        buffer.seek(0)
        page = scan.new_page(width, height)
        image = pdfium.PdfImage.new(scan)
        image.load_jpeg(buffer, inline=True)
        image.set_matrix(pdfium.PdfMatrix().scale(width, height))
        page.insert_obj(image)
        page.gen_content()
    OUT.parent.mkdir(parents=True, exist_ok=True)
    scan.save(OUT)

    check = pdfium.PdfDocument(OUT)
    text = sum(page.get_textpage().count_chars() for page in check)
    print(f"{len(check)} pages from {dict(Counter(doc for doc, _ in drawn))}")
    print(f"{OUT.stat().st_size / 1e6:.1f} MB, characters in the text layer: {text}")


if __name__ == "__main__":
    main()
