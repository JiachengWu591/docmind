"""Does the title of the document help to find its chunks? Defined in eval/METRICS.md section 7.

    uv run --project backend --extra ingest python eval/tools/measure_titles.py run \
        data/eval_private --models http://127.0.0.1:8100
    uv run --project eval python eval/tools/measure_titles.py report data/eval_private

Run from the repository root, after eval/tools/ingest_set.py, with the model service of
docs/reports/P3.md section 1.7 running. `run` writes eval/rows/p3/titles.jsonl: ids, ranks and
yes or no. The way of today is searched again and has to give the ranks of retrieval.jsonl.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

EVAL = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(EVAL), str(EVAL / "tools"), str(EVAL.parent / "backend")]

from measure_retrieval import (  # noqa: E402
    CACHE,
    dev_questions,
    digest,
    document_id,
    has_answer,
    read_jsonl,
)

from evalset import retrieval_metrics as rm  # noqa: E402

ROWS = EVAL / "rows" / "p3" / "titles.jsonl"
RETRIEVAL = EVAL / "rows" / "p3" / "retrieval.jsonl"
MAX_TITLE = 120
NAMES = {"now": "现在，不加标题", "T1": "T1 从文档里取", "T2": "T2 文件名"}
# The questions that gave the idea. They cannot also be the evidence for it.
IDEA = {"qa-006", "qa-008", "qa-014", "qa-036", "qa-091"}
Row = dict[str, Any]


def title_in(blocks: Sequence[Row], pages: int) -> str:
    """T1: the first heading of page 1 and the text right after it, whole blocks, 120 characters."""
    if pages < 2:
        return ""
    first = [b for b in blocks if b["regions"][0]["page"] == 1]
    first = [b for b in first if b["kind"] not in ("figure", "table", "formula", "margin")]
    while first and first[0]["kind"] != "heading":
        first.pop(0)
    title = ""
    for block in first:
        longer = " ".join(f"{title} {block['text']}".split())
        if len(longer) > MAX_TITLE:
            break
        title = longer
    return title


def title_of_file(name: str, pages: int) -> str:
    """T2: the file name."""
    return re.sub(r"[_-]+", " ", Path(name).stem) if pages > 1 else ""


class Item:
    """A chunk with what the metrics want to know of it."""

    def __init__(self, doc: str, number: int, chunk: Row) -> None:
        from app.passages import passage

        self.doc, self.number = doc, number
        self.pages = {(doc, region["page"]) for region in chunk["regions"]}
        self.passage = passage(chunk["heading"], chunk["text"], chunk["description"])


async def run(args: argparse.Namespace) -> None:
    import numpy as np
    from ingest_set import rechunk
    from retrieval.client import HttpModels

    models = HttpModels(args.models)
    items: list[Item] = []
    titles: dict[str, dict[str, str]] = {"now": {}, "T1": {}, "T2": {}}
    for record in read_jsonl(args.dir / "docs.jsonl"):
        doc = record["id"]
        path = CACHE / args.dir.resolve().name / f"{doc}.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        rechunk(data)
        titles["now"][doc] = ""
        titles["T1"][doc] = title_in(data["blocks"], len(data["pages"]))
        titles["T2"][doc] = title_of_file(record["file"], len(data["pages"]))
        items += [Item(doc, number, chunk) for number, chunk in enumerate(data["chunks"])]
        if args.show and titles["T1"][doc] + titles["T2"][doc]:
            print(f"{doc}: T1 {titles['T1'][doc]!r}, T2 {titles['T2'][doc]!r}")
    # The order of equal scores, as in the database.
    items.sort(key=lambda item: (document_id(item.doc), item.number))

    async def vectors(texts: Sequence[str]) -> Any:
        found: list[list[float]] = []
        for start in range(0, len(texts), 16):
            found += [e.dense for e in (await models.embed(texts[start : start + 16])).embeddings]
        return np.array(found, dtype=np.float32)

    chunks = {}
    for name, title in titles.items():
        texts = [
            f"{title[item.doc]}\n{item.passage}"
            if title[item.doc] and (item.doc, 1) not in item.pages
            else item.passage
            for item in items
        ]
        chunks[name] = await vectors(texts)
        print(f"{name}: {sum(t != i.passage for t, i in zip(texts, items, strict=True))} changed")

    questions = dev_questions(args.dir)
    asked = await vectors([question["question"] for question in questions])
    rows = []
    for question, vector in zip(questions, asked, strict=True):
        answers = {(place["doc"], place["page"]) for place in question["evidence"]}
        row: Row = {"id": question["id"], "first_hit": {}, "answer_in_5": {}, "answer_in_10": {}}
        for name, matrix in chunks.items():
            order = np.argsort(-(matrix @ vector), kind="stable")
            ranked = [items[index] for index in order]
            row["first_hit"][name] = rm.first_hit([item.pages for item in ranked], answers)
            for many in (5, 10):
                hits = [item for item in ranked[:many] if item.pages & answers]
                row[f"answer_in_{many}"][name] = has_answer(question, hits)
        rows.append(row)
    text = "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows)
    ROWS.write_text(text, encoding="utf-8", newline="\n")
    run_of = {"metrics_sha256": digest(EVAL / "METRICS.md"), "rows_sha256": digest(ROWS)}
    (ROWS.parent / "titles.run.json").write_text(
        json.dumps(run_of, indent=1) + "\n", encoding="utf-8", newline="\n"
    )


def better_and_worse(rows: Sequence[Row], first: str, second: str) -> tuple[int, int, float]:
    """Questions whose first hit `second` moves up, and down, compared with `first`."""
    pairs = [(min(r["first_hit"][first], 21), min(r["first_hit"][second], 21)) for r in rows]
    up, down = sum(b < a for a, b in pairs), sum(b > a for a, b in pairs)
    return up, down, rm.sign_test(up, down)


def report(rows: list[Row]) -> None:
    before = {row["id"]: row["first_hit"]["A"] for row in read_jsonl(RETRIEVAL)}
    moved = [row["id"] for row in rows if row["first_hit"]["now"] != before[row["id"]]]
    print(f"和第一段的名次不一样的题：{'、'.join(moved) or '没有'}\n")
    print("| 做法 | Recall@5 | 排第 1 | 前 10 | 前 5 块里有答案 | 前 10 块里有答案 |")
    print("|---|---|---|---|---|---|")
    for name, label in NAMES.items():
        ranks = [row["first_hit"][name] for row in rows]
        recalls = [rm.recall(ranks, k)[0] for k in (5, 1, 10)]
        cells = [f"{recalls[0]}/{len(rows)}", str(recalls[1]), str(recalls[2])]
        for key in ("answer_in_5", "answer_in_10"):
            known = [row[key][name] for row in rows if row[key][name] is not None]
            cells.append(f"{sum(known)}/{len(known)}")
        print(f"| {label} | {' | '.join(cells)} |")
    print("\n| 比较 | 变好 | 变差 | p |\n|---|---|---|---|")
    others = [row for row in rows if row["id"] not in IDEA]
    for label, part in {"全部": rows, "去掉那 5 道": others}.items():
        for first, second in (("now", "T1"), ("now", "T2"), ("T1", "T2")):
            up, down, p = better_and_worse(part, first, second)
            print(f"| {first} → {second}，{label} | {up} | {down} | {p:.3f} |")
    print("\n名次变了的题（现在 / T1 / T2）：")
    for row in rows:
        ranks = [row["first_hit"][name] for name in NAMES]
        if len(set(ranks)) > 1:
            print(f"- {row['id']}：{' / '.join(map(str, ranks))}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("step", choices=["run", "report"])
    parser.add_argument("dir", type=Path, help="the evaluation set folder")
    parser.add_argument("--models", default="http://127.0.0.1:8100")
    parser.add_argument("--show", action="store_true", help="print the titles (private text!)")
    args = parser.parse_args()
    if args.step == "run":
        asyncio.run(run(args))
    report(read_jsonl(ROWS))


if __name__ == "__main__":
    main()
