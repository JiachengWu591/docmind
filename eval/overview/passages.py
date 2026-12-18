"""Which chunks of a document the large model gets when a question is about all of it."""

from __future__ import annotations

from collections.abc import Sequence

# About 0.04 yuan at peak prices, so that an answer stays below 0.05 (eval/METRICS.md section 17).
MOST_UNITS = 20_000


def units(text: str) -> int:
    """At least as many as the tokens it has, without a tokenizer: a Chinese character counts 1,
    three English letters count 1."""
    return len(text.encode()) // 3 + 1


def spread(texts: Sequence[str], most: int | None = None, budget: int = MOST_UNITS) -> list[int]:
    """Positions of texts, evenly over the whole list and in its order: all of them if they fit the
    budget, else as many as fit. The first and the last are always among them."""
    number = len(texts) if most is None else min(most, len(texts))
    while number > 1:
        chosen = [round(i * (len(texts) - 1) / (number - 1)) for i in range(number)]
        if sum(units(texts[position]) for position in chosen) <= budget:
            return chosen
        number -= 1
    return [0] if texts else []
