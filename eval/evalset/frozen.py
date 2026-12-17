"""What must not change between choosing the settings on dev and asking the test questions.

eval/locks/p3_test.json lists the files that decide an answer, its verdict or its numbers, each
with its sha256. The script that asks the test questions compares all of them first and stops at
the first run that does not match (eval/METRICS.md section 13). Nothing here reads a question.
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

# Relative to the repository. A pattern that matches nothing is an error, not an empty set.
PATTERNS = [
    "backend/answer/*.py",
    "backend/app/*.py",
    "backend/ingest/*.py",
    "backend/retrieval/*.py",
    "backend/migrations/versions/*.py",
    "backend/Dockerfile",
    "backend/pyproject.toml",
    "backend/uv.lock",
    "docker-compose.yml",
    "eval/compose.limits.yml",
    "scripts/models.json",
    "eval/METRICS.md",
    "eval/judging/second_rater.md",
    "eval/locks/private.json",
    "eval/evalset/*.py",
    "eval/tools/ask_in_docker.py",
    "eval/tools/compare_describers.py",
    "eval/tools/ingest_set.py",
    "eval/tools/judging_sheet.py",
    "eval/tools/measure_answers.py",
    "eval/tools/measure_retrieval.py",
    "eval/tools/spending.py",
]
# The rules for judging, inside a document that goes on growing.
DECISIONS = "docs/DECISIONS.md"
RULES = ["D-006", "D-028"]
# Private, so only on the computer that has them: the parsed documents with their descriptions.
DATA = ["data/eval_private/docs.jsonl", "data/cache/ingested/eval_private-descriptions/*.json"]


def digest(content: bytes) -> str:
    """The same on Windows and Linux, whatever line ends git wrote."""
    return hashlib.sha256(content.replace(b"\r\n", b"\n")).hexdigest()


def _matching(repo: Path, patterns: list[str]) -> list[Path]:
    found: list[Path] = []
    for pattern in patterns:
        paths = sorted(repo.glob(pattern))
        if not paths:
            raise FileNotFoundError(pattern)
        found += paths
    return found


def rule(text: str, name: str) -> str:
    """One entry of docs/DECISIONS.md, without the entries around it."""
    match = re.search(rf"^## {name}  .*?(?=^## |\Z)", text, re.MULTILINE | re.DOTALL)
    if match is None:
        raise ValueError(f"no entry {name}")
    return match[0].rstrip() + "\n"


def build(repo: Path) -> dict[str, Any]:
    decisions = (repo / DECISIONS).read_text(encoding="utf-8")
    data = hashlib.sha256()
    for path in _matching(repo, DATA):
        data.update(f"{path.name} {digest(path.read_bytes())}\n".encode())
    return {
        "files": {
            path.relative_to(repo).as_posix(): digest(path.read_bytes())
            for path in _matching(repo, PATTERNS)
        },
        "rules": {name: digest(rule(decisions, name).encode()) for name in RULES},
        "data": data.hexdigest(),
    }


def differences(then: dict[str, Any], now: dict[str, Any]) -> list[str]:
    """In plain words. Empty if nothing changed."""
    found = []
    for part in ("files", "rules"):
        before, after = then[part], now[part]
        found += [f"没有了：{name}" for name in sorted(before.keys() - after.keys())]
        found += [f"多出来：{name}" for name in sorted(after.keys() - before.keys())]
        both = sorted(before.keys() & after.keys())
        found += [f"改过：{name}" for name in both if before[name] != after[name]]
    if then["data"] != now["data"]:
        found.append("改过：解析好的文档或图片描述（data/，不在仓库里）")
    return found


def read(path: Path) -> dict[str, Any]:
    manifest: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return manifest


def check(repo: Path, manifest: Path) -> str:
    """The digest of the manifest, if everything still is as it says. Raises ValueError if not."""
    if not manifest.exists():
        raise ValueError(f"还没有冻结清单：{manifest.name}")
    if found := differences(read(manifest), build(repo)):
        raise ValueError("和冻结清单不一致：\n  " + "\n  ".join(found))
    return digest(manifest.read_bytes())
