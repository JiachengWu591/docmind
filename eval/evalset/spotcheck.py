"""Spot check before the freeze (D-012): a random sample of Claude's questions, judged by hand.

The sample is drawn once and kept in <set>/review/spotcheck.json with a copy of every question
as it was drawn. Verdicts are about that copy, so correcting a question afterwards changes
neither the verdict nor the error rate.
"""

from __future__ import annotations

import datetime as dt
import json
import math
from pathlib import Path
from typing import Any

from .jsonl import Record
from .schema import QUESTION_FILES, EvalSet
from .split import rank
from .store import StoreError, same_content, write_text

PATH = Path("review") / "spotcheck.json"
SIZE = 30
# Not the seed of the dev/test split: dev is the questions with the lowest ranks under that one,
# so the same seed would draw nearly all of the sample from dev.
SEED = 20261212
DRAFTED = ("claude", "claude_edited")
VERDICTS = {"ok": "没问题", "wrong": "有错"}
Z95 = 1.959964


def wilson(hits: int, n: int, z: float = Z95) -> tuple[float, float]:
    """95% Wilson score interval of the proportion hits / n."""
    if not 0 <= hits <= n or n == 0:
        raise ValueError("need 0 <= hits <= n and n > 0")
    p, zz = hits / n, z * z
    middle = p + zz / (2 * n)
    half = z * math.sqrt(p * (1 - p) / n + zz / (4 * n * n))
    low, high = (middle - half) / (1 + zz / n), (middle + half) / (1 + zz / n)
    return max(low, 0.0), min(high, 1.0)


def read(root: Path) -> dict[str, Any] | None:
    path = root / PATH
    if not path.is_file():
        return None
    data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return data


def _write(root: Path, data: dict[str, Any]) -> None:
    write_text(root / PATH, json.dumps(data, ensure_ascii=False, indent=1) + "\n")


def draw(
    evalset: EvalSet, *, size: int = SIZE, seed: int = SEED, today: str | None = None
) -> dict[str, Any]:
    """Draw the sample and write it. Refuses if there is one already: drawing again until the
    sample looks good would make the error rate meaningless."""
    if read(evalset.root) is not None:
        raise StoreError(f"已经抽过了，名单在 {PATH.as_posix()}，不重新抽")
    pool = [
        (name, record)
        for name in QUESTION_FILES
        for record in evalset.records(name)
        if record.get("origin") in DRAFTED
    ]
    if len(pool) < size:
        raise StoreError(f"Claude 起草的题只有 {len(pool)} 道，不够抽 {size} 道")
    # In rank order, so whatever part has been judged from the top is a random sample too.
    pool.sort(key=lambda item: rank(seed, str(item[1]["id"])))
    data = {
        "seed": seed,
        "drawn_on": today or dt.date.today().isoformat(),
        "population": {name: sum(1 for file, _ in pool if file == name) for name in QUESTION_FILES},
        "items": [
            {"file": name, "record": record, "verdict": None, "comment": "", "checked_on": None}
            for name, record in pool[:size]
        ],
    }
    (evalset.root / PATH).parent.mkdir(exist_ok=True)
    _write(evalset.root, data)
    return data


def judge(root: Path, rid: str, verdict: str, comment: str, today: str | None = None) -> None:
    """Record the verdict on one drawn question; judging it again replaces the verdict."""
    if verdict not in VERDICTS:
        raise StoreError(f"结论只能是 {list(VERDICTS)}")
    data = read(root)
    items = [item for item in data["items"] if item["record"]["id"] == rid] if data else []
    if data is None or not items:
        raise StoreError(f"{rid!r} 不在抽查名单里")
    items[0] |= {
        "verdict": verdict,
        "comment": comment.strip(),
        "checked_on": today or dt.date.today().isoformat(),
    }
    _write(root, data)


def changed_since(item: dict[str, Any], records: dict[object, Record]) -> bool:
    """Has the question been edited or deleted since it was drawn?"""
    now = records.get(item["record"]["id"])
    return now is None or not same_content(item["file"], item["record"], now)


def summary(data: dict[str, Any]) -> dict[str, Any]:
    """Counts, the error rate and its 95% Wilson interval (None before the first verdict)."""
    items = data["items"]
    checked = [item for item in items if item["verdict"]]
    wrong = [item for item in checked if item["verdict"] == "wrong"]
    return {
        "size": len(items),
        "population": sum(data["population"].values()),
        "checked": len(checked),
        "wrong": len(wrong),
        "wrong_ids": [item["record"]["id"] for item in wrong],
        "rate": len(wrong) / len(checked) if checked else None,
        "interval": wilson(len(wrong), len(checked)) if checked else None,
    }
