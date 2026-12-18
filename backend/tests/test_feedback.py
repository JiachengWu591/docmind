"""Feedback, and that a question is only kept if the person allows it (PROJECT_SPEC section 7)."""

import logging
import uuid
from typing import Any

import pytest
from fastapi import FastAPI
from httpx2 import Response
from sqlalchemy import select

from app import cli
from app.config import Settings
from app.models import Feedback
from tests.conftest import InSession, NewPerson, Person

QUESTION = "When are the tea leaves dried?"


def give(person: Person, space_id: str, answer_id: object, **body: Any) -> Response:
    return person.client.put(f"/spaces/{space_id}/feedback/{answer_id}", json=body)


def kept(in_session: InSession) -> list[Feedback]:
    async def read(session: Any) -> list[Feedback]:
        return list(await session.scalars(select(Feedback).order_by(Feedback.created_at)))

    rows: Any = in_session(read)
    return list(rows)


@pytest.mark.parametrize("useful", [True, False])
@pytest.mark.parametrize("sent", [None, QUESTION])
def test_without_permission_the_question_is_not_kept(
    new_person: NewPerson,
    in_session: InSession,
    caplog: pytest.LogCaptureFixture,
    useful: bool,
    sent: str | None,
) -> None:
    """Not even if the browser sends it."""
    me = new_person()
    with caplog.at_level(logging.DEBUG):
        body = {"useful": useful, "question": sent}
        assert give(me, me.personal_space, uuid.uuid4(), **body).status_code == 204
    [row] = kept(in_session)
    assert (row.useful, row.question, row.reason) == (useful, None, None)
    assert (row.user_id, str(row.space_id)) == (me.id, me.personal_space)
    assert QUESTION not in caplog.text


def test_permission_can_be_given_and_taken_back(
    new_person: NewPerson, in_session: InSession
) -> None:
    me, answer = new_person(), uuid.uuid4()
    body = {"useful": False, "reason": "incomplete", "question": QUESTION}
    give(me, me.personal_space, answer, **body, share_question=True)
    [row] = kept(in_session)
    assert (row.question, row.reason) == (QUESTION, "incomplete")
    give(me, me.personal_space, answer, **body, share_question=False)
    [row] = kept(in_session)
    assert (row.question, row.reason) == (None, "incomplete"), "the words are gone"
    give(me, me.personal_space, answer, **body | {"useful": True})
    [row] = kept(in_session)
    assert (row.useful, row.reason) == (True, None)


def test_nobody_changes_what_somebody_else_said(
    new_person: NewPerson, in_session: InSession
) -> None:
    me, other, answer = new_person(), new_person(), uuid.uuid4()
    group = me.create_group(other)
    give(me, group, answer, useful=True)
    give(other, group, answer, useful=False)
    assert {(row.user_id, row.useful) for row in kept(in_session)} == {
        (me.id, True),
        (other.id, False),
    }


def test_it_goes_with_the_space(new_person: NewPerson, in_session: InSession) -> None:
    me = new_person()
    group = me.create_group()
    give(me, group, uuid.uuid4(), useful=False, share_question=True, question=QUESTION)
    assert me.client.delete(f"/spaces/{group}").status_code == 204
    assert kept(in_session) == []


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"useful": "perhaps"},
        {"useful": False, "reason": "rude"},
        {"useful": False, "question": "x" * 1001},
        {"useful": False, "question": "  "},
    ],
)
def test_bad_feedback(new_person: NewPerson, in_session: InSession, body: dict[str, Any]) -> None:
    me = new_person()
    assert give(me, me.personal_space, uuid.uuid4(), **body).status_code == 422
    assert kept(in_session) == []


def test_reading_it(
    app: FastAPI, new_person: NewPerson, settings: Settings, capsys: pytest.CaptureFixture[str]
) -> None:
    """On the command line only. Numbers, and the words of those who allowed it, without names."""
    me = new_person()
    space, secret = me.personal_space, "not for anybody"
    give(me, space, uuid.uuid4(), useful=True, question=secret)
    give(me, space, uuid.uuid4(), useful=False, reason="wrong", question=secret)
    tricky = f"{QUESTION}\n\x1b[2Jsecond line"
    body = {"useful": False, "reason": "missed", "share_question": True, "question": tricky}
    give(me, space, uuid.uuid4(), **body)
    assert cli.main(["feedback"], settings) == 0
    said = capsys.readouterr().out
    assert "有用 1 次，没用 2 次" in said and "答错了：1" in said
    assert f"资料里有，却说没有  {QUESTION} [2Jsecond line" in said
    assert secret not in said and me.email not in said and "\x1b" not in said
    assert len(said.splitlines()) == 4, "how many, two reasons, and the one question"
