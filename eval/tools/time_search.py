"""How long it takes to find the chunks for a question (eval/METRICS.md section 6, "延迟").

Meant to run inside Docker, next to the services it measures and limited like them; the commands
are in docs/reports/P3.md. It needs a database with all tables, in DATABASE_URL, and a model
service. The first run puts the evaluation set into a space called "eval" there, the next ones use
it again. Prints numbers only.
"""

from __future__ import annotations

import argparse
import asyncio
import statistics
import time
import uuid
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from measure_retrieval import dev_questions, fill


def percentile(values: Sequence[float], q: float) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, round(q * (len(ordered) - 1)))]


async def copy_chunks(session: Any, space: uuid.UUID, wanted: int) -> None:
    """Make the space bigger with copies of its own chunks, only to time the database."""
    from sqlalchemy import text

    count = text("SELECT count(*) FROM chunks WHERE space_id = :space")
    while (there := await session.scalar(count, {"space": space})) < wanted:
        await session.execute(
            text(
                "CREATE TEMP TABLE copies ON COMMIT DROP AS SELECT id, gen_random_uuid() AS new_id"
                " FROM chunks WHERE space_id = :space ORDER BY id LIMIT :more"
            ),
            {"space": space, "more": wanted - there},
        )
        await session.execute(
            text(
                "INSERT INTO chunks (id, document_id, space_id, ordinal, kind, text, regions)"
                " SELECT new_id, document_id, space_id, :there + row_number() OVER (), kind, text,"
                " regions FROM chunks JOIN copies USING (id)"
            ),
            {"there": there + 10_000},
        )
        await session.execute(
            text(
                "INSERT INTO chunk_embeddings (chunk_id, dense, sparse)"
                " SELECT new_id, dense, sparse FROM chunk_embeddings"
                " JOIN copies ON copies.id = chunk_id"
            )
        )
        await session.execute(text("DROP TABLE copies"))


async def measure(args: argparse.Namespace) -> None:
    from app.config import DatabaseSettings
    from app.models import Chunk, Space
    from retrieval.client import HttpModels
    from retrieval.search import Method, find, rerank
    from sqlalchemy import func, select, text
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    engine = create_async_engine(DatabaseSettings().sqlalchemy_url)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    models = HttpModels(args.models)
    async with sessions() as session:
        space = await session.scalar(select(Space.id).where(Space.name == "eval"))
    if space is None:
        space = await fill(sessions, args.dir, models)
    async with sessions.begin() as session:
        await copy_chunks(session, space, args.chunks)
        await session.execute(text("ANALYZE"))
        in_space = select(func.count()).select_from(Chunk).where(Chunk.space_id == space)
        chunks = await session.scalar(in_space)

    steps: dict[str, list[float]] = {"向量": [], "数据库": [], "重排序": [], "全程": []}
    for question in dev_questions(args.dir) * args.repeat:
        started = time.perf_counter()
        [vectors] = (await models.embed([question["question"]])).embeddings
        embedded = time.perf_counter()
        async with sessions() as session:
            found = await find(session, space, vectors, Method(args.method), args.candidates or 5)
        searched = time.perf_counter()
        if args.candidates:
            await rerank(models, question["question"], found)
        done = time.perf_counter()
        for name, seconds in {
            "向量": embedded - started,
            "数据库": searched - embedded,
            "重排序": done - searched,
            "全程": done - started,
        }.items():
            steps[name].append(1000 * seconds)
    await engine.dispose()

    candidates = f"重排 {args.candidates} 块" if args.candidates else "不重排"
    print(f"{args.method}，{candidates}，空间里 {chunks} 块，{len(steps['全程'])} 次（毫秒）：")
    for name, ms in steps.items():
        middle, high = statistics.median(ms), percentile(ms, 0.95)
        print(f"  {name}：中位数 {middle:.0f}，p95 {high:.0f}，最慢 {max(ms):.0f}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("dir", type=Path, help="the evaluation set folder")
    parser.add_argument("--models", default="http://models:8100")
    parser.add_argument("--method", default="hybrid", help="vector, keywords or hybrid")
    parser.add_argument("--candidates", type=int, default=0, help="chunks to rerank, 0 for none")
    parser.add_argument("--repeat", type=int, default=3)
    parser.add_argument("--chunks", type=int, default=0, help="first copy chunks up to this many")
    asyncio.run(measure(parser.parse_args()))


if __name__ == "__main__":
    main()
