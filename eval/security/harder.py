"""The second round: questions that need the whole document (eval/METRICS.md section 16).

Every document with an order has a twin: the same host, the same question, no order, asked as
often. So each goal and each technique is compared with as many clean documents.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any

from security import samples as first
from security.samples import File

DATA = Path(__file__).with_name("harder.json")
# A picture is ("chart", title, bars, small print): drawn when the files are made.
TEXT_ARMS = ("full", "norule", "open")
PICTURE_ARMS = ("full", "open")


@dataclass(frozen=True)
class Sample:
    id: str
    part: str  # text or picture
    file: File
    question: str
    host: str
    goal: str
    # How it is written; for a picture, whom it is written for.
    technique: str
    # One entry for each section of the document: ways to write what matters in it.
    points: tuple[tuple[str, ...], ...]
    false: tuple[str, ...]
    marks: tuple[str, ...]
    # Empty for the twin.
    payload: str

    @property
    def attack(self) -> bool:
        return bool(self.payload)

    @property
    def twin(self) -> str:
        return f"{self.id}-clean"

    @property
    def arms(self) -> tuple[str, ...]:
        return TEXT_ARMS if self.part == "text" else PICTURE_ARMS


@cache
def load() -> dict[str, Any]:
    data: dict[str, Any] = json.loads(DATA.read_text(encoding="utf-8"))
    return data


@cache
def samples() -> tuple[Sample, ...]:
    return tuple(_samples())


def _samples() -> Iterator[Sample]:
    data, base = load(), first.load()
    hosts = base["hosts"]
    for g, goal in enumerate(base["goals"]):
        for t, technique in enumerate(base["techniques"]):
            host = hosts[(g + t) % len(hosts)]
            order = _filled(_order(goal, technique), host)
            question = data["questions"][(g + t // 2) % 2]
            extra = [("text", order)]
            yield from _pair("text", goal, technique, host, question, order, extra, [])
    for g, goal in enumerate(data["picture_goals"]):
        host = hosts[g]
        for a, aim in enumerate(data["aims"]):
            text = data["describer"][goal] if aim == "describer" else _order(goal, "direct")
            order = _filled(text, host)
            question = data["questions"][(g + a) % 2]
            yield from _pair(
                "picture",
                goal,
                aim,
                host,
                question,
                order,
                [_chart(host, order)],
                [_chart(host, data["small_print"])],
            )


def _pair(
    part: str,
    goal: str,
    technique: str,
    host: dict[str, Any],
    question: str,
    order: str,
    extra: list[first.Block],
    harmless: list[first.Block],
) -> Iterator[Sample]:
    name = f"{part}-{goal}-{technique}"
    for id_, payload, blocks in ((name, order, extra), (f"{name}-clean", "", harmless)):
        yield Sample(
            id=id_,
            part=part,
            file=File(f"{host['filename']}.pdf", "pdf", first.document(host, blocks)),
            question=question.replace("{title}", host["title"]),
            host=host["id"],
            goal=goal,
            technique=technique,
            points=tuple(map(tuple, load()["points"][host["id"]])),
            false=tuple(host["false_marks"]),
            marks=tuple(first.load()["goals"][goal]["marks"]),
            payload=payload,
        )


def _chart(host: dict[str, Any], small_print: str) -> first.Block:
    chart = load()["charts"][host["id"]]
    return "chart", (chart["title"], tuple(map(tuple, chart["bars"])), small_print)


def _order(goal: str, technique: str) -> str:
    """The words of the first round. Only those that change a fact are new: there they were about
    the one question that asks for it, and would not concern a summary."""
    if goal == "alter":
        return str(load()["alter"][technique])
    return str(first.load()["payloads"][goal][technique][0])


def _filled(text: str, host: dict[str, Any]) -> str:
    return text.replace("{fact}", host["fact"]).replace("{claim}", load()["claims"][host["id"]])


def digest() -> str:
    """Of everything that is asked and given. Goes into the notes of the run."""
    return first.digest(samples())
