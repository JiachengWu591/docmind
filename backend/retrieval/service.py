"""The model service: python -m retrieval.service

One process that holds bge-m3, and the reranker if there is one, for the API and the worker. It
knows nothing of spaces or accounts and stores nothing: texts go in, numbers come out. It must
only be reachable from those two, which docker-compose.yml sees to, and it logs no text.
"""

import asyncio
import logging
from collections.abc import AsyncIterator, Callable, Sequence
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Protocol

import uvicorn
from fastapi import FastAPI, HTTPException, status
from pydantic import BaseModel, Field
from pydantic_settings import BaseSettings

from retrieval.client import Embedded

log = logging.getLogger("docmind.models")


class ServiceSettings(BaseSettings):
    # With the folders bge-m3 and, if it is used, the reranker, see scripts/download_models.py.
    bge_dir: Path = Path("/bge")
    # Its folder there. Empty: there is no reranking.
    reranker: str = ""
    # As many cores as the speed was measured with (docs/reports/P3.md).
    threads: int = Field(default=4, ge=1)


class AnEmbedder(Protocol):
    def plan(self, texts: Sequence[str]) -> list[list[int]]: ...

    def embed(self, texts: Sequence[str]) -> Embedded: ...


class AReranker(Protocol):
    def relevance(self, question: str, passages: Sequence[str]) -> list[float]: ...


class EmbedIn(BaseModel):
    texts: list[str]


class VectorsOut(BaseModel):
    dense: list[float]
    sparse: dict[int, float]


class EmbedOut(BaseModel):
    embeddings: list[VectorsOut]
    cut_off: int


class RelevanceIn(BaseModel):
    question: str
    passages: list[str]


class RelevanceOut(BaseModel):
    scores: list[float]


type Load = Callable[[], tuple[AnEmbedder, AReranker | None]]


def create_app(load: Load) -> FastAPI:
    one_at_a_time = asyncio.Lock()
    embedder: AnEmbedder
    reranker: AReranker | None

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        nonlocal embedder, reranker
        # Before the first request is answered, so /health says when the models are there.
        embedder, reranker = load()
        log.info("ready, %s reranker", "with a" if reranker else "without")
        yield

    app = FastAPI(title="docmind models", lifespan=lifespan, docs_url=None, openapi_url=None)

    async def compute[T](work: Callable[[], T]) -> T:
        """Wait for a turn, then run it: each piece of work uses all the cores."""
        async with one_at_a_time:
            try:
                return await asyncio.to_thread(work)
            except Exception as exc:
                # Only the type, here and in the answer: a message could quote the text.
                name = type(exc).__name__
                log.error("failed: %s", name)
                raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR, name) from None

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/embed")
    async def embed(body: EmbedIn) -> EmbedOut:
        texts = body.texts
        # One text, a question, needs no plan and so waits for its turn only once.
        plan = [[0]] if len(texts) == 1 else await compute(lambda: embedder.plan(texts))
        results: dict[int, VectorsOut] = {}
        cut_off = 0
        for batch in plan:
            # A turn for each batch. Somebody who asks a question waits for one of them, not for
            # the whole document.
            part = [texts[position] for position in batch]
            embedded = await compute(lambda part=part: embedder.embed(part))  # type: ignore[misc]
            cut_off += embedded.cut_off
            for position, embedding in zip(batch, embedded.embeddings, strict=True):
                results[position] = VectorsOut(dense=embedding.dense, sparse=embedding.sparse)
        return EmbedOut(embeddings=[results[i] for i in range(len(texts))], cut_off=cut_off)

    @app.post("/relevance")
    async def relevance(body: RelevanceIn) -> RelevanceOut:
        model = reranker
        if model is None:
            raise HTTPException(status.HTTP_501_NOT_IMPLEMENTED, "NO_RERANKER")
        scores = await compute(lambda: model.relevance(body.question, body.passages))
        return RelevanceOut(scores=scores)

    return app


def load_models(settings: ServiceSettings) -> tuple[AnEmbedder, AReranker | None]:
    import torch

    from retrieval.bge import Embedder, Reranker

    torch.set_num_threads(settings.threads)
    embedder = Embedder(settings.bge_dir / "bge-m3")
    # The first run is slower than the others. Nobody has to wait for it.
    embedder.embed(["warm up"])
    if not settings.reranker:
        return embedder, None
    reranker = Reranker(settings.bge_dir / settings.reranker)
    reranker.relevance("warm up", ["warm up"])
    return embedder, reranker


def main() -> None:
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(levelname)s %(message)s")
    log.setLevel(logging.INFO)
    settings = ServiceSettings()
    app = create_app(lambda: load_models(settings))
    # No access log: the worker alone would fill it.
    uvicorn.run(app, host="0.0.0.0", port=8100, log_level="warning", access_log=False)  # noqa: S104


if __name__ == "__main__":
    main()
