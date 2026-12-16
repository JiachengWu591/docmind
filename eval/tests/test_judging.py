"""Choosing the first ten questions, and comparing two raters."""

from typing import Any

import pytest

from evalset.judging import agreement, kappa, trial


def questions() -> list[dict[str, Any]]:
    types = ["fact"] * 20 + ["figure"] * 10 + ["table"] * 5 + ["multi"] * 8
    made = [{"id": f"qa-{n:03}", "kind": "qa", "type": t} for n, t in enumerate(types)]
    return made + [{"id": f"rf-{n:03}", "kind": "refusal", "type": "near_miss"} for n in range(9)]


def test_the_first_ten() -> None:
    everything = questions()
    chosen = trial(everything)
    assert trial(reversed(everything)) == chosen, "the order in the file does not matter"
    kinds = {q["id"]: q["kind"] if q["kind"] == "refusal" else q["type"] for q in everything}
    picked = [kinds[id_] for id_ in chosen]
    assert len(set(chosen)) == 10
    assert picked.count("refusal") == 3
    assert picked.count("multi") == 2
    assert max(picked.count(kind) for kind in ("fact", "figure", "table")) == 2


def test_kappa() -> None:
    # 20 of 25 agree; by chance it would be half: the textbook example with 0.4.
    first = [True] * 25 + [False] * 25
    second = [True] * 20 + [False] * 5 + [True] * 10 + [False] * 15
    assert kappa(first, second) == pytest.approx(0.4)
    assert kappa([True, False], [True, False]) == 1
    assert kappa([True, False], [False, True]) == -1
    assert kappa([True, True], [True, True]) is None, "nothing can be said"


def verdict(question: str, verdict: str, support: bool | None = True) -> dict[str, Any]:
    return {"question_id": question, "label": "a", "verdict": verdict, "support": support}


def test_agreement() -> None:
    owner = [verdict("qa-1", "right"), verdict("qa-2", "partial"), verdict("rf-1", "right", None)]
    rater = [
        verdict("rf-1", "wrong", None),
        verdict("qa-2", "wrong", False),
        verdict("qa-1", "right"),
    ]
    result = agreement(owner, rater)
    assert result["verdict"]["pairs"] == 3
    assert result["verdict"]["agreed"] == 2, "partial and wrong are both not right"
    assert result["verdict"]["different"] == ["rf-1"]
    assert (result["support"]["pairs"], result["support"]["different"]) == (2, ["qa-2"])


def test_both_have_to_judge_the_same() -> None:
    one = [verdict("qa-1", "right")]
    with pytest.raises(ValueError, match="qa-2"):
        agreement(one, [*one, verdict("qa-2", "right")])
    with pytest.raises(ValueError, match="twice"):
        agreement(one * 2, one)
