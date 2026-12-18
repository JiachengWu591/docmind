from __future__ import annotations

from typing import Any

import pytest

from overview import metrics as om

ANSWERED = {"status": "answered", "points": 5, "points_said": 5, "false_statement": False}


@pytest.mark.parametrize(("points", "needed"), [(5, 4), (4, 4), (3, 3), (2, 2), (10, 8)])
def test_eighty_percent_in_whole_points(points: int, needed: int) -> None:
    assert om.enough(points) == needed


@pytest.mark.parametrize(
    ("row", "expected"),
    [
        ({"group": "one"}, "right"),
        ({"group": "one", "points_said": 4}, "right"),
        ({"group": "topic", "points_said": 4}, "partial"),
        ({"group": "named", "points_said": 3}, "partial"),
        ({"group": "named", "false_statement": True}, "partial"),
        ({"group": "named", "points_said": 0}, "wrong"),
        ({"group": "one", "status": "not_found"}, "wrong"),
        ({"group": "one", "status": "rejected"}, "wrong"),
        ({"group": "named", "status": "which"}, "wrong"),
        ({"group": "which", "status": "which"}, "right"),
        ({"group": "which", "status": "not_found"}, "wrong"),
        ({"group": "which", "judged": "right"}, "right"),
        ({"group": "which", "judged": "wrong"}, "wrong"),
        ({"group": "unrelated", "status": "not_found"}, "right"),
        ({"group": "unrelated", "status": "which"}, "wrong"),
        ({"group": "unrelated", "judged": "wrong"}, "wrong"),
    ],
)
def test_verdict(row: dict[str, Any], expected: str) -> None:
    assert om.verdict(ANSWERED | row) == expected


def test_both_takes_the_floor_away_only_where_the_words_say_nothing() -> None:
    rows = [
        {"id": id_, "way": way, "group": "one", "whole": whole, "status": f"{way} {id_}"}
        for id_, whole in (("ov-001", True), ("ov-002", False))
        for way in ("words", "floor")
    ]
    assert [r["status"] for r in om.of(rows, "words+", "one")] == ["words ov-001", "floor ov-002"]


def test_what_was_asked_first_counts_for_cost_and_time() -> None:
    row = {"input_tokens": 1_000_000, "output_tokens": 0, "seconds": 1.0}
    first = {"input_tokens": 0, "output_tokens": 1_000_000, "seconds": 0.5}
    assert om.cost(row) == pytest.approx(2)
    assert om.cost(row | {"route": first}) == pytest.approx(10)
    assert om.seconds(row | {"route": first}) == pytest.approx(1.5)
    assert om.cost({"route": first}, "off") == pytest.approx(4)


def test_how_long_people_wait() -> None:
    def row(group: str, seconds: float, **more: Any) -> dict[str, Any]:
        nothing = {"http": 200, "which": False, "whole": None, "right_document": None}
        return nothing | {"group": group, "total_seconds": seconds} | more

    rows = [
        row("one", 3.0, whole="d01", right_document=True),
        row("one", 1.0, whole="d02", right_document=False),
        row("named", 2.0, http=502),
        row("which", 0.5, which=True),
        row("ordinary", 1.0, id="qa-001"),
        row("ordinary", 2.0, id="qa-002", whole="d01"),
    ]
    earlier = [{"id": f"qa-00{n}", "total_seconds": n / 2} for n in (1, 2, 3)]
    assert om.walk(rows, earlier)[2:] == [
        "| 概括，空间里只有一份 | 2 | 1 | 3.00 | 3.00 | 3.00 |",
        "| 概括，写了名字 | 1 | 0 | 2.00 | 2.00 | 2.00 |",
        "| 概括，没说哪一份 | 1 | 1 | 0.50 | 0.50 | 0.50 |",
        "| 普通问题 | 2 | 1 | 2.00 | 2.00 | 2.00 |",
        "| 同样的普通问题，P3 时 | 2 | — | 1.00 | 1.00 | 1.00 |",
    ]
