from __future__ import annotations

import random

import pytest

from evalset.split import rank, split_ids


def items(n: int, strata: int = 1) -> list[tuple[str, str]]:
    return [(f"qa-{i:03d}", f"s{i % strata}") for i in range(n)]


def test_known_split_does_not_drift() -> None:
    # Pins the algorithm: if this changes, every frozen split would change with it.
    assert rank(20261210, "qa-001")[:12] == "f5d9c10d2f14"
    assert split_ids(items(10)) == {
        "dev": ["qa-002", "qa-003", "qa-005", "qa-008"],
        "test": ["qa-000", "qa-001", "qa-004", "qa-006", "qa-007", "qa-009"],
    }


def test_partition_and_ratio() -> None:
    result = split_ids(items(103, strata=7))
    dev, test = set(result["dev"]), set(result["test"])
    assert dev.isdisjoint(test)
    assert dev | test == {rid for rid, _ in items(103)}
    assert len(dev) == 41  # round(0.4 * 103)


def test_order_of_input_does_not_matter() -> None:
    shuffled = items(50, strata=4)
    random.Random(1).shuffle(shuffled)
    assert split_ids(shuffled) == split_ids(items(50, strata=4))


def test_seed_matters() -> None:
    assert split_ids(items(30), seed=1) != split_ids(items(30), seed=2)


def test_each_stratum_gets_its_share() -> None:
    pairs = [(f"qa-{i:03d}", "table" if i < 10 else "fact") for i in range(60)]
    dev = set(split_ids(pairs)["dev"])
    assert sum(rid in dev for rid, s in pairs if s == "table") == 4
    assert sum(rid in dev for rid, s in pairs if s == "fact") == 20


def test_small_strata_add_up_to_the_target() -> None:
    # Seven strata of three: 0.4 * 3 = 1.2 each, floors sum to 7, target is round(8.4) = 8.
    result = split_ids(items(21, strata=7))
    assert len(result["dev"]) == 8


def test_bad_ratio() -> None:
    with pytest.raises(ValueError):
        split_ids(items(5), dev_ratio=1.0)
