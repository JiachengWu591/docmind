"""Build the side-by-side comparison page and the timing summary from the parser runs.

    uv --directory docling run python ../build_compare.py

Writes, under data/reports/p0_parsing/ (not committed):
- compare.html: every sample page as an image next to each GPU run's output, for reading by eye;
- summary.md: seconds per page by parser, device and sample kind. Only numbers, so it can be
  copied into docs/reports/P0.md.
"""

from __future__ import annotations

import html
import json
from collections import defaultdict
from pathlib import Path

import pypdfium2
from PIL import Image

from samples import REPORTS, discover

RUN_ORDER = ["docling", "docling-noformula", "ppstructurev3", "paddleocr-vl"]
IMAGE_WIDTH = 900


def load_runs() -> list[dict]:
    runs = [json.loads(p.read_text(encoding="utf-8")) for p in (REPORTS / "runs").glob("*/timings.json")]
    return sorted(runs, key=lambda r: (RUN_ORDER.index(r["method"]), r["device"] != "gpu" and r["device"] != "cuda"))


def summary(runs: list[dict]) -> str:
    lines = [
        "| 方案 | 设备 | 类型 | 页数 | 每页耗时（s） | 失败或跳过 |",
        "|---|---|---|---|---|---|",
    ]
    for run in runs:
        by_kind: dict[str, list[float]] = defaultdict(lambda: [0, 0.0])
        problems: dict[str, int] = defaultdict(int)
        for row in run["rows"]:
            kind = row["sample"].split("/")[0]
            if "pages" in row:
                by_kind[kind][0] += row["pages"]
                by_kind[kind][1] += row["seconds"]
            else:
                problems[kind] += 1
        device = "GPU" if run["device"] in ("gpu", "cuda") else "CPU"
        if run.get("first_page_only"):
            device += "（只跑第 1 页）"
        for kind in sorted(set(by_kind) | set(problems)):
            pages, seconds = by_kind.get(kind, [0, 0.0])
            per_page = f"{seconds / pages:.2f}" if pages else "—"
            lines.append(
                f"| {run['method']} | {device} | {kind} | {pages} | {per_page} | {problems.get(kind, 0)} |"
            )
    peaks = [f"{r['method']} {r['gpu_peak_mb']} MB" for r in runs if r.get("gpu_peak_mb")]
    if peaks:
        lines += ["", "显存峰值：" + "，".join(peaks)]
    return "\n".join(lines) + "\n"


def page_images(source: Path | None, assets: Path, stem: str) -> list[str]:
    if source is None:
        return []
    names = []
    if source.suffix.lower() == ".pdf":
        pdf = pypdfium2.PdfDocument(source)
        for i, page in enumerate(pdf, start=1):
            image = page.render(scale=110 / 72).to_pil()
            image.thumbnail((IMAGE_WIDTH, IMAGE_WIDTH * 2))
            name = f"{stem}-p{i:03d}.png"
            image.save(assets / name)
            names.append(name)
        pdf.close()
    else:
        image = Image.open(source)
        image.thumbnail((IMAGE_WIDTH, IMAGE_WIDTH * 2))
        name = f"{stem}-p001.png"
        image.convert("RGB").save(assets / name)
        names.append(name)
    return names


def main() -> None:
    runs = load_runs()
    if not runs:
        raise SystemExit("no runs found: run docling/compare.py and paddle/compare.py first")
    (REPORTS / "summary.md").write_text(summary(runs), encoding="utf-8")
    gpu_runs = [r for r in runs if r["device"] in ("gpu", "cuda")]

    assets = REPORTS / "assets"
    assets.mkdir(parents=True, exist_ok=True)
    parts = [
        "<!doctype html><meta charset='utf-8'><title>P0 解析对比</title><style>"
        "body{font-family:system-ui,'Microsoft YaHei',sans-serif;margin:16px}"
        ".row{display:grid;grid-template-columns:repeat(" + str(len(gpu_runs) + 1) + ",minmax(0,1fr));"
        "gap:8px;margin-bottom:24px}"
        "pre{white-space:pre-wrap;font-size:13px;background:#f6f6f6;padding:8px;margin:0;overflow:auto;max-height:1200px}"
        "img{width:100%;border:1px solid #ccc}h2{margin-top:32px}h4{margin:0 0 4px}"
        "</style><h1>P0 解析对比（只在本机，不提交）</h1>"
        "<p>每行：左边是原页面，右边是各方案在 GPU 上的输出原文（Markdown，表格可能是 HTML 源码）。</p>"
        "<pre>" + html.escape(summary(runs)) + "</pre>"
    ]
    for sample in discover():
        stem = sample.key.replace("/", "__")
        images = page_images(sample.as_pdf_or_image(), assets, stem)
        page_count = max(
            [len(images)]
            + [len(list((REPORTS / "runs" / f"{r['method']}-{r['device']}" / sample.key).glob("page-*.md"))) for r in gpu_runs]
        )
        parts.append(f"<h2>{html.escape(sample.key)}（{html.escape(sample.path.name)}）</h2>")
        for page in range(1, page_count + 1):
            cells = [f"<div><h4>第 {page} 页</h4>"]
            cells.append(f"<img src='assets/{images[page - 1]}'>" if page <= len(images) else "<p>（无页面图）</p>")
            cells.append("</div>")
            for run in gpu_runs:
                md = REPORTS / "runs" / f"{run['method']}-{run['device']}" / sample.key / f"page-{page:03d}.md"
                text = md.read_text(encoding="utf-8") if md.exists() else "（没有输出）"
                cells.append(f"<div><h4>{html.escape(run['method'])}</h4><pre>{html.escape(text)}</pre></div>")
            parts.append("<div class='row'>" + "".join(cells) + "</div>")
    (REPORTS / "compare.html").write_text("".join(parts), encoding="utf-8")
    print(f"wrote {REPORTS / 'compare.html'} and summary.md")
    print(summary(runs))


if __name__ == "__main__":
    main()
