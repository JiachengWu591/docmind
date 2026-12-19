"""The daily numbers of real use: what may be published, and what the README makes of them."""

import copy
import json
import shutil
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

import verify
from evalset import ops

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "eval/tools"))

import export_ops  # type: ignore[import-not-found]  # noqa: E402


def part(**change: Any) -> ops.Row:
    usual: ops.Row = {
        "questions": 10,
        "answered": 7,
        "not_in_documents": 1,
        "asked_back": 1,
        "errors": {"NO_ANSWER": 1, "DAILY_LIMIT": 2},
        "p50": 1.1,
        "p95": 3.0,
        "within_8s": 9,
        "cost_cny": 0.1,
    }
    return usual | change


def day(number: int, others: ops.Row | None = None, **me: Any) -> ops.Row:
    return {"day": f"2027-01-{number:02}", "me": part(**me), "others": others or {"people": 0}}


def test_rows_that_may_be_published() -> None:
    nothing: ops.Row = {"questions": 0, "answered": 0, "not_in_documents": 0, "asked_back": 0}
    nothing |= {"errors": {}, "p50": None, "p95": None, "within_8s": 0, "cost_cny": 0.0}
    rows = [
        day(1),
        day(2, others={"people": "1-2"}),
        day(4, others={"people": 3, **part()}),
        day(5, others={"people": "unknown"}, **nothing),
    ]
    assert ops.problems(rows) == []
    assert ops.parse("".join(f"{ops.line(row)}\n" for row in rows)) == rows


def set_in(path: str, value: object) -> Callable[[list[ops.Row]], None]:
    def change(rows: list[ops.Row]) -> None:
        here: Any = rows[0]
        *way, last = path.split(".")
        for step in way:
            here = here[step]
        here[last] = value

    return change


@pytest.mark.parametrize(
    "spoil",
    [
        # Words have no place to hide in.
        set_in("question", "青藤工作室的餐费补贴是多少？"),
        set_in("me.user", "somebody@example.com"),
        set_in("me.answered", "seven"),
        set_in("me.errors", {"青藤工作室.pdf": 1}),
        set_in("me.errors", {"NO_ANSWER": "somebody@example.com"}),
        set_in("me.p50", "fast"),
        set_in("day", "yesterday"),
        set_in("others.people", "somebody"),
        # One or two others.
        set_in("others", {"people": 2, **part()}),
        set_in("others", {"people": "1-2", "questions": 4}),
        set_in("others", {"people": 1}),
        # Numbers that cannot be.
        set_in("me.questions", 11),
        set_in("me.within_8s", 10),
        set_in("me.p50", None),
        set_in("me.cost_cny", -1),
        set_in("me.answered", True),
        # One line for each day, in order.
        lambda rows: rows.append(copy.deepcopy(rows[-1])),
        lambda rows: rows.reverse(),
    ],
)
def test_rows_that_may_not(spoil: Callable[[list[ops.Row]], None]) -> None:
    rows = [day(1), day(2)]
    assert ops.problems(rows) == []
    spoil(rows)
    assert ops.problems(rows)


def test_the_readme_says_none_yet_and_not_zero() -> None:
    [said] = ops.readme([])
    assert "**none yet**" in said and "0" not in said
    assert (
        said in (REPO / "README.md").read_text(encoding="utf-8")
        or (REPO / "eval/rows" / ops.FILE).exists()
    )


def test_what_the_readme_says_about_use() -> None:
    rows = [
        day(1),
        day(2, p50=2.0, p95=9.0, within_8s=8, errors={"NO_ANSWER": 1}),
        day(3, others={"people": "1-2"}),
        day(4, others={"people": 4, **part()}),
    ]
    said = "\n".join(ops.readme(rows))
    assert "2027-01-01 to 2027-01-04" in said
    assert "The author: 40 questions on 4 days; 4 times it said" in said
    assert "35 of 36 answers came within 8 s (97.2%)" in said
    assert "the median of a day was 1.1 to 2.0 s, its 95th percentile 3.0 to 9.0 s" in said
    assert "¥0.40 in all, ¥0.010 a question. Errors: DAILY_LIMIT 6, NO_ANSWER 4." in said
    assert "at least three of them asked something: 10 questions on 1 day;" in said
    assert "On 1 day one or two others asked something" in said


# --- verify.py and the export ---------------------------------------------------------------------


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    for name in ("eval/rows", "eval/locks", "docs/reports"):
        shutil.copytree(REPO / name, tmp_path / name)
    files = ["README.md", "eval/METRICS.md", "backend/answer/whole.py"]
    files += ["eval/public_demo/qa.jsonl", "eval/public_demo/refusal.jsonl"]
    for name in files:
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(REPO / name, tmp_path / name)
    return tmp_path


def write(repo: Path, rows: list[ops.Row]) -> None:
    path = repo / "eval/rows" / ops.FILE
    path.parent.mkdir(exist_ok=True)
    path.write_text("".join(f"{ops.line(row)}\n" for row in rows), encoding="utf-8")


def test_verify_looks_at_them(repo: Path) -> None:
    write(repo, [day(1), day(2)])
    assert any("README.md" in problem for problem in verify.check(repo))
    verify.write(repo)
    assert verify.check(repo) == []
    assert "20 questions on 2 days" in (repo / "README.md").read_text(encoding="utf-8")
    write(repo, [day(1) | {"note": "somebody@example.com"}, day(2)])
    assert any("第 1 行" in problem for problem in verify.check(repo))
    write(repo, [day(1), day(2)])
    (repo / "eval/rows/ops/questions.txt").write_text("x", encoding="utf-8")
    assert any("questions.txt" in problem for problem in verify.check(repo))


def test_the_export_shows_asks_and_then_writes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "ops" / "daily.jsonl"
    said = [day(2), day(3)]
    monkeypatch.setattr(sys, "argv", ["export_ops.py", "--file", str(path)])
    monkeypatch.setattr(export_ops, "running", lambda _: "\n".join(map(json.dumps, said)))
    monkeypatch.setattr("builtins.input", lambda _: "no")
    assert export_ops.main() == 1 and not path.exists()
    assert ops.line(day(3)) in capsys.readouterr().out, "all of it is shown before"
    monkeypatch.setattr("builtins.input", lambda _: " yes ")
    assert export_ops.main() == 0
    assert ops.parse(path.read_text(encoding="utf-8")) == said
    # A day that was published stays as it was, whatever the database says later.
    said[0]["me"]["cost_cny"] = 5.0
    said.append(day(4))
    assert export_ops.main() == 0
    assert ops.parse(path.read_text(encoding="utf-8")) == [day(2), day(3), day(4)]
    monkeypatch.setattr("builtins.input", lambda _: pytest.fail("nothing to ask"))
    assert export_ops.main() == 0
    said.append(day(5) | {"who": "somebody"})
    with pytest.raises(SystemExit, match="不符合约定"):
        export_ops.main()
