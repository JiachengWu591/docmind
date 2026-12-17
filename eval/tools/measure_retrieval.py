"""Compare ways of searching on the dev questions, as defined in eval/METRICS.md section 6.

    docker compose -f backend/compose.test.yml up -d --wait
    # one model service for each reranker, from the worker's image, see docs/reports/P3.md
    uv run --project backend --extra ingest python eval/tools/measure_retrieval.py run \
        data/eval_private --models http://127.0.0.1:8100 --models-v2 http://127.0.0.1:8101
    uv run --project eval python eval/tools/measure_retrieval.py report data/eval_private

Run from the repository root, after eval/tools/ingest_set.py has ingested the set.

`run` puts all documents into one space of a database of its own, has the worker's code make the
vectors, and searches with the real code. It writes eval/rows/p3/retrieval.jsonl: one line for
each question with ids, ranks and yes or no, nothing of questions or documents. `report` prints
the tables from that file alone. How long a search takes: eval/tools/time_search.py.

Only the dev questions are ever kept in memory, the others are dropped line by line.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import sys
import uuid
from collections.abc import AsyncIterator, Callable, Iterable, Sequence
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

EVAL = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(EVAL), str(EVAL / "tools"), str(EVAL.parent / "backend")]

from evalset import parsing_metrics as pm  # noqa: E402
from evalset import retrieval_metrics as rm  # noqa: E402

ROWS = EVAL / "rows" / "p3" / "retrieval.jsonl"
CACHE = Path("data/cache/ingested")
TEST_SERVER = "postgresql://postgres:test-only@127.0.0.1:55432/postgres"
Row = dict[str, Any]

# Judged by reading in P2, not by the word rule (METRICS section 3).
BY_HAND = {"qa-002", "qa-063", "qa-080", "qa-114", "qa-115", "qa-146", "qa-171"}
NAMES = {
    "A": "A 纯向量",
    "K": "只用关键词（不是候选）",
    "B": "B 混合，权重 0.5",
    "B-0.3": "B 混合，权重 0.3",
    "B-1.0": "B 混合，权重 1.0",
    "B-rrf": "B 混合，按名次融合",
    "C": "C 重排 20 块，base",
    "C-10": "C 重排 10 块，base",
    "C-v2-10": "C 重排 10 块，v2-m3",
    "C-v2-20": "C 重排 20 块，v2-m3",
}
TYPES = ["fact", "number", "table", "figure", "formula", "multi"]


def read_jsonl(path: Path) -> list[Row]:
    lines = path.read_text(encoding="utf-8-sig").splitlines()
    return [json.loads(line) for line in lines if line.strip()]


def questions_in(root: Path, file: str, split: str) -> list[Row]:
    """The questions of one file and one split. The others are dropped line by line."""
    lock = json.loads((EVAL / "locks" / "private.json").read_text(encoding="utf-8"))
    wanted = set(lock["split"]["files"][file][split])
    with (root / file).open(encoding="utf-8-sig") as lines:
        questions = (json.loads(line) for line in lines if line.strip())
        return sorted((q for q in questions if q["id"] in wanted), key=lambda q: str(q["id"]))


def dev_questions(root: Path) -> list[Row]:
    return questions_in(root, "qa.jsonl", "dev")


# --- The space ------------------------------------------------------------------------------------


@asynccontextmanager
async def database(server: str) -> AsyncIterator[Any]:
    """A new database with all tables, deleted afterwards."""
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import NullPool, make_url, text
    from sqlalchemy.ext.asyncio import create_async_engine

    url = make_url(server).set(drivername="postgresql+asyncpg")
    name = f"docmind_eval_{uuid.uuid4().hex}"
    admin = create_async_engine(url, poolclass=NullPool, isolation_level="AUTOCOMMIT")
    async with admin.connect() as connection:
        await connection.execute(text(f'CREATE DATABASE "{name}"'))
    try:
        config = Config(toml_file=EVAL.parent / "backend" / "pyproject.toml")
        config.attributes["url"] = url.set(database=name)
        await asyncio.to_thread(command.upgrade, config, "head")
        engine = create_async_engine(url.set(database=name))
        yield engine
        await engine.dispose()
    finally:
        async with admin.connect() as connection:
            await connection.execute(text(f'DROP DATABASE "{name}" WITH (FORCE)'))


def document_id(doc: str) -> uuid.UUID:
    """Always the same, because equal scores are sorted by it."""
    return uuid.uuid5(uuid.NAMESPACE_URL, f"docmind-eval/{doc}")


async def fill(
    sessions: Any, root: Path, models: Any, ingested: Path | None = None, name: str = "eval"
) -> uuid.UUID:
    """All documents of the set in one new space, with vectors made by the worker's code."""
    from app.models import Chunk, Document, Space
    from ingest.worker import Worker
    from ingest_set import rechunk

    space_id = uuid.uuid4()
    async with sessions.begin() as session:
        session.add(Space(id=space_id, name=name))
        await session.flush()
        for record in read_jsonl(root / "docs.jsonl"):
            folder = ingested or CACHE / root.resolve().name
            data = json.loads((folder / f"{record['id']}.json").read_text(encoding="utf-8"))
            rechunk(data)  # with the code as it is now
            owner = document_id(record["id"])
            session.add(
                Document(
                    id=owner,
                    space_id=space_id,
                    filename=Path(record["file"]).name,
                    kind="pdf",
                    size_bytes=0,
                    sha256=record["sha256"],
                    status="done",
                )
            )
            await session.flush()
            session.add_all(
                Chunk(document_id=owner, space_id=space_id, ordinal=number, **chunk)
                for number, chunk in enumerate(data["chunks"])
            )
            await session.flush()

    from ingest.queue import Queue

    unused: Any = None
    worker = Worker(Queue(sessions), unused, unused, models, max_seconds=3600)
    while await worker._index_some():
        pass
    if worker.not_indexed:
        raise SystemExit(f"no vectors for {len(worker.not_indexed)} documents")
    return space_id


