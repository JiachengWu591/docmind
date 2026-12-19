"""verify.py on the real rows and reports, and on copies with one thing changed."""

from __future__ import annotations

import json
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

import verify
from evalset.answer_metrics import TYPES, summary
from evalset.frozen import digest

REPORTS = [verify.P2, verify.P3, verify.P4, verify.P5]
NEEDED = ["eval/rows", "eval/locks", "eval/METRICS.md", "README.md", verify.STEP, *REPORTS]
NEEDED += ["eval/public_demo/qa.jsonl", "eval/public_demo/refusal.jsonl"]
Row = dict[str, Any]


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    for name in NEEDED:
        source, target = verify.REPO / name, tmp_path / name
        target.parent.mkdir(parents=True, exist_ok=True)
        if source.is_dir():
            shutil.copytree(source, target)
        else:
            shutil.copy(source, target)
    return tmp_path


def test_the_repository_fits_together() -> None:
    assert verify.check(verify.REPO) == []


def test_every_table_of_the_reports_is_made() -> None:
    tables = verify.all_tables(verify.Rows(verify.REPO))
    assert len({table.title for table in tables}) == len(tables) >= 14
    assert all(len(table.lines) >= 2 for table in tables)


def change(path: Path, old: str, new: str) -> None:
    text = path.read_text(encoding="utf-8")
    assert old in text
    path.write_text(text.replace(old, new, 1), encoding="utf-8", newline="\n")


def replace(name: str, old: str, new: str) -> Callable[[Path], None]:
    return lambda repo: change(repo / name, old, new)


def remove_last_row(repo: Path) -> None:
    path = repo / "eval/rows/p3/refusal.jsonl"
    rows = path.read_text(encoding="utf-8").splitlines()
    path.write_text("\n".join(rows[:-1]) + "\n", encoding="utf-8", newline="\n")


@pytest.mark.parametrize(
    ("damage", "complaint"),
    [
        (
            replace("eval/rows/p3/answers-2.jsonl", '"partial"', '"right"'),
            "answers-2.jsonl：被改过",
        ),
        (replace("eval/rows/p2/ocr.jsonl", '"deleted": 0', '"deleted": 1'), "ocr.jsonl：被改过"),
        (remove_last_row, "refusal.jsonl：被改过"),
        (lambda repo: (repo / "eval/rows/p3/trial.jsonl").unlink(), "文件没有了"),
        (lambda repo: (repo / "eval/rows/p3/new.jsonl").write_text("{}\n"), "清单里没有"),
        (replace("eval/METRICS.md", "至少要差 6 道", "至少要差 5 道"), "几节被改过"),
        (replace("eval/METRICS.md", "净多 **3 道或以上**", "净多 **2 道或以上**"), "几节被改过"),
        (replace(verify.P3, "| 部分对 | 7 | 7 | 5 |", "| 部分对 | 7 | 7 | 4 |"), "没有这一行"),
        (replace(verify.P2, "**67.2%** | 25 |", "**76.2%** | 25 |"), "没有这一行"),
        (replace("README.md", "**28.5%**", "**5.0%**"), "README.md：数字"),
        (replace("README.md", "**92.5%**", "**96.2%**"), "README.md：数字"),
        (replace("README.md", "102 of 106", "98 of 106"), "README.md：数字"),
        (replace(verify.P3, "| 98/102 | 0.00 |", "| 98/102 | 0.80 |"), "没有这一行"),
        (replace("eval/rows/p3/answers-3.jsonl", '"partial"', '"right"'), "被改过"),
        (replace("README.md", verify.START, ""), "README.md：找不到"),
        (replace(verify.STEP, "DOC AC", "DOC AD"), "在 test 上查过影响以后改过"),
        (replace("eval/rows/p5/test-route.json", ": 130", ": 129"), "题数和锁文件对不上"),
        (
            replace("eval/rows/p5/walk.jsonl", '"which": false', '"which": true'),
            "walk.jsonl：被改过",
        ),
        (
            replace("README.md", "14 of 16 answered right", "16 of 16 answered right"),
            "README.md：数字",
        ),
        (
            replace("eval/rows/p5/public-demo-judged.jsonl", '"wrong"', '"right"'),
            "public-demo-judged.jsonl：和记的不一样",
        ),
    ],
)
def test_a_change_is_noticed(repo: Path, damage: Callable[[Path], object], complaint: str) -> None:
    assert verify.check(repo) == []
    damage(repo)
    assert any(complaint in problem for problem in verify.check(repo))


