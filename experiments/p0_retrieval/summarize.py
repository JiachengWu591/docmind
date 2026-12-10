"""Print Markdown tables from results/*.json (written by bench.py).

    uv run python summarize.py              # project documents as test text
    uv run python summarize.py --samples    # P0 sample text (results/*-samples.json)
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

RESULTS = Path(__file__).with_name("results")
ORDER = {"cuda": 0, "cpu": 1}


def label(r: dict) -> str:
    if r["device"] == "cuda":
        return f"GPU（{r['gpu']}，fp16）"
    return f"CPU {r['threads']} 线程"


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")  # Windows consoles default to a legacy code page
    samples = "--samples" in sys.argv[1:]
    paths = [p for p in sorted(RESULTS.glob("*.json")) if p.stem.endswith("-samples") == samples]
    runs = [json.loads(p.read_text(encoding="utf-8")) for p in paths]
    runs.sort(key=lambda r: (r["task"], ORDER[r["device"]], -r["threads"]))

    embed = [r for r in runs if r["task"] == "embed"]
    if embed:
        r0 = embed[0]
        print(
            f"bge-m3（稠密 + 稀疏），{r0['passages']['count']} 个文本块，平均 "
            f"{r0['avg_chunk_chars']} 字 / {r0['avg_chunk_tokens']} token\n"
        )
        print("| 设备 | 入库吞吐（块/秒） | 单个问题生成向量 中位数 / p95（ms） | 内存增加（MB） | 显存峰值（MB） | 加载（s） |")
        print("|---|---|---|---|---|---|")
        for r in embed:
            print(
                f"| {label(r)} | {r['passages']['per_second']} | {r['query_ms']['median']} / "
                f"{r['query_ms']['p95']} | {r['rss_mb_added']} | {r.get('gpu_peak_mb', '—')} | "
                f"{r['load_seconds']} |"
            )
        print()

    rerank = [r for r in runs if r["task"].startswith("rerank")]
    if rerank:
        print("| 重排序模型 | 设备 | 20 块（ms，中位数） | 50 块（ms，中位数） | 内存增加（MB） | 显存峰值（MB） |")
        print("|---|---|---|---|---|---|")
        for r in rerank:
            print(
                f"| {r['model']} | {label(r)} | {r['rerank']['20']['median_ms']} | "
                f"{r['rerank']['50']['median_ms']} | {r['rss_mb_added']} | {r.get('gpu_peak_mb', '—')} |"
            )
        print()
        for r in (r for r in rerank if "sanity" in r):
            s = r["sanity"]
            print(f"- {r['model']} / {label(r)}：「{s['question']}」排第一的块开头：{s['top_chunk_start']!r}")


if __name__ == "__main__":
    main()
