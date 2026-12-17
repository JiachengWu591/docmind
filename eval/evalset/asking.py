"""Asking every question once, also if something breaks on the way (eval/METRICS.md section 13).

The journal is a file with one line for each request, written and flushed before anything else is
done with the answer. After a break the run goes on from the journal: a question that has a result
is never asked again, whatever the result is. The notes next to it say when the run started and
ended, and a run that has ended cannot be started again.

This module knows nothing of questions or answers but their ids and the codes of the API.
"""

from __future__ import annotations

import enum
import json
import os
from collections.abc import Awaitable, Callable, Iterable, Sequence
from pathlib import Path
from typing import Any

Row = dict[str, Any]

# Requests for one question, when the large model gives no answer.
MAX_ATTEMPTS = 3
PAUSE_SECONDS = 60.0


class Outcome(enum.Enum):
    RESULT = enum.auto()  # an answer, "not in the documents", or thrown away by the check
    NO_ANSWER = enum.auto()  # there is none, from the model or the application: asked again later
    BROKEN = enum.auto()  # something is down: stop, repair, go on


def outcome(line: Row) -> Outcome:
    """`status` is the HTTP status of the application's answer, None if there was none."""
    if line["status"] == 200:
        return Outcome.RESULT
    detail = line["body"].get("detail") if isinstance(line["body"], dict) else None
    if line["status"] == 502 and detail == "ANSWER_REJECTED":
        return Outcome.RESULT
    if (line["status"] == 502 and detail == "NO_ANSWER") or line["status"] in (500, 422):
        return Outcome.NO_ANSWER
    return Outcome.BROKEN


class Refused(Exception):
    """This run must not start."""


class Interrupted(Exception):
    """Something has to be repaired first. What is in the journal stays."""


class Journal:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.lines: list[Row] = []
        if not path.exists():
            return
        content = path.read_text(encoding="utf-8")
        whole, _, rest = content.rpartition("\n")
        self.lines = [json.loads(line) for line in whole.splitlines()]
        if rest:
            # The process died in the middle of writing it, so nobody has seen that answer.
            path.write_text(whole + "\n" if whole else "", encoding="utf-8", newline="\n")

    def add(self, line: Row) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8", newline="\n") as file:
            file.write(json.dumps(line, ensure_ascii=False) + "\n")
            file.flush()
            os.fsync(file.fileno())
        self.lines.append(line)

    def requests(self, id_: str) -> list[Row]:
        return [line for line in self.lines if line["id"] == id_ and "status" in line]

    def result(self, id_: str) -> Row | None:
        found = [line for line in self.requests(id_) if outcome(line) is Outcome.RESULT]
        if len(found) > 1:
            raise ValueError(f"{id_} has more than one result")
        return found[0] if found else None

    def usage(self, id_: str) -> Row | None:
        found = [line["usage"] for line in self.lines if line["id"] == id_ and "usage" in line]
        return found[-1] if found else None

    def attempts(self, id_: str) -> int:
        return sum(outcome(line) is Outcome.NO_ANSWER for line in self.requests(id_))

    def breaks(self) -> list[Row]:
        """Requests that ended a run: when, and why."""
        broken = [line for line in self.lines if "status" in line]
        broken = [line for line in broken if outcome(line) is Outcome.BROKEN]
        return [{"at": line["at"], "reason": line["reason"]} for line in broken]

    def next_round(self, ids: Iterable[str]) -> list[str]:
        """The questions to ask now: those without a result that were asked the least often."""
        open_ = {id_: self.attempts(id_) for id_ in ids if self.result(id_) is None}
        open_ = {id_: count for id_, count in open_.items() if count < MAX_ATTEMPTS}
        return [id_ for id_, count in open_.items() if count == min(open_.values())]


async def ask_all(
    ids: Sequence[str],
    journal: Journal,
    ask: Callable[[str], Awaitable[Row]],
    pause: Callable[[], Awaitable[None]],
    after: Callable[[Row], Awaitable[None]],
) -> None:
    """One after the other, until each question has a result or was asked MAX_ATTEMPTS times.

    `after` gets the line of each request once it is safe in the journal."""
    while open_ := journal.next_round(ids):
        if journal.attempts(open_[0]):
            await pause()
        for id_ in open_:
            line = await ask(id_)
            journal.add(line)
            if outcome(line) is Outcome.BROKEN:
                raise Interrupted(line["reason"])
            await after(line)


def begin(notes: Path, journal: Path, frozen: str, release: str, now: str) -> Row:
    """The notes of the run: new ones, or those of a run that was interrupted."""
    if not notes.exists():
        if journal.exists():
            raise Refused(f"有 {journal.name}，却没有 {notes.name}：不能当成没有跑过")
        state: Row = {"frozen": frozen, "release": release, "started": [], "finished": None}
        journal.parent.mkdir(parents=True, exist_ok=True)
        journal.touch()
    else:
        state = json.loads(notes.read_text(encoding="utf-8"))
        if state["finished"]:
            raise Refused(f"已经在 {state['finished']} 跑完了，不能再跑")
        if state["frozen"] != frozen:
            raise Refused("冻结清单和开跑的时候不一样")
        if not journal.exists():
            raise Refused(f"跑过，但 {journal.name} 不见了")
    state["started"].append(now)
    save(notes, state)
    return state


def save(path: Path, value: Row) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(value, ensure_ascii=False, indent=1) + "\n"
    path.write_text(text, encoding="utf-8", newline="\n")
