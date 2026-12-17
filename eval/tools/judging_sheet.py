"""The page on which the owner judges answers, and the same answers for the second rater (D-006).

    uv run --project backend --extra ingest python eval/tools/judging_sheet.py make \
        data/eval_private --set test
    uv run --project eval python eval/tools/judging_sheet.py compare --set test
    uv run --project backend --extra ingest python eval/tools/judging_sheet.py review \
        data/eval_private --set test

Run from the repository root, after eval/tools/ask_in_docker.py. The sets are `trial`, the ten dev
questions of eval/METRICS.md section 12, `test`, and `rehearsal`, all dev questions with whatever
a rehearsal answered. Everything goes to data/reports/p3/<set>/ (private, not committed):

make     sheet.html, a page that works without a network, and answers*.json for the second rater,
         who gets them together with eval/judging/second_rater.md and writes second_rater*.jsonl.
         What the page exports belongs there too, as owner.jsonl.
compare  prints how far both agree; for `trial` also writes eval/rows/p3/trial.jsonl.
review   review.html, a page with only the questions both judged differently, for a second look.
         What it exports belongs there as owner_final.jsonl.

Nobody runs `compare`, or opens what the second rater wrote, before the owner is done. Questions
without an answer are not judged: they count as wrong.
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
    PRIVATE,
    ROWS,
    all_questions,
    chunk_texts,
    page_image,
    page_sizes,
    read_jsonl,
    write_jsonl,
)

from evalset import answer_metrics as am  # noqa: E402
from evalset.judging import agreement, trial  # noqa: E402

# Which questions, the name of the answers, and the title of the page.
SETS = {
    "trial": ("dev", "on", "试判"),
    "rehearsal": ("dev", "rehearsal", "演练（回答是假的）"),
    "test": ("test", "test", "判题"),
}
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
button, .file { font: inherit; padding: 6px 16px; border: 0; border-radius: 6px;
         background: var(--go); color: #fff; cursor: pointer }
button:disabled { background: #9aa7b8; cursor: default }
button.plain, .file { background: #fff; color: var(--go); border: 1px solid var(--line);
                      padding: 5px 15px }
.file input { display: none }
.list { display: flex; flex-wrap: wrap; gap: 4px; margin: 12px 0 }
.list a { min-width: 34px; padding: 1px 4px; text-align: center; font-size: 13px;
          color: var(--soft); border: 1px solid var(--line); border-radius: 4px; background: #fff;
          text-decoration: none }
.list a.done { background: #1a7f4b; border-color: #1a7f4b; color: #fff }
.before { background: #fff7ed; border-radius: 6px; padding: 8px 16px; margin: 12px 0 }
section { background: #fff; border: 1px solid var(--line); border-radius: 8px; padding: 20px 24px;
          margin: 20px 0; display: grid; grid-template-columns: minmax(0, 5fr) minmax(0, 6fr);
          gap: 28px; align-items: start; scroll-margin-top: 70px }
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
.page img { display: block; width: 100%; height: auto }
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
const links = [...document.querySelectorAll(".list a")];
const byId = id => document.getElementById(id);
const get = (s, n) => (s.querySelector(`input[name="${n}-${s.id}"]:checked`) || {}).value;
function collect() {
  return sections.map(s => ({
    question_id: s.id, label: "a", verdict: get(s, "verdict") || null,
    support: s.dataset.cited === "0" ? null : { yes: true, no: false }[get(s, "support")],
    note: s.querySelector("textarea").value.trim(),
  }));
}
const finished = v => v.verdict !== null && v.support !== undefined;
let done = [];
function update() {
  const all = collect();
  all.forEach((v, i) => {
    saved[v.question_id] = [v.verdict, get(sections[i], "support"), v.note];
    sections[i].classList.toggle("done", finished(v));
    links[i].classList.toggle("done", finished(v));
  });
  localStorage.setItem(NAME, JSON.stringify(saved));
  done = all.map(finished);
  const n = done.filter(Boolean).length;
  byId("count").textContent = `已判 ${n} / ${all.length}`;
  byId("export").disabled = n < all.length;
  byId("next").disabled = n === all.length;
}
function show() {
  for (const s of sections) {
    const [verdict, support, note] = saved[s.id] || [];
    for (const [n, v] of [["verdict", verdict], ["support", support]]) {
      for (const input of s.querySelectorAll(`input[name="${n}-${s.id}"]`))
        input.checked = input.value === v;
    }
    s.querySelector("textarea").value = note || "";
  }
}
function download(text, file) {
  const link = document.createElement("a");
  link.href = URL.createObjectURL(new Blob([text], { type: "application/json" }));
  link.download = file;
  link.click();
}
document.addEventListener("input", e => { if (e.target.type !== "file") update(); });
byId("next").addEventListener("click", () => {
  // From what is on the screen on, then from the start.
  const here = sections.findIndex(s => s.getBoundingClientRect().bottom > 120);
  const order = done.map((_, i) => (here + i) % done.length);
  const current = i => i === here && sections[i].getBoundingClientRect().top > 0;
  const next = order.find(i => !done[i] && !current(i)) ?? order.find(i => !done[i]);
  if (next !== undefined) sections[next].scrollIntoView();
});
byId("export").addEventListener("click", () =>
  download(collect().map(v => JSON.stringify(v)).join("\\n") + "\\n", NAME + ".jsonl"));
byId("save").addEventListener("click", () =>
  download(JSON.stringify({ name: NAME, verdicts: saved }, null, 1),
           `${NAME}-progress-${done.filter(Boolean).length}.json`));
byId("load").addEventListener("change", async e => {
  const [file] = e.target.files;
  e.target.value = "";
  if (!file) return;
  let read;
  try { read = JSON.parse(await file.text()); } catch { read = {}; }
  if (read.name !== NAME || !read.verdicts) {
    alert("这不是这张判题表的进度文件。什么都没有改。");
    return;
  }
  const known = new Set(sections.map(s => s.id));
  const theirs = Object.entries(read.verdicts)
    .filter(([id, v]) => known.has(id) && (v[0] || v[1] || v[2]));
  const same = (a, b) => [0, 1, 2].every(i => (a[i] || "") === (b[i] || ""));
  const changed = theirs.filter(([id, v]) => {
    const mine = saved[id] || [];
    return (mine[0] || mine[1] || mine[2]) && !same(mine, v);
  });
  if (changed.length && !confirm(`有 ${changed.length} 道题，这里已经判了，和文件里的不一样。` +
      "用文件里的代替吗？选“取消”就什么都不改。")) return;
  for (const [id, v] of theirs) saved[id] = v;
  show();
  update();
  alert(`从文件里读了 ${theirs.length} 道题。`);
});
show();
update();
"""


