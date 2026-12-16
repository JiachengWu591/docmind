"""The page on which the owner judges answers, and the same answers for the second rater (D-006).

    uv run --project backend --extra ingest python eval/tools/judging_sheet.py make \
        data/eval_private --arm on
    uv run --project eval python eval/tools/judging_sheet.py compare

Run from the repository root, after `measure_answers.py http`. `make` writes the ten dev questions
of eval/METRICS.md section 12 to data/reports/p3/trial/ (private, not committed): sheet.html, a
page that works without a network, and answers.json for the second rater, who gets it together with
eval/judging/second_rater.md. What the page exports belongs there too, as owner.jsonl. `compare`
prints how far both agree and writes eval/rows/p3/trial.jsonl: ids and verdicts, no notes. Nobody
runs it, or opens second_rater.jsonl, before the owner is done.
"""

from __future__ import annotations

import argparse
import html
import json
import os
import sys
from pathlib import Path
from typing import Any

EVAL = Path(__file__).resolve().parents[1]
REPO = EVAL.parent
sys.path[:0] = [str(EVAL), str(EVAL / "tools"), str(REPO / "backend")]

from measure_answers import (  # noqa: E402
    OWNER,
    PRIVATE,
    ROWS,
    all_questions,
    chunk_texts,
    page_image,
    page_sizes,
    read_jsonl,
    write_jsonl,
)

from evalset.judging import agreement, trial  # noqa: E402

OUT = OWNER.parent
REFUSED = "资料里没有找到这个问题的答案。"
Row = dict[str, Any]

STYLE = """
:root { color-scheme: light; --ink: #1c2430; --soft: #5a6575; --line: #d5dbe3; --back: #f2f4f7;
        --mark: #b54708; --go: #1f5fbf }
* { box-sizing: border-box }
body { margin: 0; font: 16px/1.65 system-ui, "Microsoft YaHei", sans-serif; color: var(--ink);
       background: var(--back) }
main, .top > div { max-width: 1500px; margin: 0 auto; padding: 0 24px }
.top { position: sticky; top: 0; z-index: 2; background: #fff;
       border-bottom: 1px solid var(--line) }
.top > div { display: flex; flex-wrap: wrap; gap: 8px 20px; align-items: center;
             padding-block: 10px }
h1 { font-size: 20px; margin: 0 } h2 { font-size: 18px; margin: 0 0 12px }
h3 { font-size: 14px; margin: 18px 0 4px; color: var(--soft); font-weight: 600 }
button { font: inherit; padding: 6px 16px; border: 0; border-radius: 6px; background: var(--go);
         color: #fff; cursor: pointer }
button:disabled { background: #9aa7b8; cursor: default }
section { background: #fff; border: 1px solid var(--line); border-radius: 8px; padding: 20px 24px;
          margin: 20px 0; display: grid; grid-template-columns: minmax(0, 5fr) minmax(0, 6fr);
          gap: 28px; align-items: start }
section.done { border-left: 5px solid #1a7f4b }
@media (max-width: 1000px) { section { grid-template-columns: minmax(0, 1fr) } }
.answer, .quote { white-space: pre-wrap; overflow-wrap: anywhere }
.answer { background: #eef4fc; border-radius: 6px; padding: 12px 16px }
.quote { border-left: 3px solid var(--line); padding-left: 12px; color: var(--soft);
         font-size: 14px; max-height: 220px; overflow: auto }
.ai { color: var(--mark) }
fieldset { border: 1px solid var(--line); border-radius: 6px; margin: 14px 0 0; padding: 8px 14px }
legend { font-weight: 600; padding: 0 6px }
label.pick { display: inline-block; margin-right: 18px; cursor: pointer }
textarea { width: 100%; font: inherit; padding: 8px; border: 1px solid var(--line);
           border-radius: 6px; margin-top: 12px }
figure { margin: 0 0 20px } figcaption { font-size: 14px; color: var(--soft); margin-bottom: 4px }
.page { position: relative; border: 1px solid var(--line) }
.page img { display: block; width: 100% }
.box { position: absolute; border: 2px solid var(--mark); border-radius: 2px }
ul, ol { margin: 4px 0; padding-left: 22px }
"""

RULES = """
<details open><summary>怎么判（D-006）</summary>
<ul>
<li><b>对</b>：要点全部说到，也没有说错的内容。意思对就行，中文、英文都可以。
<b>部分对</b>：至少说对一条，但漏了别的，或者还说了错的。<b>错</b>：一条都没说对，或者资料里有却说没有。</li>
<li>题目没有问到的中间步骤，要点里写了、回答没说，不算漏，在备注里写明。</li>
<li>要点说全了，只是措辞前后矛盾，读的人仍能得到正确答案：<b>对</b>。多说的一句和原文不符、正确答案只当作猜测给出、
只问一个却列了一串又没说是哪个：<b>部分对</b>。</li>
<li><b>拒答题</b>：说"资料里没有"是"对"；指出问题的前提不对、并给出正确的出处，也是"对"。编出答案是"错"。</li>
<li><b>引用支持</b>：关键内容在引用的页上都能找到，而且没有引用无关的页。和答案对不对分开判。
用到 AI 生成的图片描述时，对照原图。</li>
<li>橙色的框是引用的位置。要点有错的话，按原文判，在备注里写明。</li>
</ul></details>
"""