def test_taking_changed_rows_as_they_are_does_not_hide_them(repo: Path) -> None:
    """Somebody who also renews the list is stopped by the notes of the run and by the reports."""
    change(repo / "eval/rows/p3/answers-2.jsonl", '"partial"', '"right"')
    verify.write(repo)
    problems = "\n".join(verify.check(repo))
    assert "和 answers.run.json 记的不一样" in problems
    assert "没有这一行" in problems


def test_a_verdict_must_follow_from_the_points(repo: Path) -> None:
    change(repo / "eval/rows/p5/overview.jsonl", '"verdict": "partial"', '"verdict": "right"')
    verify.write(repo)
    problems = "\n".join(verify.check(repo))
    assert "有判定和要点对不上" in problems
    assert "和 overview.run.json 记的不一样" in problems


def test_a_question_left_out_is_noticed_even_so(repo: Path) -> None:
    remove_last_row(repo)
    verify.write(repo)
    assert any("题目和锁文件对不上" in problem for problem in verify.check(repo))


def test_a_new_section_of_metrics_is_allowed(repo: Path) -> None:
    path = repo / "eval/METRICS.md"
    path.write_text(path.read_text(encoding="utf-8") + "\n## 99. 新的一节\n", encoding="utf-8")
    assert verify.check_definition(repo) == []


# --- The test set, on made-up rows ----------------------------------------------------------------


