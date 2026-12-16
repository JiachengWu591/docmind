"""Judging answers by hand (DECISIONS D-006): which questions first, and how far two raters agree.

A verdict is one line: {"question_id", "label", "verdict", "support", "note"}, as written by the
second rater (eval/judging/second_rater.md) and by the page of eval/tools/judging_sheet.py.
"""

from __future__ import annotations

import hashlib
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

TRIAL_SEED = 20261215
VERDICTS = ("right", "partial", "wrong")


def trial(questions: Iterable[Mapping[str, Any]]) -> list[str]:
    """The ten dev questions the owner judges first, see eval/METRICS.md section 12.

    Of each question `id`, `kind` ("qa" or "refusal") and `type` are used.
    """

    def place(question: Mapping[str, Any]) -> str:
        return hashlib.sha256(f"{TRIAL_SEED}:{question['id']}".encode()).hexdigest()

    wanted = {"refusal": 3, "multi": 2, "other": 5}
    chosen: list[str] = []
    groups: Counter[str] = Counter()
    types: Counter[str] = Counter()
    for question in sorted(questions, key=place):
        kind = "refusal" if question["kind"] == "refusal" else question["type"]
        group = kind if kind in wanted else "other"
        if groups[group] == wanted[group] or (group == "other" and types[kind] == 2):
            continue
        groups[group] += 1
        types[kind] += 1
        chosen.append(question["id"])
    return sorted(chosen)


def kappa(first: Sequence[bool], second: Sequence[bool]) -> float | None:
    """Cohen's kappa of two raters with two possible verdicts. None if chance alone already
    agrees always: both gave one and the same verdict to everything."""
    pairs = list(zip(first, second, strict=True))
    agreed = sum(a == b for a, b in pairs) / len(pairs)
    yes = sum(first) / len(pairs), sum(second) / len(pairs)
    chance = yes[0] * yes[1] + (1 - yes[0]) * (1 - yes[1])
    return None if chance == 1 else (agreed - chance) / (1 - chance)


def agreement(
    owner: Iterable[Mapping[str, Any]], rater: Iterable[Mapping[str, Any]]
) -> dict[str, dict[str, Any]]:
    """For "verdict" (right or not) and for "support": how many pairs, the share that agrees,
    kappa, and the questions judged differently. Both must have judged the same answers."""

    def by_answer(rows: Iterable[Mapping[str, Any]]) -> dict[tuple[str, str], Mapping[str, Any]]:
        listed = [((row["question_id"], row["label"]), row) for row in rows]
        if len(dict(listed)) != len(listed):
            raise ValueError("an answer was judged twice")
        return dict(listed)

    mine, theirs = by_answer(owner), by_answer(rater)
    if mine.keys() != theirs.keys():
        raise ValueError(f"not judged by both: {sorted(mine.keys() ^ theirs.keys())}")
    result = {}
    for name in ("verdict", "support"):
        pairs = {
            place: (row[name], theirs[place][name])
            for place, row in sorted(mine.items())
            # Nothing is cited where the answer is that the documents do not say.
            if row[name] is not None or theirs[place][name] is not None
        }
        if name == "verdict":
            pairs = {place: (a == "right", b == "right") for place, (a, b) in pairs.items()}
        first, second = ([bool(pair[i]) for pair in pairs.values()] for i in (0, 1))
        result[name] = {
            "pairs": len(pairs),
            "agreed": sum(a == b for a, b in zip(first, second, strict=True)),
            "kappa": kappa(first, second) if pairs else None,
            "different": [q for (q, _), (a, b) in pairs.items() if bool(a) != bool(b)],
        }
    return result
