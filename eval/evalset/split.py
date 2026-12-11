"""Seeded dev/test split of the questions (qa and refusal).

Each question gets a rank from sha256("<seed>:<id>"), so the split depends only on the seed and
the ids: not on Python's random module, the platform or the order of lines. Within each file the
split is stratified by (type, lang) so that dev and test have the same mix; the number of dev
questions per stratum is allotted by largest remainder, which makes the file-level share as
close to the target as whole numbers allow.
"""

from __future__ import annotations

import hashlib
import math

from .jsonl import Record

SEED = 20261210
DEV_RATIO = 0.4
SPLIT_FILES = ("qa.jsonl", "refusal.jsonl")


def rank(seed: int, rid: str) -> str:
    return hashlib.sha256(f"{seed}:{rid}".encode()).hexdigest()


def stratum(record: Record) -> str:
    return f"{record.get('type')}/{record.get('lang')}"


def split_ids(
    items: list[tuple[str, str]], *, seed: int = SEED, dev_ratio: float = DEV_RATIO
) -> dict[str, list[str]]:
    """items: (id, stratum) pairs. Returns {"dev": [...], "test": [...]}, ids sorted."""
    if not 0 < dev_ratio < 1:
        raise ValueError("dev_ratio must be between 0 and 1")
    strata: dict[str, list[str]] = {}
    for rid, key in items:
        strata.setdefault(key, []).append(rid)
    target = math.floor(dev_ratio * len(items) + 0.5)
    quota = {key: dev_ratio * len(ids) for key, ids in strata.items()}
    share = {key: math.floor(q) for key, q in quota.items()}
    extra = target - sum(share.values())
    for key in sorted(strata, key=lambda k: (share[k] - quota[k], k))[:extra]:
        share[key] += 1
    dev: list[str] = []
    test: list[str] = []
    for key, ids in strata.items():
        ranked = sorted(ids, key=lambda rid: rank(seed, rid))
        dev += ranked[: share[key]]
        test += ranked[share[key] :]
    return {"dev": sorted(dev), "test": sorted(test)}


def split_records(
    records: list[Record], *, seed: int = SEED, dev_ratio: float = DEV_RATIO
) -> dict[str, list[str]]:
    return split_ids([(str(r["id"]), stratum(r)) for r in records], seed=seed, dev_ratio=dev_ratio)
