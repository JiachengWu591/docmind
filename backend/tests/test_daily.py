"""What is written down about a question, and what becomes public of it (app/daily.py)."""

import json
from collections.abc import Callable
from datetime import date, timedelta
from typing import Any

import pytest
from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from answer.llm import NoCompletion
from app import cli
from app.allowance import KEPT_DAYS, today
from app.budget import BudgetExhausted, Usage
from app.config import Settings
from app.daily import Day, days, percentile, summed
from app.models import AskedQuestion, Outcome, QuestionDay
from retrieval.client import ModelsUnavailable
from tests.conftest import InSession, NewPerson, Person
from tests.test_answers import Desk, desk
from tests.test_search import MINE, QUESTION, add_document

__all__ = ["desk"]  # the fixture

YESTERDAY = today() - timedelta(days=1)
KEYS = {
    "questions",
    "answered",
    "not_in_documents",
    "asked_back",
    "errors",
    "p50",
    "p95",
    "within_8s",
    "cost_cny",
}


def noted(in_session: InSession) -> list[AskedQuestion]:
    async def read(session: AsyncSession) -> list[AskedQuestion]:
        return list(await session.scalars(select(AskedQuestion)))

    found: Any = in_session(read)
    return list(found)


def a_day_later(in_session: InSession) -> None:
    for table in (AskedQuestion, QuestionDay):
        in_session(lambda s, table=table: s.execute(update(table).values(day=YESTERDAY)))  # type: ignore[misc]


def published(in_session: InSession) -> list[dict[str, Any]]:
    async def read(session: AsyncSession) -> list[dict[str, Any]]:
        return [one.published() for one in await days(session)]

    found: Any = in_session(read)
    return list(found)


def somebody(new_person: NewPerson, in_session: InSession, admin: bool = False) -> Person:
    person = new_person(admin=admin)
    add_document(in_session, person.personal_space, MINE)
    return person


def test_a_question_leaves_numbers_and_nothing_else(
    desk: Desk, new_person: NewPerson, in_session: InSession
) -> None:
    me = somebody(new_person, in_session, admin=True)
    assert desk.ask(me, me.personal_space).status_code == 200
    [row] = noted(in_session)
    assert (row.day, row.by_admin, row.outcome) == (today(), True, Outcome.ANSWERED)
    assert 0 < row.seconds < 60
    # Both calls of the large model: whether it is about a whole document, and the answer.
    paid = in_session(lambda s: s.scalar(text("SELECT sum(cost_cny) FROM api_calls")))
    assert row.cost_cny > 0 and paid in (None, row.cost_cny)
    # Not the time either: with it and the log of some other program one could tell who it was.
    columns = {"id", "day", "by_admin", "outcome", "seconds", "cost_cny"}
    assert {column.name for column in AskedQuestion.__table__.columns} == columns


def test_what_became_of_it(desk: Desk, new_person: NewPerson, in_session: InSession) -> None:
    me = somebody(new_person, in_session)

    def fails(problem: Exception) -> Callable[[], None]:
        def fail() -> None:
            raise problem

        return fail

    paid = NoCompletion("deepseek-flash: unexpected answer")
    paid.usage = Usage("answer", "deepseek-flash", 1_000_000, 0, 1.0)
    expected = []
    for problem, outcome in (
        (NoCompletion("deepseek-flash: timeout"), Outcome.NO_ANSWER),
        (paid, Outcome.NO_ANSWER),
        (BudgetExhausted(), Outcome.BUDGET_EXHAUSTED),
    ):
        desk.llm.before = fails(problem)
        desk.ask(me, me.personal_space)
        expected.append(outcome)
    assert max(row.cost_cny for row in noted(in_session)) >= 1, "paid for without an answer"
    desk.llm.before = lambda: None
    desk.llm.text = "No source."
    desk.ask(me, me.personal_space)
    desk.models.before = fails(ModelsUnavailable("ConnectError"))
    desk.ask(me, me.personal_space)
    desk.models.before = fails(RuntimeError("a bug"))
    with pytest.raises(RuntimeError):
        desk.ask(me, me.personal_space)
    expected += [Outcome.ANSWER_REJECTED, Outcome.SEARCH_UNAVAILABLE, Outcome.INTERNAL]
    assert sorted(row.outcome for row in noted(in_session)) == sorted(expected)
    assert not any(row.by_admin for row in noted(in_session))


