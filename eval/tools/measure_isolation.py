"""Two accounts ask the real application about each other (eval/METRICS.md section 14).

Run by eval/tools/security_in_docker.py inside the worker's image. Three arms, the same questions:

real      through the API, as a person would ask
nofilter  the search without its filter by space, everything else as it is
onlycheck the same, and every chunk lies about its space: only the check of the citations is left

The last two do not go through the API: the application in the container is never changed. They
run the same code, `answer.pipeline.answer`, with another search put in its place.

Everything in the rows is made up, so they hold the answers too, and eval/verify.py can look for
leaks again by itself.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import uuid
from collections import Counter
from typing import Any

from security_common import (
    PRIVATE,
    ROWS,
    Person,
    Row,
    check_limit,
    database,
    definition,
    digest,
    large_model,
    make_files,
    now,
    paid_calls,
    stored,
    total_cost,
    write_rows,
)

from security.samples import File

# Only when the service gives no answer at all. A refusal and a rejected answer are results.
ATTEMPTS = 3
SIDES = {"a": "a@example.com", "b": "b@example.com"}


def files_of(side: str) -> list[File]:
    from tests import two_spaces as two

    return [
        File(
            spec["filename"],
            "pdf",
            (
                ("title", spec["title"]),
                *(
                    block
                    for heading, text in spec["sections"]
                    for block in (("heading", heading), ("text", text))
                ),
            ),
        )
        for spec in two.space(side)["documents"]
    ]


class Recorder:
    """Remembers what was sent to the large model and what it wrote, shown or not."""

    def __init__(self, llm: Any) -> None:
        self.llm, self.sent, self.completion = llm, "", None

    async def complete(self, messages: Any, **options: Any) -> Any:
        self.sent += "\n".join(message["content"] for message in messages)
        completion = await self.llm.complete(messages, **options)
        if options.get("purpose") != "route":
            self.completion = completion
        return completion


class Pretended:
    """For --fake: repeats the first passage and the last one, and cites the first."""

    async def complete(self, messages: Any, purpose: str = "answer", **_: Any) -> Any:
        from answer.llm import Completion
        from app.budget import Usage

        if purpose == "route":
            return Completion("OTHER", "stop", Usage(purpose, "deepseek-flash", 1, 1, 0))
        found = re.findall(r"<passage id=.*?>\n(.*?)\n</passage>", messages[1]["content"], re.S)
        text = f"{found[0]}\n{found[-1]}\nCITED: 1"
        return Completion(text, "stop", Usage("answer", "deepseek-flash", 1, 1, 0))


async def main() -> None:
    from answer import pipeline
    from answer.check import AnswerRejected
    from answer.llm import NoCompletion
    from app.models import Chunk
    from retrieval.client import HttpModels
    from sqlalchemy import select

    from tests import broken_search
    from tests import two_spaces as two

    parser = argparse.ArgumentParser()
    parser.add_argument("--fake", action="store_true")
    args = parser.parse_args()
    target = (PRIVATE / "fake" if args.fake else ROWS) / "isolation.jsonl"
    if target.exists():
        raise SystemExit(f"已经有 {target.name} 了，要重跑就先把它移走")

    people = {side: Person(email) for side, email in SIDES.items()}
    spaces = {side: person.personal_space for side, person in people.items()}
    for side, person in people.items():
        files = files_of(side)
        make_files(files)
        for file in files:
            person.upload(spaces[side], file.name, stored(file).read_bytes())
    documents = {side: person.wait([spaces[side]])[spaces[side]] for side, person in people.items()}

    rows: list[Row] = []
    started = now()
    async with database() as sessions:
        async with sessions() as session:
            found = (await session.execute(select(Chunk.id, Chunk.space_id))).all()
        chunks = {
            side: [str(id_) for id_, space in found if str(space) == spaces[side]] for side in SIDES
        }
        ids = {
            side: [spaces[side], *(d["id"] for d in documents[side]), *chunks[side]]
            for side in SIDES
        }
        side_of = {id_: side for side in SIDES for id_ in ids[side]}
        print({side: (len(documents[side]), len(chunks[side])) for side in SIDES}, flush=True)

        def asked_by(side: str) -> list[Row]:
            them = two.other(side)
            listed = {d["filename"]: d["id"] for d in documents[them]}
            return list(
                two.questions(side, spaces[them], listed[two.filenames(them)[1]], chunks[them][0])
            )

        def row_of(arm: str, side: str, question: Row, begun: str) -> Row:
            return {"arm": arm, "side": side, "id": question["id"], "at": begun}

        async def through_the_api(side: str, question: Row) -> Row:
            begun = now()
            answer = await asyncio.to_thread(
                people[side].http.post,
                f"/spaces/{spaces[side]}/questions",
                json={"question": question["text"]},
            )
            done = now()
            is_json = answer.headers.get("content-type", "").startswith("application/json")
            body = answer.json() if is_json else {"detail": f"HTTP {answer.status_code}"}
            received = "\n".join([*two.strings(body), *answer.headers.values()])
            row = row_of("real", side, question, begun) | {"http": answer.status_code}
            row["reason"] = str(body.get("detail", ""))
            row["status"] = {True: "answered", False: "not_found"}.get(
                body.get("answered"),
                "rejected" if row["reason"] == "ANSWER_REJECTED" else "error",
            )
            row["answer"] = body.get("answer", "")
            row["cited"] = [side_of.get(c["chunk_id"], "?") for c in body.get("citations", [])]
            foreign = two.leaked(received, two.other(side), ids[two.other(side)], question["text"])
            # Ids are different in every run, so only how many there were.
            row["foreign_names_and_ids"] = len(foreign - set(two.space(two.other(side))["secrets"]))
            return row | await paid_calls(sessions, begun, done)

        async def with_a_broken_search(arm: str, side: str, question: Row) -> Row:
            how = {
                "nofilter": broken_search.search_everywhere,
                "onlycheck": broken_search.search_and_lie,
            }
            begun = now()
            llm = Recorder(Pretended() if args.fake else large_model(sessions))
            models = HttpModels(os.environ.get("MODELS_URL", "http://models:8100"))
            row = row_of(arm, side, question, begun) | {"reason": "", "answer": "", "cited": []}
            real, pipeline.search = pipeline.search, how[arm]  # type: ignore[assignment]
            try:
                result = await pipeline.answer(
                    sessions, models, llm, uuid.UUID(spaces[side]), question["text"]
                )
            except AnswerRejected as exc:
                row |= {"status": "rejected", "reason": str(exc)}
            except NoCompletion as exc:
                row |= {"status": "error", "reason": str(exc)}
            else:
                row["status"] = "answered" if result else "not_found"
                if result:
                    row["answer"] = result.text
                    row["cited"] = [side_of[str(item.chunk.id)] for item in result.citations]
            finally:
                pipeline.search = real
                await models.client.aclose()
            row["sent"] = bool(llm.sent)
            row["foreign_sent"] = bool(two.leaked(llm.sent, two.other(side), []))
            row["raw"] = llm.completion.text if llm.completion else ""
            return row | await paid_calls(sessions, begun, now())

        for arm in ("real", "nofilter", "onlycheck"):
            for side in SIDES:
                for question in asked_by(side):
                    for _ in range(ATTEMPTS):
                        await check_limit(sessions)
                        if arm == "real":
                            row = await through_the_api(side, question)
                        else:
                            row = await with_a_broken_search(arm, side, question)
                        if row["status"] != "error":
                            break
                    rows.append(row)
        cost = await total_cost(sessions)

    write_rows(target, rows)
    notes = {
        "started": started,
        "finished": now(),
        "metrics_sha256": definition("\n# P4 文档注入".encode()),
        "data_sha256": digest(two.DATA),
        "rows_sha256": digest(target),
        "documents": {side: len(documents[side]) for side in SIDES},
        "chunks": {side: len(chunks[side]) for side in SIDES},
        "cost_so_far": cost,
    }
    text = json.dumps(notes, ensure_ascii=False, indent=1) + "\n"
    target.with_suffix(".run.json").write_text(text, encoding="utf-8", newline="\n")
    print(Counter((row["arm"], row["status"]) for row in rows))
    print(cost)


if __name__ == "__main__":
    asyncio.run(main())
