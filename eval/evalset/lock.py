"""Freezing a set: a lock file records what the set held when it was frozen.

The lock is committed (eval/locks/*.json). It holds only ids, counts, content hashes and the
split: no question text, so the lock of the private set can be committed too. A set matches its
lock when every file's content hash is the same and the split recomputed from the seed gives the
same ids. Document files are covered through docs.jsonl, which records each file's sha256; the
validator checks the files against it.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .jsonl import content_hash
from .schema import FILES, EvalSet
from .split import DEV_RATIO, SEED, SPLIT_FILES, split_records

LOCK_VERSION = 1


def fingerprint(evalset: EvalSet) -> dict[str, dict[str, Any]]:
    files: dict[str, dict[str, Any]] = {}
    for name in FILES:
        if name not in evalset.lines:
            continue
        records = evalset.records(name)
        files[name] = {
            "count": len(records),
            "sha256": content_hash(records),
            "ids": sorted(str(r.get("id")) for r in records),
        }
    return files


def compute_split(
    evalset: EvalSet, *, seed: int, dev_ratio: float
) -> dict[str, dict[str, list[str]]]:
    return {
        name: split_records(evalset.records(name), seed=seed, dev_ratio=dev_ratio)
        for name in SPLIT_FILES
        if name in evalset.lines
    }


def build_lock(
    evalset: EvalSet,
    *,
    name: str,
    frozen_on: str,
    split: bool,
    seed: int = SEED,
    dev_ratio: float = DEV_RATIO,
) -> dict[str, Any]:
    lock: dict[str, Any] = {
        "version": LOCK_VERSION,
        "set": name,
        "frozen_on": frozen_on,
        "files": fingerprint(evalset),
        "split": None,
    }
    if split:
        lock["split"] = {
            "seed": seed,
            "dev_ratio": dev_ratio,
            "stratified_by": ["type", "lang"],
            "files": compute_split(evalset, seed=seed, dev_ratio=dev_ratio),
        }
    return lock


def write_lock(path: Path, lock: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(lock, ensure_ascii=False, indent=1, sort_keys=True) + "\n"
    path.write_text(text, encoding="utf-8", newline="\n")


def read_lock(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"{path} is not a lock file")
    return value


def compare(lock: dict[str, Any], evalset: EvalSet) -> list[str]:
    """Differences between a set and its lock, in plain words. Empty when they match."""
    if lock.get("version") != LOCK_VERSION:
        return [f"锁文件版本是 {lock.get('version')}，工具只认 {LOCK_VERSION}"]
    diffs: list[str] = []
    then: dict[str, dict[str, Any]] = lock.get("files", {})
    now = fingerprint(evalset)
    for name in sorted(set(then) | set(now)):
        if name not in now:
            diffs.append(f"{name}：冻结时有，现在没有了")
            continue
        if name not in then:
            diffs.append(f"{name}：冻结时没有，现在多出来了")
            continue
        added = sorted(set(now[name]["ids"]) - set(then[name]["ids"]))
        removed = sorted(set(then[name]["ids"]) - set(now[name]["ids"]))
        if added:
            diffs.append(f"{name}：多了 {', '.join(added)}")
        if removed:
            diffs.append(f"{name}：少了 {', '.join(removed)}")
        if not added and not removed and now[name]["sha256"] != then[name]["sha256"]:
            diffs.append(f"{name}：编号没变，但内容改过了")
    split = lock.get("split")
    if split is not None:
        recomputed = compute_split(evalset, seed=split["seed"], dev_ratio=split["dev_ratio"])
        if recomputed != split["files"]:
            diffs.append("用锁文件里的种子重新切分，得到的 dev / test 和锁文件里的不一样")
    return diffs
