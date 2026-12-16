"""eval/METRICS.md section 6, on made-up results."""

from __future__ import annotations

import pytest

from evalset import retrieval_metrics as rm

RESULTS = [{("d01", 3)}, {("d02", 7), ("d02", 8)}, {("d01", 4)}, {("shot1", 1)}]


@pytest.mark.parametrize(
    ("answers", "rank"),
    [
        ([("d01", 3)], 1),
        ([("d02", 8)], 2),  # one region of the chunk is enough
        ([("d09", 1), ("d01", 4)], 3),  # and so is one of several answers
        ([("d01", 4), ("d02", 7)], 2),
        ([("d03", 3)], None),  # the right page of the wrong document
        ([("d01", 7)], None),
    ],
)
def test_first_hit(answers: list[rm.Place], rank: int | None) -> None:
    assert rm.first_hit(RESULTS, answers) == rank


def test_places_found() -> None:
    answers = [("d01", 3), ("d02", 7), ("d05", 1)]
    assert rm.places_found(RESULTS, answers, {}) == (2, 3)
    assert rm.places_found(RESULTS[:1], answers, {}) == (1, 3)


def test_a_screenshot_and_its_page_are_one_place() -> None:
    shows = {"shot1": ("d05", 2), "photo1": ("d05", 2)}
    answers = [("d05", 2), ("shot1", 1), ("photo1", 1), ("d01", 4)]
    assert rm.places_found(RESULTS, answers, shows) == (2, 2)
    assert rm.places_found(RESULTS[:2], answers, shows) == (0, 2)
    assert rm.places_found([{("d05", 2)}], [("photo1", 1)], shows) == (1, 1)


def test_recall_and_reciprocal_rank() -> None:
    ranks = [1, 5, 6, None, 2, 11]
    assert rm.recall(ranks, 5) == (3, 6)
    assert rm.recall(ranks, 1) == (1, 6)
    assert rm.recall(ranks, 10) == (4, 6)
    # The one at 11 is too far down.
    assert rm.reciprocal_rank(ranks) == pytest.approx((1 + 1 / 5 + 1 / 6 + 1 / 2) / 6)


@pytest.mark.parametrize(
    ("wins", "losses", "p"),
    [(0, 0, 1.0), (1, 1, 1.0), (5, 0, 0.0625), (6, 0, 0.03125), (7, 1, 0.0703), (8, 1, 0.0391)],
)
def test_sign_test(wins: int, losses: int, p: float) -> None:
    assert rm.sign_test(wins, losses) == pytest.approx(p, abs=1e-4)
    assert rm.sign_test(losses, wins) == rm.sign_test(wins, losses)


def test_only_questions_that_differ_count() -> None:
    first = [True, True, False, True, False, True]
    second = [True, False, False, False, True, False]
    assert rm.compare(first, second) == (3, 1, rm.sign_test(3, 1))
    with pytest.raises(ValueError, match="shorter"):
        rm.compare(first, second[:3])
