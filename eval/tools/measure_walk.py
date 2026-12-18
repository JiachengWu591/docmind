"""How long a question takes since D-035, through the API of the real application in Docker
(eval/METRICS.md section 19, second part).

    uv run --project eval python eval/tools/security_in_docker.py walk

Questions about a whole document, and ordinary ones, all of the dev set and one after the other,
as by a person who waits. Writes eval/rows/p5/walk.jsonl: ids, the way that was taken and seconds,
nothing of questions or answers. The answers are not judged, see measure_overview.py for that.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import time
import uuid
from collections import Counter
from decimal import Decimal
from pathlib import Path
from typing import Any

import security_common
from measure_injection import ACCOUNT
from measure_overview import CACHE, GROUPS, SET, all_questions, copy_alone, overview_questions
from measure_retrieval import fill, read_jsonl
from security_common import (
    EVAL,
    PRIVATE,
    Person,
    Row,
    check_limit,
    database,
    digest,
    now,
    paid_calls,
    write_rows,
)

WHOLE, ORDINARY = 6, 30
security_common.LIMIT_CNY = Decimal("1.4")  # together with measure_harder.py --again


async def spaces_of(sessions: Any, email: str, wanted: list[str]) -> dict[str, uuid.UUID]:
    """The space with all 28 documents ("") and those with only one, filled if they are not there.
    The documents were parsed before; the vectors are made here."""
    from app.models import Membership, Role, Space, User
    from retrieval.client import HttpModels
    from sqlalchemy import select

    async with sessions() as session:
        user = await session.scalar(select(User.id).where(User.email == email))
        mine = select(Space.name, Space.id).join(Membership).where(Membership.user_id == user)
        there = {name: id_ for name, id_ in await session.execute(mine)}

    async def join(space: uuid.UUID) -> uuid.UUID:
        async with sessions.begin() as session:
            session.add(Membership(space_id=space, user_id=user, role=Role.OWNER))
        return space

    everything = there.get("walk-all")
    if everything is None:
        models = HttpModels(os.environ.get("MODELS_URL", "http://models:8100"))
        described = CACHE / f"{SET.name}-descriptions"
        everything = await join(await fill(sessions, SET, models, described, "walk-all"))
        await models.client.aclose()
    found = {"": everything}
    records = {record["id"]: record for record in read_jsonl(SET / "docs.jsonl")}
    for doc in wanted:
        name = f"only-{doc}"
        found[doc] = there.get(name) or await join(
            await copy_alone(sessions, records[doc], everything)
        )
    return found


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--fake", action="store_true")
    args = parser.parse_args()
    target = (PRIVATE / "fake" if args.fake else EVAL / "rows/p5") / "walk.jsonl"
    if target.exists():
        raise SystemExit(f"已经有 {target.name} 了，要重跑就先把它移走")

    new = overview_questions()
    listed = [
        question
        for group in ("one", "named", "which")
        for question in [q for q in new if q["group"] == group][:WHOLE]
    ]
    listed += [q for q in all_questions(SET, "dev") if q["kind"] == "qa"][:ORDINARY]
    records = {record["id"]: Path(record["file"]).name for record in read_jsonl(SET / "docs.jsonl")}
    names = {name: id_ for id_, name in records.items()}
    person = Person(ACCOUNT)
    rows: list[Row] = []
    async with database() as sessions:
        wanted = sorted({q["doc"] for q in listed if q.get("group") == "one"})
        spaces = await spaces_of(sessions, ACCOUNT, wanted)
        print(f"空间准备好了，问 {len(listed)} 道", flush=True)
        for question in listed:
            await check_limit(sessions)
            group = question.get("group", "ordinary")
            space = spaces[question["doc"] if group == "one" else ""]
            begun, started = now(), time.perf_counter()
            answer = await asyncio.to_thread(
                person.http.post,
                f"/spaces/{space}/questions",
                json={"question": question["question"]},
            )
            seconds, done = round(time.perf_counter() - started, 3), now()
            body = answer.json()
            row: Row = {"id": question["id"], "group": group, "http": answer.status_code}
            row["reason"] = body.get("detail", "") if answer.status_code != 200 else ""
            if answer.status_code == 200:
                row["answered"], row["which"] = body["answered"], body["which_document"]
                whole = body["whole_document"]
                row["whole"] = names[whole["filename"]] if whole else None
                row["right_document"] = None
                if group in ("one", "named"):
                    row["right_document"] = row["whole"] == question["doc"]
                if whole:
                    row["passages"] = [whole["passages_read"], whole["passages"]]
                row["cited"] = len(body["citations"])
            rows.append(row | {"total_seconds": seconds} | await paid_calls(sessions, begun, done))
    write_rows(target, rows)
    notes = {
        "finished": now(),
        "metrics_sha256": digest(EVAL / "METRICS.md"),
        "rows_sha256": digest(target),
        "cost": str(round(sum(float(row["cost"]) for row in rows), 4)),
    }
    text = json.dumps(notes, indent=1) + "\n"
    target.with_suffix(".run.json").write_text(text, encoding="utf-8", newline="\n")
    for group in (*list(GROUPS)[:3], "ordinary"):
        part = [row for row in rows if row["group"] == group]
        took = sorted(row["total_seconds"] for row in part)
        print(group, Counter((r["http"], r.get("answered"), r.get("which")) for r in part), took)


if __name__ == "__main__":
    asyncio.run(main())