def picks(name: str, question: str, options: dict[str, str]) -> str:
    return "".join(
        f'<label class="pick"><input type="radio" name="{name}-{question}" value="{value}"> '
        f"{label}</label>"
        for value, label in options.items()
    )


VERDICTS = {"right": "对", "partial": "部分对", "wrong": "错"}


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
    for who, said in item.get("before", {}).items():
        words = VERDICTS[said["verdict"]]
        if said["support"] is not None:
            words += "，引用支持" if said["support"] else "，引用不支持"
        note = f"：{said['note']}" if said.get("note") else ""
        left.append(f'<div class="before"><b>{who}</b>判“{words}”{quoted(note)}</div>')
    verdicts = dict(VERDICTS)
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
    right = [figure(page, item["folder"]) for page in item["pages"]]
    cited = len(answer["sources"])
    return (
        f'<section id="{id_}" data-cited="{cited}"><div>{"".join(left)}</div>'
        f"<div>{''.join(right)}</div></section>"
    )


def figure(page: Row, folder: Path) -> str:
    boxes = "".join(
        f'<div class="box" style="left:{100 * left:.2f}%;top:{100 * top:.2f}%;'
        f'width:{100 * width:.2f}%;height:{100 * height:.2f}%"></div>'
        for left, top, width, height in page["boxes"]
    )
    address = Path(os.path.relpath(REPO / page["image"], folder)).as_posix()
    width, height = page["size"]
    # With its shape known the browser can wait with loading an image until it is needed.
    shape = f'width="1200" height="{1200 * height / width:.0f}"'
    return (
        f"<figure><figcaption>{html.escape(page['title'])}</figcaption>"
        f'<div class="page"><img src="{address}" alt="" {shape} loading="lazy">{boxes}</div>'
        "</figure>"
    )


