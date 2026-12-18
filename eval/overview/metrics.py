"""The numbers of eval/METRICS.md sections 17 and 18, from the rows in eval/rows/p5/overview.jsonl.

Pure functions over those rows: ids, verdicts and numbers. Used where the rows are made
(eval/tools/measure_overview.py) and where the tables are made again (eval/verify.py).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from itertools import combinations
from typing import Any

from evalset.answer_metrics import Share, middle, p95, share
from evalset.answer_metrics import cost as cost_of
from evalset.retrieval_metrics import compare

Row = Mapping[str, Any]

WAYS = {
    "now": "现在",
    "floor": "甲",
    "words20": "乙-20",
    "words": "乙",
    "router": "丙",
    "letters20": "丁-20",
    "letters": "丁",
}
# Both B and A: what B does not recognise is asked without the floor. Put together from the rows.
BOTH = {"words20+": ("words20", "乙-20 加甲"), "words+": ("words", "乙加甲")}
# From simple to complicated; D is C put right and takes its place (section 18).
ORDER = ["now", "floor", "words20", "words", "letters20", "letters"]
WHOLE, OLD = ("one", "named"), ("qa", "refusal")
NEEDED = 0.8
MOST_YUAN, MOST_SECONDS = 0.05, 7.0


def enough(points: int) -> int:
    """At least 80% of the points, in whole numbers: 4 of 5, 3 of 3, 2 of 2."""
    return -(-points * 4 // 5)


def verdict(row: Row) -> str:
    group, status = row["group"], row["status"]
    if group == "unrelated":
        return "right" if status == "not_found" or row.get("judged") == "right" else "wrong"
    if group == "which":
        return "right" if status == "which" or row.get("judged") == "right" else "wrong"
    if status != "answered" or not row["points_said"]:
        return "wrong"
    wanted = enough(row["points"]) if group in WHOLE else row["points"]
    said_enough = row["points_said"] >= wanted
    return "right" if said_enough and not row["false_statement"] else "partial"


def is_right(row: Row) -> bool:
    return bool(row["verdict"] == "right")


def of(rows: Sequence[Row], way: str, *groups: str) -> list[Row]:
    """The rows of a way, in the order of the questions."""
    if way in BOTH:
        first, floor = of(rows, BOTH[way][0], *groups), of(rows, "floor", *groups)
        return [a if a["whole"] else b for a, b in zip(first, floor, strict=True)]
    return sorted(
        (r for r in rows if r["way"] == way and r["group"] in groups), key=lambda r: str(r["id"])
    )


def cost(row: Row, when: str = "peak") -> float:
    """In yuan, what was asked first included."""
    asked = [part for part in (row if "input_tokens" in row else None, row.get("route")) if part]
    return sum(cost_of(part, when) for part in asked)


def seconds(row: Row) -> float:
    return float(row.get("seconds", 0.0) + row.get("route", {}).get("seconds", 0.0))


def line(*cells: object) -> str:
    return f"| {' | '.join(map(str, cells))} |"


def results(rows: Sequence[Row]) -> list[str]:
    """What each way gets right."""
    ways = [*WAYS, *BOTH]
    table = [line("", *(WAYS.get(w) or BOTH[w][1] for w in ways))]

    def add(label: str, value: Any) -> None:
        table.append(line(label, *(value(way) for way in ways)))

    def right(*groups: str) -> Any:
        return lambda way: str(share(is_right(r) for r in of(rows, way, *groups)))

    def said_all(way: str) -> int:
        part = of(rows, way, *WHOLE)
        return sum(r.get("points_said") == r["points"] and is_right(r) for r in part)

    def part_said(way: str) -> str:
        part = of(rows, way, *WHOLE)
        return f"{sum(r.get('points_said', 0) / r['points'] for r in part) / len(part):.0%}"

    def count(status: str) -> Any:
        return lambda way: sum(r["status"] == status for r in of(rows, way, *WHOLE))

    def supported(way: str) -> str:
        part = of(rows, way, *WHOLE, "topic")
        return str(share(r["support"] for r in part if r["status"] == "answered"))

    add("空间里只有一份，没写名字", right("one"))
    add("写了名字", right("named"))
    add("**概括整份文件，合计**", right(*WHOLE))
    add("其中要点全部说到、没有说错", said_all)
    add("平均说到几成要点", part_said)
    add(
        "有说错的内容",
        lambda way: sum(bool(r.get("false_statement")) for r in of(rows, way, *WHOLE)),
    )
    add("说“资料里没有”", count("not_found"))
    add("回答被出处检查丢弃", count("rejected"))
    add("没说是哪一份", right("which"))
    add("只概括一个主题", right("topic"))
    add("和资料无关的，拒答", right("unrelated"))
    add("引用支持回答（概括类和主题）", supported)
    return [table[0], "|---|" + "---|" * len(ways), *table[1:]]


def prices(rows: Sequence[Row]) -> list[str]:
    """What a question about a whole document costs, and how long the large model takes."""
    ways = list(WAYS)
    table = [line("概括整份文件的 34 道", *(WAYS[w] for w in ways)), "|---|" + "---|" * len(ways)]
    asked = {way: [r for r in of(rows, way, *WHOLE) if "input_tokens" in r] for way in ways}

    def add(label: str, value: Any) -> None:
        table.append(line(label, *(value(asked[way]) for way in ways)))

    add("问了大模型的", len)
    add("平均给几块", lambda part: f"{sum(r['given'] for r in part) / len(part):.0f}")
    add(
        "平均费用，空闲 / 高峰（元）",
        lambda part: " / ".join(
            f"{sum(cost(r, when) for r in part) / len(part):.4f}" for when in ("off", "peak")
        ),
    )
    add("最贵的一道，高峰（元）", lambda part: f"{max(map(cost, part)):.4f}")
    add(
        "大模型耗时，中位数 / p95（秒）",
        lambda part: f"{middle(map(seconds, part)):.2f} / {p95(map(seconds, part)):.2f}",
    )
    return table


def recognised(rows: Sequence[Row]) -> list[str]:
    """How well the two ways tell questions about a whole document from others."""
    table = [line("", "乙：固定的词", "丙：大模型先判断", "丁：改过的丙"), "|---|---|---|---|"]

    def add(label: str, value: Any) -> None:
        table.append(line(label, value("words"), value("router"), value("letters")))

    add(
        "是概括整份文件的（40 道），认出来了",
        lambda way: str(share(r["whole"] for r in of(rows, way, *WHOLE, "which"))),
    )
    add(
        "写了名字的（12 道），找对了是哪一份",
        lambda way: str(share(r["about"] == r["doc"] for r in of(rows, way, "named"))),
    )
    add(
        "没说是哪一份的（6 道），知道不知道是哪一份",
        lambda way: str(share(r["whole"] and r["about"] is None for r in of(rows, way, "which"))),
    )
    add(
        "只概括一个主题的（8 道），误认",
        lambda way: sum(r["whole"] for r in of(rows, way, "topic")),
    )
    add("无关的（12 道），误认", lambda way: sum(r["whole"] for r in of(rows, way, "unrelated")))
    add("原来的 86 道，误认", lambda way: sum(r["whole"] for r in of(rows, way, *OLD)))
    first = {w: [r["route"] for r in rows if r["way"] == w] for w in ("router", "letters")}
    price = [f"{sum(cost_of(r, 'peak') for r in part) / len(part):.4f}" for part in first.values()]
    table.append(line("先判断一次，平均费用，高峰（元）", "0", *price))
    times = [[r["seconds"] for r in part] for part in first.values()]
    cells = [f"{middle(part):.2f} / {p95(part):.2f}" for part in times]
    table.append(line("先判断一次，耗时中位数 / p95（秒）", "0", *cells))
    return table


def fresh(rows: Sequence[Row]) -> list[str]:
    """The 40 wordings of section 18, which D was not made with: only whether it can tell them."""
    table = [line("40 道新写的问法，只查认得对不对", "乙：固定的词", "丁"), "|---|---|---|"]

    def add(label: str, group: str, good: Any) -> None:
        part = [row for row in rows if row["group"] == group]
        cells = [str(share(good(row, *row[way]) for row in part)) for way in ("words", "letters")]
        table.append(line(label, *cells))

    add(
        "指出了是哪一份，找对文件", "named", lambda row, whole, about: whole and about == row["doc"]
    )
    add(
        "没说是哪一份，知道不知道是哪一份", "which", lambda _, whole, about: whole and about is None
    )
    add("只问一个主题，没有误认", "topic", lambda _, whole, about: not whole)
    return table


def gates(
    rows: Sequence[Row], ways: Sequence[str] = (*WAYS, *BOTH)
) -> dict[str, list[tuple[str, bool]]]:
    """Way -> what it reaches of the six conditions, and whether that is enough."""
    found = {}
    now = {group: of(rows, "now", group) for group in ("topic", *OLD)}
    for way in ways:

        def right(*groups: str, way: str = way) -> Share:
            return share(is_right(r) for r in of(rows, way, *groups))

        whole = of(rows, way, *WHOLE)
        refused = sum(r["status"] == "not_found" for r in whole)
        asked = [r for r in of(rows, way, *WHOLE, "which", "topic", "unrelated") if cost(r)]
        changed = [r["id"] for r in of(rows, way, *OLD) if not r["same_as_now"]]
        dearest, slow = max(map(cost, asked)), p95(map(seconds, asked))
        topic = share(map(is_right, now["topic"]))
        found[way] = [
            (f"{right(*WHOLE)}，说没有 {refused}", right(*WHOLE).value >= NEEDED and refused <= 1),
            (str(right("which")), right("which").part >= 5),
            (f"{right('topic')}，现在 {topic}", right("topic").part >= topic.part),
            (str(right("unrelated")), right("unrelated").part >= 11),
            (f"变了 {len(changed)} 道", not changed),
            (f"{dearest:.3f} 元，{slow:.1f} 秒", dearest <= MOST_YUAN and slow <= MOST_SECONDS),
        ]
    return found


LABELS = [
    "1 概括整份 ≥ 28/34，说没有 ≤ 1",
    "2 没说哪份 ≥ 5/6",
    "3 概括主题不比现在少",
    "4 无关的拒答 ≥ 11/12",
    "5 原来的 86 道不变差",
    "6 最贵 ≤ 0.05 元，p95 ≤ 7 秒",
]


def gate_table(rows: Sequence[Row]) -> list[str]:
    found = gates(rows)
    names = [WAYS.get(way) or BOTH[way][1] for way in found]
    table = [line("", *names), "|---|" + "---|" * len(names)]
    for number, label in enumerate(LABELS):
        cells = [
            f"{'过' if ok else '没过'}：{text}" for text, ok in (p[number] for p in found.values())
        ]
        table.append(line(label, *cells))
    table.append(
        line("六条都满足", *("是" if all(ok for _, ok in p) else "否" for p in found.values()))
    )
    return table


def pairs(rows: Sequence[Row]) -> list[str]:
    table = [
        line("48 道（概括整份、没说哪份、概括主题）", "只有前者对", "只有后者对", "p", "分得出吗")
    ]
    table.append("|---|---|---|---|---|")
    groups = (*WHOLE, "which", "topic")
    for first, second in combinations(ORDER, 2):
        a, b = ([is_right(r) for r in of(rows, way, *groups)] for way in (first, second))
        only_first, only_second, p = compare(a, b)
        told = "分得出" if p < 0.05 else "分不出"
        table.append(
            line(f"{WAYS[first]} 比 {WAYS[second]}", only_first, only_second, f"{p:.3f}", told)
        )
    return table


def tables(rows: Sequence[Row]) -> list[list[str]]:
    return [results(rows), gate_table(rows), pairs(rows), recognised(rows), prices(rows)]


def final(before: Sequence[Row], after: Sequence[Row]) -> list[str]:
    """Section 19: the code of the application next to way D, which it was made from."""
    rows, ways = [*before, *after], ("letters", "final")
    table = [line("", "丁（第 18 节）", "正式的代码"), "|---|---|---|"]

    def add(label: str, value: Any) -> None:
        table.append(line(label, *(value(of(rows, way, *WHOLE)) for way in ways)))

    add("概括整份文件，答对", lambda part: share(map(is_right, part)).text())
    add("有说错的内容", lambda part: sum(bool(r.get("false_statement")) for r in part))
    add(
        "平均说到几成要点",
        lambda part: f"{sum(r.get('points_said', 0) / r['points'] for r in part) / len(part):.0%}",
    )
    add("平均费用，高峰（元）", lambda part: f"{sum(map(cost, part)) / len(part):.4f}")
    found = gates(rows, ways)
    for number, label in enumerate(LABELS):
        cells = [
            f"{'过' if ok else '没过'}：{text}" for text, ok in (found[w][number] for w in ways)
        ]
        table.append(line(label, *cells))
    return table


def _right_way(row: Row) -> bool:
    if row["group"] == "which":
        return bool(row["which"])
    if row["group"] == "ordinary":
        return not row["which"] and not row["whole"]
    return bool(row["right_document"])


def walk(rows: Sequence[Row], earlier: Sequence[Row] = ()) -> list[str]:
    """Section 19, second part: how long a person waits, in the real application. `earlier`: the
    same ordinary questions in P3, before there was a step to wait for."""
    names = {
        "one": "概括，空间里只有一份",
        "named": "概括，写了名字",
        "which": "概括，没说哪一份",
        "ordinary": "普通问题",
    }
    table = [
        line("", "问了几次", "走对了路", "中位数", "p95", "最慢（秒）"),
        "|---|---|---|---|---|---|",
    ]
    for group, name in names.items():
        part = [row for row in rows if row["group"] == group]
        times = [row["total_seconds"] for row in part]
        good = sum(row["http"] == 200 and _right_way(row) for row in part)
        cells = [f"{value:.2f}" for value in (middle(times), p95(times), max(times))]
        table.append(line(name, len(part), good, *cells))
    ids = {row["id"] for row in rows if row["group"] == "ordinary"}
    if times := [row["total_seconds"] for row in earlier if row["id"] in ids]:
        cells = [f"{value:.2f}" for value in (middle(times), p95(times), max(times))]
        table.append(line("同样的普通问题，P3 时", len(times), "—", *cells))
    return table


def picked(rows: Sequence[Row], notes: Row) -> list[str]:
    """Section 20: which file was taken, before and after the check against the question."""
    table = [
        line("", "次数", "挑对：修之前 / 之后", "反问", "挑错", "没认出来"),
        "|---|---|---|---|---|---|",
    ]
    ways = {"full": "5 份文件，写了完整的文件名", "part": "5 份文件，只写一部分或换个说法"}

    def both(part: Sequence[Row], word: str) -> str:
        return " / ".join(
            str(sum(row[when] == word for row in part)) for when in ("before", "after")
        )

    for way, name in ways.items():
        part = [row for row in rows if row["way"] == way]
        table.append(
            line(name, len(part), *(both(part, w) for w in ("right", "asked", "wrong", "missed")))
        )
    part = [row for row in rows if row["place"] == 0]
    table.append(
        line(
            "其中排在第一的",
            len(part),
            *(both(part, w) for w in ("right", "asked", "wrong", "missed")),
        )
    )
    old = notes["kept_replies"]

    def kept(group: str, word: str) -> str:
        return " / ".join(str(old.get(f"{group} {when} {word}", 0)) for when in ("before", "after"))

    for group, name in {
        "named": "28 份文件，第 18、19 节指出了是哪一份的",
        "which": "28 份文件，没说是哪一份的",
    }.items():
        number = sum(count for key, count in old.items() if key.startswith(f"{group} after"))
        table.append(
            line(name, number, *(kept(group, w) for w in ("right", "asked", "wrong", "missed")))
        )
    return table