SCRIPT = """
const NAME = document.body.dataset.name, saved = JSON.parse(localStorage.getItem(NAME) || "{}");
const sections = [...document.querySelectorAll("section")];
const get = (s, n) => (s.querySelector(`input[name="${n}-${s.id}"]:checked`) || {}).value;
function collect() {
  return sections.map(s => ({
    question_id: s.id, label: "a", verdict: get(s, "verdict") || null,
    support: s.dataset.cited === "0" ? null : { yes: true, no: false }[get(s, "support")],
    note: s.querySelector("textarea").value.trim(),
  }));
}
const finished = v => v.verdict !== null && v.support !== undefined;
function update() {
  const all = collect();
  all.forEach((v, i) => {
    saved[v.question_id] = [v.verdict, get(sections[i], "support"), v.note];
    sections[i].classList.toggle("done", finished(v));
  });
  localStorage.setItem(NAME, JSON.stringify(saved));
  const n = all.filter(finished).length;
  document.getElementById("count").textContent = `已判 ${n} / ${all.length}`;
  document.getElementById("export").disabled = n < all.length;
}
for (const s of sections) {
  const [verdict, support, note] = saved[s.id] || [];
  for (const [n, v] of [["verdict", verdict], ["support", support]]) {
    const input = v && s.querySelector(`input[name="${n}-${s.id}"][value="${v}"]`);
    if (input) input.checked = true;
  }
  s.querySelector("textarea").value = note || "";
}
document.addEventListener("input", update);
document.getElementById("export").addEventListener("click", () => {
  const text = collect().map(v => JSON.stringify(v)).join("\\n") + "\\n";
  const link = document.createElement("a");
  link.href = URL.createObjectURL(new Blob([text], { type: "application/jsonl" }));
  link.download = NAME + ".jsonl";
  link.click();
});
update();
"""


def picks(name: str, question: str, options: dict[str, str]) -> str:
    return "".join(
        f'<label class="pick"><input type="radio" name="{name}-{question}" value="{value}"> '
        f"{label}</label>"
        for value, label in options.items()
    )


def section(number: int, item: Row) -> str:
    """One question: what to judge on the left, the cited pages on the right."""
    quoted = html.escape
    [answer] = item["answers"]
    refusal = "answer_points" not in item
    left = [f"<h2>{number}. {quoted(item['question'])}</h2>", "<h3>系统的回答</h3>"]
    left.append(f'<div class="answer">{quoted(answer["text"])}</div>')
    if refusal:
        left.append("<h3>这是拒答题：资料里没有答案</h3>")
        left.append(f"<p>{quoted(item['not_in_the_documents_because'])}</p>")
    else:
        points = "".join(f"<li>{quoted(point)}</li>" for point in item["answer_points"])
        left.append(f"<h3>答案要点</h3><ul>{points}</ul>")
    verdicts = {"right": "对", "partial": "部分对", "wrong": "错"}
    if refusal:
        del verdicts["partial"]
    id_ = item["question_id"]
    left.append(f"<fieldset><legend>回答</legend>{picks('verdict', id_, verdicts)}</fieldset>")
    if answer["sources"]:
        choice = picks("support", id_, {"yes": "支持", "no": "不支持"})
        left.append(f"<fieldset><legend>引用支持回答吗</legend>{choice}</fieldset>")
    left.append('<textarea rows="2" placeholder="备注（可以空着）"></textarea>')
    for source in answer["sources"]:
        left.append(f"<h3>引用：{quoted(source['file'])}，第 {source['page']} 页</h3>")
        left.append(f'<div class="quote">{quoted(source["text"]) or "（图里没有文字）"}</div>')
        if source["ai_description"]:
            left.append(
                '<div class="quote ai">AI 生成的图片描述，不是原文：\n'
                f"{quoted(source['ai_description'])}</div>"
            )
    right = [figure(page) for page in item["pages"]]
    cited = len(answer["sources"])
    return (
        f'<section id="{id_}" data-cited="{cited}"><div>{"".join(left)}</div>'
        f"<div>{''.join(right)}</div></section>"
    )


def figure(page: Row) -> str:
    boxes = "".join(
        f'<div class="box" style="left:{100 * left:.2f}%;top:{100 * top:.2f}%;'
        f'width:{100 * width:.2f}%;height:{100 * height:.2f}%"></div>'
        for left, top, width, height in page["boxes"]
    )
    address = Path(os.path.relpath(REPO / page["image"], OUT)).as_posix()
    return (
        f"<figure><figcaption>{html.escape(page['title'])}</figcaption>"
        f'<div class="page"><img src="{address}" alt="" loading="lazy">{boxes}</div></figure>'
    )


