"""The model service and its client, with models that only pretend."""

import asyncio
import logging
import threading
from collections.abc import Callable, Coroutine, Sequence
from dataclasses import dataclass, field
from typing import Any

import httpx2
import pytest

from retrieval.client import Embedded, Embedding, HttpModels, ModelsFailed, ModelsUnavailable
from retrieval.service import create_app
from tests.fake_models import fake_embedding

PRIVATE = "words from the document"


@dataclass
class FakeEmbedder:
    """Two texts in a batch, the last ones first. `during` runs while a batch is computed."""

    during: Callable[[], None] = lambda: None
    batches: list[list[str]] = field(default_factory=list)

    def plan(self, texts: Sequence[str]) -> list[list[int]]:
        order = list(reversed(range(len(texts))))
        return [order[i : i + 2] for i in range(0, len(order), 2)]

    def embed(self, texts: Sequence[str]) -> Embedded:
        self.batches.append(list(texts))
        self.during()
        return Embedded([fake_embedding(text) for text in texts], sum("long" in t for t in texts))


class FakeReranker:
    def relevance(self, question: str, passages: Sequence[str]) -> list[float]:
        return [float(len(passage)) for passage in passages]


def with_service[T](
    work: Callable[[HttpModels], Coroutine[Any, Any, T]],
    embedder: FakeEmbedder | None = None,
    reranker: FakeReranker | None = None,
) -> T:
    """Run `work` with a client that is connected to a running service."""

    async def run() -> T:
        app = create_app(lambda: (embedder or FakeEmbedder(), reranker))
        async with app.router.lifespan_context(app):
            transport = httpx2.ASGITransport(app=app)
            async with httpx2.AsyncClient(transport=transport) as client:
                return await work(HttpModels("http://models:8100", client))

    return asyncio.run(run())


def test_vectors_come_back_in_the_order_of_the_texts() -> None:
    embedder = FakeEmbedder()
    texts = ["one", "two long", "three", "four long", "five"]
    embedded = with_service(lambda models: models.embed(texts), embedder)
    assert embedder.batches == [["five", "four long"], ["three", "two long"], ["one"]]
    assert embedded.cut_off == 2
    for text, embedding in zip(texts, embedded.embeddings, strict=True):
        assert embedding == fake_embedding(text)


def test_nothing_to_do() -> None:
    assert with_service(lambda models: models.embed([])) == Embedded([])
    scores = with_service(lambda models: models.relevance("?", []), reranker=FakeReranker())
    assert scores == []


def test_relevance() -> None:
    scores = with_service(lambda m: m.relevance("?", ["abc", "a", "ab"]), reranker=FakeReranker())
    assert scores == [3.0, 1.0, 2.0]


def test_without_a_reranker() -> None:
    with pytest.raises(ModelsFailed, match="/relevance: HTTP 501"):
        with_service(lambda models: models.relevance("?", ["a"]))


def test_a_question_does_not_wait_for_a_whole_document() -> None:
    """The document has three batches. The question arrives during the first one."""
    arrived = threading.Event()
    first = threading.Event()

    def during() -> None:
        first.set()
        assert arrived.wait(10)

    embedder = FakeEmbedder(during)

    async def work(models: HttpModels) -> None:
        document = asyncio.create_task(models.embed([f"page {n}" for n in range(6)]))
        await asyncio.to_thread(first.wait, 10)
        question = asyncio.create_task(models.embed(["question"]))
        await asyncio.sleep(0.1)
        arrived.set()
        await asyncio.gather(document, question)

    with_service(work, embedder)
    assert [len(batch) for batch in embedder.batches] == [2, 1, 2, 2]
    assert embedder.batches[1] == ["question"], "it waits for one batch, not for two"


def test_failures_do_not_quote_the_text(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)

    def fail() -> None:
        raise ValueError(PRIVATE)

    async def work(models: HttpModels) -> None:
        with pytest.raises(ModelsFailed) as raised:
            await models.embed([PRIVATE])
        assert str(raised.value) == "/embed: HTTP 500"
        response = await models.client.post("http://models:8100/embed", json={"texts": [PRIVATE]})
        assert PRIVATE not in response.text
        # It goes on working.
        embedder.during = lambda: None
        assert len((await models.embed([PRIVATE])).embeddings) == 1

    embedder = FakeEmbedder(fail)
    with_service(work, embedder)
    assert "failed: ValueError" in caplog.text
    assert PRIVATE not in caplog.text


# --- The client alone -----------------------------------------------------------------------------


def client(answer: Callable[[httpx2.Request], httpx2.Response]) -> HttpModels:
    transport = httpx2.MockTransport(answer)
    return HttpModels("http://models:8100", httpx2.AsyncClient(transport=transport))


def refuse(request: httpx2.Request) -> httpx2.Response:
    raise httpx2.ConnectError(PRIVATE)


def test_a_service_that_is_not_there() -> None:
    models = client(refuse)
    assert asyncio.run(models.ready()) is False
    with pytest.raises(ModelsUnavailable, match="^ConnectError$"):
        asyncio.run(models.embed(["x"]))
    with pytest.raises(ModelsUnavailable):
        asyncio.run(client(lambda _: httpx2.Response(503)).embed(["x"]))
    assert asyncio.run(client(lambda _: httpx2.Response(503)).ready()) is False


def test_an_answer_with_too_few_results_is_refused() -> None:
    one = Embedding([0.0], {1: 0.5})
    body = {"embeddings": [{"dense": one.dense, "sparse": {"1": 0.5}}], "cut_off": 0}
    models = client(lambda _: httpx2.Response(200, json=body))
    assert asyncio.run(models.embed(["x"])) == Embedded([one])
    with pytest.raises(ModelsFailed):
        asyncio.run(models.embed(["x", "y"]))
    with pytest.raises(ModelsFailed):
        asyncio.run(client(lambda _: httpx2.Response(200, json={"scores": [1]})).relevance("?", []))