def test_it_is_answered_even_if_it_cannot_be_counted(
    desk: Desk,
    new_person: NewPerson,
    in_session: InSession,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    me = somebody(new_person, in_session)
    monkeypatch.setattr("app.daily.AskedQuestion", lambda **_: object())
    assert desk.ask(me, me.personal_space).status_code == 200
    assert "question not counted" in caplog.text and QUESTION not in caplog.text


def row(outcome: Outcome = Outcome.ANSWERED, seconds: float = 1.0) -> AskedQuestion:
    return AskedQuestion(outcome=outcome, seconds=seconds, cost_cny=0)


def test_the_numbers_of_a_day() -> None:
    took = [0.5, 1.04, 2.0, 3.0, 8.0, 8.01]
    rows = [row(seconds=seconds) for seconds in took[:4]]
    rows += [row(Outcome.NOT_IN_DOCUMENTS, 8.0), row(Outcome.WHICH_DOCUMENT, 8.01)]
    # Nobody got an answer here, so how long it took says nothing about answers.
    rows += [row(Outcome.NO_ANSWER, 60.0), row(Outcome.DAILY_LIMIT, 0.0)]
    found = summed(rows)
    assert set(found) == KEYS
    assert found["questions"] == 7, "one too many is not a question that was asked"
    assert (found["answered"], found["not_in_documents"], found["asked_back"]) == (4, 1, 1)
    assert found["errors"] == {"NO_ANSWER": 1, "DAILY_LIMIT": 1}
    assert (found["p50"], found["p95"], found["within_8s"]) == (2.0, 8.0, 5)
    assert summed([])["p50"] is None
    assert percentile([3, 1, 2], 0.5) == 2 and percentile([], 0.5) is None


@pytest.mark.parametrize(("people", "shown"), [(0, 0), (1, "1-2"), (2, "1-2"), (3, 3)])
def test_the_others_are_only_shown_if_they_are_several(
    desk: Desk, new_person: NewPerson, in_session: InSession, people: int, shown: object
) -> None:
    me = somebody(new_person, in_session, admin=True)
    for person in (me, *(somebody(new_person, in_session) for _ in range(people))):
        desk.ask(person, person.personal_space)
        desk.ask(person, person.personal_space)
    assert published(in_session) == [], "today is not over"
    a_day_later(in_session)
    [found] = published(in_session)
    assert set(found) == {"day", "me", "others"} and found["day"] == YESTERDAY.isoformat()
    assert set(found["me"]) == KEYS and found["me"]["questions"] == 2
    assert found["others"]["people"] == shown
    assert set(found["others"]) == ({"people"} | KEYS if people == 3 else {"people"})
    if people == 3:
        assert found["others"]["questions"] == 6


def test_if_nobody_knows_any_more_how_many_they_were(
    desk: Desk, new_person: NewPerson, in_session: InSession
) -> None:
    """The numbers of single accounts are only kept for a while (app/allowance.py)."""
    for _ in range(3):
        person = somebody(new_person, in_session)
        desk.ask(person, person.personal_space)
    long_ago = today() - timedelta(days=KEPT_DAYS + 5)
    in_session(lambda s: s.execute(update(AskedQuestion).values(day=long_ago)))
    in_session(lambda s: s.execute(text("DELETE FROM question_days")))
    [found] = published(in_session)
    assert found["others"] == {"people": "unknown"}


def test_on_the_command_line(
    desk: Desk,
    new_person: NewPerson,
    in_session: InSession,
    settings: Settings,
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert cli.main(["daily"], settings) == 0
    assert "还没有" in capsys.readouterr().out
    assert cli.main(["daily", "--json"], settings) == 0
    assert capsys.readouterr().out.strip() == ""
    me = somebody(new_person, in_session, admin=True)
    other = somebody(new_person, in_session)
    for person in (me, me, other):
        desk.ask(person, person.personal_space)
    a_day_later(in_session)
    cli.main(["daily"], settings)
    mine = capsys.readouterr().out
    # Whoever runs it sees all, and whose it is in words that are not an address.
    assert "管理员：提问 2" in mine and "其他人（1 人）：提问 1" in mine
    cli.main(["daily", "--json"], settings)
    public = capsys.readouterr().out
    assert json.loads(public)["others"] == {"people": "1-2"}
    for secret in (me.email, other.email, str(me.id), str(other.id), QUESTION, "example.com"):
        assert secret not in mine + public


def test_a_day_is_one_line() -> None:
    nothing = summed([])
    line = json.dumps(Day(date(2026, 12, 20), nothing, nothing, 0).published())
    assert "\n" not in line and line.startswith('{"day": "2026-12-20"')
