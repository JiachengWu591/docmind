"""What tells a question the documents answer from one they do not? (eval/METRICS.md section 11)

    uv run --project backend --extra ingest python eval/tools/measure_refusal.py run \
        data/eval_private --arm off --models http://127.0.0.1:8100
    uv run --project eval python eval/tools/measure_refusal.py report data/eval_private

`run` needs the model service with bge-reranker-base, and the answers of round 2 (eval/tools/
measure_answers.py http). Both steps write eval/rows/p3/refusal.jsonl: for each dev question the
similarity of the best chunk, the best score of the reranker among the passages that were given,
and whether the large model said that the documents do not say. No text.
"""

from __future__ import annotations

import argparse
import asyncio
import math
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

EVAL = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(EVAL), str(EVAL / "tools"), str(EVAL.parent / "backend")]

from measure_answers import (  # noqa: E402
    PRIVATE,
    all_questions,
    chunk_texts,
    withheld,
    write_jsonl,
)
from measure_retrieval import read_jsonl  # noqa: E402

ROWS = EVAL / "rows" / "p3" / "refusal.jsonl"
FULL = PRIVATE / "refusal.jsonl"
ENOUGH = 13  # of the 16, METRICS section 11
Row = dict[str, Any]


async def run(args: argparse.Namespace) -> None:
    from app.passages import passage
    from retrieval.client import HttpModels

    models = HttpModels(args.models)
    chunks = chunk_texts(args.dir, described=args.arm == "on")
    answers = {row["id"]: row for row in read_jsonl(PRIVATE / "answers" / f"{args.arm}.jsonl")}
    rows = []
    for question in all_questions(args.dir):
        row = answers[question["id"]]
        given = [chunks[item["doc"], item["ordinal"]] for item in row["given"]]
        passages = [passage(c["heading"], c["text"], c["description"]) for c in given]
        scores = await models.relevance(question["question"], passages)
        rows.append(
            {
                "id": question["id"],
                "kind": question["kind"],
                "type": question["type"],
                "similarity": round(row["top"], 4),
                "reranker": round(max(scores), 4),
                "model_refuses": row["status"] == "not_found",
            }
        )
        print(f"{len(rows)}", end="\r", flush=True)
    write_jsonl(FULL, rows)


def publish(rows: list[Row], hidden: set[str]) -> None:
    public = [
        {k: v for k, v in row.items() if k != "model_refuses"} if row["id"] in hidden else row
        for row in rows
    ]
    write_jsonl(ROWS, public)


def best(asked: Sequence[float], absent: Sequence[float], allowed: int) -> tuple[int, float]:
    """The most absent questions below a threshold that blocks at most `allowed` others."""
    threshold = sorted(asked)[allowed]  # blocked is what is below it
    return sum(score < threshold for score in absent), threshold


def report(rows: list[Row]) -> None:
    qa = [row for row in rows if row["kind"] == "qa"]
    refusals = [row for row in rows if row["kind"] == "refusal"]
    print("| 依据 | AUC | 误拦 0 | 误拦 ≤ 1 | 误拦 ≤ 2 | 误拦 ≤ 3 | 问答题 | 拒答题 |")
    print("|---|---|---|---|---|---|---|---|")
    for key, name in {"similarity": "S1 向量", "reranker": "S2 重排序"}.items():
        asked, absent = [r[key] for r in qa], [r[key] for r in refusals]
        wins = sum((a > b) + (a == b) / 2 for a in asked for b in absent)
        cells = [f"{wins / len(asked) / len(absent):.3f}"]
        cells += [str(best(asked, absent, allowed)[0]) for allowed in range(4)]
        for part in (asked, absent):
            ordered = sorted(part)
            cells.append(f"{ordered[0]:.2f} / {ordered[len(ordered) // 2]:.2f} / {ordered[-1]:.2f}")
        print(f"| {name} | {' | '.join(cells)} |")
    print("（误拦几列是 16 道拒答题里拦住几道；最后两列是最低 / 中位数 / 最高）")
    refused = sum(row["model_refuses"] for row in refusals)
    blocked = sum(row["model_refuses"] for row in qa)
    print(f"\nS3 大模型自己判断：拦住 {refused}/16，误拦 {blocked}/70")
    lowest = min(row["similarity"] for row in qa)
    floor = math.floor((lowest - 0.05) * 100) / 100
    caught = sum(row["similarity"] < floor for row in refusals)
    print(f"保底的阈值：{floor:.2f}（最低的问答题 {lowest:.4f}），拦住 {caught}/16")
    for wanted in (ENOUGH,):
        for key in ("similarity", "reranker"):
            threshold = sorted(row[key] for row in refusals)[wanted - 1]
            lost = sum(row[key] <= threshold for row in qa)
            print(f"{key}：要拦住 {wanted} 道，阈值 {threshold:.4f}，误拦 {lost}/70")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("step", choices=["run", "report"])
    parser.add_argument("dir", type=Path, help="the evaluation set folder")
    parser.add_argument("--arm", choices=["off", "on"], default="off")
    parser.add_argument("--models", default="http://127.0.0.1:8100")
    args = parser.parse_args()
    if args.step == "run":
        asyncio.run(run(args))
    rows = read_jsonl(FULL)
    publish(rows, withheld(all_questions(args.dir)))
    report(rows)


if __name__ == "__main__":
    main()