def make(args: argparse.Namespace) -> None:
    root: Path = args.dir
    records = {record["id"]: record for record in read_jsonl(root / "docs.jsonl")}
    chunks = chunk_texts(root, described=args.arm == "on")
    answers = {row["id"]: row for row in read_jsonl(PRIVATE / "answers" / f"{args.arm}.jsonl")}
    questions = all_questions(root)
    chosen = trial(questions)
    items = []
    for question in questions:
        if question["id"] not in chosen:
            continue
        row = answers[question["id"]]
        sources: list[Row] = []
        pages: dict[tuple[str, int], Row] = {}

        def show(doc: str, page: int, title: str, pages: Any = pages) -> Row:
            name = f"{Path(records[doc]['file']).name}，第 {page} 页"
            new = {"image": page_image(root, records, doc, page), "title": f"{title}：{name}"}
            shown: Row = pages.setdefault((doc, page), new | {"boxes": []})
            return shown

        for cited in row["cited"]:
            doc, chunk = cited["doc"], chunks[cited["doc"], cited["ordinal"]]
            images = []
            for region in chunk["regions"]:
                width, height = page_sizes(root, doc)[region["page"]]
                shown = show(doc, region["page"], "引用的页")
                shown["boxes"].append(
                    (
                        region["x0"] / width,
                        1 - region["y1"] / height,
                        (region["x1"] - region["x0"]) / width,
                        (region["y1"] - region["y0"]) / height,
                    )
                )
                if shown["image"] not in images:
                    images.append(shown["image"])
            sources.append(
                {
                    "file": Path(records[doc]["file"]).name,
                    "page": chunk["regions"][0]["page"],
                    "images": images,
                    "text": chunk["text"],
                    "ai_description": chunk["description"],
                }
            )
        item: Row = {"question_id": question["id"], "question": question["question"]}
        if question["kind"] == "qa":
            item["answer_points"] = question["answer_points"]
            item["answer_pages"] = []
            for place in question["evidence"]:
                shown = show(place["doc"], place["page"], "标注的答案页，没有被引用")
                where = place.get("where", "")
                item["answer_pages"].append({"image": shown["image"], "where": where})
        else:
            item["not_in_the_documents_because"] = question["why_absent"]
        text = row["text"] if row["status"] == "answered" else REFUSED
        if row["status"] not in ("answered", "not_found"):
            text = "（系统报错，没有给出回答）"
        item["answers"] = [{"label": "a", "text": text, "sources": sources}]
        items.append(item | {"pages": list(pages.values())})

    OUT.mkdir(parents=True, exist_ok=True)
    name = "owner-trial"
    body = "".join(section(number, item) for number, item in enumerate(items, start=1))
    page = f"""<!doctype html>
<html lang="zh"><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>试判 {len(items)} 道题</title><style>{STYLE}</style>
<body data-name="{name}"><div class="top"><div><h1>试判 {len(items)} 道题</h1>
<span id="count"></span><button id="export">导出结果</button>
<span>选了就自动存在这个浏览器里，全部判完才能导出。</span></div></div>
<main>{RULES}{body}</main><script>{SCRIPT}</script></body></html>
"""
    (OUT / "sheet.html").write_text(page, encoding="utf-8", newline="\n")
    for item in items:
        del item["pages"]
    text = json.dumps(items, ensure_ascii=False, indent=1) + "\n"
    (OUT / "answers.json").write_text(text, encoding="utf-8", newline="\n")
    print(f"{len(items)} 道题：{OUT / 'sheet.html'}")


def compare(_: argparse.Namespace) -> None:
    owner, rater = read_jsonl(OWNER), read_jsonl(OUT / "second_rater.jsonl")
    result = agreement(owner, rater)
    theirs = {row["question_id"]: row for row in rater}
    rows = []
    for row in sorted(owner, key=lambda row: str(row["question_id"])):
        both = {"owner": row, "rater": theirs[row["question_id"]]}
        verdicts = {who: {k: r[k] for k in ("verdict", "support")} for who, r in both.items()}
        rows.append({"id": row["question_id"], **verdicts})
    write_jsonl(ROWS / "trial.jsonl", rows)
    for name, title in {"verdict": "对 / 不是对", "support": "支持 / 不支持"}.items():
        part = result[name]
        kappa = "算不出" if part["kappa"] is None else f"{part['kappa']:.2f}"
        different = "、".join(part["different"]) or "没有"
        print(f"{title}：{part['agreed']}/{part['pairs']} 一致，κ {kappa}，不一样的：{different}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    steps = parser.add_subparsers(dest="step", required=True)
    step = steps.add_parser("make")
    step.add_argument("dir", type=Path, help="the evaluation set folder")
    step.add_argument("--arm", choices=["off", "on"], default="on")
    steps.add_parser("compare")
    args = parser.parse_args()
    make(args) if args.step == "make" else compare(args)


if __name__ == "__main__":
    main()
