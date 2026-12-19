"""What came out of the public demo set (eval/METRICS.md section 22). Everything about it is in the
repository: the documents, the questions, the answers, and what the judge said."""

import json
from pathlib import Path
from typing import Any

from evalset.answer_metrics import Share, share

Row = dict[str, Any]
ASKED, JUDGED = "p5/public-demo.jsonl", "p5/public-demo-judged.jsonl"
NOTES = "p5/public-demo.run.json"
SET = Path("eval/public_demo")


def lines(path: Path) -> list[Row]:
    return [json.loads(text) for text in path.read_text(encoding="utf-8").splitlines() if text]


def questions(repo: Path) -> list[Row]:
    return [row for name in ("qa", "refusal") for row in lines(repo / SET / f"{name}.jsonl")]


def on_a_marked_page(question: Row, asked: Row) -> bool:
    """Whether one of the cited places is on a page that was marked as having the answer."""
    marked = {(place["doc"], place["page"]) for place in question["evidence"]}
    return any(
        (source["doc"], page) in marked for source in asked["sources"] for page in source["pages"]
    )


def results(repo: Path, asked: list[Row], judged: list[Row]) -> dict[str, Share]:
    verdicts = {row["question_id"]: row for row in judged}
    known = {row["id"]: row for row in questions(repo)}
    answerable = [row for row in asked if "evidence" in known[row["id"]]]
    rest = [row for row in asked if "evidence" not in known[row["id"]]]
    given = [row for row in answerable if row["answered"]]
    return {
        "right": share(verdicts[row["id"]]["verdict"] == "right" for row in answerable),
        "partly": share(verdicts[row["id"]]["verdict"] == "partial" for row in answerable),
        "supported": share(bool(verdicts[row["id"]]["support"]) for row in given),
        "marked": share(on_a_marked_page(known[row["id"]], row) for row in given),
        "refused": share(verdicts[row["id"]]["verdict"] == "right" for row in rest),
    }


def problems(repo: Path, asked: list[Row], judged: list[Row]) -> list[str]:
    ids = [row["id"] for row in questions(repo)]
    found = []
    if [row["id"] for row in asked] != ids:
        found.append("题目和公开演示集对不上")
    if sorted(row["question_id"] for row in judged) != sorted(ids):
        found.append("判定和题目对不上")
    if any(row["verdict"] not in ("right", "partial", "wrong") for row in judged):
        found.append("有看不懂的判定")
    return found


def table(repo: Path, asked: list[Row], judged: list[Row]) -> list[str]:
    """For the report: each question, and what became of it."""
    said = {"right": "对", "partial": "部分对", "wrong": "错"}
    verdicts = {row["question_id"]: row for row in judged}
    known = {row["id"]: row for row in questions(repo)}
    out = ["| 题 | 判定 | 出处支持 | 出处里有标注的页 | 秒 |", "|---|---|---|---|---|"]
    for row in asked:
        verdict, question = verdicts[row["id"]], known[row["id"]]
        cited = "–" if not row["answered"] else "是" if verdict["support"] else "否"
        marked = (
            "–"
            if not row["answered"] or "evidence" not in question
            else "是"
            if on_a_marked_page(question, row)
            else "否"
        )
        out.append(
            f"| {row['id']} | {said[verdict['verdict']]} | {cited} | {marked}"
            f" | {row['seconds']:.1f} |"
        )
    return out


def readme(repo: Path, asked: list[Row], judged: list[Row]) -> list[str]:
    found = results(repo, asked, judged)
    right, refused, supported = found["right"], found["refused"], found["supported"]
    low, high = right.interval
    partly = f", {found['partly'].part} more in part" if found["partly"].part else ""
    return [
        "**The public demo set**, which anybody can run again: four openly licensed documents,"
        f" {right.whole} questions they answer and {refused.whole} they do not, asked once with the"
        f" settings of a new installation. {right.part} of {right.whole} answered right{partly}"
        f" (95% CI {low:.0%}–{high:.0%}), {refused.part} of {refused.whole} right about what is"
        f" not in the documents, and {supported.part} of the {supported.whole} answers supported by"
        " the pages they cite. Judged by Claude and not by a person, but the questions, the answers"
        " and the verdicts are all in [eval/rows/p5](eval/rows/p5), so judge for yourself. How to"
        " run it: [eval/tools/ask_public_demo.py](eval/tools/ask_public_demo.py).",
    ]