def assemble(root: Path, set_: str, folder: Path) -> tuple[list[Row], int]:
    """What has to be judged, and how many questions got no answer."""
    split, name, _ = SETS[set_]
    records = {record["id"]: record for record in read_jsonl(root / "docs.jsonl")}
    chunks = chunk_texts(root, described=name != "off")
    answers = {row["id"]: row for row in read_jsonl(PRIVATE / "answers" / f"{name}.jsonl")}
    questions = all_questions(root, split)
    if set_ == "trial":
        chosen = trial(questions)
        questions = [question for question in questions if question["id"] in chosen]
    sizes = {doc: page_sizes(root, doc) for doc in records}
    items = []
    failed = 0
    for question in questions:
        row = answers[question["id"]]
        if row["status"] in am.FAILED:
            failed += 1
            continue
        sources: list[Row] = []
        pages: dict[tuple[str, int], Row] = {}

        def show(doc: str, page: int, title: str, pages: Any = pages) -> Row:
            shown: Row = pages.setdefault(
                (doc, page),
                {
                    "image": page_image(root, records, doc, page),
                    "title": f"{title}：{Path(records[doc]['file']).name}，第 {page} 页",
                    "size": sizes[doc][page],
                    "boxes": [],
                },
            )
            return shown

        for cited in row["cited"]:
            doc = cited["doc"]
            # Rounds 1 and 2 kept the number of the chunk, later ones what the API returned.
            source = cited if "regions" in cited else chunks[doc, cited["ordinal"]]
            description = source.get("ai_description", source.get("description"))
            images = []
            for region in source["regions"]:
                width, height = sizes[doc][region["page"]]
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
                    "page": source["regions"][0]["page"],
                    "images": images,
                    "text": source["text"],
                    "ai_description": description,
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
        item["answers"] = [{"label": "a", "text": text, "sources": sources}]
        items.append(item | {"pages": list(pages.values()), "folder": folder})
    return items, failed


def write_page(path: Path, name: str, title: str, hint: str, items: list[Row]) -> None:
    numbers = range(1, len(items) + 1)
    links = [
        f'<a href="#{item["question_id"]}">{number}</a>'
        for number, item in zip(numbers, items, strict=True)
    ]
    body = "".join(section(number, item) for number, item in zip(numbers, items, strict=True))
    page = f"""<!doctype html>
<html lang="zh"><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>{title}</title><style>{STYLE}</style>
<body data-name="{name}"><div class="top"><div><h1>{title}</h1>
<span id="count"></span><button id="next">下一道没判的</button>
<button id="export">导出结果</button><button id="save" class="plain">导出进度</button>
<label class="file">导入进度<input id="load" type="file" accept=".json"></label></div></div>
<main><p>选了就自动存在这个浏览器里，可以分几次判。<b>清理浏览器数据会把它删掉</b>，所以每次停下来之前，点一次“导出进度”
留个底；丢了就用“导入进度”读回来。全部判完以后点“导出结果”。{hint}</p>
{RULES}<div class="list">{"".join(links)}</div>{body}</main><script>{SCRIPT}</script></body></html>
"""
    path.write_text(page, encoding="utf-8", newline="\n")
    print(f"{len(items)} 道题：{path}")


