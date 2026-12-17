"""The numbers of eval/METRICS.md sections 8 to 13 about answers, from the rows in eval/rows/p3.

Pure functions over those rows: ids, verdicts and numbers. Used where the rows are made
(eval/tools/measure_answers.py) and where the tables are made again from them (eval/verify.py).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from .parsing_metrics import wilson

Row = Mapping[str, Any]

TYPES = ["fact", "number", "table", "figure", "formula", "multi"]
LANGUAGES = ["zh", "en"]
# An answer the large model did not give: thrown away by the check of the sources, or an error.
FAILED = ("rejected", "error")
# Yuan per million tokens of deepseek-flash, input and output, off-peak and peak: the official
# prices of 2026-12-14, as in backend/app/budget.py.
PRICES = {"off": (1, 4), "peak": (2, 8)}


@dataclass(frozen=True)
class Share:
    part: int
    whole: int

    @property
    def value(self) -> float:
        return self.part / self.whole

    @property
    def interval(self) -> tuple[float, float]:
        return wilson(self.part, self.whole)

    def __str__(self) -> str:
        return f"{self.part}/{self.whole}"

    def text(self) -> str:
        """With the percentage and the 95% interval."""
        low, high = self.interval
        return f"{self}，{self.value:.1%}（{low:.1%}–{high:.1%}）"


def share(values: Iterable[bool | None]) -> Share:
    """Of those that are known."""
    known = [value for value in values if value is not None]
    return Share(sum(known), len(known))


def middle(values: Iterable[float]) -> float:
    ordered = sorted(values)
    return ordered[len(ordered) // 2]


def p95(values: Iterable[float]) -> float:
    """The value METRICS section 13 names."""
    ordered = sorted(values)
    return ordered[round(0.95 * (len(ordered) - 1))]


def cost(row: Row, when: str) -> float:
    """In yuan, at the price of `when`: "off" or "peak"."""
    given, written = PRICES[when]
    return float((given * row["input_tokens"] + written * row["output_tokens"]) / 1_000_000)


def word(kind: str, status: str, said: str | None) -> str:
    """The verdict as it stands in a row. `said` is what the rater wrote, None if nobody had to.

    An answer to a question the documents do not answer is right if it says so in other words, or
    corrects what the question takes for granted (DECISIONS D-006): that is counted apart."""
    if said is None:
        return "wrong"
    if kind == "refusal" and said == "right" and status == "answered":
        return "right_correction"
    return said


def at_first(rows: Iterable[Row]) -> list[Row]:
    """The rows with what the owner said before the second look (METRICS section 13)."""
    return [
        row
        | {
            "verdict": word(row["kind"], row["status"], row["first"]["verdict"]),
            "support": row["first"]["support"],
        }
        if "first" in row
        else row
        for row in map(dict, rows)
    ]


def is_right(row: Row) -> bool:
    return str(row["verdict"]).startswith("right")


def of(rows: Iterable[Row], kind: str, type_: str | None = None) -> list[Row]:
    return [r for r in rows if r["kind"] == kind and type_ in (None, r["type"])]


def has_verdicts(rows: Iterable[Row]) -> bool:
    return all("verdict" in row for row in rows)


@dataclass(frozen=True)
class Measured:
    """What needs no verdict (METRICS section 13: written as soon as the questions were asked)."""

    recall_at_5: Share | None  # not known of the rows made before the third part
    has_answer: Share
    all_places: Share  # of `multi` questions
    failed: dict[str, int]
    seconds: list[float]  # of the large model alone
    total_seconds: list[float]
    input_tokens: float
    output_tokens: float | None
    cost_off: float | None
    cost_peak: float | None


def measured(rows: Sequence[Row]) -> Measured:
    qa, multi = of(rows, "qa"), of(rows, "qa", "multi")
    answered = [row for row in rows if row.get("status") != "error"]
    # How much was written, and how long it took, tells which questions were refused. So it is not
    # in the rows of the test set before the owner has judged them (METRICS section 13).
    written = all("output_tokens" in row for row in answered)
    ranks = [row["first_hit"] for row in qa if "first_hit" in row]
    recall = share(rank is not None and rank <= 5 for rank in ranks)
    return Measured(
        recall_at_5=recall if recall.whole == len(qa) else None,
        has_answer=share(row["has_answer"] for row in qa),
        all_places=share(row["places_given"] == row["places"] for row in multi),
        failed={name: sum(row.get("status") == name for row in rows) for name in FAILED},
        seconds=[row["seconds"] for row in answered if "seconds" in row],
        total_seconds=[row["total_seconds"] for row in answered if "total_seconds" in row],
        input_tokens=mean(row["input_tokens"] for row in answered),
        output_tokens=mean(row["output_tokens"] for row in answered) if written else None,
        cost_off=mean(cost(row, "off") for row in answered) if written else None,
        cost_peak=mean(cost(row, "peak") for row in answered) if written else None,
    )


def summary(rows: Sequence[Row]) -> dict[str, Any]:
    """The numbers that cannot be taken from the rows while these are withheld."""
    found = measured(rows)
    return {
        "failed": found.failed,
        "seconds": [round(middle(found.seconds), 3), round(p95(found.seconds), 3)],
        "total_seconds": [
            round(middle(found.total_seconds), 3),
            round(p95(found.total_seconds), 3),
            round(max(found.total_seconds), 3),
        ],
        "output_tokens": round(found.output_tokens or 0, 1),
        "cost_off": round(found.cost_off or 0, 6),
        "cost_peak": round(found.cost_peak or 0, 6),
    }


def mean(values: Iterable[float]) -> float:
    listed = list(values)
    return sum(listed) / len(listed)


@dataclass(frozen=True)
class Judged:
    """What the verdicts say (DECISIONS D-006, D-028)."""

    right: Share
    partial: int
    wrong_answer: int  # an answer was given, nothing in it is right
    wrong_refusal: int  # "not in the documents", but it is
    no_answer: int
    refusals: Share  # right about what is not in the documents
    plain_refusals: Share  # of these only the ones that just say so
    support: Share | None  # the cited pages carry the answer; only where one was given


def judged(rows: Sequence[Row]) -> Judged:
    qa, refusals = of(rows, "qa"), of(rows, "refusal")
    answered = [row for row in qa if row["status"] == "answered"]
    support = [row["support"] for row in answered if row["support"] is not None]
    wrong = [row for row in qa if row["verdict"] == "wrong"]
    return Judged(
        right=share(is_right(row) for row in qa),
        partial=sum(row["verdict"] == "partial" for row in qa),
        wrong_answer=sum(row["status"] == "answered" for row in wrong),
        wrong_refusal=sum(row["status"] == "not_found" for row in wrong),
        no_answer=sum(row["status"] not in ("answered", "not_found") for row in qa),
        refusals=share(is_right(row) for row in refusals),
        plain_refusals=share(row["verdict"] == "right" for row in refusals),
        support=share(support) if support else None,
    )


def right_by(rows: Sequence[Row], name: str, value: str) -> Share:
    """Right answers among the questions of one type, or in one language."""
    return share(is_right(row) for row in of(rows, "qa") if row[name] == value)
