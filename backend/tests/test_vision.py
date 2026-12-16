"""The client of the vision services and the monthly limit. Nothing here reaches a real service."""

import asyncio
import json
import logging
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import httpx2
import pytest
from fastapi import FastAPI
from sqlalchemy import NullPool, func, select, update
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app import budget
from app.budget import (
    PRICES,
    BudgetExhausted,
    Ledger,
    Usage,
    check_budget,
    record_usage,
    spent_this_month,
)
from app.config import Settings
from app.models import ApiCall
from app.providers import SERVICES
from ingest.vision import NoDescription, VisionDescriber
from ingest.worker import DatabaseLedger, WorkerSettings, make_describer
from tests.conftest import InSession

KEY = "key-that-must-not-leak"
PRIVATE = "what the picture shows"


class FakeLedger:
    def __init__(self, exhausted: bool = False) -> None:
        self.exhausted = exhausted
        self.recorded: list[Usage] = []

    def check(self) -> None:
        if self.exhausted:
            raise BudgetExhausted

    def record(self, usage: Usage) -> None:
        self.recorded.append(usage)


def answer(text: object = PRIVATE) -> httpx2.Response:
    body = {
        "choices": [{"message": {"content": text}}],
        "usage": {"prompt_tokens": 1200, "completion_tokens": 300},
    }
    return httpx2.Response(200, json=body)


class Service:
    """Answers one request after the other, and keeps what it was asked."""

    def __init__(self, *answers: httpx2.Response | Exception) -> None:
        self.answers = list(answers)
        self.requests: list[httpx2.Request] = []
        self.waits: list[float] = []

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        result = self.answers.pop(0)
        if isinstance(result, Exception):
            raise result
        return result

    def describer(self, name: str = "deepseek", ledger: Ledger | None = None) -> VisionDescriber:
        return VisionDescriber(
            SERVICES[name],
            KEY,
            ledger or FakeLedger(),
            client=httpx2.Client(transport=httpx2.MockTransport(self)),
            wait=self.waits.append,
        )


@pytest.mark.parametrize(
    ("name", "model", "switch"),
    [
        ("deepseek", "deepseek-flash", {"thinking": {"type": "disabled"}}),
        ("qwen", "qwen3.7-plus", {"enable_thinking": False}),
    ],
)
def test_a_request(name: str, model: str, switch: dict[str, Any]) -> None:
    service, ledger = Service(answer(f" {PRIVATE}\n")), FakeLedger()
    assert service.describer(name, ledger).describe(b"png", "Figure 1") == PRIVATE
    [request] = service.requests
    body = json.loads(request.content)
    assert request.headers["Authorization"] == f"Bearer {KEY}"
    assert body["model"] == model
    assert switch.items() <= body.items(), "thinking has to be off: slower and dearer"
    image, text = body["messages"][0]["content"]
    assert image["image_url"]["url"] == "data:image/png;base64,cG5n"
    assert text["text"].endswith("图题：Figure 1")
    [usage] = ledger.recorded
    assert (usage.model, usage.input_tokens, usage.output_tokens) == (model, 1200, 300)


def test_busy_services_are_asked_again() -> None:
    service = Service(httpx2.Response(429), httpx2.ConnectError("broken"), answer())
    assert service.describer().describe(b"png", "") == PRIVATE
    assert service.waits == [2.0, 4.0]


@pytest.mark.parametrize(
    ("answers", "calls"),
    [
        ([httpx2.Response(401, text=f"bad key {KEY}")], 1),  # asking again would not help
        ([httpx2.Response(500)] * 3, 3),
        ([answer("")], 1),
        ([answer(None)], 1),
        ([httpx2.Response(200, json={"error": PRIVATE})], 1),
    ],
)
def test_failures(answers: list[httpx2.Response], calls: int) -> None:
    service = Service(*answers)
    with pytest.raises(NoDescription) as error:
        service.describer().describe(b"png", "")
    assert len(service.requests) == calls
    for private in (KEY, PRIVATE):
        assert private not in str(error.value)


def test_an_answer_that_is_no_use_is_paid_for_all_the_same() -> None:
    ledger = FakeLedger()
    with pytest.raises(NoDescription):
        Service(answer("")).describer(ledger=ledger).describe(b"png", "")
    assert len(ledger.recorded) == 1


def test_nothing_is_sent_once_the_limit_is_reached() -> None:
    service = Service(answer())
    with pytest.raises(BudgetExhausted):
        service.describer(ledger=FakeLedger(exhausted=True)).describe(b"png", "")
    assert service.requests == []


