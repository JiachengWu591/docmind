"""How many questions one account may ask in a day, in all spaces together.

One question is one question, whatever it costs. The day begins at midnight in Beijing, like the
month of the budget (app/budget.py), whose limit for everybody together stays what it is.
"""

import uuid
from datetime import UTC, date, datetime, timedelta

from sqlalchemy import delete, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.budget import BEIJING
from app.models import QuestionDay

KEPT_DAYS = 31


def today(now: datetime | None = None) -> date:
    return (now or datetime.now(UTC)).astimezone(BEIJING).date()


def next_day(day: date) -> datetime:
    """When the count begins again."""
    tomorrow = day + timedelta(days=1)
    return datetime(tomorrow.year, tomorrow.month, tomorrow.day, tzinfo=BEIJING).astimezone(UTC)


async def take_one(session: AsyncSession, user_id: uuid.UUID, day: date, limit: int) -> int | None:
    """Count a question before anything is done for it. How many are left, None if there was none.

    One statement, so questions that are asked at the same moment cannot share one. Commits.
    """
    taken = await session.scalar(
        insert(QuestionDay)
        .values(user_id=user_id, day=day, questions=1)
        .on_conflict_do_update(
            index_elements=[QuestionDay.user_id, QuestionDay.day],
            set_={"questions": QuestionDay.questions + 1},
            where=QuestionDay.questions < limit,
        )
        .returning(QuestionDay.questions)
    )
    old = QuestionDay.day < day - timedelta(days=KEPT_DAYS)
    await session.execute(delete(QuestionDay).where(QuestionDay.user_id == user_id, old))
    await session.commit()
    return None if taken is None else limit - taken


async def give_back(session: AsyncSession, user_id: uuid.UUID, day: date) -> None:
    """Nothing could be done for it, and not because of the question. Commits."""
    await session.execute(
        update(QuestionDay)
        .where(QuestionDay.user_id == user_id, QuestionDay.day == day, QuestionDay.questions > 0)
        .values(questions=QuestionDay.questions - 1)
    )
    await session.commit()


async def left(session: AsyncSession, user_id: uuid.UUID, limit: int) -> int:
    taken = await session.scalar(
        select(QuestionDay.questions).filter_by(user_id=user_id, day=today())
    )
    return max(0, limit - (taken or 0))
