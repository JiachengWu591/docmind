"""Reading JSONL files and hashing their content independently of formatting."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

Record = dict[str, Any]


@dataclass(frozen=True)
class Line:
    number: int  # 1-based line number in the file
    record: Record


@dataclass(frozen=True)
class ParseError:
    number: int
    message: str


def read_jsonl(path: Path) -> tuple[list[Line], list[ParseError], bool]:
    """Parse one JSON object per line. Blank lines are skipped.

    Returns the parsed lines, the lines that could not be parsed, and whether the file started
    with a UTF-8 byte order mark (allowed, but reported: some Windows editors add one).
    """
    raw = path.read_bytes()
    bom = raw.startswith(b"\xef\xbb\xbf")
    text = raw.decode("utf-8-sig")
    lines: list[Line] = []
    errors: list[ParseError] = []
    for number, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        try:
            value = json.loads(line)
        except json.JSONDecodeError as exc:
            errors.append(ParseError(number, f"不是合法的 JSON：{exc.msg}（第 {exc.colno} 列）"))
            continue
        if not isinstance(value, dict):
            errors.append(ParseError(number, "每行必须是一个 JSON 对象 {...}"))
            continue
        lines.append(Line(number, value))
    return lines, errors, bom


def canonical(record: Record) -> str:
    """One record as canonical JSON: sorted keys, no spaces, non-ASCII kept as is."""
    return json.dumps(record, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def content_hash(records: list[Record]) -> str:
    """sha256 over the records sorted by id, each in canonical JSON.

    Line endings, key order, blank lines and the order of lines do not change the hash; any
    change to a value does. Ties (and records without an id) are ordered by their canonical text.
    """
    rows = sorted((str(r.get("id", "")), canonical(r)) for r in records)
    digest = hashlib.sha256()
    for _, row in rows:
        digest.update(row.encode("utf-8"))
        digest.update(b"\n")
    return digest.hexdigest()


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()
