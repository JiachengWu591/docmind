"""Convert slides/*.pptx to PDF with LibreOffice (headless), as the ingestion pipeline will.

Paddle pipelines cannot read PPTX, and PROJECT_SPEC §3 converts PPTX to PDF anyway. Without
LibreOffice installed this prints a notice and exits; Docling still reads PPTX natively.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

from samples import CONVERTED, discover

CANDIDATES = [
    shutil.which("soffice"),
    "E:/LibreOffice/program/soffice.exe",  # where it is installed on the dev machine
    "C:/Program Files/LibreOffice/program/soffice.exe",
    "C:/Program Files (x86)/LibreOffice/program/soffice.exe",
]


def main() -> None:
    soffice = next((c for c in CANDIDATES if c and Path(c).exists()), None)
    slides = [s for s in discover() if s.kind == "slides" and s.path.suffix.lower() == ".pptx"]
    if not slides:
        print("no .pptx samples")
        return
    if soffice is None:
        print("LibreOffice not found: PPTX samples will be parsed by Docling only")
        return
    CONVERTED.mkdir(parents=True, exist_ok=True)
    for sample in slides:
        subprocess.run(
            [soffice, "--headless", "--convert-to", "pdf", "--outdir", str(CONVERTED), str(sample.path)],
            check=True,
            timeout=600,
        )
        print(f"converted {sample.path.name}")


if __name__ == "__main__":
    main()
