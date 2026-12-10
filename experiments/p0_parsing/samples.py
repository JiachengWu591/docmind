"""Where the P0 samples are and where parser outputs go. Standard library only.

Samples sit in data/samples/{scans,tables,slides,images}/ (not committed). Outputs go to
data/reports/p0_parsing/ (not committed either: they contain the text of private documents).
For a dry run, DOCMIND_SAMPLES and DOCMIND_P0_REPORTS point somewhere else.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SAMPLES = Path(os.environ.get("DOCMIND_SAMPLES", REPO / "data" / "samples"))
REPORTS = Path(os.environ.get("DOCMIND_P0_REPORTS", REPO / "data" / "reports" / "p0_parsing"))
CONVERTED = REPORTS / "converted"  # PPTX -> PDF, made by convert_slides.py
SMOKE_PAGE = Path(__file__).resolve().parent / "smoke" / "smoke_page.png"  # for warm-up

KINDS = {
    "scans": {".pdf", ".png", ".jpg", ".jpeg", ".tif", ".tiff"},
    "tables": {".pdf"},
    "slides": {".pptx", ".pdf"},
    "images": {".png", ".jpg", ".jpeg", ".webp", ".bmp"},
}


@dataclass(frozen=True)
class Sample:
    kind: str
    path: Path

    @property
    def key(self) -> str:
        return f"{self.kind}/{self.path.stem}"

    def as_pdf_or_image(self) -> Path | None:
        """Input for parsers that cannot read PPTX: the LibreOffice-converted PDF."""
        if self.path.suffix.lower() != ".pptx":
            return self.path
        converted = CONVERTED / f"{self.path.stem}.pdf"
        return converted if converted.exists() else None


def discover() -> list[Sample]:
    found: list[Sample] = []
    for kind, extensions in KINDS.items():
        folder = SAMPLES / kind
        if folder.is_dir():
            found += [
                Sample(kind, p) for p in sorted(folder.iterdir()) if p.suffix.lower() in extensions
            ]
    return found


def run_dir(method: str, device: str) -> Path:
    return REPORTS / "runs" / f"{method}-{device}"


def write_page(method: str, device: str, sample: Sample, page: int, markdown: str) -> None:
    out = run_dir(method, device) / sample.key / f"page-{page:03d}.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(markdown, encoding="utf-8")


def write_timings(method: str, device: str, rows: list[dict[str, object]], extra: dict[str, object]) -> None:
    out = run_dir(method, device) / "timings.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        json.dumps({"method": method, "device": device, **extra, "rows": rows}, ensure_ascii=False, indent=1),
        encoding="utf-8",
    )
