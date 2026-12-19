"""The daily numbers of a docmind that is used: what a row may look like, and what the README says.

A row is made by backend/app/daily.py, one for each day. The definitions are in eval/METRICS.md
section 21. Nothing that could hold words is allowed here, so no question, name or address can get
into the repository this way, not even by mistake.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from collections.abc import Iterable, Sequence
from datetime import date
from typing import Any

Row = dict[str, Any]

FILE = "ops/daily.jsonl"
# Like backend/app/models.py, class Outcome. Nothing else may stand there.
ERRORS = {
    "BUDGET_EXHAUSTED",
    "SEARCH_UNAVAILABLE",
    "NO_ANSWER",
    "ANSWER_REJECTED",
    "INTERNAL",
    "DAILY_LIMIT",
}
COUNTS = ("questions", "answered", "not_in_documents", "asked_back", "within_8s")
TIMES = ("p50", "p95")
PART = {*COUNTS, *TIMES, "errors", "cost_cny"}
# From so many on the numbers of the others are published, backend/app/daily.py.
FEWEST = 3
HIDDEN = {f"1-{FEWEST - 1}", "unknown"}


def parse(text: str) -> list[Row]:
    return [json.loads(one) for one in text.splitlines() if one.strip()]


def line(row: Row) -> str:
    return json.dumps(row, ensure_ascii=False)


def _is_count(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _is_number(value: object) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool) and value >= 0


def _part_problems(part: Row) -> Iterable[str]:
    if set(part) != PART:
        yield f"应该正好有 {'、'.join(sorted(PART))}"
        return
    if not all(_is_count(part[name]) for name in COUNTS) or not _is_number(part["cost_cny"]):
        yield "次数和费用要是不小于 0 的数"
        return
    if not all(part[name] is None or _is_number(part[name]) for name in TIMES):
        yield "时间要是数字或者空"
        return
    errors = part["errors"]
    if not isinstance(errors, dict) or not set(errors) <= ERRORS:
        yield "错误的类型只能是约定好的那几种"
        return
    if not all(_is_count(count) for count in errors.values()):
        yield "错误的次数要是不小于 0 的数"
        return
    given = part["answered"] + part["not_in_documents"] + part["asked_back"]
    failed = sum(count for name, count in errors.items() if name != "DAILY_LIMIT")
    if part["questions"] != given + failed:
        yield "提问数和各种结果加起来不一样"
    if part["within_8s"] > given or (part["p50"] is None) != (given == 0):
        yield "时间和给出的回答数对不上"


def problems(rows: Sequence[Row]) -> list[str]:
    """What is not as agreed. Empty if the rows may be published."""
    found = []
    days = []
    for number, row in enumerate(rows, 1):
        where = f"{FILE} 第 {number} 行"
        if not isinstance(row, dict) or set(row) != {"day", "me", "others"}:
            found.append(f"{where}：应该正好有 day、me、others")
            continue
        day = row["day"]
        if not isinstance(day, str) or not re.fullmatch(r"\d{4}-\d\d-\d\d", day):
            found.append(f"{where}：日期不对")
            continue
        date.fromisoformat(day)
        days.append(day)
        found += [f"{where}，me：{problem}" for problem in _part_problems(row["me"])]
        others = dict(row["others"])
        people = others.pop("people", None)
        if people == 0 or (isinstance(people, str) and people in HIDDEN):
            if others:
                found.append(f"{where}：其他用户不到 {FEWEST} 个人，不能写他们的数字")
        elif _is_count(people) and people >= FEWEST:
            found += [f"{where}，others：{problem}" for problem in _part_problems(others)]
        else:
            found.append(f"{where}：不到 {FEWEST} 个人时只写 {'、'.join(sorted(HIDDEN))}")
    if days != sorted(set(days)):
        found.append(f"{FILE}：要一天一行，按日期排")
    return found


def _days(number: int) -> str:
    return f"{number} day{'' if number == 1 else 's'}"


def _span(values: Sequence[float], form: str) -> str:
    low, high = min(values), max(values)
    return form.format(low) if low == high else f"{form.format(low)} to {form.format(high)}"


def readme(rows: Sequence[Row]) -> list[str]:
    """The lines about real use. Without rows they say so: 0 would be a number somebody counted."""
    if not rows:
        return [
            "Real use, from the daily numbers of the author's own installation: **none yet**."
            " Nothing has been recorded so far, so there is nothing to say about speed, cost and"
            " errors in everyday use."
        ]
    parts = [(row["day"], row["me"]) for row in rows if row["me"]["questions"]]
    shared = [row["others"] for row in rows if row["others"]["people"] not in (0, *HIDDEN)]
    hidden = sum(row["others"]["people"] in HIDDEN for row in rows)
    lines = [f"Real use, {rows[0]['day']} to {rows[-1]['day']}, from daily numbers:", ""]
    for who, counted in (
        ("The author", [part for _, part in parts]),
        ("Others, on days when at least three of them asked something", shared),
    ):
        if not counted:
            continue
        total: Counter[str] = Counter()
        errors: Counter[str] = Counter()
        for part in counted:
            total.update({name: part[name] for name in COUNTS})
            errors.update(part["errors"])
        given = total["answered"] + total["not_in_documents"] + total["asked_back"]
        text = (
            f"- {who}: {total['questions']} questions on {_days(len(counted))};"
            f" {total['not_in_documents']} times it said that the documents do not say."
        )
        if given:
            middle = [part["p50"] for part in counted if part["p50"] is not None]
            slow = [part["p95"] for part in counted if part["p95"] is not None]
            text += (
                f" {total['within_8s']} of {given} answers came within 8 s"
                f" ({total['within_8s'] / given:.1%}); the median of a day was"
                f" {_span(middle, '{:.1f}')} s, its 95th percentile {_span(slow, '{:.1f}')} s."
            )
        cost = sum(part["cost_cny"] for part in counted)
        if total["questions"]:
            text += f" ¥{cost:.2f} in all, ¥{cost / total['questions']:.3f} a question."
        listed = ", ".join(f"{name} {count}" for name, count in sorted(errors.items()))
        lines.append(f"{text} Errors: {listed or 'none'}.")
    if hidden:
        lines.append(
            f"- On {_days(hidden)} one or two others asked something, or nobody knows any more"
            " how many. Their numbers are left out: those who know them could tell whose they are."
        )
    return lines
