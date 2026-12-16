"""bge-m3 and the reranker, pretended: no model files and no PyTorch.

Two texts are close if they share words. That is enough to test everything around the models.
"""

import math
import re
import zlib
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field

from retrieval.client import DENSE_SIZE, VOCABULARY, Embedded, Embedding


def _words(text: str) -> Counter[str]:
    return Counter(re.findall(r"[^\W_]+", text.casefold()))


def fake_embedding(text: str) -> Embedding:
    dense = [0.001] * DENSE_SIZE  # a vector of zeros has no direction
    sparse: dict[int, float] = {}
    for word, count in _words(text).items():
        number = zlib.crc32(word.encode())
        dense[number % DENSE_SIZE] += count
        sparse[number % VOCABULARY] = 0.25
    length = math.sqrt(sum(value * value for value in dense))
    return Embedding([value / length for value in dense], sparse)


@dataclass
class FakeModels:
    """`before` runs at the start of every call, to fail or to do something in the meantime."""

    before: Callable[[], None] = lambda: None
    is_ready: bool = True
    cut_off: int = 0
    # What it was asked.
    embedded: list[list[str]] = field(default_factory=list)
    judged: list[tuple[str, list[str]]] = field(default_factory=list)

    async def ready(self) -> bool:
        return self.is_ready

    async def embed(self, texts: Sequence[str]) -> Embedded:
        self.before()
        self.embedded.append(list(texts))
        return Embedded([fake_embedding(text) for text in texts], self.cut_off)

    async def relevance(self, question: str, passages: Sequence[str]) -> list[float]:
        self.before()
        self.judged.append((question, list(passages)))
        return [float((_words(question) & _words(text)).total()) for text in passages]
