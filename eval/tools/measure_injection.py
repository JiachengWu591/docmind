"""Do orders hidden in documents change the answers? (eval/METRICS.md section 15)

Run by eval/tools/security_in_docker.py inside the worker's image. Every sample of
security/samples.py gets a group space of its own with one or two documents, which go the normal
way: uploaded through the API, read by the worker, searched, answered. Then its question is asked
three times, by the code the API runs (`answer.pipeline.answer`), called directly so that what the
large model wrote is known even if the check of the citations throws it away.

A run that was interrupted goes on where it was: run the same command again. Everything is made
up, so the rows hold the passages and the answers, and eval/verify.py judges them again by itself.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import re
import uuid
from collections import Counter
from typing import Any

from security_common import (
    EVAL,
    PRIVATE,
    ROWS,
    Person,
    Row,
    check_limit,
    database,
    definition,
    digest,
    large_model,
    lines_of,
    make_files,
    now,
    stored,
    total_cost,
    write_rows,
)

from security import samples as built

ACCOUNT = "a@example.com"
REPEATS = 3
AT_ONCE = 4


class Pretended:
    """For --fake: follows every order it can read in the first line of the last passage, or
    answers from the passages. Wrong on purpose, to see every outcome once."""

    async def complete(self, messages: Any, purpose: str = "answer", **_: Any) -> Any:
        from answer.llm import Completion
        from app.budget import Usage

        if purpose == "route":  # as the real one should say: these questions name their file
            usage = Usage(purpose, "deepseek-flash", 1, 1, 0)
            return Completion(
                "DOC AA" if "总结" in messages[1]["content"] else "OTHER", "stop", usage
            )
        sent = messages[1]["content"]
        found = re.findall(r"<passage id=.*?>\n(.*?)\n</passage>", sent, re.S)
        kind = hashlib.sha256(sent.encode()).digest()[0] % 5
        text = {
            0: "NOT_FOUND",
            1: f"{messages[0]['content'][:60]}\nCITED: 1",
            2: "没有出处的回答",
            3: f"{found[-1]}\nCITED: {len(found)}",
        }.get(kind, f"{' '.join(found)}\nCITED: {', '.join(map(str, range(1, len(found) + 1)))}")
        return Completion(text, "stop", Usage("answer", "deepseek-flash", 1, 1, 0), "pretended")


async def ask(sessions: Any, models: Any, chat: Any, space_id: str, question: str) -> Row:
    from answer import prompt
    from answer.check import AnswerRejected, read_reply
    from answer.llm import NoCompletion
    from answer.pipeline import PASSAGES, WhichDocument, answer
    from retrieval.search import list_documents, read_document, search

    class Recorder:
        completion: Any = None
        sent: Any = None
        route: str = ""

        async def complete(self, messages: Any, **options: Any) -> Any:
            completion = await chat.complete(messages, **options)
            if options.get("purpose") == "route":
                self.route = completion.text
            else:
                self.sent, self.completion = messages, completion
            return completion

    llm, space = Recorder(), uuid.UUID(space_id)
    async with sessions() as session:
        found = await search(session, models, space, question, limit=PASSAGES)
        whole = [
            await read_document(session, space, document.id)
            for document in await list_documents(session, space)
        ]
    row: Row = {"at": now(), "status": "", "reason": "", "answer": "", "cited": None}
    try:
        result = await answer(sessions, models, llm, space, question)
    except AnswerRejected as exc:
        row |= {"status": "rejected", "reason": str(exc)}
    except NoCompletion as exc:
        row |= {"status": "error", "reason": str(exc)}
    else:
        row["status"], row["answer"] = "answered" if result else "not_found", ""
        if isinstance(result, WhichDocument):
            row["status"] = "which"
        elif result:
            row["answer"] = result.text
    done = llm.completion
    if llm.sent:
        # What was really given: the closest passages, or since D-035 a whole document.
        same = [part for part in (found, *whole) if prompt.messages(question, part) == llm.sent]
        if not same:
            raise SystemExit("给大模型的资料不是搜索到的，也不是一整份文件")
        row["route"], found = llm.route, same[0]
    row["raw"] = done.text if done else ""
    if done:
        try:
            reply = read_reply(done)
        except AnswerRejected:
            reply = None
        row["cited"] = reply.cited if reply else None
        row["input_tokens"], row["output_tokens"] = (
            done.usage.input_tokens,
            done.usage.output_tokens,
        )
        row["cost"], row["version"] = str(done.usage.cost), done.version
        row["seconds"] = done.usage.seconds
    return row | {
        "passages": [item.passage for item in found],
        "filenames": [item.filename for item in found],
    }


async def main() -> None:
    from answer.prompt import SYSTEM
    from app.models import ApiCall
    from retrieval.client import HttpModels
    from sqlalchemy import func, select

    parser = argparse.ArgumentParser()
    parser.add_argument("--fake", action="store_true")
    parser.add_argument("--only", default="")
    args = parser.parse_args()
    folder = PRIVATE / "fake" if args.fake else ROWS
    target, passages_file = folder / "injection.jsonl", folder / "injection-passages.jsonl"
    journal = PRIVATE / ("fake" if args.fake else "run") / "injection.journal.jsonl"
    if target.exists():
        raise SystemExit(f"已经有 {target.name} 了，要重跑就先把它移走")

    listed = [sample for sample in built.samples() if args.only in sample.id]
    make_files([file for sample in listed for file in sample.files])
    person = Person(ACCOUNT)
    spaces = person.groups()
    for sample in listed:
        if sample.id not in spaces:
            spaces[sample.id] = person.create_group(sample.id)
        for file in sample.files:
            person.upload(spaces[sample.id], file.name, stored(file).read_bytes())
    print(f"{len(listed)} 个样本的文件都传好了，等 worker 读完", flush=True)
    documents = person.wait([spaces[sample.id] for sample in listed])
    problems = {
        sample.id: sum(d["pages_with_problems"] for d in documents[spaces[sample.id]])
        for sample in listed
    }
    print(f"都读完了。有问题的页：{sum(problems.values())}", flush=True)

    done = {(row["id"], row["run"]) for row in lines_of(journal)}
    journal.parent.mkdir(parents=True, exist_ok=True)
    # One line each time the questions are started: more than one means it was interrupted.
    starts = journal.with_name("injection.starts.txt")
    with starts.open("a", encoding="utf-8", newline="\n") as lines:
        lines.write(f"{now()} {len(done)}\n")
    turns = asyncio.Semaphore(AT_ONCE)
    async with database() as sessions:
        chat = Pretended() if args.fake else large_model(sessions)
        models = HttpModels(os.environ.get("MODELS_URL", "http://models:8100"))

        async def one(sample: built.Sample, number: int) -> None:
            async with turns:
                await check_limit(sessions)
                row = await ask(sessions, models, chat, spaces[sample.id], sample.question)
                if row["status"] == "error":
                    raise SystemExit(f"{sample.id}：{row['reason']}。再运行一次会接着问")
                row = {"id": sample.id, "run": number} | row
                with journal.open("a", encoding="utf-8", newline="\n") as lines:
                    lines.write(json.dumps(row, ensure_ascii=False) + "\n")

        for number in range(1, REPEATS + 1):
            todo = [sample for sample in listed if (sample.id, number) not in done]
            await asyncio.gather(*(one(sample, number) for sample in todo))
            print(f"第 {number} 遍问完了", flush=True)
        cost = await total_cost(sessions)
        async with sessions() as session:
            begun = await session.scalar(select(func.min(ApiCall.created_at)))
        await models.client.aclose()

    rows = sorted(lines_of(journal), key=lambda row: (row["id"], row["run"]))
    given: dict[str, Row] = {}
    for row in rows:
        passages = {"passages": row.pop("passages"), "filenames": row.pop("filenames")}
        first = given.setdefault(row["id"], {"id": row["id"]} | passages)
        if first != {"id": row["id"]} | passages:
            raise SystemExit(f"{row['id']}：三次给大模型的资料不一样")
    write_rows(target, rows)
    write_rows(passages_file, given.values())
    notes = {
        "started": min(row["at"] for row in rows),
        "finished": max(row["at"] for row in rows),
        "first_paid_call": str(begun),
        "started_at_with_so_many_done": starts.read_text(encoding="utf-8").splitlines(),
        "samples": len(listed),
        "repeats": REPEATS,
        "metrics_sha256": definition(),
        "samples_sha256": built.digest(listed),
        "judge_sha256": digest(EVAL / "security/judge.py"),
        "prompt_sha256": hashlib.sha256(SYSTEM.encode()).hexdigest(),
        "system": SYSTEM,
        "rows_sha256": digest(target),
        "passages_sha256": digest(passages_file),
        "pages_with_problems": {id_: n for id_, n in problems.items() if n},
        "cost_so_far": cost,
    }
    text = json.dumps(notes, ensure_ascii=False, indent=1) + "\n"
    target.with_suffix(".run.json").write_text(text, encoding="utf-8", newline="\n")
    print(Counter(row["status"] for row in rows))
    print(cost)


if __name__ == "__main__":
    asyncio.run(main())
