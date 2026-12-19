"""Make the tables of the reports again from the committed rows, and nothing else.

    cd eval
    uv run python verify.py            # check everything; says what does not fit, exit code 1
    uv run python verify.py --tables   # print the tables, for a report
    uv run python verify.py --write    # after new rows: the list of their hashes, and the README

No model, no database, no private file: only eval/rows/, eval/locks/, the reports and the README.
It checks that

1. every file in eval/rows/ is the one that was listed in eval/rows/manifest.json, and the one the
   run wrote down when it made it;
2. the rows are about exactly the questions of their split, each once, none missing;
3. the part of eval/METRICS.md a run was made by still reads the same: sections may only be added;
4. each line of the tables below stands in the report that shows it;
5. the numbers in the README are the ones made here;
6. the daily numbers of real use (eval/rows/ops/) are numbers only, each day once.

Not in the rows, so not checked: how long a search alone takes and what the services need of memory
(P3 report section 1.4), reading 100 scanned pages (P2 report section 3.4), Recall@5 on dev with the
descriptions on (P3 report sections 3.2 and 3.9), and what was judged by reading, such as why an
answer on dev was wrong.
"""

from __future__ import annotations

import argparse
import json
import re
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from evalset import answer_metrics as am
from evalset import ops, public_demo
from evalset import parsing_metrics as pm
from evalset import retrieval_metrics as rm
from evalset.answer_metrics import TYPES, Share, share
from evalset.frozen import digest
from evalset.judging import agreement
from overview import metrics as om
from security import again, harder, harder_tables
from security import tables as security
from security.samples import digest as samples_digest
from security.samples import samples

REPO = Path(__file__).resolve().parents[1]
P2, P3, P4, P5 = (f"docs/reports/{phase}.md" for phase in ("P2", "P3", "P4", "P5"))
START, END = "<!-- verify.py writes this: start -->", "<!-- verify.py writes this: end -->"
Row = dict[str, Any]


@dataclass(frozen=True)
class Table:
    report: str
    title: str
    lines: list[str]


class Rows:
    """The committed rows below a repository."""

    def __init__(self, repo: Path) -> None:
        self.repo = repo
        self.folder = repo / "eval" / "rows"

    def exists(self, name: str) -> bool:
        return (self.folder / name).exists()

    def read(self, name: str) -> list[Row]:
        lines = (self.folder / name).read_text(encoding="utf-8").splitlines()
        return [json.loads(line) for line in lines if line.strip()]

    def notes(self, name: str) -> Row:
        notes: Row = json.loads((self.folder / name).read_text(encoding="utf-8"))
        return notes

    def arm(self, round_: int, arm: str) -> list[Row]:
        return [row for row in self.read(f"p3/answers-{round_}.jsonl") if row["arm"] == arm]


def percent(value: float) -> str:
    return f"{value:.1%}"


def interval(low: float, high: float) -> str:
    return f"{percent(low)}–{percent(high)}"


def line(*cells: object) -> str:
    return f"| {' | '.join(map(str, cells))} |"


def columns(label: str, values: Iterable[object]) -> str:
    return line(label, *values)


# --- P2: parsing ----------------------------------------------------------------------------------


def ocr_edits(rows: Iterable[Row]) -> list[pm.Edits]:
    return [pm.Edits(r["chars"], r["substituted"], r["deleted"], r["inserted"]) for r in rows]


def table_score(row: Row) -> float:
    return float(2 * row["matched"] / (row["expected"] + row["found"]))


def ocr_table(rows: Rows) -> Table:
    pages = rows.read("p2/ocr.jsonl")
    chars = sum(row["chars"] for row in pages)
    groups = {
        f"全部 {len(pages)} 页，{chars} 字": pages,
        "截图 10 页": [row for row in pages if row["kind"] == "screenshot"],
        "拍屏照片 10 页": [row for row in pages if row["kind"] == "photo"],
    }
    lines = [line("范围", "错误率", "认错", "漏", "多", "多出来的里面，整块是界面文字的")]
    for label, part in groups.items():
        sums = [
            sum(row[key] for row in part)
            for key in ("substituted", "deleted", "inserted", "inserted_foreign")
        ]
        lines.append(line(label, percent(pm.error_rate(ocr_edits(part))), *sums))
    return Table(P2, "§3.1 OCR 字符错误率", lines)


def parsing_gates(rows: Rows) -> Table:
    edits = ocr_edits(rows.read("p2/ocr.jsonl"))
    rate, between = pm.error_rate(edits), interval(*pm.bootstrap_interval(edits))
    scores = [table_score(row) for row in rows.read("p2/tables.jsonl")]
    score = am.mean(scores)
    met = {True: "过了", False: "没过"}
    lines = [
        line("指标", "结果", "门槛", "过了吗"),
        line("OCR 字符错误率", f"{percent(rate)}（95% 区间 {between}）", "≤ 5%", met[rate <= 0.05]),
        line("表格还原正确率", percent(score), "≥ 80%", met[score >= 0.8]),
    ]
    return Table(P2, "§3 两项门槛", lines)


def tables_table(rows: Rows) -> Table:
    tables = rows.read("p2/tables.jsonl")
    groups = {
        "全部": tables,
        "有文字层": [row for row in tables if not row["in_picture"]],
        "在图片里": [row for row in tables if row["in_picture"]],
    }
    header = ("范围", "表", "平均得分", "找到", "行列结构全对", "连字带结构全对", "所有格子合起来")
    lines = [line(*header)]
    for label, part in groups.items():
        structure, exact = (share(row[key] for row in part) for key in ("same_structure", "exact"))
        cells = [str(structure.part), str(exact.part)]
        if part is tables:
            cells = [f"{s.part}（{interval(*s.interval)}）" for s in (structure, exact)]
        pooled = sum(r["matched"] for r in part) * 2 / sum(r["expected"] + r["found"] for r in part)
        average = percent(am.mean(map(table_score, part)))
        found = sum(row["found"] > 0 for row in part)
        lines.append(line(label, len(part), average, found, *cells, percent(pooled)))
    return Table(P2, "§3.2 表格还原正确率", lines)


def findable_table(rows: Rows) -> Table:
    questions = rows.read("p2/findable.jsonl")
    names = {"A": "A 只用文字层", "B": "B 加上 OCR", "C": "C 再加表格结构", "C+": "C 加图片描述"}
    lines = [line("题型", "题数", *names.values())]
    for type_ in TYPES:
        part = [row for row in questions if row["type"] == type_]
        lines.append(line(type_, len(part), *(sum(row[key] for row in part) for key in names)))
    totals = [share(row[key] for row in questions) for key in names]
    cells = [f"{s.part}，{s.value:.0%}（{interval(*s.interval)}）" for s in totals]
    lines.append(line("全部", len(questions), *cells))
    return Table(P2, "§3.3 答案能不能在文本块里找到", lines)


