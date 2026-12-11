"""Writing records into a set's JSONL files, for the annotation tool and add-doc.

Edits touch only the line of the record being saved: every other line, including lines that do
not parse, is written back as it was. Files are replaced in one step (write a temporary file,
then rename), so an interrupted save never leaves half a file. Output is UTF-8 without BOM, LF.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable
from pathlib import Path

from .documents import count_pages
from .jsonl import Record, file_sha256
from .schema import FIELDS

EDITABLE = ("qa.jsonl", "refusal.jsonl", "ocr.jsonl", "tables.jsonl")
ID_PREFIX = {"qa.jsonl": "qa-", "refusal.jsonl": "rf-", "ocr.jsonl": "ocr-", "tables.jsonl": "tb-"}


class StoreError(ValueError):
    """A save that cannot be done as asked (unknown id, wrong file). The message is shown to the
    annotator and never contains record text."""


def ordered(name: str, record: Record) -> Record:
    """Fields in the order eval/FORMAT.md lists them (id first); unknown fields last."""
    spec = FIELDS[name]
    first = {key: record[key] for key in spec if key in record}
    return first | {key: value for key, value in record.items() if key not in spec}


def dumps(record: Record) -> str:
    return json.dumps(record, ensure_ascii=False)


def next_id(prefix: str, ids: Iterable[object], width: int = 3) -> str:
    """One past the largest number used with this prefix: qa-007 -> qa-008."""
    pattern = re.compile(re.escape(prefix) + r"(\d+)$")
    numbers = [int(m.group(1)) for i in ids if isinstance(i, str) and (m := pattern.match(i))]
    return f"{prefix}{max(numbers, default=0) + 1:0{width}d}"


def _read(path: Path) -> list[tuple[str, Record | None]]:
    if not path.exists():
        return []
    lines: list[tuple[str, Record | None]] = []
    for raw in path.read_text(encoding="utf-8-sig").splitlines():
        try:
            value = json.loads(raw) if raw.strip() else None
        except json.JSONDecodeError:
            value = None
        lines.append((raw, value if isinstance(value, dict) else None))
    return lines


def _write(path: Path, lines: list[str]) -> None:
    text = "".join(line + "\n" for line in lines)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8", newline="\n")
    tmp.replace(path)


def ids(root: Path, name: str) -> list[str]:
    return [str(rec["id"]) for _, rec in _read(root / name) if rec is not None and "id" in rec]


def save(root: Path, name: str, record: Record, *, new: bool) -> str:
    """Add a record (new=True: the next free id is assigned) or replace the record with the same
    id. Returns the id."""
    if name not in EDITABLE:
        raise StoreError(f"不能用标注工具改 {name}")
    path = root / name
    lines = _read(path)
    existing = [rec.get("id") for _, rec in lines if rec is not None]
    if new:
        rid = next_id(ID_PREFIX[name], existing)
        record = {**record, "id": rid}
    else:
        given = record.get("id")
        if not isinstance(given, str) or given not in existing:
            raise StoreError(f"{name} 里没有编号 {given!r}，可能已经被删掉了")
        rid = given
    text = dumps(ordered(name, record))
    out: list[str] = []
    replaced = False
    for raw, rec in lines:
        if not replaced and not new and rec is not None and rec.get("id") == rid:
            out.append(text)
            replaced = True
        else:
            out.append(raw)
    if new:
        out.append(text)
    _write(path, out)
    return rid


def delete(root: Path, name: str, rid: str) -> None:
    if name not in EDITABLE:
        raise StoreError(f"不能用标注工具改 {name}")
    path = root / name
    lines = _read(path)
    out = [raw for raw, rec in lines if rec is None or rec.get("id") != rid]
    if len(out) == len(lines):
        raise StoreError(f"{name} 里没有编号 {rid!r}")
    _write(path, out)


def add_doc(
    root: Path, path: Path, *, doc_id: str, kind: str, lang: str, title: str | None = None
) -> Record:
    """Register a document: sha256 and page count are computed, one line is appended."""
    root, path = root.resolve(), path.resolve()
    if not path.is_relative_to(root):
        raise StoreError(f"文件要放在评测集目录 {root} 里面（建议放进 docs/）")
    record: Record = {
        "id": doc_id,
        "file": path.relative_to(root).as_posix(),
        "sha256": file_sha256(path),
        "pages": count_pages(path),
        "kind": kind,
        "lang": lang,
    }
    if title:
        record["title"] = title
    docs = root / "docs.jsonl"
    lines = [raw for raw, _ in _read(docs)]
    _write(docs, [*lines, dumps(record)])
    return record
