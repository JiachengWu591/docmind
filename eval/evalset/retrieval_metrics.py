"""The retrieval metrics of eval/METRICS.md section 6, which came first and is the definition.

Pure functions over plain data: no models, no database. eval/tools/measure_retrieval.py feeds them.
A result list is a list of chunks, the best first; of a chunk only the pages it lies on matter.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable, Mapping, Sequence
from math import comb

# A document of the evaluation set and a page of it.
Place = tuple[str, int]


def first_hit(results: Iterable[Collection[Place]], answers: Collection[Place]) -> int | None:
    """The rank, from 1, of the first chunk with a region on any page that has the answer."""
    wanted = set(answers)
    for rank, pages in enumerate(results, start=1):
        if wanted.intersection(pages):
            return rank
    return None


def places_found(
    results: Iterable[Collection[Place]],
    answers: Iterable[Place],
    shows: Mapping[str, Place],
) -> tuple[int, int]:
    """For a question that needs all its places: how many were found, and how many there are.

    `shows` says which page a screenshot or photo is of. Both are the same place.
    """

    def origin(place: Place) -> Place:
        return shows.get(place[0], place)

    wanted = {origin(place) for place in answers}
    found = {origin(place) for pages in results for place in pages}
    return len(wanted & found), len(wanted)


def recall(ranks: Iterable[int | None], k: int) -> tuple[int, int]:
    """Questions with a hit among the first k, and all questions."""
    known = list(ranks)
    return sum(rank is not None and rank <= k for rank in known), len(known)


def reciprocal_rank(ranks: Iterable[int | None], k: int = 10) -> float:
    known = list(ranks)
    return sum(1 / rank for rank in known if rank is not None and rank <= k) / len(known)


def sign_test(wins: int, losses: int) -> float:
    """Two-sided exact p: how likely a split at least this uneven is if both are equally good."""
    total = wins + losses
    tail = sum(comb(total, i) for i in range(min(wins, losses) + 1))
    return float(min(1.0, 2 * tail / 2**total))


def compare(first: Sequence[bool], second: Sequence[bool]) -> tuple[int, int, float]:
    """Questions only the first found, questions only the second found, and the p of that."""
    pairs = list(zip(first, second, strict=True))
    wins = sum(a and not b for a, b in pairs)
    losses = sum(b and not a for a, b in pairs)
    return wins, losses, sign_test(wins, losses)