# --- run ------------------------------------------------------------------------------------------


def fused_by_rank(found: Sequence[Any], k: int = 60) -> list[Any]:
    """Reciprocal rank fusion. `found` is every chunk; equal values share a rank."""

    def ranks(value: Callable[[Any], float]) -> dict[float, int]:
        ordered = sorted((value(item) for item in found), reverse=True)
        first: dict[float, int] = {}
        for rank, number in enumerate(ordered, start=1):
            first.setdefault(number, rank)
        return first

    meaning, words = ranks(lambda f: f.similarity), ranks(lambda f: f.overlap)
    return by_score(found, lambda f: 1 / (k + meaning[f.similarity]) + 1 / (k + words[f.overlap]))


def by_score(found: Sequence[Any], score: Callable[[Any], float]) -> list[Any]:
    return sorted(found, key=lambda f: (-score(f), f.chunk.document_id, f.chunk.ordinal))


async def run(args: argparse.Namespace) -> None:
    from retrieval.client import HttpModels
    from retrieval.search import Method, find, rerank
    from sqlalchemy.ext.asyncio import async_sessionmaker

    root: Path = args.dir
    questions = dev_questions(root)
    documents = read_jsonl(root / "docs.jsonl")
    names = {document_id(doc["id"]): doc["id"] for doc in documents}
    shows = {d["id"]: (d["shows"]["doc"], d["shows"]["page"]) for d in documents if "shows" in d}
    models, v2 = HttpModels(args.models), HttpModels(args.models_v2)

    def pages(item: Any) -> set[rm.Place]:
        return {(names[item.chunk.document_id], region["page"]) for region in item.chunk.regions}

    rows = []
    async with database(args.server) as engine:
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        space = await fill(sessions, root, models)
        async with sessions() as session:
            for question in questions:
                text = question["question"]
                [vectors] = (await models.embed([text])).embeddings
                everything = {
                    method: await find(session, space, vectors, method, limit=1_000_000)
                    for method in Method
                }
                all_chunks, hybrid = everything[Method.VECTOR], everything[Method.HYBRID]
                results = {
                    "A": all_chunks,
                    "K": everything[Method.KEYWORDS],
                    "B": hybrid,
                    "B-0.3": by_score(all_chunks, lambda f: f.similarity + 0.3 * f.overlap),
                    "B-1.0": by_score(all_chunks, lambda f: f.similarity + 1.0 * f.overlap),
                    "B-rrf": fused_by_rank(all_chunks),
                    "C": await rerank(models, text, hybrid[:20], 20),
                    "C-10": await rerank(models, text, hybrid[:10], 10),
                    "C-v2-10": await rerank(v2, text, hybrid[:10], 10),
                    "C-v2-20": await rerank(v2, text, hybrid[:20], 20),
                }
                answers = [(place["doc"], place["page"]) for place in question["evidence"]]
                row: Row = {"id": question["id"], "type": question["type"]}
                row["lang"] = question["lang"]
                row["first_hit"] = {
                    name: rm.first_hit(map(pages, found), answers)
                    for name, found in results.items()
                }
                row["answer_in_5"] = {
                    name: has_answer(question, [f for f in found[:5] if pages(f) & set(answers)])
                    for name, found in results.items()
                }
                if question["type"] == "multi":
                    found_places = {
                        name: rm.places_found(map(pages, found[:5]), answers, shows)
                        for name, found in results.items()
                    }
                    row["places"] = found_places["A"][1]
                    row["places_in_5"] = {name: n for name, (n, _) in found_places.items()}
                rows.append(row)
                print(f"{len(rows)}/{len(questions)}", end="\r", flush=True)
    ROWS.parent.mkdir(parents=True, exist_ok=True)
    text = "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows)
    ROWS.write_text(text, encoding="utf-8", newline="\n")
    # Which definition the rows were made by, and that nobody changed them since.
    run_of = {"metrics_sha256": digest(EVAL / "METRICS.md"), "rows_sha256": digest(ROWS)}
    (ROWS.parent / "retrieval.run.json").write_text(
        json.dumps(run_of, indent=1) + "\n", encoding="utf-8", newline="\n"
    )
    print(json.dumps(run_of, indent=1), end="\n\n")


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def has_answer(question: Row, found: Iterable[Any]) -> bool | None:
    """All points in one of these chunks, for `multi` in all of them together. None: cannot say."""
    if question["id"] in BY_HAND or question["type"] == "formula":
        return None
    texts = [item.passage for item in found]
    points = question["answer_points"]
    if question["type"] == "multi":
        return all(any(pm.has_point(point, text) for text in texts) for point in points)
    return any(all(pm.has_point(point, text) for point in points) for text in texts)


