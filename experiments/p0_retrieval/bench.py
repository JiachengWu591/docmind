"""P0 speed test for bge-m3 (dense + sparse) and two bge rerankers.

Models are run directly with transformers and timed around the forward pass. An earlier
run through FlagEmbedding's wrappers (kept in results/flagembedding-wrapper/) was
inflated: FlagEmbedding runs one extra full forward pass on every call to probe the batch
size, which doubles the time of a single query or of a single rerank batch.

One model per run, so memory numbers are clean. Examples:

    uv run python bench.py embed       --device cuda
    uv run python bench.py embed       --device cpu
    uv run python bench.py embed       --device cpu --threads 4
    uv run python bench.py rerank-v2m3 --device cpu --threads 4

--threads 4 approximates a 4-vCPU cloud server without a GPU (the machine the P0 report
§5 recommends). Only roughly: this is a power-limited laptop CPU, and cloud vCPUs differ.

Test text: by default the project's own Chinese documents, split into ~400-character
chunks. With --text-dir, the parser outputs of the P0 samples instead (page-*.md under
that folder, e.g. data/reports/p0_parsing_full/runs/docling-cuda); that text is private, so
none of it is written to the results and the reranker sanity check is skipped. Results go
to results/<task>-<device>[-t<threads>][-samples].json.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import re
import statistics
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
DOCS = ["PROJECT_SPEC.md", "docs/项目书.md", "IMPLEMENTATION_PROMPTS.md", "CLAUDE.md"]
MODELS = {
    "embed": "BAAI/bge-m3",
    "rerank-v2m3": "BAAI/bge-reranker-v2-m3",
    "rerank-base": "BAAI/bge-reranker-base",
}
QUERIES = [
    "Recall@5 的门槛是多少？",
    "拒答阈值在哪个集合上定？",
    "test 集每次发布可以跑几次？",
    "为什么空间过滤必须写在检索查询里面？",
    "扫描件 OCR 的字符错误率要求是多少？",
    "PPTX 上传以后怎么显示出处？",
    "日志里记录哪些内容？",
    "每个问题的 API 费用上限是多少？",
    "部署时为什么要注意 ICP 备案？",
    "大模型第二评分人怎么用？",
    "P4 安全阶段要测什么？",
    "表格在切块时怎么处理？",
    "What is the latency target for answering a question?",
    "Which license must dependencies avoid?",
    "删除资料时要删掉哪些东西？",
    "公开演示集有多少题？",
    "P6 每周的运行报告包括什么？",
    "出处检查失败会怎样？",
    "私有评测集为什么不提交进仓库？",
    "embedding 和重排序在哪里运行？",
]
TARGET_CHARS = 400
N_PASSAGES = 256
RERANK_SIZES = (20, 50)
MAX_LENGTH = 512


def make_chunks(text_dir: Path | None = None) -> list[str]:
    if text_dir is None:
        texts = [(ROOT / rel).read_text(encoding="utf-8") for rel in DOCS]
    else:  # parser Markdown: drop HTML tags (tables, image boxes) and image placeholders
        texts = [
            re.sub(r"<!--.*?-->|<[^>]+>", " ", page.read_text(encoding="utf-8"))
            for page in sorted(text_dir.rglob("page-*.md"))
        ]
    chunks: list[str] = []
    for text in texts:
        current = ""
        for para in (p.strip() for p in text.split("\n\n")):
            if not para:
                continue
            if current and len(current) + len(para) > TARGET_CHARS:
                chunks.append(current)
                current = ""
            current = f"{current}\n\n{para}" if current else para
        if current:
            chunks.append(current)
    return [c for c in chunks if len(c) >= 50]


def percentile(values: list[float], q: float) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, round(q * (len(ordered) - 1)))]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("task", choices=sorted(MODELS))
    parser.add_argument("--device", choices=["cuda", "cpu"], required=True)
    parser.add_argument("--threads", type=int, default=0, help="CPU threads (0 = torch default)")
    parser.add_argument("--models-dir", default=os.environ.get("DOCMIND_MODELS", "E:/models"))
    parser.add_argument("--text-dir", type=Path, help="chunk parser outputs from here (see above)")
    args = parser.parse_args()

    # Thread limits must be set before torch is imported.
    if args.threads:
        for var in ("OMP_NUM_THREADS", "MKL_NUM_THREADS"):
            os.environ[var] = str(args.threads)

    import psutil
    import torch
    from transformers import AutoModel, AutoModelForSequenceClassification, AutoTokenizer

    if args.threads:
        torch.set_num_threads(args.threads)
    device = torch.device(args.device)
    dtype = torch.float16 if args.device == "cuda" else torch.float32
    process = psutil.Process()
    rss_before = process.memory_info().rss
    model_path = Path(args.models_dir) / MODELS[args.task]

    chunks = make_chunks(args.text_dir)
    passages = (chunks * (N_PASSAGES // len(chunks) + 1))[:N_PASSAGES]

    def sync() -> None:
        if args.device == "cuda":
            torch.cuda.synchronize()

    started = time.perf_counter()
    tokenizer = AutoTokenizer.from_pretrained(model_path)
    if args.task == "embed":
        model = AutoModel.from_pretrained(model_path, dtype=dtype).to(device).eval()
        # bge-m3 sparse head: token weights = relu(linear(hidden state)).
        sparse_linear = torch.nn.Linear(model.config.hidden_size, 1)
        sparse_linear.load_state_dict(torch.load(model_path / "sparse_linear.pt", map_location="cpu"))
        sparse_linear = sparse_linear.to(device, dtype).eval()
    else:
        model = AutoModelForSequenceClassification.from_pretrained(model_path, dtype=dtype)
        model = model.to(device).eval()
    sync()
    load_seconds = time.perf_counter() - started

    result: dict[str, Any] = {
        "task": args.task,
        "model": MODELS[args.task],
        "method": "transformers forward pass, timed directly",
        "device": args.device,
        "threads": torch.get_num_threads(),
        "dtype": str(dtype).removeprefix("torch."),
        "torch": torch.__version__,
        "gpu": torch.cuda.get_device_name(0) if args.device == "cuda" else None,
        "machine": f"{platform.system()} {platform.release()}, {os.cpu_count()} logical CPUs",
        "distinct_chunks": len(chunks),
        "avg_chunk_chars": round(statistics.mean(len(c) for c in passages)),
        "avg_chunk_tokens": round(
            statistics.mean(
                len(tokenizer(c, truncation=True, max_length=MAX_LENGTH)["input_ids"]) for c in passages
            )
        ),
        "load_seconds": round(load_seconds, 2),
    }

    @torch.inference_mode()
    def embed(texts: list[str]) -> None:
        inputs = tokenizer(
            texts, padding=True, truncation=True, max_length=MAX_LENGTH, return_tensors="pt"
        ).to(device)
        hidden = model(**inputs).last_hidden_state
        torch.nn.functional.normalize(hidden[:, 0], dim=-1)  # dense vector
        torch.relu(sparse_linear(hidden))  # sparse token weights

    @torch.inference_mode()
    def rerank(query: str, texts: list[str]) -> list[float]:
        inputs = tokenizer(
            [query] * len(texts),
            texts,
            padding=True,
            truncation="only_second",
            max_length=MAX_LENGTH,
            return_tensors="pt",
        ).to(device)
        return model(**inputs).logits.view(-1).float().tolist()

    if args.task == "embed":
        embed(passages[:8])
        embed([QUERIES[0]])
        sync()
        batch = 32 if args.device == "cuda" else 16
        ordered = sorted(passages, key=len, reverse=True)  # less padding, like FlagEmbedding
        started = time.perf_counter()
        for i in range(0, len(ordered), batch):
            embed(ordered[i : i + batch])
        sync()
        seconds = time.perf_counter() - started
        result["passages"] = {
            "count": len(passages),
            "batch_size": batch,
            "seconds": round(seconds, 2),
            "per_second": round(len(passages) / seconds, 1),
        }
        latencies = []
        for query in QUERIES:
            started = time.perf_counter()
            embed([query])
            sync()
            latencies.append((time.perf_counter() - started) * 1000)
        result["query_ms"] = {
            "count": len(latencies),
            "median": round(statistics.median(latencies), 1),
            "p95": round(percentile(latencies, 0.95), 1),
        }
    else:
        rerank(QUERIES[0], passages[:4])
        sync()
        repeats = 5 if args.device == "cuda" else 3
        timings: dict[str, Any] = {}
        for size in RERANK_SIZES:
            times = []
            for r in range(repeats):
                started = time.perf_counter()
                rerank(QUERIES[r % len(QUERIES)], passages[r * size : (r + 1) * size])
                sync()
                times.append((time.perf_counter() - started) * 1000)
            timings[str(size)] = {
                "repeats": repeats,
                "median_ms": round(statistics.median(times)),
                "max_ms": round(max(times)),
            }
        result["rerank"] = timings
    if args.task != "embed" and args.text_dir is None:
        # Sanity check that the model ranks sensibly: best chunk for one question.
        question = "test 集每次发布可以跑几次？"
        scores: list[float] = []
        for i in range(0, len(chunks), 16):
            scores += rerank(question, chunks[i : i + 16])
        best = max(range(len(chunks)), key=lambda i: scores[i])
        result["sanity"] = {"question": question, "top_chunk_start": chunks[best][:80]}

    result["rss_mb_added"] = round((process.memory_info().rss - rss_before) / 2**20)
    if args.device == "cuda":
        result["gpu_peak_mb"] = round(torch.cuda.max_memory_allocated() / 2**20)

    name = f"{args.task}-{args.device}" + (f"-t{args.threads}" if args.threads else "")
    name += "-samples" if args.text_dir else ""
    out = Path(__file__).with_name("results") / f"{name}.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps(result, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"wrote {out.name}")


if __name__ == "__main__":
    main()
