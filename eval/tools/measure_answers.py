"""Answers to the dev questions, as defined in eval/METRICS.md sections 8 to 12.

    uv run --project backend --extra ingest python eval/tools/measure_answers.py ask \
        data/eval_private --arms k5,k10,k20
    # round 2 runs inside Docker, see docs/reports/P3.md section 2
    uv run --project backend --extra ingest python eval/tools/measure_answers.py sheets \
        data/eval_private 1
    uv run --project eval python eval/tools/measure_answers.py score data/eval_private 1

Run from the repository root, after eval/tools/ingest_set.py.

ask     round 1: the real code with a database of its own, a model service and DeepSeek. The key
        is read from this project's .env and nowhere else. Each arm gives so many passages.
http    round 2: the running application, asked through its API one question after the other, so
        that the times are those of a person who waits. Needs DATABASE_URL, SMOKE_PASSWORD and an
        account; puts the set into a space of it, for the arm `on` with descriptions.
sheets  files for the judges: the answers of a round to one question side by side, in random
        order, without the name of the arm. Goes to data/ (private), with images of the pages.
score   reads the verdicts and writes eval/rows/p3/answers-<round>.jsonl: ids, verdicts and
        numbers, no text. Prints the tables.

Only dev questions are ever kept in memory, the others are dropped line by line.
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
import uuid
from collections import defaultdict
from collections.abc import Iterable, Sequence
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

EVAL = Path(__file__).resolve().parents[1]
REPO = EVAL.parent
sys.path[:0] = [str(EVAL), str(EVAL / "tools"), str(REPO / "backend")]

from measure_retrieval import (  # noqa: E402
    CACHE,
    TEST_SERVER,
    TYPES,
    database,
    dev_questions,
    digest,
    document_id,
    fill,
    has_answer,
    read_jsonl,
)

from evalset import parsing_metrics as pm  # noqa: E402
from evalset import retrieval_metrics as rm  # noqa: E402
from evalset.judging import trial  # noqa: E402

PRIVATE = REPO / "data/reports/p3"
ROWS = EVAL / "rows" / "p3"
# What the owner said about the ten questions of the trial (eval/tools/judging_sheet.py).
OWNER = PRIVATE / "trial" / "owner.jsonl"
SEED = 20261215
# METRICS section 9: passages for each arm of round 1.
PASSAGES = {"k5": 5, "k10": 10, "k20": 20}
ROUNDS = {1: ["k5", "k10", "k20"], 2: ["off", "on"]}
AT_ONCE = 4
IMAGE_PIXELS = 1200
Row = dict[str, Any]


def dev_refusals(root: Path) -> list[Row]:
    lock = json.loads((EVAL / "locks" / "private.json").read_text(encoding="utf-8"))
    dev = set(lock["split"]["files"]["refusal.jsonl"]["dev"])
    with (root / "refusal.jsonl").open(encoding="utf-8-sig") as lines:
        questions = (json.loads(line) for line in lines if line.strip())
        return sorted((q for q in questions if q["id"] in dev), key=lambda q: str(q["id"]))


def all_questions(root: Path) -> list[Row]:
    asked = [question | {"kind": "qa"} for question in dev_questions(root)]
    return asked + [question | {"kind": "refusal"} for question in dev_refusals(root)]


def withheld(questions: Iterable[Row]) -> set[str]:
    """Verdicts that stay out of the repository: those on the ten questions of the trial, until the
    owner has judged them (METRICS section 12)."""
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
        row: Row = {"hit": bool(on_pages), "has_answer": has_answer(question, on_pages)}
        if question["type"] == "multi":
            row["places_given"], row["places"] = rm.places_found(pages, answers, self.shows)
        return row


# --- ask ------------------------------------------------------------------------------------------


class Recorder:
    """Keeps what the large model used, and what it wrote even if that is thrown away."""

    def __init__(self, llm: Any) -> None:
        self.llm = llm
        self.completion: Any = None

    async def complete(self, messages: Any) -> Any:
        from spending import CappedLedger

        ledger = CappedLedger()
        ledger.check()
        self.completion = await self.llm.complete(messages)
        ledger.record(self.completion.usage)
        return self.completion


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
    from app.config import DatabaseSettings
    from app.models import ApiCall, Chunk, Membership, Role, Space, User
    from retrieval.client import HttpModels
    from retrieval.search import Found, search
    from sqlalchemy import delete, func, select
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    engine = create_async_engine(DatabaseSettings().sqlalchemy_url)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    models, known = HttpModels(args.models), Set(args.dir)
    name = f"eval-{args.arm}"
    async with sessions() as session:
        space = await session.scalar(select(Space.id).where(Space.name == name))
    if space is None:
        # Not both at once: the ids of the documents are the same in the two sets.
        async with sessions.begin() as session:
            await session.execute(delete(Space).where(Space.name.like("eval-%")))
        folder = CACHE / f"{args.dir.resolve().name}-descriptions" if args.arm == "on" else None
        space = await fill(sessions, args.dir, models, folder, name)
        async with sessions.begin() as session:
            user = await session.scalar(select(User.id).where(User.email == args.email))
            session.add(Membership(space_id=space, user_id=user, role=Role.OWNER))

    origin = os.environ.get("PUBLIC_URL", "http://localhost:3000")
    rows = []
    async with httpx2.AsyncClient(
        base_url=args.api, headers={"Origin": origin}, timeout=120, trust_env=False
    ) as client:
        form = {"username": args.email, "password": os.environ["SMOKE_PASSWORD"]}
        login = await client.post("/auth/login", data=form)
        login.raise_for_status()
        # The cookie is for https, so the client would not send it by itself.
        client.headers["Cookie"] = login.headers["set-cookie"].split(";", 1)[0]
        for question in all_questions(args.dir):
            row: Row = {"id": question["id"], "arm": args.arm, "kind": question["kind"]}
            row |= {"reason": "", "text": "", "cited": []}
            row["at"] = datetime.now(UTC).isoformat(timespec="seconds")
            async with sessions() as session:
                before = await session.scalar(select(func.count()).select_from(ApiCall))
            started = time.perf_counter()
            response = await client.post(
                f"/spaces/{space}/questions", json={"question": question["question"]}
            )
            row["total_seconds"] = round(time.perf_counter() - started, 3)
            body = response.json()
            async with sessions() as session:
                if response.status_code == 200:
                    row["status"] = "answered" if body["answered"] else "not_found"
                    ids = [source["chunk_id"] for source in body["citations"]]
                    if ids:
                        row["text"] = body["answer"]
                    chunks = [await session.get_one(Chunk, uuid.UUID(chunk)) for chunk in ids]
                    row["cited"] = [known.chunk(Found(chunk, "", 0, 0, 0)) for chunk in chunks]
                else:
                    row["status"], row["reason"] = "rejected", f"{response.status_code} {body}"
                newest = select(ApiCall).order_by(ApiCall.created_at.desc()).limit(1)
                call = await session.scalar(newest)
                made = await session.scalar(select(func.count()).select_from(ApiCall))
                asked = made != before and call is not None
                row["input_tokens"] = call.input_tokens if asked else 0
                row["output_tokens"] = call.output_tokens if asked else 0
                row["seconds"] = call.seconds if asked else 0
                # What the application gave to the large model: the same search once more.
                found = await search(session, models, space, question["question"], limit=LIMIT)
            row["given"] = [known.chunk(item) for item in found]
            row["top"] = found[0].similarity
            row |= known.given(question, found)
            rows.append(row)
            write_jsonl(PRIVATE / "answers" / f"{args.arm}.jsonl", rows)
    await engine.dispose()
    print(args.arm, LIMIT, "passages;", counts(rows))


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


def costs(row: Row) -> tuple[float, float]:
    """Off-peak and peak, in yuan."""
    tokens = row["input_tokens"], row["output_tokens"]
    price = {"off": (1, 4), "peak": (2, 8)}  # deepseek-flash, backend/app/budget.py
    off, peak = (
        float(sum(Decimal(p) * t for p, t in zip(price[when], tokens, strict=True)) / 1_000_000)
        for when in ("off", "peak")
    )
    return off, peak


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


def middle_and_p95(values: Iterable[float]) -> str:
    ordered = sorted(values)
    high = ordered[min(len(ordered) - 1, round(0.95 * (len(ordered) - 1)))]
    return f"{ordered[len(ordered) // 2]:.2f} / {high:.2f}"


def ratio(part: int, whole: int) -> str:
    low, high = pm.wilson(part, whole)
    return f"{part}/{whole}，{part / whole:.1%}（{low:.1%}–{high:.1%}）"


def score(args: argparse.Namespace) -> None:
    questions = {question["id"]: question for question in all_questions(args.dir)}
    verdicts = judged(args.round)
    hidden = withheld(questions.values())
    arms = ROUNDS[args.round]
    rows: dict[str, list[Row]] = {}
    for arm in arms:
        rows[arm] = []
        for row in read_jsonl(PRIVATE / "answers" / f"{arm}.jsonl"):
            question = questions[row["id"]]
            verdict = verdicts.get((row["id"], arm))
            if question["kind"] == "qa":
                word = verdict["verdict"] if verdict else "wrong"
            else:
                word = "right" if row["status"] == "not_found" else "wrong"
                if verdict and verdict["verdict"] == "right":
                    word = "right_correction"
            rows[arm].append(
                row
                | {"type": question["type"], "verdict": word}
                | {"support": verdict.get("support") if verdict else None}
            )

    def of(arm: str, kind: str, type_: str | None = None) -> list[Row]:
        return [r for r in rows[arm] if r["kind"] == kind and type_ in (None, r["type"])]

    def right(part: Iterable[Row]) -> int:
        return sum(row["verdict"] == "right" for row in part)

    table: dict[str, list[str]] = defaultdict(list)
    for arm in arms:
        qa, refusals = of(arm, "qa"), of(arm, "refusal")
        answered = [row for row in qa if row["status"] == "answered"]
        table["对"].append(ratio(right(qa), len(qa)))
        table["部分对"].append(str(sum(r["verdict"] == "partial" for r in qa)))
        table["错，给了回答"].append(str(sum(r["verdict"] == "wrong" for r in answered)))
        table["错，说资料里没有"].append(str(sum(r["status"] == "not_found" for r in qa)))
        table["错，出处检查丢弃或服务出错"].append(
            str(sum(r["status"] not in ("answered", "not_found") for r in qa))
        )
        refused = sum(r["verdict"] == "right" for r in refusals)
        corrected = sum(r["verdict"] == "right_correction" for r in refusals)
        table["拒答题对了"].append(ratio(refused + corrected, len(refusals)))
        table["其中只算说资料里没有"].append(str(refused))
        known = [row["support"] for row in answered if row["support"] is not None]
        if known:
            table["引用支持回答"].append(ratio(sum(known), len(known)))
        known = [row["has_answer"] for row in qa if row["has_answer"] is not None]
        table["给到的块里有完整答案"].append(f"{sum(known)}/{len(known)}")
        multi = of(arm, "qa", "multi")
        full = sum(row["places_given"] == row["places"] for row in multi)
        table["综合题，每一处都给到了"].append(f"{full}/{len(multi)}")
        everything = rows[arm]
        n = len(everything)
        for name in ("input_tokens", "output_tokens"):
            table[f"平均 {name}"].append(f"{sum(r[name] for r in everything) / n:.0f}")
        money = [costs(row) for row in everything]
        table["每题费用，空闲 / 高峰（元）"].append(
            f"{sum(m[0] for m in money) / n:.4f} / {sum(m[1] for m in money) / n:.4f}"
        )
        table["大模型耗时，中位数 / p95（秒）"].append(
            middle_and_p95(row["seconds"] for row in everything)
        )
        if "total_seconds" in everything[0]:
            table["全程耗时，中位数 / p95（秒）"].append(
                middle_and_p95(row["total_seconds"] for row in everything)
            )
    for type_ in TYPES:
        for arm in arms:
            part = of(arm, "qa", type_)
            table[f"{type_}，对"].append(f"{right(part)}/{len(part)}")
    print("| | " + " | ".join(arms) + " |\n|---|" + "---|" * len(arms))
    for label, cells in table.items():
        print(f"| {label} | {' | '.join(cells)} |")

    print("\n| 比较 | 只有前者对 | 只有后者对 | p |\n|---|---|---|---|")
    for number, first in enumerate(arms):
        for second in arms[number + 1 :]:
            pairs = [[r["verdict"] == "right" for r in of(arm, "qa")] for arm in (first, second)]
            only_first, only_second, p = rm.compare(*pairs)
            print(f"| {first} 和 {second} | {only_first} | {only_second} | {p:.3f} |")
    if args.show:  # ids with verdicts: not for the report before the owner has judged the ten
        print("\n试判的 10 道：", "、".join(trial(questions.values())))
        for arm in arms:
            bad = [r for r in rows[arm] if not r["verdict"].startswith("right")]
            print(arm, "、".join(f"{r['id']}({r['verdict']},{r['status']})" for r in bad))

    out = []
    for arm in arms:
        for row in rows[arm]:
            kept = {k: row[k] for k in ("id", "arm", "kind", "type", "status", "reason")}
            kept["cited"] = len(row["cited"])
            for name in ("hit", "has_answer", "places", "places_given"):
                if name in row:
                    kept[name] = row[name]
            kept["top"] = round(row["top"], 4)
            for name in ("input_tokens", "output_tokens", "seconds", "total_seconds", "at"):
                if name in row:
                    kept[name] = row[name]
            if row["id"] in hidden:
                kept["withheld"] = True
                for name in ("status", "reason", "cited", "output_tokens"):  # these would tell
                    del kept[name]
            else:
                kept["verdict"], kept["support"] = row["verdict"], row["support"]
            out.append(kept)
    write_jsonl(ROWS / f"answers-{args.round}.jsonl", out)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    steps = parser.add_subparsers(dest="step", required=True)
    for name in ("ask", "http", "sheets", "score"):
        step = steps.add_parser(name)
        step.add_argument("dir", type=Path, help="the evaluation set folder")
        if name in ("sheets", "score"):
            step.add_argument("round", type=int, choices=list(ROUNDS))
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
            step.add_argument("--arm", choices=ROUNDS[2], required=True)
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
