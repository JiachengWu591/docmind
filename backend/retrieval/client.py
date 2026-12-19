"""Vectors and relevance scores from the model service (retrieval/service.py).

The models are loaded once, in that service, and shared by the API and the worker. A copy takes
almost 2 GB, and a computer at home has little to spare (DECISIONS D-022).
"""

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol

import httpx2

# The sizes of bge-m3's two vectors. The sparse one has a dimension for each token it knows.
DENSE_SIZE = 1024
VOCABULARY = 250002


@dataclass(frozen=True)
class Embedding:
    dense: list[float]
    # Token id -> weight, only for the tokens that occur.
    sparse: dict[int, float]


@dataclass(frozen=True)
class Embedded:
    embeddings: list[Embedding]
    # How many of the texts were longer than the model reads. Their ends are not in the vectors.
    cut_off: int = 0


class ModelsUnavailable(Exception):
    """The service cannot be reached, or is still starting. Worth another try."""


class ModelsFailed(Exception):
    """The service could not do it, and would not the next time. Says nothing about the texts."""


class Models(Protocol):
    async def ready(self) -> bool: ...

    async def embed(self, texts: Sequence[str]) -> Embedded:
        """The vectors of passages or questions; bge-m3 makes no difference between them."""

    async def relevance(self, question: str, passages: Sequence[str]) -> list[float]:
        """How well each passage answers the question, from the reranker. Higher is better."""


def http_client(seconds: float = 900) -> httpx2.AsyncClient:
    """`seconds` is how long to wait for an answer. A request with several very long tables takes
    minutes on four cores."""
    # Inside the Docker network: never through a proxy from the environment.
    return httpx2.AsyncClient(timeout=httpx2.Timeout(seconds, connect=5), trust_env=False)


@dataclass
class HttpModels:
    url: str
    client: httpx2.AsyncClient = field(default_factory=http_client)

    async def ready(self) -> bool:
        try:
            response = await self.client.get(f"{self.url}/health", timeout=10)
        except httpx2.TransportError:
            return False
        return response.status_code == 200

    async def embed(self, texts: Sequence[str]) -> Embedded:
        answer = await self._post("/embed", {"texts": list(texts)})
        embeddings = [
            Embedding(item["dense"], {int(token): w for token, w in item["sparse"].items()})
            for item in answer["embeddings"]
        ]
        if len(embeddings) != len(texts):
            raise ModelsFailed("/embed: wrong number of vectors")
        return Embedded(embeddings, answer["cut_off"])

    async def relevance(self, question: str, passages: Sequence[str]) -> list[float]:
        answer = await self._post("/relevance", {"question": question, "passages": list(passages)})
        scores = [float(score) for score in answer["scores"]]
        if len(scores) != len(passages):
            raise ModelsFailed("/relevance: wrong number of scores")
        return scores

    async def _post(self, path: str, body: dict[str, Any]) -> dict[str, Any]:
        try:
            response = await self.client.post(self.url + path, json=body)
        except httpx2.TransportError as exc:
            raise ModelsUnavailable(type(exc).__name__) from exc
        if response.status_code == 503:
            raise ModelsUnavailable("HTTP 503")
        if response.status_code != 200:
            raise ModelsFailed(f"{path}: HTTP {response.status_code}")
        answer: dict[str, Any] = response.json()
        return answer
