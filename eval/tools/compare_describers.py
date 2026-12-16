"""Check the descriptions of pictures on the dev figure questions (eval/METRICS.md section 4).

    uv run --project backend --extra ingest python eval/tools/compare_describers.py describe
    uv run --project backend --extra ingest python eval/tools/compare_describers.py blind
    uv run --project backend --extra ingest python eval/tools/compare_describers.py score
    uv run --project backend --extra ingest python eval/tools/compare_describers.py apply

describe  sends the pictures on the answer pages of the dev questions of type `figure` to the
          service, each one once. The key is read from this project's .env and nowhere else.
          Answers are kept in data/reports/p2/describers/ (private), so nothing is paid twice.
blind     writes judge.jsonl, the descriptions in random order without the name of the service,
          and the pictures. Both are judged by reading; the verdicts go into verdicts.jsonl.
score     prints the table for the report and says which of the lines drawn in METRICS.md were
          crossed. Writes eval/rows/p2/describers.jsonl: ids, verdicts, tokens, cost. No text.
apply     puts the descriptions into the stored chunks, as the pipeline would have, in a copy of
          the ingested set, for `measure_parsing.py findable`.

Only DeepSeek by default (DECISIONS D-019). `--services deepseek,qwen` compares both.
Run from the repository root, after eval/tools/ingest_set.py.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import random
import sys
import time
from collections import defaultdict
from dataclasses import asdict
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(REPO / "backend"), str(REPO / "eval"), str(REPO / "eval/tools")]

from app.budget import Usage  # noqa: E402
from app.geometry import Region  # noqa: E402
from app.providers import SERVICES  # noqa: E402
from ingest.blocks import ParsedPage  # noqa: E402
from ingest.describe import MIN_PAGE_SHARE, render  # noqa: E402
from ingest.vision import PROMPT, NoDescription, VisionDescriber  # noqa: E402
from ingest_set import rechunk, write  # noqa: E402
from pydantic import SecretStr  # noqa: E402
from pydantic_settings import BaseSettings, SettingsConfigDict  # noqa: E402

from evalset.parsing_metrics import has_point  # noqa: E402

ROOT = REPO / "data/eval_private"
INGESTED = REPO / "data/cache/ingested/eval_private"
DESCRIBED = REPO / "data/cache/ingested/eval_private-described"
OUT = REPO / "data/reports/p2/describers"
ROWS = REPO / "eval/rows/p2/describers.jsonl"
SEED = 20261214
Row = dict[str, Any]

# Answers that are formulas: read, not matched word by word.
BY_HAND = {"qa-146", "qa-171"}

# METRICS section 4, fixed before the first call.
MIN_ANSWERED, MAX_WRONG_PICTURES, MAX_WITHOUT = 9, 3, 1


class Keys(BaseSettings):
    """Only from this project's .env: the environment may hold keys meant for something else."""

    model_config = SettingsConfigDict(env_file=REPO / ".env", extra="ignore")
    docmind_deepseek_api_key: SecretStr = SecretStr("")
    docmind_dashscope_api_key: SecretStr = SecretStr("")

    @classmethod
    def settings_customise_sources(cls, settings_cls: Any, **sources: Any) -> Any:
        return (sources["dotenv_settings"],)


class ListLedger:
    """Keeps the costs of this comparison. It is far below any limit: some 60 pictures."""

    def __init__(self) -> None:
        self.calls: list[Usage] = []

    def check(self) -> None:
        pass

    def record(self, usage: Usage) -> None:
        self.calls.append(usage)


def read_jsonl(path: Path) -> list[Row]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def write_jsonl(path: Path, rows: list[Row]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows)
    path.write_text(text, encoding="utf-8", newline="\n")


def dev_figure_questions() -> list[Row]:
    lock = json.loads((REPO / "eval/locks/private.json").read_text(encoding="utf-8"))
    dev = set(lock["split"]["files"]["qa.jsonl"]["dev"])
    return [q for q in read_jsonl(ROOT / "qa.jsonl") if q["id"] in dev and q["type"] == "figure"]


def pictures_on(doc: str, page: int) -> list[Row]:
    """The figures the pipeline would have described on a page."""
    data = json.loads((INGESTED / f"{doc}.json").read_text(encoding="utf-8"))
    [size] = [p for p in data["pages"] if p["page"] == page]
    found = []
    for number, block in enumerate(data["blocks"]):
        region = block["regions"][0]
        area = (region["x1"] - region["x0"]) * (region["y1"] - region["y0"])
        large = area >= MIN_PAGE_SHARE * size["width"] * size["height"]
        if block["kind"] == "figure" and region["page"] == page and large:
            found.append(
                {
                    "picture": f"{doc}-p{page}-{number}",
                    "doc": doc,
                    "region": region,
                    "width": size["width"],
                    "height": size["height"],
                    "caption": block["caption"],
                }
            )
    return found


