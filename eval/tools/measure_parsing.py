"""The parsing metrics of P2, as defined in eval/METRICS.md.

    uv run --project eval python eval/tools/measure_parsing.py ocr      data/eval_private
    uv run --project eval python eval/tools/measure_parsing.py tables   data/eval_private
    uv run --project eval python eval/tools/measure_parsing.py findable data/eval_private

Run from the repository root, after eval/tools/ingest_set.py has ingested the set (for
`findable`, also with --no-tables and --no-ocr, see METRICS section 3).

Prints Markdown for the report and writes one line per page, table or question to
eval/rows/p2/*.jsonl. Those lines hold ids and numbers only, nothing of the documents, questions
or annotations, and are committed. `findable` reads the dev questions and no others.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import Counter, defaultdict
from collections.abc import Iterable
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from evalset import parsing_metrics as pm  # noqa: E402
from evalset.tables import Cell, resolve  # noqa: E402

EVAL = Path(__file__).resolve().parents[1]
ROWS = EVAL / "rows" / "p2"
CACHE = Path("data/cache/ingested")
Row = dict[str, Any]

# Judged by reading, not by the word rule (METRICS section 3).
BY_HAND = {"qa-002", "qa-063", "qa-080", "qa-114", "qa-115", "qa-146", "qa-171"}
SETTINGS = {"A": "-text", "B": "-ocr", "C": ""}
# C with descriptions of pictures: counted once compare_describers.py apply has made that copy.
DESCRIBED = "-described"


def read_jsonl(path: Path) -> list[Row]:
    lines = path.read_text(encoding="utf-8-sig").splitlines()
    return [json.loads(line) for line in lines if line.strip()]


def write_rows(name: str, rows: Iterable[Row]) -> None:
    ROWS.mkdir(parents=True, exist_ok=True)
    text = "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows)
    (ROWS / f"{name}.jsonl").write_text(text, encoding="utf-8", newline="\n")
    print(f"\n逐条结果：eval/rows/p2/{name}.jsonl")


def ingested(root: Path, suffix: str, doc: str) -> Row:
    path = CACHE / f"{root.resolve().name}{suffix}" / f"{doc}.json"
    data: Row = json.loads(path.read_text(encoding="utf-8"))
    return data


def percent(value: float) -> str:
    return f"{value:.1%}"


def interval(low: float, high: float) -> str:
    return f"{percent(low)}–{percent(high)}"


# --- OCR ----------------------------------------------------------------------------------------


def lines_of(block: Row, inside_figures: bool) -> list[str]:
    """A block as the annotation would write it (METRICS section 1)."""
    caption = [block["caption"]] if block["caption"] else []
    if block["kind"] == "formula":
        return []
    if block["kind"] == "figure":
        return caption + ([block["text"]] if inside_figures and block["text"] else [])
    if block["kind"] == "table":
        rows: dict[int, list[tuple[int, str]]] = defaultdict(list)
        for cell in block["table"]["cells"]:
            if cell["text"].strip():
                rows[cell["row"]].append((cell["col"], cell["text"]))
        return caption + [" ".join(text for _, text in sorted(rows[row])) for row in sorted(rows)]
    return [block["text"]]


def measure_ocr(root: Path) -> None:
    kinds = {doc["id"]: doc["kind"] for doc in read_jsonl(root / "docs.jsonl")}
    rows, strict, loose = [], {}, {}
    foreign: Counter[str] = Counter()
    for record in sorted(read_jsonl(root / "ocr.jsonl"), key=lambda r: str(r["doc"])):
        doc = record["doc"]
        blocks = [b for b in ingested(root, "", doc)["blocks"] if record["page"] in b["pages"]]
        reference = pm.normalize_text(record["text"])
        texts = {
            inside: [line for block in blocks for line in lines_of(block, inside)]
            for inside in (False, True)
        }
        strict[doc] = pm.edits(reference, pm.normalize_text("\n".join(texts[False])))
        loose[doc] = pm.edits(reference, pm.normalize_text("\n".join(texts[True])))
        foreign[doc] = pm.foreign_chars(record["text"], texts[False])
        page = strict[doc]
        rows.append(
            {
                "id": record["id"],
                "doc": doc,
                "kind": kinds[doc],
                "chars": page.chars,
                "substituted": page.substituted,
                "deleted": page.deleted,
                "inserted": page.inserted,
                "inserted_foreign": foreign[doc],
                "errors_with_figure_text": loose[doc].errors,
            }
        )

    print("| 图 | 字符数 | 错误率 | 替换 | 漏 | 多 | 其中界面文字 | 算上图里的字 |")
    print("|---|---|---|---|---|---|---|---|")
    for doc, page in strict.items():
        print(
            f"| {doc} | {page.chars} | {percent(page.errors / page.chars)} | {page.substituted} "
            f"| {page.deleted} | {page.inserted} | {foreign[doc]} "
            f"| {percent(loose[doc].errors / page.chars)} |"
        )
    print("\n| 范围 | 错误率 | 95% 区间 | 替换 | 漏 | 多 | 其中界面文字 | 算上图里的字 |")
    print("|---|---|---|---|---|---|---|---|")
    for name, wanted in {
        "**全部 20 页**": {"screenshot", "photo"},
        "截图": {"screenshot"},
        "拍屏照片": {"photo"},
    }.items():
        docs = [doc for doc in strict if kinds[doc] in wanted]
        pages = [strict[doc] for doc in docs]
        print(
            f"| {name} | {percent(pm.error_rate(pages))} "
            f"| {interval(*pm.bootstrap_interval(pages))} "
            f"| {sum(p.substituted for p in pages)} | {sum(p.deleted for p in pages)} "
            f"| {sum(p.inserted for p in pages)} | {sum(foreign[doc] for doc in docs)} "
            f"| {percent(pm.error_rate(loose[doc] for doc in docs))} |"
        )
    write_rows("ocr", rows)


# --- Tables -------------------------------------------------------------------------------------


# Docling writes curly quotation marks as straight ones. METRICS.md did not foresee that and stays
# as it is; the score with both written the same way is reported next to it.
STRAIGHT = str.maketrans({"\u2018": "'", "\u2019": "'", "\u201c": '"', "\u201d": '"'})


def score_tables(
    root: Path, same_quotes: bool
) -> tuple[dict[str, pm.TableScore], dict[str, tuple[str, int]]]:
    """The score of every annotated table, and where it is."""

    def text(value: str) -> str:
        return value.translate(STRAIGHT) if same_quotes else value

    by_page: dict[tuple[str, int], list[Row]] = defaultdict(list)
    for record in read_jsonl(root / "tables.jsonl"):
        by_page[record["doc"], record["pages"][0]].append(record)
    scores, places = {}, {}
    for (doc, page), records in by_page.items():
        found = [
            pm.make_grid(
                [
                    Cell(
                        c["row"],
                        c["col"],
                        c.get("rowspan", 1),
                        c.get("colspan", 1),
                        text(c["text"]),
                    )
                    for c in block["table"]["cells"]
                ],
                block["table"]["rows"],
                block["table"]["cols"],
            )
            for block in ingested(root, "", doc)["blocks"]
            if block["kind"] == "table" and page in block["pages"]
        ]
        expected = []
        for record in records:
            rows = [[text(value) for value in row] for row in record["rows"]]
            cells, problems = resolve(rows)
            if problems:
                raise SystemExit(f"{record['id']}: {problems}")
            expected.append(pm.make_grid(cells, len(rows), len(rows[0])))
        matches = pm.pair_tables(expected, found)
        for record, grid, match in zip(records, expected, matches, strict=True):
            scores[record["id"]] = pm.score_table(grid, None if match is None else found[match])
            places[record["id"]] = (doc, page)
    return scores, places


def measure_tables(root: Path) -> None:
    kinds = {doc["id"]: doc["kind"] for doc in read_jsonl(root / "docs.jsonl")}
    scores, places = score_tables(root, same_quotes=False)
    quotes_aside, _ = score_tables(root, same_quotes=True)

    # Pages without a text layer: the table is part of a picture, so its text comes from OCR.
    pictures = {
        table
        for table, (doc, page) in places.items()
        if kinds[doc] in ("screenshot", "photo") or (doc, page) in PICTURE_TABLES
    }
    print("| 表 | 位置 | 得分 | 对上 / 标注 / 识别 | 结构全对 | 全部全对 |")
    print("|---|---|---|---|---|---|")
    for table in sorted(scores):
        score, (doc, page) = scores[table], places[table]
        print(
            f"| {table} | {doc} 第 {page} 页{'（图）' if table in pictures else ''} "
            f"| {percent(score.score)} | {score.matched} / {score.expected} / {score.found} "
            f"| {'是' if score.same_structure else ''} | {'是' if score.exact else ''} |"
        )
    print("\n| 范围 | 表 | 平均得分 | 找到 | 结构全对 | 全部全对 | 所有格子合在一起 |")
    print("|---|---|---|---|---|---|---|")
    for name, tables in {
        "**全部**": set(scores),
        "有文字层": set(scores) - pictures,
        "在图片里": pictures,
    }.items():
        part = [scores[table] for table in tables]
        n = len(part)
        same, exact = sum(s.same_structure for s in part), sum(s.exact for s in part)
        pooled = 2 * sum(s.matched for s in part) / sum(s.expected + s.found for s in part)
        print(
            f"| {name} | {n} | {percent(sum(s.score for s in part) / n)} "
            f"| {sum(s.found > 0 for s in part)} "
            f"| {same}（{interval(*pm.wilson(same, n))}） "
            f"| {exact}（{interval(*pm.wilson(exact, n))}） | {percent(pooled)} |"
        )
    better = [table for table in sorted(scores) if quotes_aside[table] != scores[table]]
    part = list(quotes_aside.values())
    average = percent(sum(s.score for s in part) / len(part))
    print(
        f"\n附加：弯引号和直引号当成一样，平均得分 {average}，全部全对"
        f" {sum(s.exact for s in part)} 张。受影响的表：{', '.join(better)}"
    )
    write_rows(
        "tables",
        (
            {
                "id": table,
                "doc": places[table][0],
                "page": places[table][1],
                "in_picture": table in pictures,
                "matched": score.matched,
                "expected": score.expected,
                "found": score.found,
                "same_structure": score.same_structure,
                "exact": score.exact,
                "matched_quotes_aside": quotes_aside[table].matched,
            }
            for table, score in sorted(scores.items())
        ),
    )


# P1 report section 5: the tables without a text layer, besides the one on a screenshot.
PICTURE_TABLES = {("d03", 23), ("d04", 9), ("d04", 13), ("d05", 20)}


# --- Answers in chunks --------------------------------------------------------------------------


def chunks_on(root: Path, suffix: str, places: Iterable[tuple[str, int]]) -> list[str]:
    """The chunks with a region on one of these pages, heading and description included."""
    texts = []
    for doc in dict.fromkeys(doc for doc, _ in places):
        wanted = {page for other, page in places if other == doc}
        for chunk in ingested(root, suffix, doc)["chunks"]:
            if wanted & {region["page"] for region in chunk["regions"]}:
                parts = [chunk["heading"], chunk["text"], chunk.get("description")]
                texts.append("\n".join(filter(None, parts)))
    return texts


def measure_findable(root: Path, judged_path: Path) -> None:
    lock = json.loads((EVAL / "locks" / "private.json").read_text(encoding="utf-8"))
    dev = set(lock["split"]["files"]["qa.jsonl"]["dev"])
    questions = [q for q in read_jsonl(root / "qa.jsonl") if q["id"] in dev]
    judged: dict[str, dict[str, bool]] = defaultdict(dict)
    if judged_path.exists():
        for row in read_jsonl(judged_path):
            judged[row["id"]][row["setting"]] = row["found"]

    settings = dict(SETTINGS)
    if (CACHE / f"{root.resolve().name}{DESCRIBED}").exists():
        settings["C+"] = DESCRIBED

    rows = []
    for question in questions:
        row: Row = {"id": question["id"], "type": question["type"]}
        places = [(place["doc"], place["page"]) for place in question["evidence"]]
        for setting, suffix in settings.items():
            points = question["answer_points"]
            chunks = chunks_on(root, suffix, places)
            in_one = any(all(pm.has_point(p, chunk) for p in points) for chunk in chunks)
            if question["id"] in BY_HAND:
                row[setting] = judged[question["id"]].get(setting)
                if setting == "C+" and chunks == chunks_on(root, SETTINGS["C"], places):
                    row[setting] = row["C"]  # nothing new to read
                continue
            anywhere = all(any(pm.has_point(p, chunk) for chunk in chunks) for p in points)
            row[setting] = anywhere if question["type"] == "multi" else in_one
            row[f"{setting}_page"] = anywhere or any(
                all(pm.has_point(p, "\n".join(chunks_on(root, suffix, [place]))) for p in points)
                for place in places
            )
        rows.append(row)

    open_ = sorted({r["id"] for r in rows for s in settings if r[s] is None})
    if open_:
        print(f"还没判的题：{', '.join(open_)}（写进 {judged_path}）\n")
    types = ["fact", "number", "table", "figure", "formula", "multi"]
    names = ["A 只用文字层", "B 加上 OCR", "C 再加表格结构", "C 加图片描述"][: len(settings)]
    print(f"| 题型 | 题数 | {' | '.join(names)} |")
    print("|---|---|" + "---|" * len(names))
    for name in [*types, "**全部**"]:
        part = [r for r in rows if r["type"] == name or name == "**全部**"]
        cells = []
        for setting in settings:
            found = sum(bool(r[setting]) for r in part)
            extra = f"（{interval(*pm.wilson(found, len(part)))}）" if name == "**全部**" else ""
            cells.append(f"{found}{extra}")
        print(f"| {name} | {len(part)} | {' | '.join(cells)} |")
    for setting in settings:
        missing = [r["id"] for r in rows if not r[setting]]
        scattered = [r["id"] for r in rows if not r[setting] and r.get(f"{setting}_page")]
        print(f"\n{setting} 找不到 {len(missing)} 道：{', '.join(missing)}")
        print(f"  其中同一页里有、只是不在一块里：{', '.join(scattered) or '没有'}")
    write_rows("findable", rows)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("metric", choices=["ocr", "tables", "findable"])
    parser.add_argument("dir", type=Path, help="the evaluation set folder")
    parser.add_argument(
        "--judged", type=Path, default=Path("data/reports/p2/findable_judged.jsonl")
    )
    args = parser.parse_args()
    definition = hashlib.sha256((EVAL / "METRICS.md").read_bytes()).hexdigest()
    print(f"算法：eval/METRICS.md，sha256 {definition[:16]}…\n")
    if args.metric == "ocr":
        measure_ocr(args.dir)
    elif args.metric == "tables":
        measure_tables(args.dir)
    else:
        measure_findable(args.dir, args.judged)


if __name__ == "__main__":
    main()
