"""Does the new way for questions about a whole document touch the questions of the test set?
(eval/METRICS.md section 19, fourth part; DECISIONS D-036)

    uv run --project backend python eval/tools/check_test_route.py --release "who allowed it, when"

Runs once. Each test question goes through the first step of the application, `answer.whole.route`,
with the names of the 28 documents: nothing is searched, nothing is answered, nobody judges. What
comes out are three numbers, and nothing else is printed or written: how many questions, how many
the model took for one about a whole document, and how many got no reply after three tries.

The journal in data/ (private) keeps ids and replies, only so that a broken run can go on.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

EVAL = Path(__file__).resolve().parents[1]
REPO = EVAL.parent
sys.path[:0] = [str(EVAL), str(EVAL / "tools"), str(REPO / "backend")]

from measure_overview import PRIVATE, Purse  # noqa: E402
from measure_retrieval import (  # noqa: E402
    TEST_SERVER,
    database,
    digest,
    document_id,
    questions_in,
    read_jsonl,
)

SET = REPO / "data/eval_private"
TARGET = EVAL / "rows/p5/test-route.json"
JOURNAL = PRIVATE / "test-route.journal.jsonl"
TRIES = 3
AT_ONCE = 4


class Counting:
    """Stands between the step and the service: keeps what came back, for the journal."""

    def __init__(self, llm: Any, purse: Purse) -> None:
        self.llm, self.purse = llm, purse
        self.said: str | None = None
        self.version = ""

    async def complete(self, messages: Any, **options: Any) -> Any:
        self.purse.check()
        done = await self.llm.complete(messages, **options)
        self.purse.record(done.usage)
        self.said, self.version = done.text, done.version
        return done


async def only_names(sessions: Any) -> list[Any]:
    """The 28 documents as the application lists them, in the order the database sorts names.
    There is nothing in them."""
    from app.models import Document, Space
    from retrieval.search import list_documents

    space = uuid.uuid4()
    async with sessions.begin() as session:
        session.add(Space(id=space, name="names"))
        await session.flush()
        session.add_all(
            Document(
                id=document_id(record["id"]),
                space_id=space,
                filename=Path(record["file"]).name,
                kind="pdf",
                size_bytes=0,
                sha256=record["sha256"],
                status="done",
            )
            for record in read_jsonl(SET / "docs.jsonl")
        )
    async with sessions() as session:
        return list(await list_documents(session, space))


async def run(release: str) -> None:
    from answer.llm import ChatService
    from answer.whole import route, shortlist
    from app.providers import DEEPSEEK
    from compare_describers import Keys
    from sqlalchemy.ext.asyncio import async_sessionmaker

    done = {row["id"]: row for row in read_jsonl(JOURNAL)} if JOURNAL.exists() else {}
    questions = [
        question
        for file in ("qa.jsonl", "refusal.jsonl")
        for question in questions_in(SET, file, "test")
    ]
    key = Keys().docmind_deepseek_api_key.get_secret_value()
    async with database(TEST_SERVER) as engine:
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        documents = await only_names(sessions)
        chat, purse = ChatService(DEEPSEEK, key, sessions), Purse.final()
        turns = asyncio.Semaphore(AT_ONCE)

        async def one(question: dict[str, Any]) -> None:
            if question["id"] in done:
                return
            text = question["question"]
            names = [document.filename for document in shortlist(documents, text)]
            async with turns:
                for _ in range(TRIES):
                    llm = Counting(chat, purse)
                    about = await route(llm, text, names, alone=False)
                    if llm.said is not None:
                        break
            row = {"id": question["id"], "replied": llm.said is not None}
            row |= {"whole": about is not None, "version": llm.version}
            done[question["id"]] = row
            with JOURNAL.open("a", encoding="utf-8", newline="\n") as lines:
                lines.write(json.dumps(row) + "\n")

        await asyncio.gather(*map(one, questions))
    rows = list(done.values())
    result = {
        "release": release,
        "finished": datetime.now(UTC).isoformat(timespec="seconds"),
        "questions": len(rows),
        "about_a_whole_document": sum(row["whole"] for row in rows),
        "without_a_reply": sum(not row["replied"] for row in rows),
        "versions": sorted({row["version"] for row in rows if row["version"]}),
        "metrics_sha256": digest(EVAL / "METRICS.md"),
        "code": {
            name: digest(REPO / "backend" / name) for name in ("answer/whole.py", "answer/llm.py")
        },
    }
    text = json.dumps(result, ensure_ascii=False, indent=1) + "\n"
    TARGET.write_text(text, encoding="utf-8", newline="\n")
    print({name: result[name] for name in list(result)[2:5]})


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--release", required=True, help="who allowed it, and when")
    args = parser.parse_args()
    if TARGET.exists():
        raise SystemExit("已经查过了，只查一次")
    asyncio.run(run(args.release))


if __name__ == "__main__":
    main()