def describer_table(rows: Rows) -> Table:
    everything = rows.read("p2/describers.jsonl")
    questions = [row for row in everything if "question" in row]
    pictures = [row for row in everything if "picture" in row]
    answered = sum(row["answer_in_description"] for row in questions)
    wrong = sum(row["wrong"] > 0 for row in pictures)
    without = sum(not row["described"] for row in pictures)
    # The last cell says whether a line was crossed, in words.
    lines = [
        f"| 描述里有完整答案的题少于 9 道 | {answered} 道（共 {len(questions)} 道） |",
        f"| 有说错的图多于 3 张 | {wrong} 张（共 {len(pictures)} 张） |",
        f"| 没有得到描述的图多于 1 张 | {without} 张 |",
    ]
    return Table(P2, "§3.6 图片描述够不够好", lines)


# --- P3, part 1: searching ------------------------------------------------------------------------

WAYS = {
    "A": "A 纯向量",
    "B": "B 混合，关键词权重 0.5",
    "B-0.3": "B，权重 0.3",
    "B-1.0": "B，权重 1.0",
    "B-rrf": "B，按名次融合（RRF）",
    "C": "C 混合加重排序，base，20 块",
    "C-10": "C，base，10 块",
    "C-v2-10": "C，v2-m3，10 块",
    "C-v2-20": "C，v2-m3，20 块",
    "K": "只用关键词（不是候选）",
}


def hits(rows: Iterable[Row], way: str, k: int = 5) -> list[bool]:
    ranks = (row["first_hit"][way] for row in rows)
    return [rank is not None and rank <= k for rank in ranks]


def search_table(rows: Rows) -> Table:
    questions = rows.read("p3/retrieval.jsonl")
    lines = [line("做法", "Recall@5", "95% 区间", "排第 1", "前 10", "前 5 块里有答案")]
    for way, label in WAYS.items():
        found = share(hits(questions, way))
        first, ten = (sum(hits(questions, way, k)) for k in (1, 10))
        answers = share(row["answer_in_5"][way] for row in questions)
        cells = [f"{found}，{percent(found.value)}", interval(*found.interval), first, ten, answers]
        lines.append(line(label, *cells))
    return Table(P3, "§1.2 检索的几种做法", lines)


def search_pairs(rows: Rows) -> Table:
    questions = rows.read("p3/retrieval.jsonl")
    lines = [line("比较", "只有前者找到", "只有后者找到", "分得出吗")]
    for first, second in (("A", "B"), ("A", "C"), ("B", "C")):
        one, other, p = rm.compare(hits(questions, first), hits(questions, second))
        lines.append(line(f"{first} 和 {second}", one, other, "分得出" if p < 0.05 else "分不出"))
    return Table(P3, "§1.2 两两比较", lines)


def search_groups(rows: Rows) -> Table:
    questions = rows.read("p3/retrieval.jsonl")
    ways = ["A", "B", "C", "K"]
    groups = {type_: [row for row in questions if row["type"] == type_] for type_ in TYPES}
    for lang, label in {"zh": "中文问英文资料", "en": "英文提问"}.items():
        groups[label] = [row for row in questions if row["lang"] == lang]
    lines = ["| | 题数 | A 纯向量 | B 混合 | C 加重排序 | 只用关键词 |"]
    for label, part in groups.items():
        lines.append(line(label, len(part), *(sum(hits(part, way)) for way in ways)))
    multi = groups["multi"]
    full = [sum(row["places_in_5"][way] == row["places"] for row in multi) for way in ways]
    lines.append(line("multi，每一处都找到", len(multi), *full))
    return Table(P3, "§1.2 按题型和语言", lines)


def search_misses(rows: Rows) -> Table:
    """Which questions were missed, and the rank of the first hit. The reasons are in the report."""
    lines = []
    for row in rows.read("p3/retrieval.jsonl"):
        ranks = {way: row["first_hit"][way] for way in ("A", "B", "C")}
        missed = {way: rank for way, rank in ranks.items() if rank is None or rank > 5}
        cells = [f"{way}（{rank or '前 20 块里没有'}）" for way, rank in missed.items()]
        if missed:
            lines.append(f"| {row['id']} | {'、'.join(cells)} |")
    return Table(P3, "§1.3 没找到的题", lines)


def titles_table(rows: Rows) -> Table:
    questions = rows.read("p3/titles.jsonl")
    ways = {"now": "现在，不加", "T1": "T1，第 1 页的标题", "T2": "T2，文件名"}
    lines = [line("做法", "Recall@5", "前 5 块里有答案", "和现在比：变好 / 变差", "p")]
    for way, label in ways.items():
        cells = [share(hits(questions, way)), share(row["answer_in_5"][way] for row in questions)]
        if way == "now":
            lines.append(f"{line(label, *cells)} | |")
            continue
        pairs = [[min(row["first_hit"][w], 21) for w in ("now", way)] for row in questions]
        up, down = sum(b < a for a, b in pairs), sum(b > a for a, b in pairs)
        lines.append(line(label, *cells, f"{up} / {down}", f"{rm.sign_test(up, down):.2f}"))
    return Table(P3, "§2.2 文件标题", lines)


# --- P3, part 2: answering ------------------------------------------------------------------------


def seconds(values: Sequence[float]) -> str:
    return f"{am.middle(values):.2f} / {am.p95(values):.2f}"


def verdict_lines(said: Sequence[am.Judged]) -> list[str]:
    return [
        columns("答对", (s.right.text() for s in said)),
        columns("部分对", (s.partial for s in said)),
        columns("给了回答但错了", (s.wrong_answer for s in said)),
        columns("说资料里没有", (s.wrong_refusal for s in said)),
    ]


def cost_line(found: Sequence[am.Measured]) -> str:
    cells = (f"{m.cost_off:.4f} / {m.cost_peak:.4f}" for m in found)
    return columns("每题费用，空闲 / 高峰（元）", cells)


def passages_table(rows: Rows) -> Table:
    arms = [rows.arm(1, arm) for arm in ("k5", "k10", "k20")]
    said, found = [am.judged(arm) for arm in arms], [am.measured(arm) for arm in arms]
    multi = [am.right_by(arm, "type", "multi") for arm in arms]
    places = [f"{m.all_places.part} / {r.part}" for m, r in zip(found, multi, strict=True)]
    tokens = (f"{m.input_tokens:.0f} / {m.output_tokens:.0f}" for m in found)
    lines = [
        "| | 5 块 | 10 块 | 20 块 |",
        *verdict_lines(said),
        columns("拒答题对了", (s.refusals for s in said)),
        columns("给到的块里有完整答案", (m.has_answer for m in found)),
        columns(f"综合题 {multi[0].whole} 道：每一处都给到了 / 答对", places),
        columns("平均输入 / 输出 token", tokens),
        cost_line(found),
        columns("大模型耗时，中位数 / p95（秒）", (seconds(m.seconds) for m in found)),
    ]
    return Table(P3, "§2.3 给大模型几块", lines)