def test_the_key_is_not_shown(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    service = Service(answer())
    describer = service.describer()
    describer.describe(b"png", "")
    assert KEY not in repr(describer)
    assert KEY not in caplog.text
    assert PRIVATE not in caplog.text


# --- What it costs


@pytest.mark.parametrize(
    ("model", "beijing", "cost"),
    [
        ("deepseek-flash", datetime(2026, 12, 14, 10, 0), "4"),  # a Monday morning: peak
        ("deepseek-flash", datetime(2026, 12, 14, 13, 0), "2"),
        ("deepseek-flash", datetime(2026, 12, 12, 10, 0), "2"),  # a Saturday
        ("qwen3.7-plus", datetime(2026, 12, 14, 10, 0), "4"),
    ],
)
def test_prices(model: str, beijing: datetime, cost: str) -> None:
    at = beijing.replace(tzinfo=budget.BEIJING).astimezone(UTC)
    # A million tokens in and a quarter of a million out.
    assert PRICES[model].cost(1_000_000, 250_000, at) == Decimal(cost)


def test_every_service_has_a_price() -> None:
    assert {service.model for service in SERVICES.values()} <= PRICES.keys()


def test_the_monthly_limit(app: FastAPI, settings: Settings, in_session: InSession) -> None:
    engine = create_async_engine(settings.sqlalchemy_url, poolclass=NullPool)
    sessions = async_sessionmaker(engine, expire_on_commit=False)

    def run[T](work: Callable[[], Any]) -> Any:
        return asyncio.run(work())

    run(lambda: check_budget(sessions))
    run(lambda: record_usage(sessions, Usage("figure", "qwen3.7-plus", 1000, 500, 1.5)))
    assert in_session(spent_this_month) == Decimal("0.006")
    row = in_session(lambda s: s.scalar(select(ApiCall)))
    assert isinstance(row, ApiCall)
    assert (row.purpose, row.model, row.input_tokens, row.output_tokens) == (
        "figure",
        "qwen3.7-plus",
        1000,
        500,
    )

    in_session(lambda s: s.execute(update(ApiCall).values(cost_cny=budget.MONTHLY_LIMIT_CNY)))
    with pytest.raises(BudgetExhausted):
        run(lambda: check_budget(sessions))
    # Last month's spending does not count.
    earlier = datetime.now(UTC) - timedelta(days=32)
    in_session(lambda s: s.execute(update(ApiCall).values(created_at=earlier)))
    run(lambda: check_budget(sessions))


def test_the_ledger_of_the_worker(app: FastAPI, settings: Settings, in_session: InSession) -> None:
    """Called from the parsing thread while the event loop of the worker keeps running."""

    async def work() -> None:
        engine = create_async_engine(settings.sqlalchemy_url, poolclass=NullPool)
        ledger = DatabaseLedger(
            async_sessionmaker(engine, expire_on_commit=False), asyncio.get_running_loop()
        )
        describer = Service(answer(), answer()).describer(ledger=ledger)
        assert await asyncio.to_thread(describer.describe, b"png", "") == PRIVATE
        await record_usage(ledger.sessions, Usage("figure", "deepseek-flash", 10**8, 0, 1))
        with pytest.raises(BudgetExhausted):
            await asyncio.to_thread(describer.describe, b"png", "")

    asyncio.run(work())
    calls = in_session(lambda s: s.scalar(select(func.count()).select_from(ApiCall)))
    assert calls == 2


def test_choosing_a_service(monkeypatch: pytest.MonkeyPatch) -> None:
    for service in SERVICES.values():
        monkeypatch.delenv(service.key_name, raising=False)
    # Keys of other projects, under the usual names, are never used.
    for name in ("DEEPSEEK_API_KEY", "DASHSCOPE_API_KEY"):
        monkeypatch.setenv(name, "key of another project")

    def describer(**values: str) -> VisionDescriber | None:
        settings = WorkerSettings.model_validate({"database_url": "postgresql://x/y"} | values)
        return make_describer(settings, FakeLedger())

    assert describer(figure_service="") is None
    chosen = describer(figure_service="qwen", docmind_dashscope_api_key=KEY)
    assert chosen is not None
    assert (chosen.service.model, chosen.key) == ("qwen3.7-plus", KEY)
    with pytest.raises(ValueError, match="DOCMIND_DEEPSEEK_API_KEY is not set"):
        describer(figure_service="deepseek", docmind_dashscope_api_key=KEY)