# --- report ---------------------------------------------------------------------------------------


def share(part: int, whole: int) -> str:
    return f"{part}/{whole}，{part / whole:.1%}" if whole else "–"


def report(rows: list[Row]) -> None:
    def ranks(name: str, part: Iterable[Row] = rows) -> list[int | None]:
        return [row["first_hit"][name] for row in part]

    def hits(name: str) -> list[bool]:
        return [rank is not None and rank <= 5 for rank in ranks(name)]

    print("| 做法 | Recall@5 | 95% 区间 | Recall@1 | Recall@10 | MRR@10 | 前 5 块里有答案 |")
    print("|---|---|---|---|---|---|---|")
    for name, label in NAMES.items():
        found, n = rm.recall(ranks(name), 5)
        low, high = pm.wilson(found, n)
        judged = [row["answer_in_5"][name] for row in rows if row["answer_in_5"][name] is not None]
        print(
            f"| {label} | {share(found, n)} | {low:.1%}–{high:.1%} | {rm.recall(ranks(name), 1)[0]}"
            f" | {rm.recall(ranks(name), 10)[0]} | {rm.reciprocal_rank(ranks(name)):.3f}"
            f" | {share(sum(judged), len(judged))} |"
        )

    groups: dict[str, list[Row]] = {}
    for kind in TYPES:
        groups[kind] = [row for row in rows if row["type"] == kind]
    for lang, label in {"zh": "中文提问", "en": "英文提问"}.items():
        groups[label] = [row for row in rows if row["lang"] == lang]
    print(f"\n| Recall@5 | 题数 | {' | '.join(NAMES)} |")
    print("|---|---|" + "---|" * len(NAMES))
    for label, part in groups.items():
        cells = [str(rm.recall(ranks(name, part), 5)[0]) for name in NAMES]
        print(f"| {label} | {len(part)} | {' | '.join(cells)} |")
    multi = groups["multi"]
    cells = [str(sum(row["places_in_5"][name] == row["places"] for row in multi)) for name in NAMES]
    print(f"| multi，每一处都找到 | {len(multi)} | {' | '.join(cells)} |")

    print("\n| 比较 | 只有前者找到 | 只有后者找到 | p | 分得出吗 |")
    print("|---|---|---|---|---|")
    pairs = [("B", "B-0.3"), ("B", "B-1.0"), ("B", "B-rrf"), ("C", "C-10"), ("C", "C-v2-10")]
    pairs += [("C", "C-v2-20"), ("A", "B"), ("A", "C"), ("B", "C"), ("A", "C-v2-20")]
    for first, second in pairs:
        only_first, only_second, p = rm.compare(hits(first), hits(second))
        verdict = "分得出" if p < 0.05 else "分不出"
        print(f"| {first} 比 {second} | {only_first} | {only_second} | {p:.3f} | {verdict} |")

    print("\n前 5 块没找到的题（第一个命中排第几，– 是候选里没有）：")
    for name in ("A", "B", "C"):
        missed = [row for row, hit in zip(rows, hits(name), strict=True) if not hit]
        text = "、".join(f"{row['id']}（{row['first_hit'][name] or '–'}）" for row in missed)
        print(f"- {name}：{len(missed)} 道。{text}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("step", choices=["run", "report"])
    parser.add_argument("dir", type=Path, help="the evaluation set folder")
    parser.add_argument("--models", default="http://127.0.0.1:8100", help="with bge-reranker-base")
    parser.add_argument("--models-v2", default="http://127.0.0.1:8101", help="with v2-m3")
    parser.add_argument("--server", default=TEST_SERVER, help="PostgreSQL, for a new database")
    args = parser.parse_args()
    if args.step == "run":
        asyncio.run(run(args))
    report(read_jsonl(ROWS))


if __name__ == "__main__":
    main()