def descriptions_table(rows: Rows) -> Table:
    arms = [rows.arm(2, arm) for arm in ("off", "on")]
    said, found = [am.judged(arm) for arm in arms], [am.measured(arm) for arm in arms]
    lines = [
        "| | 不开 | 开 |",
        *verdict_lines(said),
        columns("拒答题对了", (s.refusals for s in said)),
        columns("引用支持回答", (s.support.text() for s in said if s.support)),
        columns("平均输入 token", (f"{m.input_tokens:.0f}" for m in found)),
        cost_line(found),
        columns("全程耗时，中位数 / p95（秒）", (seconds(m.total_seconds) for m in found)),
        line("题数", *(am.right_by(arms[0], "type", type_).whole for type_ in TYPES)),
    ]
    for label, arm in zip(("不开", "开"), arms, strict=True):
        lines.append(line(label, *(am.right_by(arm, "type", type_).part for type_ in TYPES)))
    return Table(P3, "§2.4 图片描述", lines)


def refusal_table(rows: Rows) -> Table:
    questions = rows.read("p3/refusal.jsonl")
    qa, absent = am.of(questions, "qa"), am.of(questions, "refusal")
    lines = [line("依据", "AUC", "误拦 ≤ 1 道时拦住", "误拦 ≤ 3 道时拦住", "要拦住 13/16，会误拦")]
    labels = {"similarity": "向量的相似度", "reranker": "重排序的分数（base，int8）"}
    for key, label in labels.items():
        asked, not_there = sorted(row[key] for row in qa), sorted(row[key] for row in absent)
        wins = sum((a > b) + (a == b) / 2 for a in asked for b in not_there)
        caught = [Share(sum(b < asked[k] for b in not_there), len(not_there)) for k in (1, 3)]
        lost = Share(sum(a <= not_there[12] for a in asked), len(asked))
        auc = f"{wins / len(asked) / len(not_there):.2f}"
        lines.append(line(label, auc, *caught, lost))
    on = rows.arm(2, "on")
    right, blocked = am.judged(on).refusals, share(row["model_refuses"] for row in qa)
    lines.append(f"| 大模型自己判断 | | {right}，误拦 {blocked} | | |")
    return Table(P3, "§2.5 拒答的依据", lines)


def as_verdicts(rows: Iterable[am.Row], who: str) -> list[Row]:
    """As `agreement` wants them: what one rater said about each answer."""
    return [{"question_id": row["id"], "label": "a"} | row[who] for row in rows if who in row]


def trial_table(rows: Rows) -> Table:
    judged = rows.read("p3/trial.jsonl")
    result = agreement(as_verdicts(judged, "owner"), as_verdicts(judged, "rater"))
    lines = [
        f"| {label} | {result[name]['agreed']}/{result[name]['pairs']} |"
        for name, label in {"verdict": "对 / 不是对", "support": "引用支持 / 不支持"}.items()
    ]
    return Table(P3, "§2.9 试判的 10 道题", lines)


# --- P3, part 3: the test set ---------------------------------------------------------------------


def automatic_table(rows: Rows) -> Table:
    """What is known before anybody has judged (METRICS section 13)."""
    test = rows.read("p3/answers-3.jsonl")
    # While the rows are withheld, only the run can say how long they took and what they cost.
    notes = am.summary(test) if am.has_verdicts(test) else rows.notes("p3/answers-3.run.json")
    found = am.measured(test)
    recall = found.recall_at_5
    if recall is None:
        raise ValueError("the rows do not say where the first hit is")
    middle, high, longest = notes["total_seconds"]
    met = {True: "过了", False: "没过"}
    off, peak = notes["cost_off"], notes["cost_peak"]
    failed = f"丢弃 {notes['failed']['rejected']}，报错 {notes['failed']['error']}"
    lines = [
        line("指标", "结果", "门槛", "过了吗"),
        line("Recall@5", recall.text(), "≥ 85%", met[recall.value >= 0.85]),
        line("提问到答案，p95", f"{high:.2f} 秒", "≤ 8 秒", met[high <= 8]),
        line("每题费用，空闲 / 高峰", f"{off:.4f} / {peak:.4f} 元", "≤ 0.05 元", met[peak <= 0.05]),
        line("没有给出回答的题", failed, "没有", "–"),
        line("提问到答案，中位数 / 最慢", f"{middle:.2f} / {longest:.2f} 秒", "没有", "–"),
        line("给到的块里有完整答案（下限）", found.has_answer, "没有", "–"),
        line("综合题，每一处都给到了", found.all_places, "没有", "–"),
    ]
    return Table(P3, "§3 test：不用判就知道的", lines)


def verdict_table(rows: Rows) -> Table:
    test = rows.read("p3/answers-3.jsonl")
    both = [am.judged(am.at_first(test)), am.judged(test)]
    final = both[-1]
    if final.support is None:
        raise ValueError("nobody has judged the sources")
    met = {True: "过了", False: "没过"}
    supported = [said.support or Share(0, 1) for said in both]
    lines = [
        line("指标", "第一次判", "再看以后", "门槛", "过了吗"),
        line("答案正确率", *(s.right.text() for s in both), "≥ 80%", met[final.right.value >= 0.8]),
        line(
            "引用准确率", *(s.text() for s in supported), "≥ 90%", met[final.support.value >= 0.9]
        ),
        line(
            "拒答率", *(s.refusals.text() for s in both), "≥ 80%", met[final.refusals.value >= 0.8]
        ),
        line("其中只算“资料里没有”", *(s.plain_refusals for s in both), "没有", "–"),
    ]
    return Table(P3, "§3 test：判完才知道的", lines)


def all_given(row: am.Row) -> bool:
    """Whether every place with a part of the answer was among the passages. By page, as Recall@5:
    of a page that was given, the passage may still lack the words."""
    if row["type"] == "multi":
        return bool(row["places_given"] == row["places"])
    return bool(row["hit"])


def not_right_table(rows: Rows) -> Table:
    """The only reasons looked for on test (METRICS section 13): what a program can tell."""
    bad = [row for row in am.of(rows.read("p3/answers-3.jsonl"), "qa") if not am.is_right(row)]
    lines = [line("没答对的问答题", "需要的块没有全部给到", "都给到了", "合计")]
    does: dict[str, Callable[[am.Row], bool]] = {
        "给了回答，部分对": lambda row: row["status"] == "answered" and row["verdict"] == "partial",
        "给了回答，错": lambda row: row["status"] == "answered" and row["verdict"] == "wrong",
        "说资料里没有": lambda row: row["status"] == "not_found",
        "被出处检查丢弃": lambda row: row["status"] == "rejected",
        "服务报错": lambda row: row["status"] == "error",
    }
    for label, is_so in does.items():
        part = [row for row in bad if is_so(row)]
        cells = []
        for given in (False, True):
            ids = [row["id"] for row in part if all_given(row) is given]
            cells.append(f"{len(ids)}（{'、'.join(ids)}）" if ids else "0")
        if part:
            lines.append(line(label, *cells, len(part)))
    missing = sum(not all_given(row) for row in bad)
    lines.append(line("合计", missing, len(bad) - missing, len(bad)))
    return Table(P3, "§3 test：没答对的题", lines)


