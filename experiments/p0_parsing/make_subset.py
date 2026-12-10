"""Cut the P0 samples down to the pages used for the side-by-side comparison.

    uv --directory docling run python ../make_subset.py

Reads data/samples/subset.json (not committed, since it names private files):
    {"copy_all": ["scans", "images"],
     "pages": {"tables/report.pdf": [14, 16], "slides/topic1.pdf": [13]}}
"copy_all" kinds are copied whole; for the other kinds only the listed PDFs and pages are kept
(1-based page numbers). Writes data/reports/p0_parsing/samples/<kind>/..., which run_all.sh then
uses through DOCMIND_SAMPLES. Non-ASCII file names are replaced by <kind>-NN, because some OCR
libraries cannot open them on Windows; the mapping is written to samples/names.json.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pypdfium2

REPO = Path(__file__).resolve().parents[2]
SOURCE = REPO / "data" / "samples"
TARGET = REPO / "data" / "reports" / "p0_parsing" / "samples"


def safe_name(kind: str, index: int, path: Path, suffix: str) -> str:
    stem = path.stem
    return f"{stem}{suffix}" if stem.isascii() and " " not in stem else f"{kind}-{index:02d}{suffix}"


def main() -> None:
    plan = json.loads((SOURCE / "subset.json").read_text(encoding="utf-8"))
    if TARGET.exists():
        shutil.rmtree(TARGET)
    names: dict[str, str] = {}
    for kind in plan.get("copy_all", []):
        (TARGET / kind).mkdir(parents=True)
        for i, src in enumerate(sorted(p for p in (SOURCE / kind).iterdir() if p.is_file()), start=1):
            dst = TARGET / kind / safe_name(kind, i, src, src.suffix.lower())
            shutil.copyfile(src, dst)
            names[f"{kind}/{dst.name}"] = f"{kind}/{src.name}"
    for i, (rel, pages) in enumerate(sorted(plan["pages"].items()), start=1):
        src = SOURCE / rel
        kind = rel.split("/")[0]
        (TARGET / kind).mkdir(parents=True, exist_ok=True)
        stem = Path(safe_name(kind, i, src, "")).name
        dst = TARGET / kind / f"{stem}-p{'-'.join(str(p) for p in pages)}.pdf"
        whole = pypdfium2.PdfDocument(src)
        part = pypdfium2.PdfDocument.new()
        part.import_pages(whole, [p - 1 for p in pages])
        part.save(dst)
        part.close()
        whole.close()
        names[f"{kind}/{dst.name}"] = f"{rel} pages {pages}"
    (TARGET / "names.json").write_text(json.dumps(names, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{len(names)} files in {TARGET}")


if __name__ == "__main__":
    main()
