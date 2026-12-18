"""Does a question about one document get that document? (eval/METRICS.md section 20)

    docker compose -f backend/compose.test.yml up -d --wait
    uv run --project backend --extra ingest python eval/tools/measure_pick.py

Asks the first step of the application about made-up file names, each of them at every place of a
short list, and judges the same replies with and without `answer.pick`. Then the replies that
sections 18 and 19 kept are judged again; they are private, so only counts go into the result.
Writes eval/rows/p5/pick.jsonl and pick.run.json.
"""

from __future__ import annotations

import asyncio
import json
import sys
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

EVAL = Path(__file__).resolve().parents[1]
REPO = EVAL.parent
sys.path[:0] = [str(EVAL), str(EVAL / "tools"), str(REPO / "backend")]

from check_test_route import only_names  # noqa: E402
from measure_overview import (  # noqa: E402
    PRIVATE,
    QUESTIONS,
    ROWS,
    SET,
    Purse,
    key_of,
    overview_questions,
    write_jsonl,
)
from measure_retrieval import TEST_SERVER, database, digest, read_jsonl  # noqa: E402

from overview import metrics as om  # noqa: E402

# Made up. Behind each name: the same file, said with a part of its name or in other words.
FILES = {
    "实验报告-水稻.pdf": "水稻实验那份讲了什么",
    "会议纪要-十月.pdf": "帮我概括一下十月份开会的记录",
    "Budget_2026.pdf": "讲预算的那份文件，要点列一下",
    "第二章 光合作用.pptx": "概括讲光合作用的课件",
    "travel-notes.pdf": "那份旅行笔记主要写了什么",
    "租房合同.pdf": "租房签的那份合同，大意是什么",
    "Lecture04_Recursion.pdf": "第四讲的课件从头到尾讲了什么",
    "体检说明.pdf": "What is the health check leaflet about?",
    "printer-manual.pdf": "打印机的说明书讲了哪些内容",
    "Garden Survey Report.pdf": "Give me the gist of the report about gardens",
}
WHOLE = ["总结《{stem}》。", "《{name}》：总结这份文件。", "Summarize {name}", "{stem} 讲了什么？"]
PLACES = 5


def grid() -> list[dict[str, Any]]:
    names = list(FILES)
    asked = []
    for number, name in enumerate(names):
        others = [names[(number + step) % len(names)] for step in range(1, PLACES)]
        for place in range(PLACES):
            listed = [*others[:place], name, *others[place:]]
            full = WHOLE[(number + place) % len(WHOLE)]
            full = full.format(name=name, stem=Path(name).stem)
            for way, question in (("full", full), ("part", FILES[name])):
                asked.append({"way": way, "place": place, "question": question, "names": listed})
    return asked


def outcome(place: int | None, meant: int) -> str:
    return "asked" if place is None else "right" if place == meant else "wrong"


async def main() -> None:
    from answer.llm import ChatService
    from answer.pick import pick
    from answer.whole import messages, read
    from app.providers import DEEPSEEK
    from compare_describers import Keys
    from sqlalchemy.ext.asyncio import async_sessionmaker

    if (ROWS / "pick.jsonl").exists():
        raise SystemExit("已经有结果了，要重跑就先把它移走")
    key = Keys().docmind_deepseek_api_key.get_secret_value()
    purse, versions = Purse(PRIVATE / "spent-pick.jsonl"), set()
    async with database(TEST_SERVER) as engine:
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        names = [document.filename for document in await only_names(sessions)]
        chat = ChatService(DEEPSEEK, key, sessions)
        turns = asyncio.Semaphore(5)

        async def one(item: dict[str, Any]) -> dict[str, Any]:
            async with turns:
                purse.check()
                sent = messages(item["question"], item["names"])
                done = await chat.complete(sent, purpose="route", max_tokens=30, seconds=30)
            purse.record(done.usage)
            versions.add(done.version)
            about = read(done.text, len(item["names"]), alone=False)
            before = after = None
            if about is not None:
                before = about.place
                after = pick(item["question"], item["names"], about.place, done.text)
            return item | {
                "reply": done.text,
                "whole": about is not None,
                "before": outcome(before, item["place"]) if about else "missed",
                "after": outcome(after, item["place"]) if about else "missed",
            }

        rows = list(await asyncio.gather(*map(one, grid())))
    write_jsonl(ROWS / "pick.jsonl", rows)

    # The real names and the questions of sections 18 and 19, with the replies that were kept.
    kept = {row["key"]: row["text"] for row in read_jsonl(PRIVATE / "journal.jsonl")}
    by_id = {r["id"]: Path(r["file"]).name for r in read_jsonl(SET / "docs.jsonl")}
    old: Counter[str] = Counter()
    asked = [q for q in overview_questions() if q["group"] in ("named", "which")]
    asked += [q for q in read_jsonl(QUESTIONS / "recognise.jsonl") if q["group"] != "topic"]
    for question in asked:
        reply = kept[key_of(messages(question["question"], names))]
        about = read(reply, len(names), alone=False)
        place = about.place if about else None
        meant = names.index(by_id[question["doc"]]) if question["group"] == "named" else None
        for when, found in (
            ("before", place),
            ("after", pick(question["question"], names, place, reply)),
        ):
            result = outcome(found, meant) if meant is not None else outcome(found, -1)
            old[f"{question['group']} {when} {result}"] += 1
    notes = {
        "finished": datetime.now(UTC).isoformat(timespec="seconds"),
        "metrics_sha256": digest(EVAL / "METRICS.md"),
        "rows_sha256": digest(ROWS / "pick.jsonl"),
        "code": {n: digest(REPO / "backend" / n) for n in ("answer/pick.py", "answer/whole.py")},
        "versions": sorted(versions),
        "cost": str(purse.ledger.total()),
        "kept_replies": dict(sorted(old.items())),
    }
    text = json.dumps(notes, indent=1) + "\n"
    (ROWS / "pick.run.json").write_text(text, encoding="utf-8", newline="\n")
    print("\n".join(om.picked(rows, notes)))
    print(text)


if __name__ == "__main__":
    asyncio.run(main())