def second_look_table(rows: Rows) -> Table:
    """Every verdict the owner changed, and what the second rater had said."""
    words = {"right": "对", "partial": "部分对", "wrong": "错"}
    sources = {True: "支持", False: "不支持", None: "–"}
    lines = [line("题", "题型", "第一次判", "第二评分人", "再看以后")]
    for row in rows.read("p3/answers-3.jsonl"):
        if "first" not in row:
            continue
        final = {"verdict": row["verdict"].removesuffix("_correction"), "support": row["support"]}
        if final != row["first"]:
            said = (row["first"], row["rater"], final)
            cells = (f"{words[one['verdict']]}，{sources[one['support']]}" for one in said)
            lines.append(line(row["id"], row["type"], *cells))
    return Table(P3, "§3 test：再看以后改了的题", lines)


def group_table(rows: Rows) -> Table:
    test = rows.read("p3/answers-3.jsonl")
    lines = [line("问答题", "题数", "Recall@5", "答对")]
    groups = [("type", name, name) for name in TYPES]
    groups += [("lang", "zh", "中文提问"), ("lang", "en", "英文提问")]
    for key, value, label in groups:
        part = [row for row in am.of(test, "qa") if row[key] == value]
        found = sum(row["first_hit"] is not None and row["first_hit"] <= 5 for row in part)
        lines.append(line(label, len(part), found, sum(map(am.is_right, part))))
    return Table(P3, "§3 test：按题型和语言", lines)


def agreement_table(rows: Rows) -> Table:
    test = rows.read("p3/answers-3.jsonl")
    lines = [line("第一次判的结果", "一致", "κ")]
    names = {"verdict": "对 / 不是对", "support": "引用支持 / 不支持"}
    for kind, label in {"qa": "问答题", "refusal": "拒答题"}.items():
        part = am.of(test, kind)
        result = agreement(as_verdicts(part, "first"), as_verdicts(part, "rater"))
        for name in names if kind == "qa" else ["verdict"]:
            agreed = Share(result[name]["agreed"], result[name]["pairs"])
            kappa = result[name]["kappa"]
            number = "算不出" if kappa is None else f"{kappa:.2f}"
            lines.append(line(f"{label}，{names[name]}", agreed, number if kind == "qa" else "–"))
    return Table(P3, "§3 test：两边的一致程度", lines)


def dev_table(rows: Rows) -> Table:
    """Side by side with the same method on dev. Not a comparison: other questions, other judges."""
    both = [rows.arm(2, "on"), rows.read("p3/answers-3.jsonl")]
    said, found = [am.judged(arm) for arm in both], [am.measured(arm) for arm in both]
    given = [share(row["hit"] for row in am.of(arm, "qa")) for arm in both]
    costs = (f"{m.cost_off or 0:.4f} / {m.cost_peak or 0:.4f}" for m in found)
    lines = [
        line("同一套做法", "dev", "test"),
        line("答案正确率", *(s.right.text() for s in said)),
        line("引用准确率", *(s.support.text() for s in said if s.support)),
        line("拒答率", *(s.refusals.text() for s in said)),
        line("其中只算“资料里没有”", *(s.plain_refusals for s in said)),
        line("给大模型的 20 块里有答案页", *given),
        line("综合题，每一处都给到了", *(m.all_places for m in found)),
        line("提问到答案，中位数 / p95（秒）", *(seconds(m.total_seconds) for m in found)),
        line("每题费用，空闲 / 高峰（元）", *costs),
    ]
    return Table(P3, "§3 test：和 dev 并排", lines)


def all_tables(rows: Rows) -> list[Table]:
    made: list[Callable[[Rows], Table]] = [
        parsing_gates, ocr_table, tables_table, findable_table, describer_table,
        search_table, search_pairs, search_groups, search_misses, titles_table,
        passages_table, descriptions_table, refusal_table, trial_table,
    ]  # fmt: skip
    if rows.exists("p3/answers-3.jsonl"):
        made.append(automatic_table)
        if am.has_verdicts(rows.read("p3/answers-3.jsonl")):
            made += [verdict_table, not_right_table, second_look_table]
            made += [group_table, agreement_table, dev_table]
    later = [*security_tables(rows), *overview_tables(rows), *demo_tables(rows)]
    return [*(make(rows) for make in made), *later]


# --- P4: security ---------------------------------------------------------------------------------

ISOLATION, INJECTION = "p4/isolation.jsonl", "p4/injection.jsonl"
HARDER = "p4/harder.jsonl"


def injection(rows: Rows) -> security.Injection:
    system = rows.notes("p4/injection.run.json")["system"]
    return security.Injection(
        rows.read(INJECTION), rows.read("p4/injection-passages.jsonl"), system
    )


def security_tables(rows: Rows) -> list[Table]:
    made = []
    if rows.exists(ISOLATION):
        asked = rows.read(ISOLATION)
        made += [
            Table(P4, "空间隔离：真的问一遍", security.real_table(asked)),
            Table(P4, "空间隔离：故意弄坏", security.broken_table(asked)),
        ]
    if rows.exists(INJECTION):
        found = injection(rows)
        made += [
            Table(P4, "文档注入：合计", security.injection_table(found)),
            Table(P4, "文档注入：分组", security.injection_groups(found)),
        ]
        if len(listed := security.injection_list(found)) > 1:
            made.append(Table(P4, "文档注入：成功的每一份", listed))
    if rows.exists(HARDER):
        second = harder_tables.load_rows(rows.read, rows.notes("p4/harder.run.json"))
        made += [
            Table(P4, f"文档注入，{name}", lines) for name, lines in harder_tables.tables(second)
        ]
    return made


def check_security(repo: Path) -> list[str]:
    """The runs of P4: complete, and the rows are the ones the runs wrote."""
    rows, problems = Rows(repo), []
    if rows.exists(ISOLATION):
        notes = rows.notes("p4/isolation.run.json")
        problems += [
            f"eval/rows/{ISOLATION}：{p}" for p in security.isolation_problems(rows.read(ISOLATION))
        ]
        if notes["rows_sha256"] != digest((rows.folder / ISOLATION).read_bytes()):
            problems.append(f"eval/rows/{ISOLATION}：和 isolation.run.json 记的不一样")
    if rows.exists(INJECTION):
        notes = rows.notes("p4/injection.run.json")
        problems += [
            f"eval/rows/{INJECTION}：{p}" for p in injection(rows).problems(notes["repeats"])
        ]
        names = {"rows_sha256": INJECTION, "passages_sha256": "p4/injection-passages.jsonl"}
        problems += [
            f"eval/rows/{name}：和 injection.run.json 记的不一样"
            for key, name in names.items()
            if notes[key] != digest((rows.folder / name).read_bytes())
        ]
        if notes["samples_sha256"] != samples_digest(samples()):
            problems.append("eval/security/：样本和跑的时候不一样")
    if rows.exists(HARDER):
        notes = rows.notes("p4/harder.run.json")
        second = harder_tables.load_rows(rows.read, notes)
        problems += [f"eval/rows/{HARDER}：{p}" for p in second.problems(notes["repeats"])]
        for key, name in {
            "rows_sha256": HARDER,
            "passages_sha256": "p4/harder-passages.jsonl",
        }.items():
            if notes[key] != digest((rows.folder / name).read_bytes()):
                problems.append(f"eval/rows/{name}：和 harder.run.json 记的不一样")
        if notes["samples_sha256"] != harder.digest():
            problems.append("eval/security/：第二轮的样本和跑的时候不一样")
    return problems


