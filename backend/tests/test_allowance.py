"""How many questions one account may ask in a day (app/allowance.py)."""

from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest
from fastapi import FastAPI
from sqlalchemy import select, update

from answer.llm import NoCompletion
from app.allowance import KEPT_DAYS, next_day, today
from app.auth import COOKIE_NAME
from app.budget import BudgetExhausted
from app.models import QuestionDay
from retrieval.client import ModelsUnavailable
from tests.conftest import InSession, NewPerson, Person, new_client
from tests.test_answers import Desk, desk
from tests.test_search import MINE, QUESTION, add_document

__all__ = ["desk"]  # the fixture


@pytest.fixture(autouse=True)
def three_a_day(app: FastAPI) -> Iterator[None]:
    real = app.state.settings
    app.state.settings = real.model_copy(update={"questions_per_day": 3})
    yield
    app.state.settings = real


def left_of(person: Person) -> int:
    return int(person.client.get("/me").json()["questions_left"])


def test_the_day_is_the_one_in_beijing() -> None:
    assert today(datetime(2026, 12, 18, 15, 59, tzinfo=UTC)) == date(2026, 12, 18)
    assert today(datetime(2026, 12, 18, 16, 0, tzinfo=UTC)) == date(2026, 12, 19)
    assert next_day(date(2026, 12, 31)) == datetime(2026, 12, 31, 16, 0, tzinfo=UTC)


def test_after_the_last_one_nothing_is_looked_up_or_sent(
    desk: Desk, new_person: NewPerson, in_session: InSession
) -> None:
    me, other = new_person(), new_person()
    group = me.create_group(other)
    for space in (me.personal_space, group):
        add_document(in_session, space, MINE)
    # In whatever space, and also if the documents do not say.
    for space, question, left in (
        (me.personal_space, QUESTION, 2),
        (group, QUESTION, 1),
        (group, "Zebra?", 0),
    ):
        assert desk.ask(me, space, question).json()["questions_left"] == left == left_of(me)
    asked, embedded = len(desk.llm.asked), len(desk.models.embedded)
    for space in (me.personal_space, group):
        response = desk.ask(me, space)
        assert response.status_code == 429
        detail = response.json()["detail"]
        assert (detail["code"], detail["limit"]) == ("DAILY_LIMIT", 3)
        again = datetime.fromisoformat(detail["again_at"])
        assert again == next_day(today()) and timedelta(0) < again - datetime.now(UTC)
        assert 0 < int(response.headers["Retry-After"]) <= 24 * 3600
    assert (len(desk.llm.asked), len(desk.models.embedded)) == (asked, embedded)
    assert desk.ask(other, group).status_code == 200, "everybody has their own"


def test_at_the_same_moment(
    app: FastAPI, desk: Desk, new_person: NewPerson, in_session: InSession
) -> None:
    me = new_person()
    space = me.personal_space
    add_document(in_session, space, MINE)

    def ask(_: int) -> int:
        client = new_client(app)
        client.cookies.set(COOKIE_NAME, me.client.cookies[COOKIE_NAME])
        body = {"question": QUESTION}
        return int(client.post(f"/spaces/{space}/questions", json=body).status_code)

    with ThreadPoolExecutor(12) as pool:
        answers = sorted(pool.map(ask, range(12)))
    assert answers == [200] * 3 + [429] * 9
    assert len(desk.llm.asked) == 3


def test_the_next_day(desk: Desk, new_person: NewPerson, in_session: InSession) -> None:
    me = new_person()
    add_document(in_session, me.personal_space, MINE)
    for _ in range(4):
        desk.ask(me, me.personal_space)
    assert left_of(me) == 0
    yesterday = today() - timedelta(days=1)
    in_session(lambda s: s.execute(update(QuestionDay).values(day=yesterday)))
    assert left_of(me) == 3
    assert desk.ask(me, me.personal_space).status_code == 200
    # Numbers of long ago are not kept.
    long_ago = today() - timedelta(days=KEPT_DAYS + 1)
    old = update(QuestionDay).where(QuestionDay.day == yesterday).values(day=long_ago)
    in_session(lambda s: s.execute(old))
    desk.ask(me, me.personal_space)

    async def read(session: Any) -> list[date]:
        return list(await session.scalars(select(QuestionDay.day)))

    assert in_session(read) == [today()]


@pytest.mark.parametrize(
    ("problem", "left"),
    [
        (ModelsUnavailable("ConnectError"), 3),
        (BudgetExhausted(), 3),
        # Something was asked and perhaps paid for.
        (NoCompletion("deepseek-flash: timeout"), 2),
    ],
)
def test_what_is_not_the_fault_of_the_question(
    desk: Desk, new_person: NewPerson, in_session: InSession, problem: Exception, left: int
) -> None:
    me = new_person()
    add_document(in_session, me.personal_space, MINE)

    def fail() -> None:
        raise problem

    if isinstance(problem, ModelsUnavailable):
        desk.models.before = fail
    else:
        desk.llm.before = fail
    assert desk.ask(me, me.personal_space).status_code in (502, 503)
    assert left_of(me) == left


def test_an_answer_that_is_thrown_away_counts(
    desk: Desk, new_person: NewPerson, in_session: InSession
) -> None:
    """Or somebody could ask all day for answers without a source, which cost as much."""
    me = new_person()
    add_document(in_session, me.personal_space, MINE)
    desk.llm.text = "No source."
    assert desk.ask(me, me.personal_space).status_code == 502
    assert left_of(me) == 2


def test_a_question_in_a_space_of_somebody_else_is_not_one(
    desk: Desk, new_person: NewPerson
) -> None:
    me, other = new_person(), new_person()
    assert desk.ask(me, other.personal_space).status_code == 404
    assert desk.ask(me, me.personal_space, "").status_code == 422
    assert left_of(me) == 3