def all_pictures() -> dict[str, Row]:
    return {
        picture["picture"]: picture
        for question in dev_figure_questions()
        for place in question["evidence"]
        for picture in pictures_on(place["doc"], place["page"])
    }


def pdf_of(doc: str) -> Path:
    [record] = [d for d in read_jsonl(ROOT / "docs.jsonl") if d["id"] == doc]
    source = ROOT / record["file"]
    return source if source.suffix == ".pdf" else INGESTED / f"{doc}.pdf"


def secret(name: str, picture: str) -> str:
    """Stands for a description while it is judged. Says nothing about who wrote it."""
    return hashlib.sha256(f"{SEED}:{name}:{picture}".encode()).hexdigest()[:8]


def picture_png(picture: Row) -> bytes:
    size = ParsedPage(picture["region"]["page"], picture["width"], picture["height"])
    return render(pdf_of(picture["doc"]), Region(**picture["region"]), size)


def describe(names: list[str]) -> None:
    keys = Keys()
    chosen = {name: getattr(keys, SERVICES[name].key_name.lower()) for name in names}
    missing = [SERVICES[n].key_name for n, key in chosen.items() if not key.get_secret_value()]
    if missing:
        raise SystemExit(f"还没有填：{', '.join(missing)}（写进 {REPO / '.env'}）")
    print("提示词 sha256", hashlib.sha256(PROMPT.encode()).hexdigest()[:16])
    for name, key in chosen.items():
        path = OUT / f"{name}.jsonl"
        rows = read_jsonl(path) if path.exists() else []
        done = {row["picture"] for row in rows}
        for picture_id, picture in all_pictures().items():
            if picture_id in done:
                continue  # one answer per picture, whatever it was
            ledger = ListLedger()
            describer = VisionDescriber(SERVICES[name], key.get_secret_value(), ledger)
            retries: list[float] = []
            describer.wait = lambda seconds, log=retries: (log.append(seconds), time.sleep(seconds))
            png = picture_png(picture)
            started = time.perf_counter()
            text, problem = "", ""
            try:
                text = describer.describe(png, picture["caption"])
            except NoDescription as exc:
                problem = str(exc)
                if not ledger.calls:
                    # Nothing was answered: a wrong key, no money, no connection. Not a verdict
                    # on the service, so it is not kept, and can be tried again.
                    raise SystemExit(f"{name} {picture_id}: {problem}") from exc
            usage = [asdict(call) | {"cost": float(call.cost)} for call in ledger.calls]
            rows.append(
                {
                    "picture": picture_id,
                    "text": text,
                    "problem": problem,
                    "seconds": round(time.perf_counter() - started, 2),
                    "retries": len(retries),
                    "usage": usage,
                }
            )
            write_jsonl(path, rows)
            print(f"{name} {picture_id}: {problem or f'{len(text)} 字'}", flush=True)


def blind(names: list[str]) -> None:
    rows = [
        {"key": secret(name, row["picture"]), "picture": row["picture"], "text": row["text"]}
        for name in names
        for row in read_jsonl(OUT / f"{name}.jsonl")
    ]
    random.Random(SEED).shuffle(rows)  # noqa: S311 - an order, not a secret
    write_jsonl(OUT / "judge.jsonl", rows)
    pictures = OUT / "pictures"
    pictures.mkdir(exist_ok=True)
    for picture_id, picture in all_pictures().items():
        (pictures / f"{picture_id}.png").write_bytes(picture_png(picture))
    print(f"{len(rows)} 条描述写进 {OUT / 'judge.jsonl'}，图在 {pictures}")