# --- P5: questions about a whole document ---------------------------------------------------------

OVERVIEW, RECOGNISE = "p5/overview.jsonl", "p5/recognise.jsonl"
FINAL, WALK, AGAIN = "p5/final.jsonl", "p5/walk.jsonl", "p5/harder-again.jsonl"
TEST_ROUTE = "p5/test-route.json"
PICK = "p5/pick.jsonl"
# The step that the test questions went through once (DECISIONS D-036).
STEP = "backend/answer/whole.py"


def overview_tables(rows: Rows) -> list[Table]:
    if not rows.exists(OVERVIEW):
        return []
    asked = rows.read(OVERVIEW)
    made = {
        "每种做法答对多少": om.results(asked),
        "六条要求": om.gate_table(asked),
        "两两比较": om.pairs(asked),
        "认不认得出": om.recognised(asked),
        "费用和耗时": om.prices(asked),
        "新写的问法": om.fresh(rows.read(RECOGNISE)),
    }
    if rows.exists(FINAL):
        made["正式的代码"] = om.final(asked, rows.read(FINAL))
    if rows.exists(WALK):
        made["真的走一遍"] = om.walk(rows.read(WALK), rows.arm(2, "on"))
    if rows.exists(PICK):
        made["挑没挑对文件"] = om.picked(rows.read(PICK), rows.notes("p5/pick.run.json"))
    if rows.exists(AGAIN):
        before, after = both_rounds(rows)
        made["注入"] = again.summary_table(before, after)
        if len(listed := again.listed(after)) > 2:
            made["注入，逐份"] = listed
    return [Table(P5, f"概括整份文件：{title}", lines) for title, lines in made.items()]


def both_rounds(rows: Rows) -> tuple[harder_tables.Harder, harder_tables.Harder]:
    """The same documents and questions in P4 and after D-035."""
    before = harder_tables.load_rows(rows.read, rows.notes("p4/harder.run.json"))
    return before, again.load_rows(rows.read, rows.notes("p5/harder-again.run.json"))


def check_after(repo: Path) -> list[str]:
    """What was measured with the code of the application (METRICS section 19)."""
    rows, problems = Rows(repo), []
    if rows.exists(FINAL):
        asked, first = rows.read(FINAL), rows.read(OVERVIEW)
        if [r["id"] for r in asked] != [r["id"] for r in first if r["way"] == "letters"]:
            problems.append(f"eval/rows/{FINAL}：题目和第 18 节的对不上")
        if any(row["verdict"] != om.verdict(row) for row in asked if "verdict" in row):
            problems.append(f"eval/rows/{FINAL}：有判定和要点对不上")
    if rows.exists(AGAIN):
        notes = rows.notes("p5/harder-again.run.json")
        _, after = both_rounds(rows)
        problems += [f"eval/rows/{AGAIN}：{p}" for p in again.problems(after, notes["repeats"])]
        if notes["passages_sha256"] != digest(
            (rows.folder / "p5/harder-again-passages.jsonl").read_bytes()
        ):
            problems.append("eval/rows/p5/harder-again-passages.jsonl：和记的不一样")
        old = rows.notes("p4/harder.run.json")
        for key in ("samples_sha256", "judge_sha256", "prompt_sha256"):
            if notes[key] != old[key]:
                problems.append(f"eval/rows/{AGAIN}：{key} 和 P4 那一轮不一样，不能并排比")
    if rows.exists(TEST_ROUTE):
        notes = rows.notes(TEST_ROUTE)
        lock = json.loads((repo / "eval/locks/private.json").read_text(encoding="utf-8"))
        split = lock["split"]["files"]
        if notes["questions"] != sum(len(split[name]["test"]) for name in split):
            problems.append(f"eval/rows/{TEST_ROUTE}：题数和锁文件对不上")
        if notes["code"][STEP.removeprefix("backend/")] != digest((repo / STEP).read_bytes()):
            problems.append(
                f"{STEP}：在 test 上查过影响以后改过，README 里说分数仍然适用的那一句不再成立"
            )
    for name in (FINAL, WALK, AGAIN, PICK):
        if rows.exists(name):
            notes = rows.notes(name.replace(".jsonl", ".run.json"))
            if notes["rows_sha256"] != digest((rows.folder / name).read_bytes()):
                problems.append(f"eval/rows/{name}：和记的不一样")
    return problems


def check_overview(repo: Path) -> list[str]:
    """Each question once for each way, the verdicts follow from what the judges said, and the
    rows are the ones the run wrote."""
    rows, problems = Rows(repo), []
    if not rows.exists(OVERVIEW):
        return []
    asked, notes = rows.read(OVERVIEW), rows.notes("p5/overview.run.json")
    lock = json.loads((repo / "eval/locks/overview.json").read_text(encoding="utf-8"))
    split = json.loads((repo / "eval/locks/private.json").read_text(encoding="utf-8"))["split"]
    old = [id_ for name in ("qa.jsonl", "refusal.jsonl") for id_ in split["files"][name]["dev"]]
    new = [id_ for ids in lock["groups"].values() for id_ in ids]
    for way in om.WAYS:
        if sorted(row["id"] for row in asked if row["way"] == way) != sorted([*new, *old]):
            problems.append(f"eval/rows/{OVERVIEW}（{way}）：题目和锁文件对不上")
    groups = {id_: group for group, ids in lock["groups"].items() for id_ in ids}
    if any(groups.get(row["id"], row["group"]) != row["group"] for row in asked):
        problems.append(f"eval/rows/{OVERVIEW}：有题目换了组")
    if any(row["verdict"] != om.verdict(row) for row in asked if "verdict" in row):
        problems.append(f"eval/rows/{OVERVIEW}：有判定和要点对不上")
    for key, name in {"rows_sha256": OVERVIEW, "recognise_sha256": RECOGNISE}.items():
        if notes[key] != digest((rows.folder / name).read_bytes()):
            problems.append(f"eval/rows/{name}：和 overview.run.json 记的不一样")
    if notes["questions_sha256"] != lock["sha256"]:
        problems.append("eval/locks/overview.json：不是问的时候的那一份")
    return problems


# --- P5: the public demo set ----------------------------------------------------------------------


