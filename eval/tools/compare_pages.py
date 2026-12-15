"""Ten random pages, the page image next to what the pipeline made of it, for the owner to look at.

    uv run --project backend --extra ingest python eval/tools/compare_pages.py data/eval_private

Run from the repository root, after eval/tools/ingest_set.py. Writes data/reports/p2/compare.html,
one file that works without a network. It shows private documents and is not committed; the report
only names the pages.
"""

from __future__ import annotations

import argparse
import base64
import html
import json
import random
import sys
from io import BytesIO
from pathlib import Path
from typing import Any

import pypdfium2 as pdfium

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "backend"))

from app.geometry import Region  # noqa: E402

SEED = 20261214
PAGES = 10
PIXELS = 1100  # the longer side of a page image
OUT = REPO / "data/reports/p2/compare.html"
Row = dict[str, Any]

STYLE = """
:root { color-scheme: light; --ink: #1d2430; --soft: #5b6675; --line: #d8dde4; --back: #f3f5f8 }
* { box-sizing: border-box }
body { margin: 0; font: 15px/1.6 system-ui, "Microsoft YaHei", sans-serif; color: var(--ink);
       background: var(--back) }
header, section { max-width: 1500px; margin: 0 auto; padding: 24px }
h1 { font-size: 24px; margin: 0 0 8px } h2 { font-size: 18px; margin: 0 0 12px }
nav a { display: inline-block; margin: 4px 8px 4px 0; padding: 2px 10px;
        border: 1px solid var(--line); border-radius: 4px; background: #fff;
        color: inherit; text-decoration: none }
.pair { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); gap: 20px;
        align-items: start }
@media (max-width: 900px) { .pair { grid-template-columns: minmax(0, 1fr) } }
.page { position: relative; background: #fff; border: 1px solid var(--line) }
.page img { display: block; width: 100% }
.box { position: absolute; border: 2px solid; border-radius: 2px }
.box b, .chunk b.no { font: 600 12px/18px system-ui; color: #fff; padding: 0 6px;
                      border-radius: 3px }
.box b { position: absolute; top: -10px; left: -2px }
.text { --c: #1f6feb } .table { --c: #b54708 } .figure { --c: #1a7f4b }
.box { border-color: var(--c) } .box b, .chunk b.no { background: var(--c) }
.chunk { background: #fff; border: 1px solid var(--line); border-left: 4px solid var(--c);
         padding: 10px 14px; margin: 0 0 10px; overflow-x: auto }
.chunk p { margin: 6px 0 0; white-space: pre-wrap; overflow-wrap: anywhere }
.small { color: var(--soft); font-size: 13px }
table { border-collapse: collapse; margin-top: 8px; font-size: 13px }
td, th { border: 1px solid var(--line); padding: 3px 8px; text-align: left; vertical-align: top }
th { background: var(--back) }
"""
KINDS = {"text": "文字", "table": "表格", "figure": "图片"}


def table_html(table: Row) -> str:
    rows: list[list[str]] = [[] for _ in range(table["rows"])]
    for cell in table["cells"]:
        tag = "th" if cell.get("header") else "td"
        spans = "".join(
            f' {name}="{cell[name]}"' for name in ("rowspan", "colspan") if name in cell
        )
        rows[cell["row"]].append(f"<{tag}{spans}>{html.escape(cell['text'])}</{tag}>")
    return "<table>" + "".join(f"<tr>{''.join(row)}</tr>" for row in rows) + "</table>"


