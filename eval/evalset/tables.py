"""Table annotations: a rectangular grid of strings with merge markers.

A table is written as rows of equal length. A merged cell is written once, in its top-left
slot; the other slots it covers hold a marker:

- "<"  this slot belongs to the same cell as the slot on its left;
- "^"  this slot belongs to the same cell as the slot above it.

A cell whose whole text really is "<" or "^" is written with a backslash: "\\<", "\\^"
(a cell that starts with a backslash followed by one of these is unescaped the same way).
"""

from __future__ import annotations

from dataclasses import dataclass

LEFT = "<"
UP = "^"


@dataclass(frozen=True)
class Cell:
    row: int
    col: int
    rowspan: int
    colspan: int
    text: str


def unescape(text: str) -> str:
    if text in ("\\" + LEFT, "\\" + UP):
        return text[1:]
    return text


def resolve(rows: list[list[str]]) -> tuple[list[Cell], list[str]]:
    """Turn the grid into cells with spans. Returns (cells, problems).

    Problems: ragged rows, a marker with nothing to its left or above, and merged regions
    that are not rectangles (an L shape cannot be one cell).
    """
    problems: list[str] = []
    if not rows or not rows[0]:
        return [], ["表格至少要有一行一列"]
    width = len(rows[0])
    for r, row in enumerate(rows):
        if len(row) != width:
            problems.append(f"第 {r + 1} 行有 {len(row)} 格，第 1 行有 {width} 格；每行格数要一样")
    if problems:
        return [], problems

    anchor: list[list[tuple[int, int]]] = []
    for r, row in enumerate(rows):
        anchor.append([])
        for c, value in enumerate(row):
            if value == LEFT:
                if c == 0:
                    problems.append(f"第 {r + 1} 行第 1 格是 '<'，左边没有格子可以合并")
                    anchor[r].append((r, c))
                else:
                    anchor[r].append(anchor[r][c - 1])
            elif value == UP:
                if r == 0:
                    problems.append(f"第 1 行第 {c + 1} 格是 '^'，上面没有格子可以合并")
                    anchor[r].append((r, c))
                else:
                    anchor[r].append(anchor[r - 1][c])
            else:
                anchor[r].append((r, c))

    groups: dict[tuple[int, int], list[tuple[int, int]]] = {}
    for r, row_anchors in enumerate(anchor):
        for c, a in enumerate(row_anchors):
            groups.setdefault(a, []).append((r, c))

    # Markers only point left or up, so every slot lies below and right of its anchor; the
    # slots form a rectangle exactly when they fill their bounding box.
    cells: list[Cell] = []
    for (ar, ac), slots in sorted(groups.items()):
        rowspan = max(r for r, _ in slots) - ar + 1
        colspan = max(c for _, c in slots) - ac + 1
        if len(slots) != rowspan * colspan:
            problems.append(f"从第 {ar + 1} 行第 {ac + 1} 格开始的合并区域不是矩形")
        cells.append(Cell(ar, ac, rowspan, colspan, unescape(rows[ar][ac])))
    return cells, problems


def escape(text: str) -> str:
    """The cell text as it is written in a grid: a lone marker character gets a backslash."""
    return "\\" + text if text in (LEFT, UP) else text


def to_rows(cells: list[Cell], n_rows: int, n_cols: int) -> list[list[str]]:
    """The inverse of resolve: cells with spans -> a grid with merge markers.

    Used to turn a parser's table (Docling's cells) into a starting point for annotation. Slots
    no cell covers become "". A cell that would overlap one already placed, or reach outside the
    grid, keeps only its top-left slot: the annotator fixes such tables by hand anyway.
    """
    grid: list[list[str | None]] = [[None] * n_cols for _ in range(n_rows)]
    for cell in sorted(cells, key=lambda c: (c.row, c.col)):
        r0, c0 = cell.row, cell.col
        if not (0 <= r0 < n_rows and 0 <= c0 < n_cols) or grid[r0][c0] is not None:
            continue
        r1, c1 = r0 + max(cell.rowspan, 1), c0 + max(cell.colspan, 1)
        slots = [(r, c) for r in range(r0, r1) for c in range(c0, c1)]
        fits = r1 <= n_rows and c1 <= n_cols and all(grid[r][c] is None for r, c in slots)
        grid[r0][c0] = escape(cell.text)
        if not fits:
            continue
        for r, c in slots:
            if (r, c) != (r0, c0):
                grid[r][c] = UP if c == c0 else LEFT
    return [["" if value is None else value for value in row] for row in grid]