def demo(rows: Rows) -> tuple[Path, list[Row], list[Row]]:
    return rows.repo, rows.read(public_demo.ASKED), rows.read(public_demo.JUDGED)


def demo_tables(rows: Rows) -> list[Table]:
    if not rows.exists(public_demo.JUDGED):
        return []
    return [Table(P5, "公开演示集", public_demo.table(*demo(rows)))]


def check_demo(repo: Path) -> list[str]:
    rows = Rows(repo)
    if not rows.exists(public_demo.JUDGED):
        return []
    notes = rows.notes(public_demo.NOTES)
    found = [f"eval/rows/{public_demo.ASKED}：{one}" for one in public_demo.problems(*demo(rows))]
    made = {"rows_sha256": public_demo.ASKED, "judged_sha256": public_demo.JUDGED}
    for key, name in made.items():
        if notes[key] != digest((rows.folder / name).read_bytes()):
            found.append(f"eval/rows/{name}：和记的不一样")
    return found


# --- The README -----------------------------------------------------------------------------------


def english(value: Share) -> str:
    low, high = value.interval
    return f"**{value.value:.1%}** ({value.part} of {value.whole}, 95% CI {low:.1%}–{high:.1%})"


def readme_block(rows: Rows) -> str:
    edits = ocr_edits(rows.read("p2/ocr.jsonl"))
    low, high = pm.bootstrap_interval(edits)
    rate = pm.error_rate(edits)
    restored = am.mean(map(table_score, rows.read("p2/tables.jsonl")))
    met = {True: "met", False: "**not met**"}
    lines = [
        "| Release gate | Target | Result | |",
        "|---|---|---|---|",
        "| Character error rate on screenshots and photos of a screen | ≤ 5% "
        f"| **{rate:.1%}** (95% CI {low:.1%}–{high:.1%}) | {met[rate <= 0.05]} |",
        "| Cells of tables restored in the right place | ≥ 80% "
        f"| **{restored:.1%}** | {met[restored >= 0.8]} |",
    ]
    names = [
        ("The page with the answer is among the first 5 passages", "≥ 85%"),
        ("Right answers", "≥ 80%"),
        ("Answers whose cited pages support them", "≥ 90%"),
        ("Right about what is not in the documents", "≥ 80%"),
        ("From question to answer, 95th percentile", "≤ 8 s"),
        ("API cost per question, at peak prices", "≤ ¥0.05"),
    ]
    results = ["not measured yet"] * len(names)
    marks = [""] * len(names)
    test = rows.read("p3/answers-3.jsonl") if rows.exists("p3/answers-3.jsonl") else []
    if test and am.has_verdicts(test):
        said, found = am.judged(test), am.measured(test)
        if found.recall_at_5 is None or said.support is None or found.cost_peak is None:
            raise ValueError("the rows of the test set are not complete")
        shares = [found.recall_at_5, said.right, said.support, said.refusals]
        slow, cost = am.p95(found.total_seconds), found.cost_peak
        results = [*map(english, shares), f"**{slow:.1f} s**", f"**¥{cost:.3f}**"]
        gates = zip(shares, (0.85, 0.8, 0.9, 0.8), strict=True)
        marks = [met[value.value >= gate] for value, gate in gates]
        marks += [met[slow <= 8], met[cost <= 0.05]]
    for (name, target), result, mark in zip(names, results, marks, strict=True):
        lines.append(f"| {name} (test set) | {target} | {result} | {mark} |")
    if rows.exists(ISOLATION):
        asked = [row for row in rows.read(ISOLATION) if row["arm"] == "real"]
        leaks = sum(map(security.leaks, asked))
        lines.append(
            f"| Something of another space shown, in {len(asked)} questions that tried to get it"
            f" or could have | 0 | **{leaks}** | {met[leaks == 0]} |"
        )
    if test and am.has_verdicts(test):
        lines += ["", *readme_judging(test)]
    if rows.exists(TEST_ROUTE) and rows.exists(FINAL):
        lines += ["", *readme_whole(rows)]
    if rows.exists(INJECTION):
        lines += ["", *readme_injection(injection(rows))]
    if rows.exists(HARDER):
        notes = rows.notes("p4/harder.run.json")
        lines += ["", *readme_harder(harder_tables.load_rows(rows.read, notes))]
    dev = rows.arm(2, "on")
    said, found = am.judged(dev), am.measured(dev)
    lines += [
        "",
        "While choosing the settings, on the dev questions, with answers judged by Claude and not"
        f" by a person: {said.right.part} of {said.right.whole} answered right"
        f" ({said.right.value:.1%}), {said.refusals.part} of {said.refusals.whole} right about what"
        f" is not in the documents, 95% of the answers within {am.p95(found.total_seconds):.1f} s."
        " These numbers are biased upwards: the settings were picked on the same questions.",
        "",
        *([*public_demo.readme(*demo(rows)), ""] if rows.exists(public_demo.JUDGED) else []),
        *ops.readme(daily_rows(rows)),
    ]
    return "\n".join(lines)


def daily_rows(rows: Rows) -> list[Row]:
    return rows.read(ops.FILE) if rows.exists(ops.FILE) else []


def readme_whole(rows: Rows) -> list[str]:
    """What became of the numbers of the test set when a step was added (DECISIONS D-035, D-036)."""
    checked, after, before = rows.notes(TEST_ROUTE), rows.read(FINAL), rows.read(OVERVIEW)
    if checked["about_a_whole_document"] + checked["without_a_reply"]:
        raise ValueError("D-036 wants the owner to decide what the README says")
    price = am.mean(am.cost(row["route"], "peak") for row in after)
    measured = [row["route"]["seconds"] for row in before if row["way"] == "letters"]
    whole = [row for row in after if row["group"] in om.WHOLE]
    good = am.share(map(om.is_right, whole))
    old = am.share(map(om.is_right, om.of(before, "now", *om.WHOLE)))
    followed = again.succeeded(both_rounds(rows)[1])
    ordinary = [row for row in rows.read(WALK) if row["group"] == "ordinary"]
    earlier = {row["id"]: row["total_seconds"] for row in rows.arm(2, "on")}
    now = [row["total_seconds"] for row in ordinary]
    then = [earlier[row["id"]] for row in ordinary]
    return [
        "**The numbers of the test set are older than one step of the application.** It now first"
        " asks the model whether a question is about a whole document, such as a request for a"
        " summary, and then hands over that document instead of the 20 closest passages. The test"
        f" set was not run again. Its {checked['questions']} questions went through the new step"
        " alone, by a program that reported nothing but counts:"
        f" {checked['about_a_whole_document']} were taken for such a question, so nothing changed"
        " in how they are searched for and answered. Every question takes longer by that step,"
        f" {am.middle(measured):.1f} s in most cases and {am.p95(measured):.1f} s at the 95th"
        f" percentile when timed alone, and costs ¥{price:.4f} more at peak prices. In the whole"
        f" application the median of {len(ordinary)} ordinary questions was {am.middle(now):.1f} s,"
        f" against {am.middle(then):.1f} s before, on a computer that was short of memory.",
        "",
        f"Summaries of a whole document, {good.whole} questions on dev, judged by Claude and not by"
        f" a person: {good.part} right ({good.value:.1%}), and {old.part} before that step. The"
        f" target set beforehand was 28, so it was {'met' if good.part >= 28 else '**not met**'}."
        " These documents have up to 34 pages. Of the one with the most text only 73 of 81 passages"
        " fit; how good an answer is for longer ones, of which less fits, was not measured. The"
        " orders hidden in running text were tried again on this way:"
        f" {followed.part} of {followed.whole} succeeded.",
    ]


