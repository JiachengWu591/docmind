"""Answers to the questions of the evaluation set, as defined in eval/METRICS.md sections 8 to 13.

    uv run --project backend --extra ingest python eval/tools/measure_answers.py ask \
        data/eval_private --arms k5,k10,k20
    uv run --project eval python eval/tools/ask_in_docker.py ...      # runs the step `http`
    uv run --project backend --extra ingest python eval/tools/measure_answers.py sheets \
        data/eval_private 1
    uv run --project backend --extra ingest python eval/tools/measure_answers.py score \
        data/eval_private 1

Run from the repository root, after eval/tools/ingest_set.py.

ask     round 1, dev only: the real code with a database of its own, a model service and DeepSeek.
        The key is read from this project's .env and nowhere else. Each arm gives so many passages.
http    round 2 on dev and round 3 on test: the running application, asked through its API one
        question after the other, so that the times are those of a person who waits. Needs
        DATABASE_URL, SMOKE_PASSWORD and an account; puts the set into a space of it, for the arm
        `on` with descriptions. Started again after a break it goes on where it was, see
        evalset/asking.py. `--split test` runs once: only with the files listed in
        eval/locks/p3_test.json unchanged, and with the words of whoever released it.
sheets  rounds 1 and 2: files for the judges, the answers to one question side by side, in random
        order, without the name of the arm. Goes to data/ (private), with images of the pages.
        For round 3 see eval/tools/judging_sheet.py.
score   writes eval/rows/p3/answers-<round>.jsonl: ids, verdicts and numbers, no text. Prints the
        tables. Round 3 takes the verdicts of the owner; before there are any it writes and prints
        only what needs none. Round 0 is a rehearsal of round 3 on dev, kept in data/.

Only the questions of one split are ever kept in memory, the others are dropped line by line, and
those of the test split are not read at all before that run was released.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import random
import sys
import time
from collections import defaultdict
from collections.abc import Iterable, Sequence
from datetime import UTC, datetime
from itertools import combinations
from pathlib import Path
from typing import Any

EVAL = Path(__file__).resolve().parents[1]
REPO = EVAL.parent
sys.path[:0] = [str(EVAL), str(EVAL / "tools"), str(REPO / "backend")]

from measure_retrieval import (  # noqa: E402
    CACHE,
    TEST_SERVER,
    database,
    digest,
    document_id,
    fill,
    has_answer,
    questions_in,
    read_jsonl,
)

from evalset import answer_metrics as am  # noqa: E402
from evalset import asking, frozen  # noqa: E402
from evalset import retrieval_metrics as rm  # noqa: E402
from evalset.judging import trial  # noqa: E402

PRIVATE = REPO / "data/reports/p3"
ROWS = EVAL / "rows" / "p3"
# What the owner said about the ten questions of the trial (eval/tools/judging_sheet.py).
OWNER = PRIVATE / "trial" / "owner.jsonl"
SEED = 20261215
# METRICS section 9: passages for each arm of round 1.
PASSAGES = {"k5": 5, "k10": 10, "k20": 20}
# 0 is a rehearsal of 3 on the dev questions.
ROUNDS = {0: ["rehearsal"], 1: ["k5", "k10", "k20"], 2: ["off", "on"], 3: ["test"]}
BY_OWNER = (0, 3)
MANIFEST = EVAL / "locks" / "p3_test.json"
TEST_NOTES = PRIVATE / "answers" / "test.run.json"
AT_ONCE = 4
IMAGE_PIXELS = 1200
Row = dict[str, Any]


def all_questions(root: Path, split: str = "dev") -> list[Row]:
    if split == "test" and not TEST_NOTES.exists():
        raise SystemExit("test 还没有放行，它的题目不读")
    asked = [question | {"kind": "qa"} for question in questions_in(root, "qa.jsonl", split)]
    refusals = questions_in(root, "refusal.jsonl", split)
    return asked + [question | {"kind": "refusal"} for question in refusals]


def withheld(questions: Iterable[Row]) -> set[str]:
    """Verdicts of rounds 1 and 2 that stay out of the repository: those on the ten questions of
    the trial, until the owner has judged them (METRICS section 12)."""
    return set() if OWNER.exists() else set(trial(questions))


def write_jsonl(path: Path, rows: Iterable[Row]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows)
    path.write_text(text, encoding="utf-8", newline="\n")


# --- What was found -------------------------------------------------------------------------------


class Set:
    """Names of the documents by their ids in the database, and what a screenshot is of."""

    def __init__(self, root: Path) -> None:
        self.records = read_jsonl(root / "docs.jsonl")
        self.names = {str(document_id(r["id"])): r["id"] for r in self.records}
        self.shows = {
            r["id"]: (r["shows"]["doc"], r["shows"]["page"]) for r in self.records if "shows" in r
        }

    def chunk(self, item: Any) -> Row:
        chunk = item.chunk
        return {
            "doc": self.names[str(chunk.document_id)],
            "ordinal": chunk.ordinal,
            "pages": sorted({region["page"] for region in chunk.regions}),
            "kind": str(chunk.kind),
            "described": chunk.description is not None,
        }

    def cited(self, citations: Iterable[Row]) -> list[Row]:
        """The same for what the API returned."""
        return [
            {
                "doc": self.names[source["document_id"]],
                "regions": source["regions"],
                "text": source["text"],
                "pages": sorted({region["page"] for region in source["regions"]}),
                "kind": source["kind"],
                "ai_description": source["ai_description"],
            }
            for source in citations
        ]

    def given(self, question: Row, found: Sequence[Any]) -> Row:
        """Whether the passages had the answer, and all places of a `multi` question."""
        if question["kind"] == "refusal":
            return {}
        answers = [(place["doc"], place["page"]) for place in question["evidence"]]
        chunks = [(item, self.chunk(item)) for item in found]
        pages = [{(chunk["doc"], page) for page in chunk["pages"]} for _, chunk in chunks]
        on_pages = [
            item for (item, _), there in zip(chunks, pages, strict=True) if there & {*answers}
        ]
        row: Row = {"hit": bool(on_pages), "first_hit": rm.first_hit(pages, answers)}
        row["has_answer"] = has_answer(question, on_pages)
        if question["type"] == "multi":
            row["places_given"], row["places"] = rm.places_found(pages, answers, self.shows)
        return row


# --- ask ------------------------------------------------------------------------------------------


class Recorder:
    """Keeps what the large model used, and what it wrote even if that is thrown away."""

    def __init__(self, llm: Any) -> None:
        self.llm = llm
        self.completion: Any = None

    async def complete(self, messages: Any, **options: Any) -> Any:
        from spending import CappedLedger

        ledger = CappedLedger()
        ledger.check()
        completion = await self.llm.complete(messages, **options)
        ledger.record(completion.usage)
        if options.get("purpose") != "route":
            self.completion = completion
        return completion


async def ask_one(
    question: Row,
    arm: str,
    limit: int,
    known: Set,
    sessions: Any,
    models: Any,
    chat: Any,
    space: Any,
) -> Row:
    from answer.check import AnswerRejected
    from answer.llm import NoCompletion
    from answer.pipeline import answer
    from retrieval.search import search

    async with sessions() as session:
        found = await search(session, models, space, question["question"], limit=limit)
    row: Row = {
        "id": question["id"],
        "arm": arm,
        "kind": question["kind"],
        "reason": "",
        "text": "",
    }
    row["at"] = datetime.now(UTC).isoformat(timespec="seconds")
    llm = Recorder(chat)
    cited: list[Any] = []
    try:
        result = await answer(
            sessions, models, llm, space, question["question"], limit=limit, min_similarity=0.0
        )
    except (AnswerRejected, NoCompletion) as exc:
        row["status"], row["reason"] = type(exc).__name__, str(exc)
        row["text"] = llm.completion.text if llm.completion else ""
    else:
        row["status"] = "answered" if result else "not_found"
        if result:
            row["text"], cited = result.text, result.citations
    done = llm.completion
    row["cited"] = [known.chunk(item) for item in cited]
    row["given"] = [known.chunk(item) for item in found]
    row["top"] = found[0].similarity
    row |= known.given(question, found)
    row["input_tokens"] = done.usage.input_tokens if done else 0
    row["output_tokens"] = done.usage.output_tokens if done else 0
    row["seconds"] = done.usage.seconds if done else 0
    row["version"] = done.version if done else ""
    return row


async def ask(args: argparse.Namespace) -> None:
    from answer.llm import ChatService
    from answer.prompt import SYSTEM
    from app.providers import DEEPSEEK
    from compare_describers import Keys
    from retrieval.client import HttpModels
    from sqlalchemy.ext.asyncio import async_sessionmaker

    questions, known = all_questions(args.dir), Set(args.dir)
    models = HttpModels(args.models)
    key = Keys().docmind_deepseek_api_key.get_secret_value()
    async with database(args.server) as engine:
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        space = await fill(sessions, args.dir, models, args.ingested)
        chat = ChatService(DEEPSEEK, key, sessions)
        for arm in args.arms.split(","):
            turns = asyncio.Semaphore(AT_ONCE)

            async def one(question: Row, arm: str = arm, turns: Any = turns) -> Row:
                async with turns:
                    return await ask_one(
                        question, arm, PASSAGES[arm], known, sessions, models, chat, space
                    )

            rows = await asyncio.gather(*map(one, questions))
            write_jsonl(PRIVATE / "answers" / f"{arm}.jsonl", rows)
            print(arm, counts(rows))
    run_of = {
        "prompt_sha256": hashlib.sha256(SYSTEM.encode()).hexdigest(),
        "metrics_sha256": digest(EVAL / "METRICS.md"),
    }
    print(json.dumps(run_of))
    write_jsonl(PRIVATE / "answers" / "round-1.run.json", [run_of])


async def http(args: argparse.Namespace) -> None:
    import httpx2
    from answer.pipeline import PASSAGES as LIMIT
    from app.budget import Usage
    from app.config import DatabaseSettings
    from app.models import ApiCall, Chunk, ChunkEmbedding, Membership, Role, Space, User
    from retrieval.client import HttpModels
    from retrieval.search import search
    from spending import CappedLedger, LimitReached
    from sqlalchemy import delete, func, select
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    files = PRIVATE / "answers"
    target, journal_path = files / f"{args.name}.jsonl", files / f"{args.name}.journal.jsonl"
    notes_path = files / f"{args.name}.run.json"
    manifest = ""
    if args.split == "test":
        if (args.name, args.arm, args.first) != ("test", "on", None):
            raise SystemExit("test 只能是 --name test --arm on，问全部的题")
        if not args.release:
            raise SystemExit("test 要先放行：--release 写明是谁、什么时候放行的")
        if (ROWS / "answers-3.jsonl").exists():
            raise SystemExit("已经有 test 的结果了，不能再跑")
        try:
            manifest = frozen.check(REPO, MANIFEST)
        except ValueError as exc:
            raise SystemExit(f"不跑：{exc}") from exc
    if target.exists() and not notes_path.exists():
        raise SystemExit(f"{target.name} 是以前的结果，换一个 --name")
    try:
        notes = asking.begin(notes_path, journal_path, manifest, args.release, now())
    except asking.Refused as exc:
        raise SystemExit(f"不跑：{exc}") from exc
    journal = asking.Journal(journal_path)
    questions = {q["id"]: q for q in all_questions(args.dir, args.split)[: args.first]}

    engine = create_async_engine(DatabaseSettings().sqlalchemy_url)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    models, known = HttpModels(args.models), Set(args.dir)
    ledger = CappedLedger(PRIVATE / args.spent)
    name = f"eval-{args.arm}"
    ready = select(Space.id).join(Membership).join(User).where(User.email == args.email)
    async with sessions() as session:
        space = await session.scalar(ready.where(Space.name == name))
    if space is None:
        # Not both sets at once: the ids of the documents are the same in them. A space without a
        # member was not filled to the end.
        async with sessions.begin() as session:
            await session.execute(delete(Space).where(Space.name.like("eval-%")))
        folder = CACHE / f"{args.dir.resolve().name}-descriptions" if args.arm == "on" else None
        space = await fill(sessions, args.dir, models, folder, name)
        async with sessions.begin() as session:
            user = await session.scalar(select(User.id).where(User.email == args.email))
            session.add(Membership(space_id=space, user_id=user, role=Role.OWNER))
    async with sessions() as session:
        vectors = select(ChunkEmbedding.chunk_id)
        missing = await session.scalar(
            select(func.count()).select_from(Chunk).where(Chunk.id.not_in(vectors))
        )
    if missing:
        raise SystemExit(f"{missing} 块还没有向量")
    notes["versions"] = [*notes.get("versions", []), await model_version(sessions, ledger)]
    asking.save(notes_path, notes)

    async def count_usage(line: Row) -> None:
        """What the large model used for this request: one call in its time, or none."""
        begun, done = (datetime.fromisoformat(line[key]) for key in ("at", "finished"))
        in_time = ApiCall.created_at.between(begun, done)
        async with sessions() as session:
            calls = (await session.scalars(select(ApiCall).where(in_time))).all()
        usage = {"input_tokens": 0, "output_tokens": 0, "seconds": 0.0}
        for call in calls:  # whether it is about a whole document (D-035), and the answer
            part = {key: getattr(call, key) for key in usage}
            ledger.record(Usage(purpose=call.purpose, model=call.model, **part))
            usage = {key: usage[key] + part[key] for key in usage}
        journal.add({"id": line["id"], "usage": usage})

    origin = os.environ.get("PUBLIC_URL", "http://localhost:3000")
    async with httpx2.AsyncClient(
        base_url=args.api, headers={"Origin": origin}, timeout=120, trust_env=False
    ) as client:
        form = {"username": args.email, "password": os.environ["SMOKE_PASSWORD"]}
        login = await client.post("/auth/login", data=form)
        login.raise_for_status()
        # The cookie is for https, so the client would not send it by itself.
        client.headers["Cookie"] = login.headers["set-cookie"].split(";", 1)[0]

        async def ask_it(id_: str) -> Row:
            ledger.check()
            line: Row = {"id": id_, "at": now(), "status": None, "body": None, "reason": ""}
            body = {"question": questions[id_]["question"]}
            started = time.perf_counter()
            try:
                response = await client.post(f"/spaces/{space}/questions", json=body)
                line["total_seconds"] = round(time.perf_counter() - started, 3)
                line["status"] = response.status_code
                if response.headers.get("content-type", "").startswith("application/json"):
                    line["body"] = response.json()
                if line["status"] != 200:
                    said = line["body"] if isinstance(line["body"], dict) else {}
                    # Not every detail is a code: one about a bad request quotes the question.
                    is_code = isinstance(said.get("detail"), str)
                    line["reason"] = said["detail"] if is_code else f"HTTP {line['status']}"
            except httpx2.TransportError as exc:
                line["reason"] = type(exc).__name__
            return line | {"finished": now()}

        async def pause() -> None:
            await asyncio.sleep(args.pause)

        try:
            await asking.ask_all(list(questions), journal, ask_it, pause, count_usage)
        except (asking.Interrupted, LimitReached) as exc:
            done = sum(journal.result(id_) is not None for id_ in questions)
            raise SystemExit(f"停在 {done}/{len(questions)}：{exc}。修好以后再运行一次") from exc

    rows = []
    for question in questions.values():
        line = journal.result(question["id"])
        row: Row = {"id": question["id"], "arm": args.name, "kind": question["kind"]}
        last = line or journal.requests(question["id"])[-1]
        row |= {"status": "error", "reason": last["reason"], "text": "", "cited": []}
        row["at"] = last["at"]
        usage = {"input_tokens": 0, "output_tokens": 0, "seconds": 0.0}
        if line is not None:
            if journal.usage(question["id"]) is None:  # it died right after the answer came
                await count_usage(line)
            usage = journal.usage(question["id"]) or usage
            row["status"], body = "rejected", line["body"]
            if line["status"] == 200:
                row["status"] = "answered" if body["answered"] else "not_found"
                if body["answered"]:
                    row["text"], row["cited"] = body["answer"], known.cited(body["citations"])
            row["total_seconds"] = line["total_seconds"]
        async with sessions() as session:
            # What the application gave to the large model: the same search once more.
            found = await search(session, models, space, question["question"], limit=LIMIT)
        row["given"] = [known.chunk(item) for item in found]
        row["top"] = found[0].similarity
        rows.append(row | usage | known.given(question, found))
    write_jsonl(target, rows)
    notes["versions"].append(await model_version(sessions, ledger))
    # More than none means the database was not the one of the run, and the cost is too low.
    unpaid = sum(row["status"] == "answered" and not row["input_tokens"] for row in rows)
    notes |= {"finished": now(), "breaks": journal.breaks(), "passages": LIMIT}
    notes["answers_without_usage"] = unpaid
    asking.save(notes_path, notes)
    await engine.dispose()
    failed = {name: sum(row["status"] == name for row in rows) for name in am.FAILED}
    print(f"{args.name}：{len(rows)} 道题都问完了，中间断过 {len(notes['started']) - 1} 次")
    print(f"没有给出回答：出处检查丢弃 {failed['rejected']} 道，服务报错 {failed['error']} 道")
    if unpaid:
        print(f"注意：{unpaid} 个回答没有找到用量，费用会偏低")


def now() -> str:
    return datetime.now(UTC).isoformat()


async def model_version(sessions: Any, ledger: Any) -> Row:
    """Which version of the model answers now. The application does not say, so it is asked
    directly, about nothing in particular."""
    from answer.llm import ChatService, NoCompletion
    from app.providers import DEEPSEEK

    version = "没有密钥，没有问"
    if key := os.environ.get(DEEPSEEK.key_name, ""):
        try:
            done = await ChatService(DEEPSEEK, key, sessions).complete(
                [{"role": "user", "content": "Reply with the word OK."}]
            )
            ledger.record(done.usage)
            version = done.version
        except NoCompletion as exc:
            version = f"没有问到：{exc}"
    return {"at": now(), "version": version}


def counts(rows: Iterable[Row]) -> str:
    found: dict[str, int] = defaultdict(int)
    for row in rows:
        found[f"{row['kind']} {row['status']} {row['reason']}".strip()] += 1
    return ", ".join(f"{name}: {number}" for name, number in sorted(found.items()))


# --- sheets ---------------------------------------------------------------------------------------


def page_image(root: Path, records: dict[str, Row], doc: str, page: int) -> str:
    """The path of the image of a page, made when it is first wanted."""
    from evalset.render import pdf_page_size, render_pdf_page

    target = PRIVATE / "pages" / f"{doc}-p{page}.png"
    if not target.exists():
        source = root / records[doc]["file"]
        if source.suffix.lower() != ".pdf":
            source = CACHE / root.resolve().name / f"{doc}.pdf"
        target.parent.mkdir(parents=True, exist_ok=True)
        scale = IMAGE_PIXELS / max(pdf_page_size(source, page))
        target.write_bytes(render_pdf_page(source, page, scale))
    return target.relative_to(REPO).as_posix()


def page_sizes(root: Path, doc: str) -> dict[int, tuple[float, float]]:
    path = CACHE / root.resolve().name / f"{doc}.json"
    pages = json.loads(path.read_text(encoding="utf-8"))["pages"]
    return {page["page"]: (page["width"], page["height"]) for page in pages}


def chunk_texts(root: Path, described: bool) -> dict[tuple[str, int], Row]:
    """The chunks as they were in the space, by document and number."""
    from ingest_set import rechunk  # the code as it is now, like `fill`

    folder = CACHE / (f"{root.resolve().name}-descriptions" if described else root.resolve().name)
    found = {}
    for record in read_jsonl(root / "docs.jsonl"):
        data = json.loads((folder / f"{record['id']}.json").read_text(encoding="utf-8"))
        rechunk(data)
        for number, chunk in enumerate(data["chunks"]):
            found[record["id"], number] = chunk
    return found


def sheets(args: argparse.Namespace) -> None:
    root: Path = args.dir
    records = {record["id"]: record for record in read_jsonl(root / "docs.jsonl")}
    arms = {
        arm: {row["id"]: row for row in read_jsonl(PRIVATE / "answers" / f"{arm}.jsonl")}
        for arm in ROUNDS[args.round]
    }
    texts = {arm: chunk_texts(root, described=arm == "on") for arm in arms}
    draw = random.Random(SEED + args.round)  # noqa: S311 - an order, not a secret
    items: list[Row] = []
    key: list[Row] = []
    for question in all_questions(root):
        variants: dict[str, Row] = {}
        for arm, rows in arms.items():
            row = rows[question["id"]]
            if row["status"] != "answered":
                continue
            sources = [
                {
                    "file": Path(records[c["doc"]]["file"]).name,
                    "page": c["pages"][0],
                    "images": [page_image(root, records, c["doc"], page) for page in c["pages"]],
                    "text": texts[arm][c["doc"], c["ordinal"]]["text"],
                    "ai_description": texts[arm][c["doc"], c["ordinal"]]["description"],
                }
                for c in row["cited"]
            ]
            # The same words from the same places are one answer.
            same = json.dumps([row["text"], sources], ensure_ascii=False)
            variants.setdefault(same, {"text": row["text"], "sources": sources, "arms": []})
            variants[same]["arms"].append(arm)
        if not variants:
            continue
        mixed = list(variants.values())
        draw.shuffle(mixed)
        item: Row = {"question_id": question["id"], "question": question["question"]}
        if question["kind"] == "qa":
            item["answer_points"] = question["answer_points"]
            item["answer_pages"] = [
                {
                    "image": page_image(root, records, place["doc"], place["page"]),
                    "where": place.get("where", ""),
                }
                for place in question["evidence"]
            ]
        else:
            item["not_in_the_documents_because"] = question["why_absent"]
        item["answers"] = []
        for label, variant in zip("abcdef", mixed, strict=False):
            key.append({"id": question["id"], "label": label, "arms": variant.pop("arms")})
            item["answers"].append({"label": label, **variant})
        items.append(item)
    out = PRIVATE / "judge" / f"round-{args.round}"
    out.mkdir(parents=True, exist_ok=True)
    write_jsonl(PRIVATE / "judge" / f"key-{args.round}.jsonl", key)
    for number in range(args.batches):
        part = items[number :: args.batches]
        path = out / f"batch-{number + 1}.json"
        text = json.dumps(part, ensure_ascii=False, indent=1) + "\n"
        path.write_text(text, encoding="utf-8", newline="\n")
        print(path, len(part), "questions,", sum(len(i["answers"]) for i in part), "answers")


# --- score ----------------------------------------------------------------------------------------


def judged(round_: int) -> dict[tuple[str, str], Row]:
    """(question, arm) -> verdict. Every answer needs exactly one."""
    folder = PRIVATE / "judge" / f"round-{round_}"
    verdicts: dict[tuple[str, str], Row] = {}
    for path in sorted(folder.glob("verdicts-*.jsonl")):
        for row in read_jsonl(path):
            place = row["question_id"], row["label"]
            if place in verdicts:
                raise SystemExit(f"judged twice: {place}")
            verdicts[place] = row
    result = {}
    for row in read_jsonl(PRIVATE / "judge" / f"key-{round_}.jsonl"):
        verdict = verdicts.pop((row["id"], row["label"]), None)
        if verdict is None:
            raise SystemExit(f"not judged: {row['id']} {row['label']}")
        result |= {(row["id"], arm): verdict for arm in row["arms"]}
    if verdicts:
        raise SystemExit(f"verdicts without an answer: {sorted(verdicts)}")
    return result


def by_owner(name: str, rows: Iterable[Row]) -> dict[str, Row] | None:
    """What the owner said about each answer, with what both raters said at first. None if the
    owner has not judged yet."""
    folder = PRIVATE / name
    if not (folder / "owner.jsonl").exists():
        return None
    first = {row["question_id"]: row for row in read_jsonl(folder / "owner.jsonl")}
    final = dict(first)
    if (folder / "owner_final.jsonl").exists():  # after a second look at where they differ
        final |= {row["question_id"]: row for row in read_jsonl(folder / "owner_final.jsonl")}
    files = sorted(folder.glob("second_rater*.jsonl"))
    rater = {row["question_id"]: row for path in files for row in read_jsonl(path)}
    wanted = {row["id"] for row in rows if row["status"] not in am.FAILED}
    for who, verdicts in {"owner": first, "final": final, "second rater": rater}.items():
        if verdicts.keys() != wanted:
            raise SystemExit(f"{who}: {sorted(verdicts.keys() ^ wanted)}")

    def short(row: Row) -> Row:
        return {"verdict": row["verdict"], "support": row["support"]}

    return {
        id_: short(final[id_]) | {"first": short(first[id_]), "rater": short(rater[id_])}
        for id_ in wanted
    }


# What tells whether a question was refused, directly or not (METRICS section 13).
TELLING = ("status", "reason", "cited", "output_tokens", "seconds", "total_seconds", "at")


def score(args: argparse.Namespace) -> None:
    owner, arms = args.round in BY_OWNER, ROUNDS[args.round]
    split = "test" if args.round == 3 else "dev"
    questions = {question["id"]: question for question in all_questions(args.dir, split)}
    by_judges = {} if owner else judged(args.round)
    hidden = set() if owner else withheld(questions.values())
    full: dict[str, list[Row]] = {}
    for arm in arms:
        full[arm] = []
        answers = read_jsonl(PRIVATE / "answers" / f"{arm}.jsonl")
        verdicts = by_owner(arm, answers) if owner else None
        for row in answers:
            question = questions[row["id"]]
            said = (verdicts or {}).get(row["id"]) if owner else by_judges.get((row["id"], arm))
            if not owner and question["kind"] == "refusal" and row["status"] == "not_found":
                said = {"verdict": "right", "support": None}  # the judges did not get to see these
            new: Row = {"type": question["type"]}
            if owner and verdicts is None and row["status"] not in am.FAILED:
                hidden.add(row["id"])
            else:
                new["verdict"] = am.word(row["kind"], row["status"], said and said["verdict"])
                new["support"] = said and said["support"]
            if owner:
                new["lang"] = question["lang"]
                new |= {name: said[name] for name in ("first", "rater")} if said else {}
            full[arm].append(row | new)
    if owner and not hidden:
        [rows] = full.values()
        tables({"第一次判": am.at_first(rows), "再看以后": rows}, with_verdicts=True)
    else:
        tables(full, with_verdicts=not owner)
        if len(full) > 1:
            compare(full)
    if args.show and not hidden:
        for arm in arms:
            bad = [r for r in full[arm] if not am.is_right(r)]
            print(arm, "、".join(f"{r['id']}({r['verdict']},{r['status']})" for r in bad))

    out = []
    for row in (row for arm in arms for row in full[arm]):
        kept = {k: row[k] for k in ("id", "arm", "kind", "type", "status", "reason")}
        kept["cited"] = len(row["cited"])
        for name in ("lang", "hit", "first_hit", "has_answer", "places", "places_given"):
            if name in row:
                kept[name] = row[name]
        kept["top"] = round(row["top"], 4)
        for name in ("input_tokens", "output_tokens", "seconds", "total_seconds", "at"):
            if name in row:
                kept[name] = row[name]
        if row["id"] in hidden:
            kept = {k: v for k, v in kept.items() if k not in TELLING} | {"withheld": True}
        else:
            kept |= {k: row[k] for k in ("verdict", "support", "first", "rater") if k in row}
        out.append(kept)
    folder = PRIVATE / "rehearsal" if args.round == 0 else ROWS
    write_jsonl(folder / f"answers-{args.round}.jsonl", out)
    if owner:
        [arm] = arms
        notes = json.loads((PRIVATE / "answers" / f"{arm}.run.json").read_text(encoding="utf-8"))
        # The journal says what happened when, this only that something did.
        asking.save(folder / f"answers-{args.round}.run.json", notes | am.summary(full[arm]))


def tables(full: dict[str, list[Row]], with_verdicts: bool) -> None:
    table: dict[str, list[str]] = defaultdict(list)
    for rows in full.values():
        if with_verdicts:
            said = am.judged(rows)
            table["对"].append(said.right.text())
            table["部分对"].append(str(said.partial))
            table["错，给了回答"].append(str(said.wrong_answer))
            table["错，说资料里没有"].append(str(said.wrong_refusal))
            table["拒答题对了"].append(said.refusals.text())
            table["其中只算说资料里没有"].append(str(said.plain_refusals.part))
            table["引用支持回答"].append(said.support.text() if said.support else "没有判")
        found = am.measured(rows)
        table["没有给出回答：丢弃 / 报错"].append(" / ".join(map(str, found.failed.values())))
        table["Recall@5"].append(found.recall_at_5.text() if found.recall_at_5 else "没有记")
        table["给到的块里有完整答案"].append(str(found.has_answer))
        table["综合题，每一处都给到了"].append(str(found.all_places))
        table["平均输入 token"].append(f"{found.input_tokens:.0f}")
        table["平均输出 token"].append(f"{found.output_tokens:.0f}")
        table["每题费用，空闲 / 高峰（元）"].append(f"{found.cost_off:.4f} / {found.cost_peak:.4f}")
        for label, values in {
            "大模型耗时，中位数 / p95（秒）": found.seconds,
            "全程耗时，中位数 / p95（秒）": found.total_seconds,
        }.items():
            cell = f"{am.middle(values):.2f} / {am.p95(values):.2f}" if values else "没有记"
            table[label].append(cell)
        for type_ in am.TYPES if with_verdicts else []:
            table[f"{type_}，对"].append(str(am.right_by(rows, "type", type_)))
    print("| | " + " | ".join(full) + " |\n|---|" + "---|" * len(full))
    for label, cells in table.items():
        print(f"| {label} | {' | '.join(cells)} |")


def compare(full: dict[str, list[Row]]) -> None:
    print("\n| 比较 | 只有前者对 | 只有后者对 | p |\n|---|---|---|---|")
    for first, second in combinations(full, 2):
        pairs = [[am.is_right(r) for r in am.of(full[arm], "qa")] for arm in (first, second)]
        only_first, only_second, p = rm.compare(*pairs)
        print(f"| {first} 和 {second} | {only_first} | {only_second} | {p:.3f} |")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    steps = parser.add_subparsers(dest="step", required=True)
    for name in ("ask", "http", "sheets", "score"):
        step = steps.add_parser(name)
        step.add_argument("dir", type=Path, help="the evaluation set folder")
        if name in ("sheets", "score"):
            rounds = [1, 2] if name == "sheets" else list(ROUNDS)
            step.add_argument("round", type=int, choices=rounds)
        if name == "sheets":
            step.add_argument("--batches", type=int, default=4)
        if name == "score":
            step.add_argument("--show", action="store_true", help="also print ids of wrong answers")
        if name == "ask":
            step.add_argument("--arms", default="k5,k10,k20")
            step.add_argument("--ingested", type=Path, help="not the usual ingested set")
            step.add_argument("--models", default="http://127.0.0.1:8100")
            step.add_argument("--server", default=TEST_SERVER)
        if name == "http":
            step.add_argument("--name", required=True, help="of the files with the answers")
            step.add_argument("--split", choices=["dev", "test"], default="dev")
            step.add_argument("--arm", choices=ROUNDS[2], default="on")
            step.add_argument("--first", type=int, help="dev only: not all questions")
            step.add_argument("--release", default="", help="test only: who released it, and when")
            step.add_argument("--pause", type=float, default=asking.PAUSE_SECONDS)
            step.add_argument("--spent", default="spent.jsonl", help="where the costs are kept")
            step.add_argument("--email", required=True, help="an account of the application")
            step.add_argument("--api", default="http://backend:8000")
            step.add_argument("--models", default="http://models:8100")
    args = parser.parse_args()
    if args.step == "ask":
        asyncio.run(ask(args))
    elif args.step == "http":
        asyncio.run(http(args))
    elif args.step == "sheets":
        sheets(args)
    else:
        score(args)


if __name__ == "__main__":
    main()
