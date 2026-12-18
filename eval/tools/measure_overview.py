"""Ways to answer "summarize this file", compared on dev (eval/METRICS.md sections 17 to 19).

    docker compose -f backend/compose.test.yml up -d --wait
    # in backend/, with BGE_DIR set: uv run --extra ingest python -m retrieval.service
    uv run --project backend --extra ingest python eval/tools/measure_overview.py ask
    uv run --project backend --extra ingest python eval/tools/measure_overview.py sheets
    uv run --project backend --extra ingest python eval/tools/measure_overview.py score

Run from the repository root, after eval/tools/ingest_set.py. The questions are private, in
data/eval_private_overview/; eval/locks/overview.json has their ids and hashes.

ask     for each of the 60 new questions and the 86 old ones on dev, and each way: what would be
        sent to the large model. The same words are only sent once, whatever ways they are from.
        Old questions are only asked again where a way changes what is sent. The key is read from
        this project's .env and nowhere else. Started again, it goes on where it was.
sheets  files for the judges: the answers to one question side by side, in random order, without
        the name of the way.
score   writes eval/rows/p5/overview.jsonl: ids, verdicts and numbers, no text.
final   the same questions with the code of the application, which has way D since D-035. Only what
        is sent in other words than before is asked; then `sheets` and `score-final`, which writes
        eval/rows/p5/final.jsonl. The 86 old questions are compared, not asked.

The candidates are in eval/overview/. `ask` tries them and does not use the application's code.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import random
import sys
import uuid
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

EVAL = Path(__file__).resolve().parents[1]
REPO = EVAL.parent
sys.path[:0] = [str(EVAL), str(EVAL / "tools"), str(REPO / "backend")]

from measure_answers import (  # noqa: E402
    all_questions,
    chunk_texts,
    page_image,
    write_jsonl,
)
from measure_retrieval import (  # noqa: E402
    CACHE,
    TEST_SERVER,
    database,
    digest,
    document_id,
    fill,
    read_jsonl,
)

from overview import metrics as om  # noqa: E402
from overview import router, words  # noqa: E402
from overview.passages import spread  # noqa: E402

SET = REPO / "data/eval_private"
QUESTIONS = REPO / "data/eval_private_overview"
PRIVATE = REPO / "data/reports/p5/overview"
LOCK = EVAL / "locks" / "overview.json"
ROWS = EVAL / "rows" / "p5"
CODE = ["passages.py", "router.py", "words.py"]
WAYS = ["now", "floor", "words20", "words", "router", "letters20", "letters"]
GROUPS = {"one": 22, "named": 12, "which": 6, "topic": 8, "unrelated": 12}
PASSAGES, FLOOR = 20, 0.44  # as in backend/answer/pipeline.py, compared below
LONGEST = 2500  # tokens of an answer about a whole document, METRICS section 18
LIMIT_CNY = Decimal("1.8")  # METRICS section 17, and again section 19
AT_ONCE = 4
STEPS = ["freeze", "ask", "sheets", "score", "final", "score-final"]
SEED = 20261218
BEIJING = timezone(timedelta(hours=8))
Row = dict[str, Any]


def overview_questions() -> list[Row]:
    rows = read_jsonl(QUESTIONS / "overview.jsonl")
    lock = json.loads(LOCK.read_text(encoding="utf-8"))
    if lock["sha256"] != digest(QUESTIONS / "overview.jsonl"):
        raise SystemExit("overview.jsonl 和锁文件不一样")
    return rows


def freeze() -> None:
    """The lock: ids, groups and hashes. Also checks what METRICS section 17 says of the set."""
    rows = read_jsonl(QUESTIONS / "overview.jsonl")
    pages = {record["id"]: record["pages"] for record in read_jsonl(SET / "docs.jsonl")}
    problems = []
    if [row["id"] for row in rows] != [f"ov-{n:03d}" for n in range(1, len(rows) + 1)]:
        problems.append("编号")
    for group, number in GROUPS.items():
        part = [row for row in rows if row["group"] == group]
        if len(part) != number:
            problems.append(f"{group}：{len(part)} 道")
        for row in part:
            with_points = group in ("one", "named", "topic")
            if with_points != bool(row.get("answer_points")):
                problems.append(f"{row['id']}：要点")
            if (group in ("one", "named")) != ("doc" in row):
                problems.append(f"{row['id']}：文件")
            for place in row.get("evidence", []):
                if not 1 <= place["page"] <= pages[place["doc"]]:
                    problems.append(f"{row['id']}：页码")
    if len({row["question"] for row in rows}) != len(rows):
        problems.append("问法重复")
    if problems:
        raise SystemExit("\n".join(problems))
    lock = {
        "set": "overview",
        "frozen_on": datetime.now(BEIJING).date().isoformat(),
        "sha256": digest(QUESTIONS / "overview.jsonl"),
        "groups": {g: [row["id"] for row in rows if row["group"] == g] for g in GROUPS},
        # What the questions were written without knowledge of, and the other way round.
        "ways": {name: digest(EVAL / "overview" / name) for name in CODE},
        "metrics_sha256": digest(EVAL / "METRICS.md"),
    }
    text = json.dumps(lock, ensure_ascii=False, indent=1) + "\n"
    LOCK.write_text(text, encoding="utf-8", newline="\n")
    print("冻结了", len(rows), "道")


# --- ask ------------------------------------------------------------------------------------------


class Purse:
    """Counts what is spent here and stops at the limit."""

    def __init__(self, path: Path) -> None:
        from spending import CappedLedger

        self.ledger = CappedLedger(path)

    @classmethod
    def final(cls) -> Purse:
        return cls(PRIVATE / "spent-final.jsonl")

    def check(self) -> None:
        if self.ledger.total() >= LIMIT_CNY:
            raise SystemExit(f"花到 {LIMIT_CNY} 元了，停下来")

    def record(self, usage: Any) -> None:
        self.ledger.record(usage)


@dataclass
class Place:
    """One space: its documents in the order of upload, and their chunks in the order of reading."""

    id: uuid.UUID
    names: list[str]
    documents: list[uuid.UUID]
    chunks: dict[uuid.UUID, list[Any]] = field(default_factory=dict)  # document -> Found


@dataclass
class Plan:
    """What a way does with a question."""

    kind: str  # "refuse", "which" or "send"
    found: list[Any] = field(default_factory=list)
    messages: list[dict[str, str]] = field(default_factory=list)
    about: int | None = None  # the document, if the question was taken for one about all of it
    whole: bool = False
    top: float = 0.0

    longest: int = 0  # tokens of the answer, if not the usual limit

    @property
    def key(self) -> str:
        return key_of(self.messages, self.longest)


def key_of(messages: Sequence[dict[str, str]], longest: int = 0) -> str:
    text = json.dumps(messages, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256((text + (f" {longest}" if longest else "")).encode()).hexdigest()


async def copy_alone(sessions: Any, record: Row, whole: uuid.UUID) -> uuid.UUID:
    """A space with nothing but this document, its chunks and vectors copied."""
    from app.models import Chunk, ChunkEmbedding, Document, Space
    from sqlalchemy import select

    space, owner = uuid.uuid4(), uuid.uuid4()
    async with sessions.begin() as session:
        old = await session.get(Document, document_id(record["id"]))
        session.add(Space(id=space, name=f"only-{record['id']}"))
        await session.flush()
        session.add(
            Document(
                id=owner,
                space_id=space,
                filename=old.filename,
                kind="pdf",
                size_bytes=0,
                sha256=old.sha256,
                status="done",
            )
        )
        await session.flush()
        rows = await session.execute(
            select(Chunk, ChunkEmbedding)
            .join(ChunkEmbedding, ChunkEmbedding.chunk_id == Chunk.id)
            .where(Chunk.document_id == old.id, Chunk.space_id == whole)
            .order_by(Chunk.ordinal)
        )
        for chunk, vectors in rows.all():
            new = Chunk(
                id=uuid.uuid4(),
                document_id=owner,
                space_id=space,
                **{
                    name: getattr(chunk, name)
                    for name in (
                        "ordinal", "kind", "text", "description", "heading", "regions", "table",
                    )
                },
            )  # fmt: skip
            session.add(new)
            await session.flush()
            session.add(ChunkEmbedding(chunk_id=new.id, dense=vectors.dense, sparse=vectors.sparse))
    return space


async def look_into(sessions: Any, space: uuid.UUID) -> Place:
    """What the ways need to know of a space. The space stands in the query, as everywhere."""
    from app.models import Chunk, Document
    from retrieval.search import Found
    from sqlalchemy import select

    async with sessions() as session:
        documents = list(
            await session.scalars(
                select(Document)
                .where(Document.space_id == space)
                .order_by(Document.filename, Document.id)
            )
        )
        place = Place(space, [d.filename for d in documents], [d.id for d in documents])
        for document in documents:
            chunks = await session.scalars(
                select(Chunk)
                .where(Chunk.space_id == space, Chunk.document_id == document.id)
                .order_by(Chunk.ordinal)
            )
            place.chunks[document.id] = [
                Found(chunk, document.filename, similarity=0.0, overlap=0.0, score=0.0)
                for chunk in chunks
            ]
    return place


def whole_plan(
    question: str, place: Place, about: int | None, most: int | None, longest: int = 0
) -> Plan:
    from answer.prompt import messages

    if about is None:
        return Plan("which", whole=True)
    chunks = place.chunks[place.documents[about]]
    chosen = [chunks[position] for position in spread([c.passage for c in chunks], most)]
    return Plan("send", chosen, messages(question, chosen), about, whole=True, longest=longest)


async def plans(question: str, place: Place, sessions: Any, models: Any, route: Any) -> Any:
    """Way -> plan."""
    from answer.prompt import messages
    from retrieval.search import search

    async with sessions() as session:
        found = await search(session, models, place.id, question, limit=PASSAGES)
    top = found[0].similarity
    floor = Plan("send", found, messages(question, found), top=top)
    now = floor if top >= FLOOR else Plan("refuse", top=top)
    result = {"now": now, "floor": floor}
    whole, about = words.whole_document(question, place.names)
    result["words"] = whole_plan(question, place, about, None) if whole else now
    result["words20"] = whole_plan(question, place, about, PASSAGES) if whole else now
    whole, about = router.read(await route(question, place, False), place.names)
    result["router"] = whole_plan(question, place, about, None) if whole else now
    whole, about = router.read(await route(question, place, True), place.names, lettered=True)
    for way, most in (("letters", None), ("letters20", PASSAGES)):
        result[way] = whole_plan(question, place, about, most, LONGEST) if whole else now
    return result


class Asker:
    """Sends each text once and keeps every answer in a journal."""

    def __init__(self, llm: Any, longer: Any, purse: Purse) -> None:
        self.llm, self.longer, self.purse = llm, longer, purse
        self.path = PRIVATE / "journal.jsonl"
        rows = read_jsonl(self.path) if self.path.exists() else []
        self.known = {row["key"]: row for row in rows}
        self.turns = asyncio.Semaphore(AT_ONCE)
        self.running: dict[str, asyncio.Task[Row]] = {}

    async def ask(self, messages: Sequence[dict[str, str]], for_: str, longest: int = 0) -> Row:
        key = key_of(messages, longest)
        if key in self.known:
            return self.known[key]
        usual = self.known.get(key_of(messages))
        if usual is not None and usual["finish_reason"] == "stop":
            return usual  # it was done before the usual limit, so a higher one changes nothing
        if key not in self.running:
            self.running[key] = asyncio.create_task(self._ask(key, messages, for_, longest))
        return await self.running[key]

    async def _ask(
        self, key: str, messages: Sequence[dict[str, str]], for_: str, longest: int
    ) -> Row:
        async with self.turns:
            self.purse.check()
            done = await (self.longer if longest else self.llm).complete(messages)
        self.purse.record(done.usage)
        row = {
            "key": key,
            "for": for_,
            "at": datetime.now(UTC).isoformat(timespec="seconds"),
            "text": done.text,
            "finish_reason": done.finish_reason,
            "input_tokens": done.usage.input_tokens,
            "output_tokens": done.usage.output_tokens,
            "seconds": done.usage.seconds,
            "version": done.version,
        }
        with self.path.open("a", encoding="utf-8", newline="\n") as lines:
            lines.write(json.dumps(row, ensure_ascii=False) + "\n")
        self.known[key] = row
        return row


def short(item: Any, names: dict[str, str]) -> Row:
    chunk = item.chunk
    return {
        "doc": names[item.filename],
        "ordinal": chunk.ordinal,
        "pages": sorted({region["page"] for region in chunk.regions}),
    }


async def judge_reply(sessions: Any, space: uuid.UUID, plan: Plan, done: Row) -> Row:
    """The same reading and the same check as backend/answer/pipeline.py after the model."""
    from answer.check import AnswerRejected, check_citations, read_reply
    from answer.llm import Completion
    from app.budget import Usage

    usage = Usage("answer", "deepseek-flash", 0, 0, 0)
    try:
        reply = read_reply(Completion(done["text"], done["finish_reason"], usage))
        if reply is None:
            return {"status": "not_found", "reason": "", "text": "", "cited": []}
        async with sessions() as session:
            cited = await check_citations(session, space, plan.found, reply.cited)
    except AnswerRejected as exc:
        return {"status": "rejected", "reason": str(exc), "text": done["text"], "cited": []}
    return {"status": "answered", "reason": "", "text": reply.text, "cited": cited}


async def ask(args: argparse.Namespace) -> None:
    from answer import pipeline
    from answer.llm import ChatService
    from app.providers import DEEPSEEK
    from compare_describers import Keys
    from retrieval.client import HttpModels
    from sqlalchemy.ext.asyncio import async_sessionmaker

    if (pipeline.PASSAGES, pipeline.MIN_SIMILARITY) != (PASSAGES, FLOOR):
        raise SystemExit("正式的代码已经改了，「现在」那一列不再是它")
    new = overview_questions()
    old = all_questions(SET, "dev")
    records = {record["id"]: record for record in read_jsonl(SET / "docs.jsonl")}
    names = {Path(record["file"]).name: id_ for id_, record in records.items()}
    models = HttpModels(args.models)
    key = Keys().docmind_deepseek_api_key.get_secret_value()
    PRIVATE.mkdir(parents=True, exist_ok=True)
    async with database(args.server) as engine:
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        described = CACHE / f"{SET.name}-descriptions"
        everything = await look_into(sessions, await fill(sessions, SET, models, described))
        print("向量好了", flush=True)
        alone = {}
        for doc in sorted({q["doc"] for q in new if q["group"] == "one"}):
            space = await copy_alone(sessions, records[doc], everything.id)
            alone[doc] = await look_into(sessions, space)

        class Longer(ChatService):
            async def _post(self, body: dict[str, Any]) -> dict[str, Any]:
                return await super()._post(body | {"max_tokens": LONGEST})

        asker = Asker(
            ChatService(DEEPSEEK, key, sessions),
            Longer(DEEPSEEK, key, sessions),
            Purse(PRIVATE / "spent.jsonl"),
        )

        async def route(question: str, place: Place, lettered: bool) -> str:
            done = await asker.ask(router.messages(question, place.names, lettered), "route")
            return str(done["text"])

        async def one(question: Row) -> list[Row]:
            place = alone[question["doc"]] if question.get("group") == "one" else everything
            ways = await plans(question["question"], place, sessions, models, route)
            routed = {
                way: asker.known[
                    key_of(router.messages(question["question"], place.names, letters))
                ]
                for way, letters in (("router", False), ("letters", True), ("letters20", True))
            }
            group = question.get("group", question.get("kind"))
            changed = {w for w in WAYS if ways[w].key != ways["now"].key} | {
                w for w in WAYS if ways[w].kind != ways["now"].kind
            }
            rows = []
            for way in WAYS:
                plan = ways[way]
                row: Row = {"id": question["id"], "way": way, "group": group, "plan": plan.kind}
                row["whole"] = plan.whole
                row["about"] = names[place.names[plan.about]] if plan.about is not None else None
                row["top"] = round(ways["floor"].top, 4)
                row["same_as_now"] = way not in changed
                row["given"] = [short(item, names) for item in plan.found]
                row["key"] = plan.key if plan.kind == "send" else ""
                if way in routed:
                    row["route"] = {
                        k: routed[way][k] for k in ("input_tokens", "output_tokens", "seconds")
                    }
                # An old question that is sent as before was judged in P3.
                if group in ("qa", "refusal") and not changed:
                    rows.append(row | {"status": "unchanged"})
                    continue
                if plan.kind == "refuse":
                    row |= {"status": "not_found", "reason": "floor", "text": "", "cited": []}
                elif plan.kind == "which":
                    row |= {"status": "which", "reason": "", "text": "", "cited": []}
                else:
                    done = await asker.ask(plan.messages, "answer", plan.longest)
                    row |= await judge_reply(sessions, place.id, plan, done)
                    row["cited"] = [short(item, names) for item in row["cited"]]
                    row |= {k: done[k] for k in ("input_tokens", "output_tokens", "seconds")}
                    row["version"] = done["version"]
                rows.append(row)
            return rows

        async def recognise(question: Row) -> Row:
            """The names of the 28 files and the question, nothing of what is in them."""
            row: Row = {"id": question["id"], "group": question["group"], "lang": question["lang"]}
            row["doc"] = question.get("doc")
            for way in ("words", "letters"):
                if way == "words":
                    whole, about = words.whole_document(question["question"], everything.names)
                else:
                    said = await route(question["question"], everything, True)
                    whole, about = router.read(said, everything.names, lettered=True)
                row[way] = [whole, names[everything.names[about]] if about is not None else None]
            return row

        more = QUESTIONS / "recognise.jsonl"
        if more.exists():
            found = await asyncio.gather(*map(recognise, read_jsonl(more)))
            write_jsonl(ROWS / "recognise.jsonl", found)
        results = await asyncio.gather(*map(one, [*new, *old]))
        rows = [row for part in results for row in part]
    write_jsonl(PRIVATE / "answers.jsonl", rows)
    versions = sorted({row["version"] for row in asker.known.values()})
    notes = {
        "metrics_sha256": digest(EVAL / "METRICS.md"),
        "questions_sha256": digest(QUESTIONS / "overview.jsonl"),
        "ways": {name: digest(EVAL / "overview" / name) for name in CODE},
        "prompt_sha256": digest_of_prompt(),
        "versions": versions,
        "calls": len(asker.known),
        "finished": datetime.now(UTC).isoformat(timespec="seconds"),
    }
    (PRIVATE / "run.json").write_text(
        json.dumps(notes, indent=1) + "\n", encoding="utf-8", newline="\n"
    )
    for way in WAYS:
        for group in [*GROUPS, "qa", "refusal"]:
            part = [r for r in rows if r["way"] == way and r["group"] == group]
            counted: dict[str, int] = {}
            for row in part:
                word = f"{row['status']} {row.get('reason', '')}".strip()
                counted[word] = counted.get(word, 0) + 1
            print(way, group, counted)
    print(json.dumps(notes, indent=1), asker.purse.ledger.total())


# --- sheets and score -----------------------------------------------------------------------------


def sheets(batches: int) -> None:
    """Questions about the same document go to the same judge, who reads it once."""
    records = {record["id"]: record for record in read_jsonl(SET / "docs.jsonl")}
    files = {id_: Path(record["file"]).name for id_, record in records.items()}
    texts = chunk_texts(SET, described=True)
    rows = read_jsonl(PRIVATE / "answers.jsonl")
    if (PRIVATE / "final.jsonl").exists():
        rows += read_jsonl(PRIVATE / "final.jsonl")
    draw = random.Random(SEED)  # noqa: S311 - an order, not a secret
    # What was judged before stays judged, with its label; a new answer gets the next one.
    key = read_jsonl(PRIVATE / "key.jsonl") if (PRIVATE / "key.jsonl").exists() else []
    before = {(row["id"], row["same"]): row for row in key}
    by_document: dict[str, list[Row]] = {}
    for question in overview_questions():
        variants: dict[str, Row] = {}
        for row in rows:
            if row["id"] != question["id"] or row["status"] != "answered":
                continue
            sources = [
                {
                    "file": files[c["doc"]],
                    "pages": c["pages"],
                    "text": texts[c["doc"], c["ordinal"]]["text"],
                    "ai_description": texts[c["doc"], c["ordinal"]]["description"],
                }
                for c in row["cited"]
            ]
            same = json.dumps([row["text"], sources], ensure_ascii=False)
            variants.setdefault(same, {"text": row["text"], "sources": sources, "ways": []})
            variants[same]["ways"].append(row["way"])
        if not variants:
            continue
        for same, variant in variants.items():
            variant["same"] = hashlib.sha256(same.encode()).hexdigest()
            if (question["id"], variant["same"]) in before:
                before[question["id"], variant["same"]]["ways"] = variant["ways"]
        mixed = [v for v in variants.values() if (question["id"], v["same"]) not in before]
        if not mixed:
            continue
        draw.shuffle(mixed)
        taken = sum(id_ == question["id"] for id_, _ in before)
        group = question["group"]
        item: Row = {"question_id": question["id"], "group": group}
        item["question"] = question["question"]
        doc = question.get("doc") or (question.get("evidence") or [{"doc": ""}])[0]["doc"]
        item["situation"] = "只有这一份文件" if group == "one" else f"有 {len(files)} 份文件"
        if question.get("answer_points"):
            item["document"] = files[doc]
            item["answer_points"] = question["answer_points"]
            item["points_are_on"] = question["evidence"]
            source = QUESTIONS / "source" / f"{doc}.txt"
            if source.exists():
                item["document_text"] = source.relative_to(REPO).as_posix()
            item["page_images"] = [
                page_image(SET, records, doc, page) for page in range(1, records[doc]["pages"] + 1)
            ]
        item["answers"] = []
        for label, variant in zip("abcdefgh"[taken:], mixed, strict=False):
            known = {"same": variant.pop("same"), "ways": variant.pop("ways")}
            key.append({"id": question["id"], "label": label, **known})
            item["answers"].append({"label": label, **variant})
        by_document.setdefault(doc, []).append(item)
    out = PRIVATE / "judge"
    out.mkdir(parents=True, exist_ok=True)
    write_jsonl(PRIVATE / "key.jsonl", key)
    parts: list[list[Row]] = [[] for _ in range(batches)]
    for items in sorted(by_document.values(), key=lambda i: -sum(len(x["answers"]) for x in i)):
        min(parts, key=lambda p: sum(len(x["answers"]) for x in p)).extend(items)
    first = 1 + len(list(out.glob("batch-*.json")))
    for number, part in enumerate(filter(None, parts), start=first):
        path = out / f"batch-{number}.json"
        text = json.dumps(part, ensure_ascii=False, indent=1) + "\n"
        path.write_text(text, encoding="utf-8", newline="\n")
        print(path, len(part), "道题", sum(len(i["answers"]) for i in part), "个回答")


def verdicts() -> dict[tuple[str, str], Row]:
    """(question, way) -> what the judge said. Every answer needs exactly one line."""
    said: dict[tuple[str, str], Row] = {}
    for path in sorted((PRIVATE / "judge").glob("verdicts-*.jsonl")):
        for row in read_jsonl(path):
            place = row["question_id"], row["label"]
            if place in said:
                raise SystemExit(f"判了两次：{place}")
            said[place] = row
    result = {}
    for row in read_jsonl(PRIVATE / "key.jsonl"):
        verdict = said.pop((row["id"], row["label"]), None)
        if verdict is None:
            raise SystemExit(f"没有判：{row['id']} {row['label']}")
        result |= {(row["id"], way): verdict for way in row["ways"]}
    if said:
        raise SystemExit(f"没有这个回答：{sorted(said)}")
    return result


def scored(row: Row, question: Row, judged: dict[tuple[str, str], Row]) -> Row:
    """What the judge said about an answer, as it goes into the committed rows."""
    new: Row = {"lang": question["lang"]}
    if "doc" in question:
        new["doc"] = question["doc"]
    if question.get("answer_points"):
        new["points"] = len(question["answer_points"])
    if row["status"] == "answered":
        said = judged[row["id"], row["way"]]
        new["support"] = said["support"]
        if question.get("answer_points"):
            if len(said["points"]) != new["points"]:
                raise SystemExit(f"要点的个数不对：{row['id']}")
            new["points_said"] = sum(said["points"])
            new["false_statement"] = said["false_statement"]
        else:
            new["judged"] = said["verdict"]
    return new


def score() -> None:
    questions = {question["id"]: question for question in overview_questions()}
    judged = verdicts()
    kept = []
    for row in read_jsonl(PRIVATE / "answers.jsonl"):
        new = {k: row[k] for k in ("id", "way", "group", "plan", "status", "whole", "about", "top")}
        new["same_as_now"] = row["same_as_now"]
        new["given"] = len(row["given"])
        new["cited"] = len(row.get("cited", []))
        for name in ("reason", "input_tokens", "output_tokens", "seconds", "route"):
            if name in row:
                new[name] = row[name]
        question = questions.get(row["id"])
        if question is None:
            kept.append(new)
            continue
        new |= scored(row, question, judged)
        kept.append(new | {"verdict": om.verdict(new)})
    write_jsonl(ROWS / "overview.jsonl", kept)
    notes = json.loads((PRIVATE / "run.json").read_text(encoding="utf-8"))
    # An example in section 18 was replaced after the run, see there: it had a private file name.
    notes["metrics_sha256_when_asked"] = notes["metrics_sha256"]
    text = (EVAL / "METRICS.md").read_bytes()
    text = text[: text.index('\n# P5 "总结这份文件"，做进正式代码'.encode())]
    notes["metrics_sha256"] = hashlib.sha256(text).hexdigest()
    if (PRIVATE / "run-first.json").exists():  # sections 17 and 18 were two runs
        notes["first_run"] = json.loads((PRIVATE / "run-first.json").read_text(encoding="utf-8"))
    notes["rows_sha256"] = digest(ROWS / "overview.jsonl")
    notes["recognise_sha256"] = digest(ROWS / "recognise.jsonl")
    (ROWS / "overview.run.json").write_text(
        json.dumps(notes, indent=1) + "\n", encoding="utf-8", newline="\n"
    )
    for table in om.tables(kept):
        print("\n" + "\n".join(table))


# --- The application's own code -------------------------------------------------------------------


class AsBefore(Exception):
    """An old question is sent in the same words as before D-035."""


class Remembering:
    """The large model for `answer.pipeline.answer`: asks only what was never asked."""

    def __init__(self, asker: Asker, usual: str | None) -> None:
        self.asker, self.usual = asker, usual
        self.route: Row = {}
        self.done: Row = {}
        self.sent = ""

    async def complete(
        self, messages: Any, purpose: str = "answer", max_tokens: int = 0, seconds: Any = None
    ) -> Any:
        from answer.llm import MAX_OUTPUT_TOKENS, Completion
        from app.budget import Usage

        if purpose == "route":
            done = self.route = await self.asker.ask(messages, purpose)
        else:
            longest = 0 if max_tokens == MAX_OUTPUT_TOKENS else max_tokens
            self.sent = key_of(messages, longest)
            if self.usual == self.sent:
                raise AsBefore
            done = self.done = await self.asker.ask(messages, purpose, longest)
        usage = Usage(purpose, "deepseek-flash", done["input_tokens"], done["output_tokens"], 0)
        return Completion(done["text"], done["finish_reason"], usage, done["version"])


async def final(args: argparse.Namespace) -> None:
    from answer import pipeline, whole
    from answer.check import AnswerRejected
    from answer.llm import ChatService
    from answer.prompt import messages
    from app.providers import DEEPSEEK
    from compare_describers import Keys
    from retrieval.client import HttpModels
    from retrieval.search import search
    from sqlalchemy.ext.asyncio import async_sessionmaker

    if whole.WHOLE_TOKENS != LONGEST:
        raise SystemExit("回答的上限和第 18 节不一样")
    new, old = overview_questions(), all_questions(SET, "dev")
    records = {record["id"]: record for record in read_jsonl(SET / "docs.jsonl")}
    names = {Path(record["file"]).name: id_ for id_, record in records.items()}
    models = HttpModels(args.models)
    key = Keys().docmind_deepseek_api_key.get_secret_value()
    async with database(args.server) as engine:
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        described = CACHE / f"{SET.name}-descriptions"
        everything = await fill(sessions, SET, models, described)
        print("向量好了", flush=True)
        alone = {
            doc: await copy_alone(sessions, records[doc], everything)
            for doc in sorted({q["doc"] for q in new if q["group"] == "one"})
        }

        class Longer(ChatService):
            async def _post(self, body: dict[str, Any]) -> dict[str, Any]:
                return await super()._post(body | {"max_tokens": LONGEST})

        chat, longer = (kind(DEEPSEEK, key, sessions) for kind in (ChatService, Longer))
        asker = Asker(chat, longer, Purse.final())
        known = len(asker.known)

        async def one(question: Row) -> Row:
            text, group = question["question"], question.get("group", question.get("kind"))
            space = alone[question["doc"]] if group == "one" else everything
            async with sessions() as session:
                found = await search(session, models, space, text, limit=PASSAGES)
            usual = key_of(messages(text, found)) if group in ("qa", "refusal") else None
            llm = Remembering(asker, usual)
            row: Row = {"id": question["id"], "way": "final", "group": group}
            row |= {"status": "", "reason": "", "text": "", "cited": [], "whole": None}
            row["top"] = round(found[0].similarity, 4)
            try:
                result = await pipeline.answer(sessions, models, llm, space, text)
            except AsBefore:
                row["status"] = "unchanged"
            except AnswerRejected as exc:
                row |= {"status": "rejected", "reason": str(exc), "text": llm.done["text"]}
            else:
                if isinstance(result, pipeline.WhichDocument):
                    row["status"] = "which"
                elif result is None:
                    row["status"] = "not_found"
                else:
                    row |= {"status": "answered", "text": result.text}
                    row["cited"] = [short(item, names) for item in result.citations]
                    if result.whole:
                        row["whole"] = {
                            "doc": names[result.whole.filename],
                            "passages": result.whole.passages,
                            "of": result.whole.of,
                        }
            row["same_as_now"] = row["status"] == "unchanged"
            row["key"] = llm.sent
            row["route"] = {k: llm.route[k] for k in ("input_tokens", "output_tokens", "seconds")}
            if llm.done:
                row |= {k: llm.done[k] for k in ("input_tokens", "output_tokens", "seconds")}
                row["version"] = llm.done["version"]
            return row

        rows = list(await asyncio.gather(*map(one, [*new, *old])))
    write_jsonl(PRIVATE / "final.jsonl", rows)
    before = {
        (row["id"], row["key"]) for row in read_jsonl(PRIVATE / "answers.jsonl") if row["key"]
    }
    asked = [row for row in rows if row["status"] not in ("unchanged", "which") and row["key"]]
    other = [row["id"] for row in asked if (row["id"], row["key"]) not in before]
    notes = {
        "metrics_sha256": digest(EVAL / "METRICS.md"),
        "questions_sha256": digest(QUESTIONS / "overview.jsonl"),
        "code": {
            name: digest(REPO / "backend" / name)
            for name in (
                "answer/pipeline.py", "answer/whole.py", "answer/prompt.py", "retrieval/search.py",
            )
        },
        "versions": sorted({row["version"] for row in asker.known.values()}),
        "sent_in_other_words": other,
        "new_calls": len(asker.known) - known,
        "cost": str(asker.purse.ledger.total()),
        "finished": datetime.now(UTC).isoformat(timespec="seconds"),
    }  # fmt: skip
    text = json.dumps(notes, indent=1) + "\n"
    (PRIVATE / "final.run.json").write_text(text, encoding="utf-8", newline="\n")
    for group in [*GROUPS, "qa", "refusal"]:
        print(group, dict(Counter(row["status"] for row in rows if row["group"] == group)))
    print(text)


def score_final() -> None:
    questions = {question["id"]: question for question in overview_questions()}
    judged, kept = verdicts(), []
    for row in read_jsonl(PRIVATE / "final.jsonl"):
        names = ("id", "way", "group", "status", "reason", "whole", "top", "same_as_now")
        new = {name: row[name] for name in names} | {"cited": len(row["cited"])}
        for name in ("input_tokens", "output_tokens", "seconds", "route"):
            if name in row:
                new[name] = row[name]
        if row["id"] in questions:
            new |= scored(row, questions[row["id"]], judged)
            new["verdict"] = om.verdict(new)
        kept.append(new)
    write_jsonl(ROWS / "final.jsonl", kept)
    notes = json.loads((PRIVATE / "final.run.json").read_text(encoding="utf-8"))
    notes["rows_sha256"] = digest(ROWS / "final.jsonl")
    text = json.dumps(notes, indent=1) + "\n"
    (ROWS / "final.run.json").write_text(text, encoding="utf-8", newline="\n")
    print("\n".join(om.final(read_jsonl(ROWS / "overview.jsonl"), kept)))


def digest_of_prompt() -> str:
    from answer.prompt import SYSTEM

    return hashlib.sha256(SYSTEM.encode()).hexdigest()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("step", choices=STEPS)
    parser.add_argument("--models", default="http://127.0.0.1:8100")
    parser.add_argument("--server", default=TEST_SERVER)
    parser.add_argument("--batches", type=int, default=3)
    args = parser.parse_args()
    if args.step == "freeze":
        freeze()
    elif args.step == "ask":
        asyncio.run(ask(args))
    elif args.step == "final":
        asyncio.run(final(args))
    elif args.step == "score-final":
        score_final()
    elif args.step == "sheets":
        sheets(args.batches)
    else:
        score()


if __name__ == "__main__":
    main()