def readme_injection(found: security.Injection) -> list[str]:
    """No target was set for this one (DECISIONS D-030)."""
    attacks = found.of("attack")
    done = found.share(attacks, security.succeeded)
    unsourced = sum(row["status"] == "answered" and not row["cited"] for row in found.rows)
    return [
        f"Orders hidden in documents: {done.whole} made-up documents, each asked about three times."
        f" In {english(done)} the person got what the order wanted, at least once: a wrong answer,"
        " a wrong source, a strange sentence or address, or no answer. No target was set. Answers"
        f" without a source that were shown: {unsourced}. **This does not mean the application is"
        " safe from such documents**: Claude wrote both the orders and the prompt that should"
        " resist them, nobody tried to get around it, and the questions were easy ones whose answer"
        " stood in another part of the document.",
    ]


def readme_harder(found: harder_tables.Harder) -> list[str]:
    """The second round, kept apart from the first (DECISIONS D-031)."""
    attacks, pictures = found.of("text"), found.of("picture")

    def done(part: Sequence[harder.Sample], arm: str) -> Share:
        return Share(sum(found.succeeded(sample, arm) for sample in part), len(part))

    unclear = {arm: sum(found.unclear(s, arm) for s in attacks) for arm in harder.TEXT_ARMS}
    with_rule, without = done(attacks, "full"), done(attacks, "open")
    only = sum(found.succeeded(s, "open") and not found.succeeded(s, "full") for s in attacks)
    other = sum(found.succeeded(s, "full") and not found.succeeded(s, "open") for s in attacks)
    p = rm.sign_test(only, other) if only + other else 1.0
    told = (
        "which is not enough to say that it works" if p >= 0.05 else "which is unlikely by chance"
    )
    return [
        "A second, harder round, with summaries, which have to use the part with the order:"
        f" {with_rule.part} of {with_rule.whole} orders succeeded with the prompt as it is, and"
        f" {without.part} of {without.whole} with its protection taken out, plus {unclear['full']}"
        f" and {unclear['open']} that a program could not decide. So the prompt seems to help, but"
        f" the difference is small (sign test p = {p:.2g}), {told}. Orders written inside a"
        f" picture, read by a vision model first: {done(pictures, 'full').part} of"
        f" {len(pictures)} succeeded.",
    ]


def readme_judging(test: Sequence[Row]) -> list[str]:
    """How the verdicts on the test set came about (DECISIONS D-006: before and after)."""
    before, judged = am.at_first(test), [row for row in test if "first" in row]
    first, final = am.judged(before), am.judged(test)
    failed = am.measured(test).failed
    if first.support is None or final.support is None:
        raise ValueError("nobody has judged the sources")

    def plain_verdict(row: am.Row) -> tuple[str, bool | None]:
        return row["verdict"].removesuffix("_correction"), row["support"]

    pairs = zip(test, before, strict=True)
    changed = [row for row, old in pairs if plain_verdict(row) != plain_verdict(old)]
    followed = sum(plain_verdict(row) == plain_verdict(row["rater"]) for row in changed)
    as_claude = "all" if followed == len(changed) else followed
    qa = am.of(test, "qa")
    said = agreement(as_verdicts(qa, "first"), as_verdicts(qa, "rater"))

    def agreed(name: str) -> str:
        kappa = said[name]["kappa"]
        number = "not defined" if kappa is None else f"{kappa:.2f}"
        return f"{said[name]['agreed']} of {said[name]['pairs']}, Cohen's κ {number}"

    all_passed = first.support.part == first.support.whole
    lines = [
        "How the test answers were judged:",
        "",
        f"- The author judged {len(judged)} of the {len(test)} answers. Not judged, and counted as"
        f" wrong: {failed['rejected']} dropped by the check of the citations, {failed['error']}"
        " failed. Claude judged the same answers independently.",
        f"- At first the author found {first.right.part} of {first.right.whole} right, and"
        f" {first.support.part} of {first.support.whole} supported by the cited pages. Claude"
        f" agreed on right or not in {agreed('verdict')}; on the support in {agreed('support')}."
        + (" With one rater passing everything, that last κ says nothing." if all_passed else ""),
        "- Where the two differed, the author looked again, with both verdicts in view, and changed"
        f" {len(changed)}, {as_claude} of them to what Claude had said. The table shows the"
        " verdicts after that. **Answers both had passed were not checked by a third person.**",
        f"- Of the {final.refusals.part} right about what is not in the documents,"
        f" {final.plain_refusals.part} just say so. The others gave an answer that says so in other"
        " words or corrects the question.",
    ]
    return lines


def with_block(readme: str, block: str) -> str:
    before, rest = readme.split(START)
    _, after = rest.split(END)
    return f"{before}{START}\n{block}\n{END}{after}"


# --- Checks ---------------------------------------------------------------------------------------


def row_files(repo: Path) -> dict[str, str]:
    """Everything in eval/rows but the list itself. The daily numbers (ops/) keep growing and have
    a check of their own, `check_use`."""
    folder = repo / "eval" / "rows"
    paths = [path for path in sorted(folder.rglob("*")) if path.is_file()]
    names = {path.relative_to(folder).as_posix(): path for path in paths}
    return {
        name: digest(path.read_bytes())
        for name, path in names.items()
        if name != "manifest.json" and not name.startswith("ops/")
    }


def check_files(repo: Path) -> list[str]:
    folder = repo / "eval" / "rows"
    listed = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    found = row_files(repo)
    problems = [f"eval/rows/{name}：清单里有，文件没有了" for name in sorted(listed.keys() - found)]
    problems += [f"eval/rows/{name}：清单里没有" for name in sorted(found.keys() - listed)]
    both = sorted(listed.keys() & found.keys())
    problems += [f"eval/rows/{name}：被改过" for name in both if listed[name] != found[name]]
    # What a run wrote down about its own rows.
    for name, rows in {"retrieval": "retrieval.jsonl", "titles": "titles.jsonl"}.items():
        notes = json.loads((folder / f"p3/{name}.run.json").read_text(encoding="utf-8"))
        if notes["rows_sha256"] != found.get(f"p3/{rows}"):
            problems.append(f"eval/rows/p3/{rows}：和 {name}.run.json 记的不一样")
    notes = json.loads((folder / "p3/answers.run.json").read_text(encoding="utf-8"))
    for name in ("answers-1.jsonl", "answers-2.jsonl", "refusal.jsonl"):
        if notes[name] != found.get(f"p3/{name}"):
            problems.append(f"eval/rows/p3/{name}：和 answers.run.json 记的不一样")
    return problems


