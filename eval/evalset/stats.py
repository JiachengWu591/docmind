"""Counts for the phase report: sizes and distributions, never question text."""

from __future__ import annotations

from collections import Counter
from typing import Any

from . import spotcheck
from .documents import DOC_KINDS
from .schema import ORIGINS, QA_TYPES, REFUSAL_TYPES, EvalSet
from .tables import resolve


def _table(title: str, counter: Counter[str], labels: dict[str, str] | None = None) -> list[str]:
    total = sum(counter.values())
    lines = [f"| {title} | 数量 | 占比 |", "|---|---|---|"]
    order = list(labels) if labels else sorted(counter)
    order += sorted(k for k in counter if k not in order)
    for key in order:
        if counter[key]:
            name = f"{key}（{labels[key].split('：')[0]}）" if labels and key in labels else key
            lines.append(f"| {name} | {counter[key]} | {counter[key] / total:.0%} |")
    lines.append(f"| 合计 | {total} | |")
    return lines


def _spot_check(data: dict[str, Any]) -> list[str]:
    s = spotcheck.summary(data)
    out = [
        "### 冻结前抽查",
        "",
        f"从 {s['population']} 道 Claude 起草的题里随机抽 {s['size']} 道（种子 {data['seed']}，"
        f"{data['drawn_on']} 抽），已查 {s['checked']} 道，有错 {s['wrong']} 道。",
    ]
    if s["rate"] is not None:
        low, high = s["interval"]
        out.append(f"错误率 {s['rate']:.1%}，95% Wilson 区间 {low:.1%}–{high:.1%}。")
    if s["checked"] < s["size"]:
        out.append("还没查完，查完再用这个数字。")
    if s["wrong_ids"]:
        out.append(f"有错的题：{'、'.join(s['wrong_ids'])}。")
    return [*out, ""]


def summarize(
    evalset: EvalSet,
    split: dict[str, Any] | None = None,
    drafts: dict[str, dict[str, int]] | None = None,
    spot: dict[str, Any] | None = None,
) -> str:
    """`drafts`: {"left": {file: n}, "deleted": {file: n}} for Claude's drafts (D-011).
    `spot`: the spot check (spotcheck.read)."""
    docs = {r["id"]: r for r in evalset.records("docs.jsonl") if "id" in r}
    qa = evalset.records("qa.jsonl")
    refusal = evalset.records("refusal.jsonl")
    ocr = evalset.records("ocr.jsonl")
    tables = evalset.records("tables.jsonl")
    out: list[str] = []

    out += ["### 文档", ""]
    out += _table("类型", Counter(str(d.get("kind")) for d in docs.values()), _kind_labels())
    pages = sum(int(d.get("pages", 0)) for d in docs.values())
    out += ["", f"共 {len(docs)} 份，{pages} 页。", ""]

    if qa:
        out += ["### 问答题", ""]
        out += _table("题型", Counter(str(q.get("type")) for q in qa), QA_TYPES)
        out += [""]
        out += _table("提问语言", Counter(str(q.get("lang")) for q in qa))
        out += [""]
        out += _table("来源", Counter(str(q.get("origin", "self")) for q in qa), ORIGINS)
        kinds: Counter[str] = Counter()
        cross = 0
        for q in qa:
            ev_docs = [docs.get(e.get("doc")) for e in q.get("evidence", []) if isinstance(e, dict)]
            for kind in sorted({str(d.get("kind")) for d in ev_docs if d}):
                kinds[kind] += 1
            langs = {d.get("lang") for d in ev_docs if d}
            if q.get("lang") not in langs and "mixed" not in langs:
                cross += 1
        out += ["", "答案所在文档的类型（一题的答案在几类文档里就各算一次）：", ""]
        out += _table("文档类型", kinds, _kind_labels())
        out += ["", f"用和文档不同的语言提问的题：{cross} 道。", ""]

    if refusal:
        out += ["### 拒答题", ""]
        out += _table("类型", Counter(str(q.get("type")) for q in refusal), REFUSAL_TYPES)
        out += [""]
        out += _table("提问语言", Counter(str(q.get("lang")) for q in refusal))
        out += [""]
        out += _table("来源", Counter(str(q.get("origin", "self")) for q in refusal), ORIGINS)
        out += [""]

    if drafts and (any(drafts["left"].values()) or any(drafts["deleted"].values())):
        out += ["### Claude 起草的草稿", ""]
        out += ["| | 待审 | 删掉 |", "|---|---|---|"]
        labels = {
            "qa.jsonl": "问答题",
            "refusal.jsonl": "拒答题",
            "ocr.jsonl": "OCR 标注",
            "tables.jsonl": "表格标注",
        }
        for name, label in labels.items():
            left, deleted = drafts["left"].get(name, 0), drafts["deleted"].get(name, 0)
            out.append(f"| {label} | {left} | {deleted} |")
        out += [""]

    if spot:
        out += _spot_check(spot)

    if split and split.get("files"):
        out += ["### dev / test 切分", ""]
        out += [
            f"种子 {split['seed']}，dev 占比目标 {split['dev_ratio']:.0%}，"
            f"按（{', '.join(split['stratified_by'])}）分层。",
            "",
            "| 集合 | dev | test | dev 占比 |",
            "|---|---|---|---|",
        ]
        for name, parts in split["files"].items():
            dev, test = len(parts["dev"]), len(parts["test"])
            out.append(f"| {name} | {dev} | {test} | {dev / max(dev + test, 1):.0%} |")
        out += [""]

    if ocr:
        out += ["### OCR 标注", ""]
        by_kind = Counter(str(docs.get(r.get("doc"), {}).get("kind")) for r in ocr)
        out += _table("页面类型", by_kind, _kind_labels())
        chars = sum(len(str(r.get("text", ""))) for r in ocr)
        out += ["", f"共 {len(ocr)} 页，正确文本共 {chars} 个字符。", ""]
        out += _table("来源", Counter(str(r.get("origin", "self")) for r in ocr), ORIGINS)
        out += [""]

    if tables:
        out += ["### 表格标注", ""]
        merged = multi_page = 0
        sizes: list[int] = []
        for t in tables:
            cells, problems = resolve(t.get("rows", []))
            if not problems:
                merged += any(c.rowspan > 1 or c.colspan > 1 for c in cells)
                sizes.append(len(t["rows"]) * len(t["rows"][0]))
            multi_page += len(t.get("pages", [])) > 1
        out += [
            f"共 {len(tables)} 张；有合并单元格的 {merged} 张，跨页的 {multi_page} 张；"
            f"格子数从 {min(sizes, default=0)} 到 {max(sizes, default=0)}。",
            "",
        ]
        out += _table("来源", Counter(str(t.get("origin", "self")) for t in tables), ORIGINS)
        out += [""]
    return "\n".join(out)


def _kind_labels() -> dict[str, str]:
    return {key: desc for key, (desc, _) in DOC_KINDS.items()}
