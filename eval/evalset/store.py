"""Writing records into a set's JSONL files, for the annotation tool and add-doc.

Edits touch only the line of the record being saved: every other line, including lines that do
not parse, is written back as it was. Files are replaced in one step (write a temporary file,
then rename), so an interrupted save never leaves half a file; a replace that Windows refuses is
retried. Output is UTF-8 without BOM, LF.
"""

from __future__ import annotations

import contextlib
import json
import re
import time
from collections.abc import Callable, Iterable
from pathlib import Path

from .documents import count_pages
from .jsonl import Record, file_sha256
from .schema import DRAFT_FILES, DRAFTS_DIR, FIELDS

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


# Windows refuses to replace a file that another program has open, and virus scanners and the
# search indexer open every new file for a moment. Seconds to wait between tries, 1.6 s in all.
RETRY_DELAYS = (0.02, 0.05, 0.1, 0.2, 0.4, 0.8)


def _retry(step: Callable[[], object]) -> None:
    for delay in RETRY_DELAYS:
        try:
            step()
            return
        except PermissionError:
            time.sleep(delay)
    step()


def write_text(path: Path, text: str) -> None:
    """Replace a file in one step. If it stays refused, the old file is left as it was."""
    tmp = path.with_name(path.name + ".tmp")
    try:
        _retry(lambda: tmp.write_text(text, encoding="utf-8", newline="\n"))
        _retry(lambda: tmp.replace(path))
    except PermissionError as exc:
        with contextlib.suppress(OSError):
            tmp.unlink(missing_ok=True)
        raise StoreError(f"{path.name} 正被别的程序占用，这次没有保存。过几秒再试一次") from exc


def _write(path: Path, lines: list[str]) -> None:
    write_text(path, "".join(line + "\n" for line in lines))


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


# -- drafts (D-011, D-013): Claude's drafts in <set>/drafts/, reviewed one by one ---------------

DRAFT_LOG = "log.json"
CONTENT_FIELDS = {
    "qa.jsonl": ("question", "lang", "type", "answer_points", "evidence"),
    "refusal.jsonl": ("question", "lang", "type", "why_absent"),
    "ocr.jsonl": ("doc", "page", "text"),
    "tables.jsonl": ("doc", "pages", "caption", "header_rows", "header_cols", "rows"),
}


def _content(name: str, record: Record) -> list[object]:
    """What the reviewer can change about a draft. A note or the searched keywords are not
    part of it: adding a note does not make a draft "edited"."""
    out: list[object] = []
    for key in CONTENT_FIELDS[name]:
        value = record.get(key)
        if key == "evidence" and isinstance(value, list):
            value = [
                (e.get("doc"), e.get("page"), str(e.get("where") or "").strip())
                for e in value
                if isinstance(e, dict)
            ]
        elif key == "answer_points" and isinstance(value, list):
            value = [str(v).strip() for v in value]
        elif key == "rows" and isinstance(value, list):
            value = [[" ".join(str(c).split()) for c in row] for row in value]
        elif key in ("caption", "header_cols"):  # optional: absent is the same as empty or 0
            value = str(value or "").strip()
        elif isinstance(value, str):
            value = value.strip()
        out.append(value)
    return out


def same_content(name: str, a: Record, b: Record) -> bool:
    return _content(name, a) == _content(name, b)


def drafts_path(root: Path, name: str) -> Path:
    return root / DRAFTS_DIR / name


def read_drafts(root: Path, name: str) -> list[Record]:
    return [rec for _, rec in _read(drafts_path(root, name)) if rec is not None]


def draft_log(root: Path) -> dict[str, dict[str, int]]:
    path = root / DRAFTS_DIR / DRAFT_LOG
    data = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    deleted = data.get("deleted", {}) if isinstance(data, dict) else {}
    return {"deleted": {name: int(deleted.get(name, 0)) for name in DRAFT_FILES}}


def _remove_draft(root: Path, name: str, draft_id: str) -> Record:
    if name not in DRAFT_FILES:
        raise StoreError(f"{name} 没有草稿")
    path = drafts_path(root, name)
    lines = _read(path)
    found = [rec for _, rec in lines if rec is not None and rec.get("id") == draft_id]
    if not found:
        raise StoreError(f"草稿里没有 {draft_id!r}，可能已经处理过了")
    _write(path, [raw for raw, rec in lines if rec is None or rec.get("id") != draft_id])
    return found[0]


def accept_draft(root: Path, name: str, draft_id: str, record: Record) -> tuple[str, str]:
    """Move a reviewed draft into the set. `record` is the draft as the reviewer left it; the
    origin is "claude" when its content is unchanged, else "claude_edited". Returns the new id
    and the origin.

    An OCR page is annotated once: if the set already has a record for the page and its text is
    still empty, the draft fills that record; if it has text, the draft is refused.

    Two files change: the record is saved first, then the draft is removed. If the draft cannot
    be removed, the save is undone, so a second try does not add it twice."""
    drafts = {rec.get("id"): rec for rec in read_drafts(root, name)}
    draft = drafts.get(draft_id)
    if draft is None:
        raise StoreError(f"草稿里没有 {draft_id!r}，可能已经处理过了")
    origin = "claude" if same_content(name, draft, record) else "claude_edited"
    final = {key: value for key, value in record.items() if key != "id"} | {"origin": origin}
    empty = _ocr_page(root, final) if name == "ocr.jsonl" else None
    if empty is not None and str(empty.get("text") or "").strip():
        raise StoreError(f"这一页已经有标注 {empty['id']}，没有采纳。要用草稿的话，先删掉它")
    if empty is not None:
        new_id = save(root, name, final | {"id": empty["id"]}, new=False)
    else:
        new_id = save(root, name, final, new=True)
    try:
        _remove_draft(root, name, draft_id)
    except StoreError as exc:
        try:
            if empty is not None:
                save(root, name, empty, new=False)
            else:
                delete(root, name, new_id)
        except StoreError:
            raise StoreError(
                f"已经存为 {new_id}，但草稿 {draft_id} 没能移走。请删掉这个草稿，不要再采纳一次"
            ) from exc
        raise StoreError("草稿没能移走，这次采纳已经撤销。过几秒再采纳一次") from exc
    return new_id, origin


def _ocr_page(root: Path, record: Record) -> Record | None:
    """The set's OCR record for the same page, if there is one."""
    page = (record.get("doc"), record.get("page"))
    for _, rec in _read(root / "ocr.jsonl"):
        if rec is not None and "id" in rec and (rec.get("doc"), rec.get("page")) == page:
            return rec
    return None


def delete_draft(root: Path, name: str, draft_id: str) -> None:
    """Drop a draft. Only the number of deleted drafts is kept (drafts/log.json)."""
    _remove_draft(root, name, draft_id)
    log = draft_log(root)
    log["deleted"][name] += 1
    try:
        write_text(root / DRAFTS_DIR / DRAFT_LOG, json.dumps(log, indent=1) + "\n")
    except StoreError as exc:
        raise StoreError("草稿已经删掉，但删掉的数量没能记上") from exc
