"""Fingerprint tests: the evaluation sets must still be exactly what was frozen.

- Public demo set (eval/public_demo/, committed): checked everywhere, CI included.
- Private set (data/eval_private/, not committed): checked on the machine that has it; skipped in
  CI. Set DOCMIND_EVAL_PRIVATE to check a copy somewhere else.

A set without a lock file has not been frozen yet, and its test is skipped with that reason.
To change a frozen set, the project owner first agrees; then re-freeze with --force, and the
lock's diff in git shows what changed.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from evalset.lock import compare, read_lock
from evalset.schema import validate

REPO = Path(__file__).resolve().parents[2]
LOCKS = REPO / "eval" / "locks"
PUBLIC = REPO / "eval" / "public_demo"
PRIVATE = Path(os.environ.get("DOCMIND_EVAL_PRIVATE", REPO / "data" / "eval_private"))


def check(root: Path, lock_path: Path, *, public: bool) -> None:
    if not lock_path.exists():
        pytest.skip(f"{lock_path.name} 还不存在：评测集还没冻结")
    if not root.is_dir():
        pytest.skip(f"{root} 不在这台机器上")
    evalset = validate(root, public=public)
    assert [str(e) for e in evalset.errors] == []
    assert compare(read_lock(lock_path), evalset) == []


def test_public_demo_matches_lock() -> None:
    check(PUBLIC, LOCKS / "public_demo.json", public=True)


def test_private_set_matches_lock() -> None:
    check(PRIVATE, LOCKS / "private.json", public=False)


def test_public_demo_lock_exists_when_the_set_does() -> None:
    if (PUBLIC / "docs.jsonl").exists():
        assert (LOCKS / "public_demo.json").exists(), "公开演示集还没冻结"


def test_private_lock_is_split_and_public_is_not() -> None:
    private, public = LOCKS / "private.json", LOCKS / "public_demo.json"
    if private.exists():
        assert read_lock(private)["split"] is not None
    if public.exists():
        assert read_lock(public)["split"] is None