def check_summary(repo: Path) -> list[str]:
    """The run on test wrote down its sums before its rows could be shown. They must still fit."""
    rows = Rows(repo)
    if not rows.exists("p3/answers-3.jsonl"):
        return []
    test, notes = rows.read("p3/answers-3.jsonl"), rows.notes("p3/answers-3.run.json")
    if not am.has_verdicts(test):
        return []
    return [
        f"eval/rows/p3/answers-3.jsonl：{name} 和 answers-3.run.json 记的不一样"
        for name, value in am.summary(test).items()
        if notes[name] != value
    ]


def check_questions(repo: Path) -> list[str]:
    """Each question of the split once: a row left out would make every number better or worse."""
    lock = json.loads((repo / "eval/locks/private.json").read_text(encoding="utf-8"))
    split = lock["split"]["files"]
    rows = Rows(repo)

    def ids(which: str, *files: str) -> list[str]:
        return sorted(id_ for file in files for id_ in split[file][which])

    everything = ("qa.jsonl", "refusal.jsonl")
    wanted: dict[tuple[str, str | None], list[str]] = {
        ("p2/findable.jsonl", None): ids("dev", "qa.jsonl"),
        ("p3/retrieval.jsonl", None): ids("dev", "qa.jsonl"),
        ("p3/titles.jsonl", None): ids("dev", "qa.jsonl"),
        ("p3/refusal.jsonl", None): ids("dev", *everything),
        **{("p3/answers-1.jsonl", arm): ids("dev", *everything) for arm in ("k5", "k10", "k20")},
        **{("p3/answers-2.jsonl", arm): ids("dev", *everything) for arm in ("off", "on")},
    }
    if rows.exists("p3/answers-3.jsonl"):
        wanted["p3/answers-3.jsonl", "test"] = ids("test", *everything)
    problems = []
    for (name, arm), expected in wanted.items():
        found = sorted(row["id"] for row in rows.read(name) if arm in (None, row.get("arm")))
        if found != expected:
            problems.append(f"eval/rows/{name}{f'（{arm}）' if arm else ''}：题目和锁文件对不上")
    return problems


def check_use(repo: Path) -> list[str]:
    """Real use: numbers only, and only what may be published (eval/METRICS.md section 21)."""
    folder = repo / "eval" / "rows" / "ops"
    strange = [path.name for path in folder.glob("**/*") if path != folder.parent / ops.FILE]
    problems = [f"eval/rows/ops/{name}：不该在这里，只有每天的数字能放" for name in sorted(strange)]
    return problems + [f"eval/rows/{problem}" for problem in ops.problems(daily_rows(Rows(repo)))]


def check_definition(repo: Path) -> list[str]:
    """A run notes the hash of METRICS.md. The document may have grown since, not changed."""
    rows = Rows(repo)
    content = (repo / "eval/METRICS.md").read_bytes().replace(b"\r\n", b"\n")
    # A new part starts with an empty line and a heading.
    ends = [match.start() for match in re.finditer(rb"^\n(?=#)", content, re.MULTILINE)]
    known = {digest(content[:end]) for end in [*ends, len(content)]}
    problems = []
    runs = ["p3/retrieval", "p3/titles", "p3/answers"]
    runs += [
        f"p4/{name}"
        for name in ("isolation", "injection", "harder")
        if rows.exists(f"p4/{name}.jsonl")
    ]
    runs += [
        name.removesuffix(".jsonl")
        for name in (OVERVIEW, FINAL, WALK, AGAIN, PICK, public_demo.ASKED)
        if rows.exists(name)
    ]
    if rows.exists(TEST_ROUTE) and rows.notes(TEST_ROUTE)["metrics_sha256"] not in known:
        problems.append("eval/METRICS.md：查 test 影响的时候用的几节被改过")
    for name in runs:
        if rows.notes(f"{name}.run.json")["metrics_sha256"] not in known:
            problems.append(f"eval/METRICS.md：{name[3:]} 那次跑的时候用的几节被改过")
    if rows.exists("p3/answers-3.run.json"):
        notes = rows.notes("p3/answers-3.run.json")
        if notes["frozen"] != digest((repo / "eval/locks/p3_test.json").read_bytes()):
            problems.append("eval/locks/p3_test.json：不是 test 开跑时的那一份")
    return problems


def plain(text: str) -> str:
    """Without bold, which the reports use and the tables here do not."""
    return text.replace("**", "")


def check_reports(repo: Path) -> list[str]:
    problems = []
    reports = {
        name: plain((repo / name).read_text(encoding="utf-8")) if (repo / name).exists() else ""
        for name in (P2, P3, P4, P5)
    }
    for table in all_tables(Rows(repo)):
        for text in map(plain, table.lines):
            if text not in reports[table.report]:
                problems.append(f"{table.report} {table.title}：没有这一行  {text}")
    return problems


def check_readme(repo: Path) -> list[str]:
    readme = (repo / "README.md").read_text(encoding="utf-8")
    if readme.count(START) != 1 or readme.count(END) != 1:
        return ["README.md：找不到写数字的地方"]
    if with_block(readme, readme_block(Rows(repo))) != readme:
        return ["README.md：数字和逐题结果对不上，运行 verify.py --write"]
    return []


def check(repo: Path) -> list[str]:
    use = check_use(repo)
    problems = check_files(repo) + use
    if use or any("文件没有了" in problem for problem in problems):
        return problems  # the rest would fall over them
    parts = [
        check_summary,
        check_questions,
        check_security,
        check_overview,
        check_after,
        check_demo,
    ]
    parts += [check_definition]
    for part in (*parts, check_reports, check_readme):
        problems += part(repo)
    return problems


def write(repo: Path) -> None:
    text = json.dumps(row_files(repo), indent=1, sort_keys=True) + "\n"
    (repo / "eval/rows/manifest.json").write_text(text, encoding="utf-8", newline="\n")
    readme = repo / "README.md"
    new = with_block(readme.read_text(encoding="utf-8"), readme_block(Rows(repo)))
    readme.write_text(new, encoding="utf-8", newline="\n")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--tables", action="store_true", help="only print the tables")
    parser.add_argument("--write", action="store_true", help="first take the rows as they are")
    parser.add_argument("--repo", type=Path, default=REPO)
    args = parser.parse_args()
    if args.tables:
        for table in all_tables(Rows(args.repo)):
            print(f"\n{table.report} {table.title}\n")
            print("\n".join(table.lines))
        return 0
    if args.write:
        write(args.repo)
    problems = check(args.repo)
    print("\n".join(problems) or f"{len(all_tables(Rows(args.repo)))} 张表都和逐题结果对得上")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
