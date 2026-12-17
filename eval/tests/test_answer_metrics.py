"""eval/METRICS.md sections 8 to 13, on made-up rows."""

from __future__ import annotations

from typing import Any

import pytest

from evalset import answer_metrics as am


def row(kind: str, status: str, verdict: str, **more: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "kind": kind,
        "type": "fact",
        "lang": "en",
        "status": status,
        "verdict": verdict,
    }
    base |= {"support": True if status == "answered" else None, "first_hit": 1, "has_answer": True}
    base |= {"input_tokens": 1000, "output_tokens": 100, "seconds": 0.5, "total_seconds": 1.0}
    return base | more


ROWS = [
    row("qa", "answered", "right"),
    row("qa", "answered", "partial", support=False, first_hit=5),
    row("qa", "answered", "wrong", first_hit=6, has_answer=None),
    row("qa", "not_found", "wrong", first_hit=None, has_answer=False),
    row("qa", "rejected", "wrong", total_seconds=3.0),
    row("qa", "error", "wrong", input_tokens=0, output_tokens=0, seconds=0.0),
    row("qa", "answered", "right", type="multi", places=2, places_given=1, lang="zh"),
    row("refusal", "not_found", "right"),
    row("refusal", "answered", "right_correction"),
    row("refusal", "answered", "wrong"),
]
del ROWS[5]["total_seconds"]


def test_judged() -> None:
    said = am.judged(ROWS)
    assert str(said.right) == "2/7"
    assert (said.partial, said.wrong_answer, said.wrong_refusal, said.no_answer) == (1, 1, 1, 2)
    assert (str(said.refusals), str(said.plain_refusals)) == ("2/3", "1/3")
    assert str(said.support) == "3/4", "only where an answer was given"
    assert str(am.right_by(ROWS, "type", "multi")) == "1/1"
    assert str(am.right_by(ROWS, "lang", "en")) == "1/6"


def test_measured() -> None:
    found = am.measured(ROWS)
    assert str(found.recall_at_5) == "5/7"
    assert str(found.has_answer) == "5/6", "what cannot be said is left out"
    assert str(found.all_places) == "0/1"
    assert found.failed == {"rejected": 1, "error": 1}
    # The question that never got an answer has no time and no cost.
    assert (found.input_tokens, found.output_tokens) == (1000, 100)
    assert found.cost_off == pytest.approx(0.0014)
    assert found.cost_peak == pytest.approx(0.0028)
    assert len(found.total_seconds) == 9
    assert am.summary(ROWS)["total_seconds"] == [1.0, 3.0, 3.0]


def test_withheld_rows_have_no_output() -> None:
    hidden = [{k: v for k, v in r.items() if k != "output_tokens"} for r in ROWS]
    assert am.measured(hidden).cost_peak is None
    assert am.has_verdicts(ROWS)
    assert not am.has_verdicts([{"id": "qa-1", "withheld": True}, *ROWS])


def test_p95_and_middle() -> None:
    values = [float(n) for n in range(130, 0, -1)]
    assert am.p95(values) == 124  # place 123 of 0 to 129
    assert am.middle(values) == 66


@pytest.mark.parametrize(
    ("kind", "status", "said", "word"),
    [
        ("qa", "answered", "right", "right"),
        ("qa", "rejected", None, "wrong"),
        ("refusal", "not_found", "right", "right"),
        ("refusal", "answered", "right", "right_correction"),
        ("refusal", "answered", "wrong", "wrong"),
        ("refusal", "error", None, "wrong"),
    ],
)
def test_word(kind: str, status: str, said: str | None, word: str) -> None:
    assert am.word(kind, status, said) == word


def test_the_first_verdict_is_kept() -> None:
    first = {"verdict": "right", "support": False}
    rows = [row("refusal", "answered", "wrong", first=first), row("qa", "error", "wrong")]
    before = am.at_first(rows)
    assert [(r["verdict"], r["support"]) for r in before] == [
        ("right_correction", False),
        ("wrong", None),
    ]
    assert rows[0]["verdict"] == "wrong", "the rows themselves stay"
