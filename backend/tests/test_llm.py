"""The client of the large model. Nothing here reaches the real service."""

import asyncio
import json
from collections.abc import Callable, Coroutine
from decimal import Decimal
from typing import Any

import httpx2
import pytest
from fastapi import FastAPI
from sqlalchemy import NullPool, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from answer.llm import ChatService, Completion, NoCompletion
from app import budget
from app.budget import BudgetExhausted, Usage
from app.config import Settings
from app.models import ApiCall
from app.providers import DEEPSEEK
from tests.conftest import InSession

KEY = "key-that-must-not-leak"
MESSAGES = [{"role": "system", "content": "Rules."}, {"role": "user", "content": "Private."}]


def reply(**choice: Any) -> httpx2.Response:
    body = {
        "choices": [{"message": {"content": "Text."}, "finish_reason": "stop"} | choice],
        "usage": {"prompt_tokens": 1500, "completion_tokens": 200},
        "system_fingerprint": "fp_1",
    }
    return httpx2.Response(200, json=body)


class Service:
    """Answers one request after the other, and keeps what it was asked."""

    def __init__(self, *answers: httpx2.Response | Exception) -> None:
        self.answers = list(answers)
        self.requests: list[httpx2.Request] = []
        self.waits: list[float] = []

    async def __call__(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        result = self.answers.pop(0)
        if isinstance(result, Exception):
            raise result
        return result

    async def wait(self, seconds: float) -> None:
        self.waits.append(seconds)


type Ask = Callable[..., Completion]


@pytest.fixture
def ask(app: FastAPI, settings: Settings) -> Ask:
    """One question to a pretended service, with the real ledger in the database."""

    def run(
        handler: Callable[[httpx2.Request], Coroutine[None, None, httpx2.Response]],
        asked: dict[str, Any] | None = None,
        **options: Any,
    ) -> Completion:
        async def call() -> Completion:
            engine = create_async_engine(settings.sqlalchemy_url, poolclass=NullPool)
            transport = httpx2.MockTransport(handler)
            async with httpx2.AsyncClient(transport=transport) as client:
                sessions = async_sessionmaker(engine, expire_on_commit=False)
                chat = ChatService(DEEPSEEK, KEY, sessions, client, **options)
                assert KEY not in repr(chat)
                return await chat.complete(MESSAGES, **asked or {})

        return asyncio.run(call())

    return run


def ledger(in_session: InSession) -> list[ApiCall]:
    async def read(session: AsyncSession) -> list[ApiCall]:
        return list(await session.scalars(select(ApiCall)))

    rows: Any = in_session(read)
    return list(rows)


def test_a_request(ask: Ask, in_session: InSession) -> None:
    service = Service(reply())
    completion = ask(service)
    assert (completion.text, completion.finish_reason) == ("Text.", "stop")
    assert completion.version == "fp_1"
    [request] = service.requests
    assert request.headers["Authorization"] == f"Bearer {KEY}"
    body = json.loads(request.content)
    assert body["messages"] == MESSAGES
    assert body["model"] == "deepseek-flash"
    assert body["temperature"] == 0
    assert body["thinking"] == {"type": "disabled"}, "slower and dearer"
    assert "tools" not in body, "the model must not be able to do anything (PROJECT_SPEC 3)"
    [row] = ledger(in_session)
    assert (row.purpose, row.model) == ("answer", "deepseek-flash")
    assert (row.input_tokens, row.output_tokens) == (1500, 200)
    assert row.cost_cny in (Decimal("0.0023"), Decimal("0.0046")), "off-peak or peak"


def test_a_busy_service_is_asked_once_more(ask: Ask) -> None:
    for problem in (httpx2.Response(429), httpx2.Response(503), httpx2.ConnectError("broken")):
        service = Service(problem, reply())
        assert ask(service, wait=service.wait).text == "Text."
        assert service.waits == [1.0]


@pytest.mark.parametrize(
    ("answers", "calls"),
    [
        ([httpx2.Response(401, text=f"bad key {KEY}")], 1),  # asking again would not help
        ([httpx2.Response(402)], 1),
        ([httpx2.Response(500)] * 2, 2),
        ([httpx2.Response(200, json={"error": "Private."})], 1),
        ([httpx2.Response(200, json=["Private."])], 1),
        ([httpx2.Response(200, text="Private.")], 1),
    ],
)
def test_no_answer(ask: Ask, answers: list[httpx2.Response], calls: int) -> None:
    service = Service(*answers)
    with pytest.raises(NoCompletion) as problem:
        ask(service, wait=service.wait)
    assert len(service.requests) == calls
    assert KEY not in str(problem.value) and "Private" not in str(problem.value)


def test_an_empty_answer_is_left_to_the_check(ask: Ask) -> None:
    assert ask(Service(reply(message={"content": None}))).text == ""


def test_it_does_not_wait_for_ever(ask: Ask) -> None:
    """The service keeps a waiting connection alive, so only a limit for everything helps."""

    async def slow(_: httpx2.Request) -> httpx2.Response:
        await asyncio.sleep(30)
        return reply()

    with pytest.raises(NoCompletion, match="timeout"):
        ask(slow, total_seconds=0.05)


def test_a_call_for_something_else(ask: Ask, in_session: InSession) -> None:
    """Its cost goes into the same table, so it counts for the monthly limit (D-018)."""
    service = Service(reply())
    ask(service, {"purpose": "route", "max_tokens": 30, "seconds": 5})
    assert json.loads(service.requests[0].content)["max_tokens"] == 30
    [row] = ledger(in_session)
    assert (row.purpose, row.input_tokens, row.cost_cny > 0) == ("route", 1500, True)

    async def slow(_: httpx2.Request) -> httpx2.Response:
        await asyncio.sleep(30)
        return reply()

    with pytest.raises(NoCompletion, match="timeout"):
        ask(slow, {"seconds": 0.05})


@pytest.mark.parametrize("purpose", ["answer", "route"])
def test_nothing_is_sent_once_the_month_is_used_up(
    ask: Ask, in_session: InSession, monkeypatch: pytest.MonkeyPatch, purpose: str
) -> None:
    """Pictures and answers share one limit (DECISIONS D-018)."""
    monkeypatch.setattr(budget, "MONTHLY_LIMIT_CNY", Decimal("0.001"))

    async def spend(session: AsyncSession) -> None:
        used = Usage("figure", "deepseek-flash", input_tokens=1000, output_tokens=0, seconds=1)
        session.add(
            ApiCall(
                purpose=used.purpose,
                model=used.model,
                input_tokens=used.input_tokens,
                output_tokens=0,
                cost_cny=used.cost,
                seconds=1,
            )
        )

    in_session(spend)
    service = Service()
    with pytest.raises(BudgetExhausted):
        ask(service, {"purpose": purpose})
    assert service.requests == []