def made_up(repo: Path, judged: bool) -> None:
    """Rows as `measure_answers.py score` writes them for round 3: of 10 questions with an answer
    8 are right, one half right, one thrown away; every fourth refusal is an invented answer."""
    split = json.loads((repo / "eval/locks/private.json").read_text(encoding="utf-8"))["split"]
    ids = [id_ for f in ("qa.jsonl", "refusal.jsonl") for id_ in split["files"][f]["test"]]
    rows, complete = [], []
    for n, id_ in enumerate(ids):
        qa = id_.startswith("qa")
        row: Row = {"id": id_, "arm": "test", "kind": "qa" if qa else "refusal"}
        row |= {"type": TYPES[n % 6] if qa else "near_miss", "lang": "zh" if n % 2 else "en"}
        row |= {"top": 0.6, "input_tokens": 5000}
        if qa:
            row |= {"hit": True, "first_hit": 7 if n % 10 == 1 else 1, "has_answer": n % 3 > 0}
        if row["type"] == "multi":
            row |= {"places": 2, "places_given": 1 + n % 4 // 2}
        thrown_away = qa and n % 10 == 9
        status = "rejected" if thrown_away else "answered" if qa or n % 4 == 0 else "not_found"
        more: Row = {"status": status, "reason": "", "cited": 1, "output_tokens": 40}
        more |= {"seconds": 0.5, "total_seconds": 1 + n / 100, "at": ""}
        wrong = thrown_away or (not qa and n % 4 == 0)
        first = {"verdict": "right", "support": True if status == "answered" else None}
        if qa and n % 10 == 8:
            first["verdict"] = "partial"
        if wrong:
            first = {"verdict": "wrong", "support": None if thrown_away else False}
        more |= first if thrown_away else first | {"first": first, "rater": first}
        if n == 0:  # the owner changed this one after a second look
            more |= {"verdict": "wrong", "rater": {"verdict": "wrong", "support": True}}
        complete.append(row | more)
        hidden = not judged and not thrown_away
        rows.append(row | ({"withheld": True} if hidden else more))
    text = "".join(json.dumps(row) + "\n" for row in rows)
    (repo / "eval/rows/p3/answers-3.jsonl").write_text(text, encoding="utf-8", newline="\n")
    frozen = repo / "eval/locks/p3_test.json"
    frozen.write_text("{}\n", encoding="utf-8", newline="\n")
    notes = {"frozen": digest(frozen.read_bytes())} | summary(complete)
    path = repo / "eval/rows/p3/answers-3.run.json"
    path.write_text(json.dumps(notes) + "\n", encoding="utf-8", newline="\n")


def new_tables(repo: Path) -> dict[str, list[str]]:
    tables = verify.all_tables(verify.Rows(repo))
    return {table.title: table.lines for table in tables if table.title.startswith("§3 test")}


def test_before_the_owner_has_judged(repo: Path) -> None:
    made_up(repo, judged=False)
    verify.write(repo)
    tables = new_tables(repo)
    assert list(tables) == ["§3 test：不用判就知道的"]
    [lines] = tables.values()
    assert "| Recall@5 | 95/106，89.6%（82.4%–94.1%） | ≥ 85% | 过了 |" in lines
    assert "| 提问到答案，p95 | 2.23 秒 | ≤ 8 秒 | 过了 |" in lines
    assert "| 没有给出回答的题 | 丢弃 10，报错 0 | 没有 | – |" in lines
    readme = (repo / "README.md").read_text(encoding="utf-8")
    assert readme.count("not measured yet") == 6, "nothing of the test set before that"
    # The report does not have the new table yet, and nothing else is wrong.
    assert all("§3 test" in problem for problem in verify.check(repo))


def test_after_the_owner_has_judged(repo: Path) -> None:
    made_up(repo, judged=True)
    verify.write(repo)
    tables = new_tables(repo)
    assert len(tables) == 7
    lines = tables["§3 test：判完才知道的"]
    # 106 questions: 10 thrown away, 10 half right, one changed to wrong afterwards.
    assert (
        "| 答案正确率 | 86/106，81.1%（72.6%–87.4%） | 85/106，80.2%（71.6%–86.7%） |" in lines[1]
    )
    assert lines[1].endswith("| ≥ 80% | 过了 |")
    assert "| 引用准确率 | 96/96，" in lines[2]
    assert "18/24，75.0%" in lines[3] and lines[3].endswith("| ≥ 80% | 没过 |")
    # Thrown away: n = 9, 19 … 99. Half right: n = 8, 18 … 98. The type is n % 6, `multi` is 5.
    bad = {text.split(" | ")[0][2:]: text for text in tables["§3 test：没答对的题"]}
    assert bad["给了回答，错"].endswith(" | 0 | 1（qa-001） | 1 |")
    assert bad["给了回答，部分对"].endswith(" | 10 |")
    assert bad["被出处检查丢弃"].endswith(" | 10 |")
    assert "说资料里没有" not in bad
    assert bad["合计"].endswith(" | 21 |")
    lines = tables["§3 test：再看以后改了的题"]
    assert lines[1:] == ["| qa-001 | fact | 对，支持 | 错，支持 | 错，支持 |"]
    lines = tables["§3 test：两边的一致程度"]
    assert lines[1].startswith("| 问答题，对 / 不是对 | 95/96 | 0.9")
    readme = (repo / "README.md").read_text(encoding="utf-8")
    assert "not measured yet" not in readme
    assert "**80.2%** (85 of 106, 95% CI 71.6%–86.7%) | met |" in readme
    assert "**75.0%** (18 of 24," in readme and "**not met** |" in readme
    assert "**¥0.010** | met |" in readme
    assert "judged 120 of the 130 answers" in readme and "10 dropped by the check" in readme
    assert "found 86 of 106 right, and 96 of 96 supported" in readme
    assert "in 95 of 96, Cohen's κ 0.9" in readme
    assert "changed 1, all of them to what Claude had said" in readme
    assert "Of the 18 right about what is not in the documents, 18 just say so" in readme


def test_what_the_owner_wrote_is_not_what_the_system_did(repo: Path) -> None:
    """On test the owner called three answers half right that only said "not in the documents".
    They are counted by what the system did, and left as they were written."""
    made_up(repo, judged=True)
    change(
        repo / "eval/rows/p3/answers-3.jsonl",
        '"status": "answered", "reason": "", "cited": 1, "output_tokens": 40, "seconds": 0.5, '
        '"total_seconds": 1.08, "at": "", "verdict": "partial"',
        '"status": "not_found", "reason": "", "cited": 1, "output_tokens": 40, "seconds": 0.5, '
        '"total_seconds": 1.08, "at": "", "verdict": "partial"',
    )
    lines = {text.split(" | ")[0][2:]: text for text in new_tables(repo)["§3 test：没答对的题"]}
    assert lines["说资料里没有"].endswith(" | 1 |")
    assert lines["给了回答，部分对"].endswith(" | 9 |")
    assert lines["合计"].endswith(" | 21 |")


def test_rows_that_do_not_fit_the_sums_of_the_run(repo: Path) -> None:
    """Before the rows could be shown, the run wrote down what they cost and how long they took."""
    made_up(repo, judged=True)
    assert verify.check_summary(repo) == []
    change(repo / "eval/rows/p3/answers-3.jsonl", '"total_seconds": 2.23', '"total_seconds": 1.23')
    verify.write(repo)  # somebody who also renews the list
    found = [
        problem for problem in verify.check(repo) if "answers-3.run.json 记的不一样" in problem
    ]
    assert len(found) == 1 and "total_seconds" in found[0]


def test_rows_of_another_freeze(repo: Path) -> None:
    made_up(repo, judged=True)
    (repo / "eval/locks/p3_test.json").write_text('{"files": {}}\n', encoding="utf-8")
    assert any("不是 test 开跑时的那一份" in problem for problem in verify.check_definition(repo))