def score(names: list[str]) -> None:
    """verdicts.jsonl, one line per description: {"key", "wrong", "left_out", "points",
    "contradicts"}. The first two count; `points` says for the questions read by hand whether
    the answer is there; `contradicts` lists questions it would lead to a wrong answer."""
    verdicts = {row["key"]: row for row in read_jsonl(OUT / "verdicts.jsonl")}
    questions = [
        question
        for question in dev_figure_questions()
        if any(pictures_on(place["doc"], place["page"]) for place in question["evidence"])
    ]
    results: list[Row] = []
    table: dict[str, list[str]] = defaultdict(list)
    crossed: list[str] = []
    for name in names:
        model = SERVICES[name].model
        rows = {row["picture"]: row for row in read_jsonl(OUT / f"{name}.jsonl")}
        verdict = {picture: verdicts[secret(name, picture)] for picture in rows}
        hits = {}
        for question in questions:
            pictures = [
                picture["picture"]
                for place in question["evidence"]
                for picture in pictures_on(place["doc"], place["page"])
            ]
            points = question["answer_points"]
            hits[question["id"]] = any(
                bool(verdict[picture]["points"].get(question["id"]))
                if question["id"] in BY_HAND
                else all(has_point(point, rows[picture]["text"]) for point in points)
                for picture in pictures
            )
            results.append(
                {
                    "service": model,
                    "question": question["id"],
                    "pictures": len(pictures),
                    "answer_in_description": hits[question["id"]],
                }
            )
        wrong = sum(v["wrong"] > 0 for v in verdict.values())
        without = sum(not row["text"] for row in rows.values())
        against = sorted({q for v in verdict.values() for q in v["contradicts"]})
        calls = [call for row in rows.values() for call in row["usage"]]
        seconds = sorted(row["seconds"] for row in rows.values())
        results += [
            {
                "service": model,
                "picture": picture,
                "described": bool(row["text"]),
                "wrong": verdict[picture]["wrong"],
                "left_out": verdict[picture]["left_out"],
                "input_tokens": sum(call["input_tokens"] for call in row["usage"]),
                "output_tokens": sum(call["output_tokens"] for call in row["usage"]),
                "cost_cny": round(sum(call["cost"] for call in row["usage"]), 6),
                "seconds": row["seconds"],
                "retries": row["retries"],
            }
            for picture, row in rows.items()
        ]
        missed = [question for question, hit in hits.items() if not hit]
        table["描述里有完整答案的题"].append(f"{sum(hits.values())} / {len(hits)}")
        table["没有的"].append("、".join(missed) or "–")
        table["有说错的图"].append(f"{wrong} / {len(rows)}")
        table["说错的地方"].append(str(sum(v["wrong"] for v in verdict.values())))
        table["有漏说的图"].append(str(sum(v["left_out"] > 0 for v in verdict.values())))
        table["和标注答案相反的题"].append("、".join(against) or "0")
        table["没有得到描述的图"].append(str(without))
        table["调用次数 / 重试次数"].append(
            f"{len(calls)} / {sum(row['retries'] for row in rows.values())}"
        )
        table["费用合计（元）"].append(f"{sum(call['cost'] for call in calls):.4f}")
        table["平均每张费用（元）"].append(f"{sum(c['cost'] for c in calls) / len(rows):.4f}")
        table["平均输入 / 输出 token"].append(
            f"{sum(c['input_tokens'] for c in calls) / len(calls):.0f}"
            f" / {sum(c['output_tokens'] for c in calls) / len(calls):.0f}"
        )
        table["每张耗时，中位数 / 最慢（秒）"].append(
            f"{seconds[len(seconds) // 2]:.1f} / {seconds[-1]:.1f}"
        )
        for bad, line in (
            (sum(hits.values()) < MIN_ANSWERED, f"有完整答案的题少于 {MIN_ANSWERED} 道"),
            (wrong > MAX_WRONG_PICTURES, f"有说错的图多于 {MAX_WRONG_PICTURES} 张"),
            (bool(against), "有题和标注的答案相反"),
            (without > MAX_WITHOUT, f"没有得到描述的图多于 {MAX_WITHOUT} 张"),
        ):
            if bad:
                crossed.append(f"{name}：{line}")
    print("| | " + " | ".join(names) + " |\n|---|" + "---|" * len(names))
    for label, values in table.items():
        print(f"| {label} | {' | '.join(values)} |")
    print("\n碰到的线：" + ("；".join(crossed) or "没有"))
    write_jsonl(ROWS, results)


def apply(names: list[str]) -> None:
    [name] = names
    texts = {row["picture"]: row["text"] for row in read_jsonl(OUT / f"{name}.jsonl")}
    DESCRIBED.mkdir(parents=True, exist_ok=True)
    used = 0
    for path in sorted(INGESTED.glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        for number, block in enumerate(data["blocks"]):
            page = block["regions"][0]["page"]
            if text := texts.get(f"{path.stem}-p{page}-{number}"):
                block["description"] = text
                used += 1
        rechunk(data)
        write(DESCRIBED / path.name, data)
    print(f"{used} 条描述放进了 {DESCRIBED}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("step", choices=["describe", "blind", "score", "apply"])
    parser.add_argument("--services", default="deepseek", help="comma separated")
    arguments = parser.parse_args()
    steps = {"describe": describe, "blind": blind, "score": score, "apply": apply}
    steps[arguments.step](arguments.services.split(","))
