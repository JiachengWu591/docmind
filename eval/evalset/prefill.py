"""Reading the Docling prefill written by eval/tools/docling_prefill.py.

<set>/prefill/docling/<doc id>.json holds, per page, the tables Docling found (cells with spans)
and, for screenshots and photos, the OCR text. A prefill made from another version of the file
(different sha256) is not used.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .jsonl import Record
from .tables import Cell, to_rows

PREFILL_DIR = Path("prefill") / "docling"


def load(root: Path, doc: Record) -> dict[str, Any] | None:
    path = root / PREFILL_DIR / f"{doc['id']}.json"
    if not path.is_file():
        return None
    data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    if data.get("sha256") != doc.get("sha256"):
        return None
    return data


def _clean(text: object) -> str:
    # FORMAT §6 rule 3: a line break inside a cell is written as one space.
    return " ".join(str(text).split())


def header_count(cells: list[dict[str, Any]], size: int, axis: str, flag: str) -> int:
    """Leading rows (axis="row") or columns (axis="col") whose cells are all marked as headers.
    A row with no cell of its own (all covered by cells from above) continues the run."""
    count = 0
    for index in range(size):
        own = [c for c in cells if c.get(axis) == index]
        if own and not all(c.get(flag) for c in own):
            break
        if not own and count == 0:
            break
        count = index + 1
    return count if count < size else 0


def table_grid(table: dict[str, Any]) -> dict[str, Any]:
    """One Docling table as a starting point for a tables.jsonl record."""
    n_rows, n_cols = int(table["num_rows"]), int(table["num_cols"])
    raw: list[dict[str, Any]] = table["cells"]
    cells = [
        Cell(int(c["row"]), int(c["col"]), int(c["rowspan"]), int(c["colspan"]), _clean(c["text"]))
        for c in raw
    ]
    return {
        "caption": _clean(table.get("caption") or ""),
        "rows": to_rows(cells, n_rows, n_cols),
        "header_rows": header_count(raw, n_rows, "row", "column_header"),
        "header_cols": header_count(raw, n_cols, "col", "row_header"),
    }


def page(root: Path, doc: Record, number: int) -> dict[str, Any]:
    """What the prefill has for one page: {"tool", "text" (or None), "tables": [...]}."""
    data = load(root, doc)
    if data is None:
        return {"tool": None, "text": None, "tables": []}
    entry = data.get("pages", {}).get(str(number), {})
    return {
        "tool": data.get("tool"),
        "text": entry.get("text"),
        "tables": [table_grid(t) for t in entry.get("tables", [])],
    }


def texts(root: Path, doc: Record) -> list[str]:
    """OCR text of every page ("" where there is none), for keyword search over images."""
    data = load(root, doc)
    pages = int(doc.get("pages", 1))
    if data is None:
        return [""] * pages
    entries = data.get("pages", {})
    return [str(entries.get(str(p), {}).get("text") or "") for p in range(1, pages + 1)]
