"""What a day was like: how many questions, how long, how much, and what went wrong.

Each question leaves one row of numbers (`AskedQuestion`). It does not say what was asked, who
asked, in which space or at what time: only the day, and whether it was an administrator, which
is "me" in PROJECT_SPEC section 8. `python -m app.cli daily` adds the rows of a day up.

Two ways to look at it. Whoever runs docmind sees all of it. What is meant to be published
(`--json`, eval/tools/export_ops.py) leaves out the numbers of the others on days when only one
or two of them asked something: in a small group everybody would know whose they are.
"""

import logging
import time
from collections import Counter
from collections.abc import AsyncIterator, Iterable, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any

from fastapi import HTTPException
from sqlalchemy import distinct, func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from answer.llm import MAX_OUTPUT_TOKENS, Completion, Llm, NoCompletion
from app.allowance import today
from app.models import ApiCall, AskedQuestion, Outcome, QuestionDay, User

log = logging.getLogger(__name__)

# The release gate (PROJECT_SPEC section 5). Counted for each day, because a percentile of many
# days cannot be made from the percentiles of each.
WITHIN_SECONDS = 8.0
# So many others have to have asked something before their numbers are published.
FEWEST = 3
GIVEN = (Outcome.ANSWERED, Outcome.NOT_IN_DOCUMENTS, Outcome.WHICH_DOCUMENT)


class Note:
    """The large model for one question, and what is written down about that question."""

    def __init__(self, llm: Llm) -> None:
        self.llm = llm
        self.cost = Decimal(0)
        # Until it turns out otherwise.
        self.outcome = Outcome.INTERNAL

    async def complete(
        self,
        messages: Sequence[dict[str, str]],
        purpose: str = "answer",
        max_tokens: int = MAX_OUTPUT_TOKENS,
        seconds: float | None = None,
    ) -> Completion:
        try:
            completion = await self.llm.complete(messages, purpose, max_tokens, seconds)
        except NoCompletion as exc:
            if exc.usage is not None:
                self.cost += exc.usage.cost
            raise
        self.cost += completion.usage.cost
        return completion


@asynccontextmanager
async def note_question(
    sessions: async_sessionmaker[AsyncSession], llm: Llm, day: date, by_admin: bool
) -> AsyncIterator[Note]:
    """Writes one row at the end, however it ends. A refusal says itself what it is."""
    note, started = Note(llm), time.monotonic()
    try:
        yield note
    except HTTPException as exc:
        code = exc.detail["code"] if isinstance(exc.detail, dict) else exc.detail
        note.outcome = Outcome(code)
        raise
    finally:
        row = AskedQuestion(
            day=day,
            by_admin=by_admin,
            outcome=note.outcome,
            seconds=round(time.monotonic() - started, 3),
            cost_cny=note.cost,
        )
        try:
            async with sessions.begin() as session:
                session.add(row)
        except Exception as exc:
            # Nobody goes without an answer because it could not be counted.
            log.error("question not counted: %s", type(exc).__name__)


def percentile(values: Iterable[float], share: float) -> float | None:
    """Like eval/evalset/answer_metrics.p95, so that the numbers can be compared."""
    ordered = sorted(values)
    return ordered[round(share * (len(ordered) - 1))] if ordered else None


def summed(rows: Sequence[AskedQuestion]) -> dict[str, Any]:
    count = Counter(row.outcome for row in rows)
    # As long as somebody waited for an answer. A refusal after a second would make it look good.
    took = [row.seconds for row in rows if row.outcome in GIVEN]
    middle, slow = percentile(took, 0.5), percentile(took, 0.95)
    errors = {o.value: count[o] for o in Outcome if o not in GIVEN and count[o]}
    return {
        "questions": len(rows) - count[Outcome.DAILY_LIMIT],
        "answered": count[Outcome.ANSWERED],
        "not_in_documents": count[Outcome.NOT_IN_DOCUMENTS],
        "asked_back": count[Outcome.WHICH_DOCUMENT],
        "errors": errors,
        "p50": None if middle is None else round(middle, 1),
        "p95": None if slow is None else round(slow, 1),
        "within_8s": sum(seconds <= WITHIN_SECONDS for seconds in took),
        "cost_cny": round(float(sum((row.cost_cny for row in rows), Decimal(0))), 4),
    }


@dataclass(frozen=True)
class Day:
    day: date
    me: dict[str, Any]
    others: dict[str, Any]
    # How many others asked something. None if it is too long ago to be known (app/allowance.py).
    people: int | None

    def published(self) -> dict[str, Any]:
        """Without what would tell a group of friends what one of them did."""
        if self.people == 0 and not self.others["questions"]:
            others: dict[str, Any] = {"people": 0}
        elif self.people is not None and self.people >= FEWEST:
            others = {"people": self.people, **self.others}
        else:
            others = {"people": f"1-{FEWEST - 1}" if self.people else "unknown"}
        return {"day": self.day.isoformat(), "me": self.me, "others": others}


async def days(session: AsyncSession, before: date | None = None) -> list[Day]:
    """Every day on which somebody asked something. Today is not over, so it is left out."""
    end = before or today()
    rows = (await session.scalars(select(AskedQuestion).where(AskedQuestion.day < end))).all()
    users = User.__table__.c
    asked = await session.execute(
        select(QuestionDay.day, func.count(distinct(QuestionDay.user_id)))
        .join(User, users.id == QuestionDay.user_id)
        .where(QuestionDay.day < end, QuestionDay.questions > 0, ~users.is_superuser)
        .group_by(QuestionDay.day)
    )
    people = {day: number for day, number in asked}
    found = []
    for day in sorted({row.day for row in rows}):
        here = [row for row in rows if row.day == day]
        mine, others = [r for r in here if r.by_admin], [r for r in here if not r.by_admin]
        # Those of whom nothing is known any more are not nobody.
        number = people.get(day, None if others else 0)
        found.append(Day(day, summed(mine), summed(others), number))
    return found


async def pictures(session: AsyncSession) -> Decimal:
    """What describing pictures has cost so far. It belongs to no question."""
    total = select(func.coalesce(func.sum(ApiCall.cost_cny), 0)).where(ApiCall.purpose == "figure")
    return Decimal(await session.scalar(total) or 0)


def _line(name: str, part: dict[str, Any]) -> str:
    if not part["questions"] and not part["errors"]:
        return f"  {name}：没有提问"
    said = [
        f"提问 {part['questions']}",
        f"回答了 {part['answered']}",
        f"说资料里没有 {part['not_in_documents']}",
        f"反问哪一份 {part['asked_back']}",
    ]
    if part["p50"] is not None:
        said.append(f"一半在 {part['p50']} 秒以内，95% 在 {part['p95']} 秒以内")
    said.append(f"{part['cost_cny']:.3f} 元")
    if part["errors"]:
        said.append("出错：" + "、".join(f"{code} {n}" for code, n in part["errors"].items()))
    return f"  {name}：" + "；".join(said)


def for_me(found: Sequence[Day], pictures_cny: Decimal) -> str:
    """For whoever runs docmind: all of it."""
    if not found:
        return "还没有。今天的要到明天（北京时间 0 点以后）才算完。"
    lines = []
    for one in found:
        lines.append(one.day.isoformat())
        lines.append(_line("管理员", one.me))
        if one.others["questions"] or one.others["errors"] or one.people:
            who = "几个人不知道了" if one.people is None else f"{one.people} 人"
            lines.append(_line(f"其他人（{who}）", one.others))
    lines.append(f"另外，描述图片一共花了 {pictures_cny:.2f} 元。")
    return "\n".join(lines)
