"""Descriptions of all pictures of the evaluation set (eval/METRICS.md section 10).

    uv run --project backend --extra ingest python eval/tools/describe_set.py

Run from the repository root, after eval/tools/ingest_set.py. Sends every picture the pipeline
would have described to DeepSeek, once, with the pipeline's code and prompt. The 14 that P2 had
described are taken over. Keeps the texts in data/reports/p3/descriptions.jsonl (private), so
nothing is paid twice, and writes the ingested set with them to
data/cache/ingested/eval_private-descriptions. Prints numbers only.
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(REPO / "backend"), str(REPO / "eval"), str(REPO / "eval/tools")]

from app.providers import DEEPSEEK  # noqa: E402
from compare_describers import (  # noqa: E402  # noqa: E402
    INGESTED,
    Keys,
    Row,
    picture_png,
    pictures_on,
    read_jsonl,
    write_jsonl,
)
from compare_describers import OUT as P2  # noqa: E402
from ingest.vision import NoDescription, VisionDescriber  # noqa: E402
from ingest_set import rechunk, write  # noqa: E402
from spending import CappedLedger  # noqa: E402

TEXTS = REPO / "data/reports/p3/descriptions.jsonl"
DESCRIBED = INGESTED.parent / "eval_private-descriptions"


def all_pictures() -> dict[str, Row]:
    found = {}
    for path in sorted(INGESTED.glob("*.json")):
        pages = json.loads(path.read_text(encoding="utf-8"))["pages"]
        for page in pages:
            found |= {p["picture"]: p for p in pictures_on(path.stem, page["page"])}
    return found


def main() -> None:
    pictures = all_pictures()
    rows = read_jsonl(TEXTS) if TEXTS.exists() else []
    if not rows:
        known = read_jsonl(P2 / "deepseek.jsonl")
        rows = [
            {"picture": r["picture"], "text": r["text"], "problem": r["problem"]} for r in known
        ]
    done = {row["picture"] for row in rows}
    ledger = CappedLedger()
    key = Keys().docmind_deepseek_api_key.get_secret_value()
    describer = VisionDescriber(DEEPSEEK, key, ledger)
    before, started = ledger.total(), time.monotonic()
    for number, (name, picture) in enumerate(pictures.items(), start=1):
        if name in done:
            continue
        text, problem = "", ""
        try:
            text = describer.describe(picture_png(picture), picture["caption"])
        except NoDescription as exc:
            problem = str(exc)
        rows.append({"picture": name, "text": text, "problem": problem})
        write_jsonl(TEXTS, rows)
        print(f"{number}/{len(pictures)}", end="\r", flush=True)

    texts = {row["picture"]: row["text"] for row in rows}
    DESCRIBED.mkdir(parents=True, exist_ok=True)
    used = 0
    for path in sorted(INGESTED.glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        for number, block in enumerate(data["blocks"]):
            if text := texts.get(f"{path.stem}-p{block['regions'][0]['page']}-{number}"):
                block["description"] = text
                used += 1
        rechunk(data)
        write(DESCRIBED / path.name, data)
    failed = [row["picture"] for row in rows if not row["text"]]
    print(f"{len(pictures)} 张图，{used} 条描述放进了文本块，没有描述的：{failed or '没有'}")
    spent, seconds = ledger.total() - before, time.monotonic() - started
    print(f"这一次花了 {spent:.4f} 元，{seconds:.0f} 秒")


if __name__ == "__main__":
    main()