def page_html(number: int, doc: str, page: int, data: Row, pdf: pdfium.PdfDocument) -> str:
    [info] = [p for p in data["pages"] if p["page"] == page]
    scale = PIXELS / max(info["width"], info["height"])
    buffer = BytesIO()
    pdf[page - 1].render(scale=scale).to_pil().convert("RGB").save(buffer, "JPEG", quality=85)
    image = base64.b64encode(buffer.getvalue()).decode("ascii")
    chunks = [c for c in data["chunks"] if any(r["page"] == page for r in c["regions"])]
    boxes, texts = [], []
    for index, chunk in enumerate(chunks, start=1):
        first = True
        for region in chunk["regions"]:
            if region["page"] != page:
                continue
            view = Region(**region).in_view(info["height"])
            place = (
                f"left:{view.left / info['width']:.3%};top:{view.top / info['height']:.3%};"
                f"width:{view.width / info['width']:.3%};height:{view.height / info['height']:.3%}"
            )
            label = f"<b>{index}</b>" if first else ""
            boxes.append(f'<div class="box {chunk["kind"]}" style="{place}">{label}</div>')
            first = False
        pages = sorted({region["page"] for region in chunk["regions"]})
        notes = [KINDS[chunk["kind"]]]
        if len(pages) > 1:
            notes.append(f"跨第 {'、'.join(map(str, pages))} 页")
        if chunk["heading"]:
            notes.append(f"上面的标题：{html.escape(chunk['heading'])}")
        body = f"<p>{html.escape(chunk['text'])}</p>"
        if chunk.get("description"):
            body += f"<p><i>AI 生成的图片描述：</i>{html.escape(chunk['description'])}</p>"
        if chunk["table"]:
            body += table_html(chunk["table"])
        texts.append(
            f'<div class="chunk {chunk["kind"]}"><b class="no">{index}</b> '
            f'<span class="small">{" · ".join(notes)}</span>{body}</div>'
        )
    notes = ["有文字是 OCR 认的"] if info["ocr"] else []
    if info["problems"]:
        notes.append("标出的问题：" + "、".join(info["problems"]))
    return (
        f'<section id="p{number}"><h2>{number}. {doc} 第 {page} 页 '
        f'<span class="small">{"；".join(notes)}</span></h2><div class="pair">'
        f'<div class="page"><img alt="{doc} 第 {page} 页" src="data:image/jpeg;base64,{image}">'
        f"{''.join(boxes)}</div>"
        f"<div>{''.join(texts) or '<p>这一页没有文本块。</p>'}</div></div></section>"
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("dir", type=Path, help="the evaluation set folder")
    root: Path = parser.parse_args().dir.resolve()
    ingested = REPO / "data/cache/ingested" / root.name
    lines = (root / "docs.jsonl").read_text(encoding="utf-8").splitlines()
    records = {record["id"]: record for record in map(json.loads, lines)}
    every = [(doc, page) for doc, r in records.items() for page in range(1, r["pages"] + 1)]
    drawn = sorted(random.Random(SEED).sample(every, PAGES))  # noqa: S311 - a sample

    sections, links = [], []
    for number, (doc, page) in enumerate(drawn, start=1):
        source = root / records[doc]["file"]
        pdf = pdfium.PdfDocument(source if source.suffix == ".pdf" else ingested / f"{doc}.pdf")
        data = json.loads((ingested / f"{doc}.json").read_text(encoding="utf-8"))
        sections.append(page_html(number, doc, page, data, pdf))
        links.append(f'<a href="#p{number}">{doc} 第 {page} 页</a>')
        pdf.close()
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(
        '<!DOCTYPE html><html lang="zh"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f"<title>P2 解析抽查</title><style>{STYLE}</style></head><body><header>"
        "<h1>P2 解析抽查：随机 10 页</h1>"
        "<p>左边是原页面，框是文本块的位置；右边是入库后的内容，编号对应。"
        "蓝色是文字，橙色是表格，绿色是图片。"
        "看三件事：有没有漏字或错字，表格的行列对不对，框的位置对不对。</p>"
        f"<nav>{''.join(links)}</nav></header>{''.join(sections)}</body></html>",
        encoding="utf-8",
        newline="\n",
    )
    print(f"{OUT}: " + "、".join(f"{doc} 第 {page} 页" for doc, page in drawn))


if __name__ == "__main__":
    main()