def make(args: argparse.Namespace) -> None:
    folder = PRIVATE / args.set
    if (folder / "owner.jsonl").exists():
        raise SystemExit(f"{folder.name} 已经判过了，不再改它的判题表")
    folder.mkdir(parents=True, exist_ok=True)
    items, failed = assemble(args.dir, args.set, folder)
    hint = f"另外有 {failed} 道题系统没有给出回答，自动算错，不在这里。" if failed else ""
    title = f"{SETS[args.set][2]} {len(items)} 道题"
    write_page(folder / "sheet.html", f"owner-{args.set}", title, hint, items)
    for item in items:
        del item["pages"], item["folder"]
    for number in range(args.batches):
        part = items[number :: args.batches]
        name = "answers.json" if args.batches == 1 else f"answers-{number + 1}.json"
        text = json.dumps(part, ensure_ascii=False, indent=1) + "\n"
        (folder / name).write_text(text, encoding="utf-8", newline="\n")
        print(f"给第二评分人：{name}，{len(part)} 道")


def both(set_: str) -> tuple[list[Row], list[Row]]:
    folder = PRIVATE / set_
    files = sorted(folder.glob("second_rater*.jsonl"))
    return read_jsonl(folder / "owner.jsonl"), [row for path in files for row in read_jsonl(path)]


def compare(args: argparse.Namespace) -> None:
    owner, rater = both(args.set)
    if args.set == "trial":
        theirs = {row["question_id"]: row for row in rater}
        rows = []
        for row in sorted(owner, key=lambda row: str(row["question_id"])):
            said = {"owner": row, "rater": theirs[row["question_id"]]}
            verdicts = {who: {k: r[k] for k in ("verdict", "support")} for who, r in said.items()}
            rows.append({"id": row["question_id"], **verdicts})
        write_jsonl(ROWS / "trial.jsonl", rows)
        groups = {"": ("qa", "rf")}
    else:  # METRICS section 13: kappa is about the questions that have an answer
        groups = {"问答题，": ("qa",), "拒答题，": ("rf",)}
    for label, kinds in groups.items():
        parts = [[r for r in rows if r["question_id"][:2] in kinds] for rows in (owner, rater)]
        result = agreement(*parts)
        for name, title in {"verdict": "对 / 不是对", "support": "支持 / 不支持"}.items():
            part = result[name]
            kappa = "算不出" if part["kappa"] is None else f"{part['kappa']:.2f}"
            different = "、".join(part["different"]) or "没有"
            print(
                f"{label}{title}：{part['agreed']}/{part['pairs']} 一致，κ {kappa}，"
                f"不一样的：{different}"
            )


def review(args: argparse.Namespace) -> None:
    owner, rater = both(args.set)
    result = agreement(owner, rater)
    different = {id_ for part in result.values() for id_ in part["different"]}
    mine, theirs = ({row["question_id"]: row for row in rows} for rows in (owner, rater))
    folder = PRIVATE / args.set
    items, _ = assemble(args.dir, args.set, folder)
    items = [
        item | {"before": {"你": mine[id_], "第二评分人": theirs[id_]}}
        for item in items
        if (id_ := item["question_id"]) in different
    ]
    hint = "这些题你和第二评分人判得不一样。请再看一遍，重新判；最后以你为准。"
    title = f"再看一遍：{len(items)} 道题"
    write_page(folder / "review.html", f"owner-{args.set}-final", title, hint, items)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    steps = parser.add_subparsers(dest="step", required=True)
    for name in ("make", "compare", "review"):
        step = steps.add_parser(name)
        if name != "compare":
            step.add_argument("dir", type=Path, help="the evaluation set folder")
        step.add_argument("--set", choices=list(SETS), required=True)
        if name == "make":
            step.add_argument("--batches", type=int, default=1, help="files for the second rater")
    args = parser.parse_args()
    {"make": make, "compare": compare, "review": review}[args.step](args)


if __name__ == "__main__":
    main()
