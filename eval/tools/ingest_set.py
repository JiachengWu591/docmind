"""Run the ingestion pipeline over the documents of an evaluation set, and audit the result.

    uv run --project backend --extra ingest python eval/tools/ingest_set.py data/eval_private \
        --models E:/models/docling --soffice E:/LibreOffice/program/soffice.exe

Writes <out>/<doc id>.json (pages, chunks, seconds) and the PDFs made from images; <out> is
data/cache/ingested/<set> unless --out says otherwise, and is not committed. Documents already
there are skipped, --force redoes them, --audit-only parses nothing. --no-ocr and --no-tables
are for the comparison in eval/METRICS.md section 3; give them an --out of their own.

Two checks against the text layer as pdfium reads it, which is not what the parser uses:

- coverage: how many words of a page are in the chunks of that page. What is missing was lost.
- placement: how many words of a chunk are inside the regions stored with it. Only words that
  the text layer of the page has at all; the others were read from pictures.

Pages without a text layer (scans, screenshots, photos) are not part of either; the character
error rate on the annotated pages covers those. Nothing here reads questions, answers or
annotations, and nothing of a document's text is printed, unless --show asks for lost words.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
import unicodedata
from collections import Counter
from pathlib import Path
from typing import Any

import pypdfium2 as pdfium

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))

from app.geometry import Region  # noqa: E402
from app.models import FileKind  # noqa: E402
from ingest.blocks import Block, BlockKind, Cell, Table  # noqa: E402
from ingest.chunk import ChunkDraft, build_chunks  # noqa: E402
from ingest.convert import IngestError  # noqa: E402
from ingest.pipeline import Ingested, Pipeline  # noqa: E402

KINDS = {
    ".pdf": FileKind.PDF,
    ".pptx": FileKind.PPTX,
    ".png": FileKind.PNG,
    ".jpg": FileKind.JPEG,
    ".jpeg": FileKind.JPEG,
}


def to_json(result: Ingested, seconds: float) -> dict[str, Any]:
    return {
        "seconds": round(seconds, 1),
        "pages": [
            {
                "page": item.page.page,
                "width": item.page.width,
                "height": item.page.height,
                "status": item.status.value,
                "ocr": item.page.ocr,
                "problems": sorted(item.page.problems),
            }
            for item in result.pages
        ],
        "chunks": [chunk_json(chunk) for chunk in result.chunks],
        # Before chunking. measure_parsing.py compares these with the annotations.
        "blocks": [
            {
                "kind": block.kind.name.lower(),
                "text": block.text,
                "caption": block.caption,
                "caption_regions": [region.model_dump() for region in block.caption_regions],
                "description": block.description,
                "pages": sorted({region.page for region in block.regions}),
                "regions": [region.model_dump() for region in block.regions],
                "table": block.table.to_json() if block.table else None,
            }
            for block in result.blocks
        ],
    }


def rechunk(data: dict[str, Any]) -> None:
    """Make the chunks again from the stored blocks, after a change to ingest/chunk.py."""
    blocks = []
    for item in data["blocks"]:
        table = item["table"] and Table(
            item["table"]["rows"],
            item["table"]["cols"],
            tuple(Cell(**cell) for cell in item["table"]["cells"]),
        )
        blocks.append(
            Block(
                kind=BlockKind[item["kind"].upper()],
                text=item["text"],
                regions=tuple(Region(**region) for region in item["regions"]),
                caption=item["caption"],
                caption_regions=tuple(Region(**r) for r in item.get("caption_regions", [])),
                table=table,
                description=item["description"],
            )
        )
    slides = {page["page"] for page in data["pages"] if page["width"] > page["height"]}
    data["chunks"] = [chunk_json(chunk) for chunk in build_chunks(blocks, slides)]


def chunk_json(chunk: ChunkDraft) -> dict[str, Any]:
    return {
        "kind": chunk.kind.value,
        "text": chunk.text,
        "description": chunk.description,
        "heading": chunk.heading,
        "regions": [region.model_dump() for region in chunk.regions],
        "table": chunk.table,
    }


def squeeze(text: str) -> str:
    """Letters and digits only: spaces, hyphens and bullets differ between any two readers."""
    return re.sub(r"[\W_]+", "", unicodedata.normalize("NFKC", text)).casefold()


def words_of(text: str) -> list[str]:
    # pdfium marks a hyphen at a line end with U+FFFE; the parser puts the word back together.
    text = re.sub(r"[\ufffe\u00ad]\s*", "", text)
    return [word for part in text.split() if (word := squeeze(part))]


def audit(pdf_path: Path, data: dict[str, Any]) -> dict[str, Any]:
    chunks = data["chunks"]
    on_page: dict[int, str] = {}
    for chunk in chunks:
        for page in {region["page"] for region in chunk["regions"]}:
            text = " ".join(filter(None, [chunk["heading"], chunk["text"]]))
            on_page[page] = on_page.get(page, "") + "|" + squeeze(text)

    pages, lost, whole = {}, {}, {}
    pdf = pdfium.PdfDocument(pdf_path)
    textpages = [page.get_textpage() for page in pdf]
    for number, textpage in enumerate(textpages, start=1):
        words = words_of(textpage.get_text_range())
        if not words:
            continue
        whole[number] = "".join(words)
        # A page number alone is dropped on purpose.
        missing = [w for w in words if w not in on_page.get(number, "") and w != str(number)]
        pages[number] = (len(words) - len(missing), len(words))
        if missing:
            lost[number] = missing

    placed = total = 0
    for chunk in chunks:
        if any(region["page"] not in pages for region in chunk["regions"]):
            continue
        inside = ""
        for region in chunk["regions"]:
            # Half a point around the box: pdfium leaves out characters that touch its edge.
            # `get_text_bounded` wants the coordinates of the unrotated page; none is rotated.
            textpage = textpages[region["page"] - 1]
            inside += squeeze(
                textpage.get_text_bounded(
                    region["x0"] - 0.5, region["y0"] - 0.5, region["x1"] + 0.5, region["y1"] + 0.5
                )
            )
        known = "".join(whole[page] for page in {region["page"] for region in chunk["regions"]})
        words = [word for word in words_of(chunk["text"]) if len(word) > 1 and word in known]
        placed += sum(word in inside for word in words)
        total += len(words)
    pdf.close()
    return {
        "found": sum(found for found, _ in pages.values()),
        "words": sum(words for _, words in pages.values()),
        "pages": pages,
        "lost": lost,
        "placed": placed,
        "chunk_words": total,
    }


def write(path: Path, data: dict[str, Any]) -> None:
    text = json.dumps(data, ensure_ascii=False, indent=1) + "\n"
    path.write_text(text, encoding="utf-8", newline="\n")


def percent(part: int, whole: int) -> str:
    return f"{part / whole:7.2%}" if whole else "      –"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("dir", type=Path, help="the evaluation set folder")
    parser.add_argument("--out", type=Path)
    parser.add_argument("--docs", help="only these document ids, comma separated")
    parser.add_argument("--models", type=Path, default=Path("/models"))
    parser.add_argument("--soffice", default="soffice")
    parser.add_argument("--threads", type=int, default=4)
    parser.add_argument("--no-ocr", action="store_true", help="text layer only, for comparison")
    parser.add_argument("--no-tables", action="store_true", help="no table structure")
    parser.add_argument("--force", action="store_true", help="redo documents already done")
    parser.add_argument("--audit-only", action="store_true")
    parser.add_argument("--rechunk", action="store_true", help="only make the chunks again")
    parser.add_argument("--show", action="store_true", help="print lost words (private text!)")
    args = parser.parse_args()

    root: Path = args.dir.resolve()
    out: Path = args.out or Path("data/cache/ingested") / root.name
    out.mkdir(parents=True, exist_ok=True)
    records = [
        json.loads(line)
        for line in (root / "docs.jsonl").read_text(encoding="utf-8-sig").splitlines()
        if line.strip()
    ]
    if args.docs:
        records = [record for record in records if record["id"] in args.docs.split(",")]

    pipeline = None
    failed = 0
    for record in records:
        target = out / f"{record['id']}.json"
        if args.rechunk and target.exists():
            data = json.loads(target.read_text(encoding="utf-8"))
            rechunk(data)
            write(target, data)
        if args.rechunk or args.audit_only or (target.exists() and not args.force):
            continue
        if pipeline is None:
            from ingest.parser import DoclingParser

            docling = DoclingParser(
                args.models, args.threads, ocr=not args.no_ocr, tables=not args.no_tables
            )
            pipeline = Pipeline(docling, describer=None, soffice=args.soffice, max_pages=500)
        source = root / record["file"]
        started = time.perf_counter()
        try:
            result = pipeline.run(source, KINDS[source.suffix.lower()], target.with_suffix(".pdf"))
        except IngestError as exc:
            print(f"{record['id']}: FAILED {exc.reason.value}", flush=True)
            failed += 1
            continue
        data = to_json(result, time.perf_counter() - started)
        write(target, data)
        print(f"{record['id']}: {len(data['pages'])} pages, {data['seconds']} s", flush=True)

    print(
        "\n| doc | pages | s/page | text | table | figure | OCR | coverage | placement | problems |"
    )
    print("|---|---|---|---|---|---|---|---|---|---|")
    sums: Counter[str] = Counter()
    for record in records:
        target = out / f"{record['id']}.json"
        if not target.exists():
            continue
        data = json.loads(target.read_text(encoding="utf-8"))
        source = root / record["file"]
        pdf = source if source.suffix.lower() == ".pdf" else target.with_suffix(".pdf")
        result_audit = audit(pdf, data)
        kinds = Counter(chunk["kind"] for chunk in data["chunks"])
        problems = Counter(p for page in data["pages"] for p in page["problems"])
        for key in ("found", "words", "placed", "chunk_words"):
            sums[key] += result_audit[key]
        sums["pages"] += len(data["pages"])
        print(
            f"| {record['id']} | {len(data['pages'])} | {data['seconds'] / len(data['pages']):.1f} "
            f"| {kinds['text']} | {kinds['table']} | {kinds['figure']} "
            f"| {sum(page['ocr'] for page in data['pages'])} "
            f"| {percent(result_audit['found'], result_audit['words'])} "
            f"| {percent(result_audit['placed'], result_audit['chunk_words'])} "
            f"| {', '.join(f'{name} {count}' for name, count in sorted(problems.items()))} |"
        )
        worst = sorted(result_audit["pages"].items(), key=lambda item: item[1][0] - item[1][1])
        for number, (found, words) in worst[:3]:
            if found < words and args.show:
                print(
                    f"    page {number}: {words - found} of {words} lost:",
                    " ".join(result_audit["lost"][number][:30]),
                )
    print(
        f"\n{sums['pages']} pages. Coverage {sums['found']}/{sums['words']} words"
        f" ({percent(sums['found'], sums['words']).strip()}), placement"
        f" {sums['placed']}/{sums['chunk_words']}"
        f" ({percent(sums['placed'], sums['chunk_words']).strip()})."
    )
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
