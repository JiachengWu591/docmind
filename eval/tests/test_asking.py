"""A run over all questions that breaks in every way, see eval/METRICS.md section 13."""

from __future__ import annotations

import asyncio
import json
from collections import Counter
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

from evalset.asking import Interrupted, Journal, Outcome, Refused, ask_all, begin, outcome, save

OK = {"status": 200, "body": {"answered": True}, "reason": ""}
NOT_THERE = {"status": 200, "body": {"answered": False}, "reason": ""}
REJECTED = {"status": 502, "body": {"detail": "ANSWER_REJECTED"}, "reason": "ANSWER_REJECTED"}
NO_ANSWER = {"status": 502, "body": {"detail": "NO_ANSWER"}, "reason": "NO_ANSWER"}
NO_SEARCH = {"status": 503, "body": {"detail": "SEARCH_UNAVAILABLE"}, "reason": "SEARCH"}
NO_CONNECTION = {"status": None, "body": None, "reason": "ConnectError"}
IDS = ["qa-1", "qa-2", "qa-3"]


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        (OK, Outcome.RESULT),
        (NOT_THERE, Outcome.RESULT),
        (REJECTED, Outcome.RESULT),  # counts as wrong, and is not asked again
        (NO_ANSWER, Outcome.NO_ANSWER),
        (NO_SEARCH, Outcome.BROKEN),
        (NO_CONNECTION, Outcome.BROKEN),
        ({"status": 503, "body": {"detail": "BUDGET_EXHAUSTED"}}, Outcome.BROKEN),
        ({"status": 404, "body": {"detail": "SPACE_NOT_FOUND"}}, Outcome.BROKEN),
        # The application itself fails at this question, or does not take it.
        ({"status": 500, "body": None}, Outcome.NO_ANSWER),
        ({"status": 422, "body": {"detail": [{"input": "a question"}]}}, Outcome.NO_ANSWER),
        ({"status": 502, "body": None}, Outcome.BROKEN),  # from something in between
    ],
)
def test_outcome(line: dict[str, Any], expected: Outcome) -> None:
    assert outcome(line) is expected


class Run:
    """Answers as told, one after the other for each question, and keeps count."""

    def __init__(self, path: Path, **answers: Sequence[dict[str, Any]]) -> None:
        self.path = path
        self.answers = {id_.replace("_", "-"): list(a) for id_, a in answers.items()}
        self.asked: list[str] = []
        self.after: list[str] = []
        self.pauses = 0

    def go(self) -> Journal:
        journal = Journal(self.path)

        async def ask(id_: str) -> dict[str, Any]:
            self.asked.append(id_)
            return {"id": id_, "at": "now"} | self.answers[id_].pop(0)

        async def pause() -> None:
            self.pauses += 1

        async def after(line: dict[str, Any]) -> None:
            assert json.loads(self.path.read_text(encoding="utf-8").splitlines()[-1]) == line
            self.after.append(line["id"])

        asyncio.run(ask_all(IDS, journal, ask, pause, after))
        return journal


def test_everything_is_asked_once(tmp_path: Path) -> None:
    run = Run(tmp_path / "j", qa_1=[OK], qa_2=[NOT_THERE], qa_3=[REJECTED])
    journal = run.go()
    assert run.asked == run.after == IDS
    assert run.pauses == 0
    assert all(journal.result(id_) for id_ in IDS)
    # Once more: nothing is asked.
    assert run.go().lines == journal.lines
    assert run.asked == IDS


def test_without_an_answer_it_is_asked_again_after_the_others(tmp_path: Path) -> None:
    run = Run(tmp_path / "j", qa_1=[NO_ANSWER, OK], qa_2=[OK], qa_3=[NO_ANSWER] * 3 + [OK])
    journal = run.go()
    assert run.asked == [*IDS, "qa-1", "qa-3", "qa-3"], "three times at most"
    assert run.pauses == 2
    assert journal.result("qa-1") is not None
    assert journal.result("qa-3") is None
    run.go()
    assert run.asked.count("qa-3") == 3, "nor by starting again"


@pytest.mark.parametrize("trouble", [NO_SEARCH, NO_CONNECTION])
def test_a_break(tmp_path: Path, trouble: dict[str, Any]) -> None:
    run = Run(tmp_path / "j", qa_1=[OK], qa_2=[trouble, trouble, trouble, trouble, OK], qa_3=[OK])
    for _ in range(4):
        with pytest.raises(Interrupted):
            run.go()
    journal = run.go()
    assert Counter(run.asked) == {"qa-1": 1, "qa-2": 5, "qa-3": 1}
    assert run.after == IDS, "nothing is counted for a request that came to nothing"
    assert [item["reason"] for item in journal.breaks()] == [trouble["reason"]] * 4


def test_a_process_that_died_while_writing(tmp_path: Path) -> None:
    path = tmp_path / "j"
    Run(path, qa_1=[OK], qa_2=[NO_ANSWER, OK], qa_3=[OK]).go()
    lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    for kept, rest in ((2, '{"id": "qa-3", "sta'), (0, '{"id"'), (3, "")):
        path.write_text("".join(lines[:kept]) + rest, encoding="utf-8", newline="\n")
        journal = Journal(path)
        assert len(journal.lines) == kept
        journal.add({"id": "qa-9"} | OK)
        assert len(Journal(path).lines) == kept + 1


def test_two_results_are_an_error(tmp_path: Path) -> None:
    journal = Journal(tmp_path / "j")
    for _ in range(2):
        journal.add({"id": "qa-1"} | OK)
    with pytest.raises(ValueError, match="more than one"):
        journal.result("qa-1")


def test_what_was_used_stands_next_to_the_result(tmp_path: Path) -> None:
    journal = Journal(tmp_path / "j")
    journal.add({"id": "qa-1"} | OK)
    assert journal.usage("qa-1") is None
    journal.add({"id": "qa-1", "usage": {"input_tokens": 5}})
    assert Journal(tmp_path / "j").usage("qa-1") == {"input_tokens": 5}
    assert journal.result("qa-1") is not None and journal.attempts("qa-1") == 0


def test_a_run_happens_once(tmp_path: Path) -> None:
    notes, journal = tmp_path / "a" / "notes", tmp_path / "a" / "journal"
    state = begin(notes, journal, "hash", "the owner", "t1")
    assert (state["started"], state["finished"]) == (["t1"], None)
    # It broke off: going on is allowed, with the same files only.
    assert begin(notes, journal, "hash", "", "t2")["started"] == ["t1", "t2"]
    assert json.loads(notes.read_text(encoding="utf-8"))["release"] == "the owner"
    with pytest.raises(Refused, match="冻结清单"):
        begin(notes, journal, "other", "", "t3")
    state = json.loads(notes.read_text(encoding="utf-8"))
    save(notes, state | {"finished": "t4"})
    with pytest.raises(Refused, match="跑完了"):
        begin(notes, journal, "hash", "", "t5")


def test_deleting_a_file_does_not_allow_another_run(tmp_path: Path) -> None:
    notes, journal = tmp_path / "notes", tmp_path / "journal"
    begin(notes, journal, "hash", "", "t1")
    journal.unlink()
    with pytest.raises(Refused, match="不见了"):
        begin(notes, journal, "hash", "", "t2")
    notes.unlink()
    journal.touch()
    with pytest.raises(Refused, match="不能当成没有跑过"):
        begin(notes, journal, "hash", "", "t2")
