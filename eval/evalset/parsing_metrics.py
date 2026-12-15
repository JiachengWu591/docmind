"""The parsing metrics of eval/METRICS.md. That document came first and is the definition.

Pure functions over plain data: no parser, no files. eval/tools/measure_parsing.py feeds them.
"""

from __future__ import annotations

import math
import random
import re
import unicodedata
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from .tables import Cell

BOOTSTRAP_SEED = 20261214
BOOTSTRAP_ROUNDS = 10_000

# --- 1. OCR character error rate ----------------------------------------------------------------

FORMULA_LINE = "[公式]"
_BULLET = re.compile(r"^\s*[•‣◦▪■□●○·*\-–](?=\s)")
_CJK = r"、-〿㐀-鿿豈-﫿＀-･"
_SPACE_AT_CJK = re.compile(rf"(?<=[{_CJK}]) | (?=[{_CJK}])")


def normalize_text(text: str) -> str:
    """Both sides of the comparison go through this (METRICS section 1)."""
    lines = [line for line in text.splitlines() if line.strip() != FORMULA_LINE]
    lines = [unify(line) for line in lines]
    lines = [_BULLET.sub("", line) for line in lines]
    text = re.sub(r"\s+", " ", " ".join(lines)).strip()
    return _SPACE_AT_CJK.sub("", text)


def unify(text: str) -> str:
    return unicodedata.normalize("NFKC", text).replace("−", "-")


@dataclass(frozen=True)
class Edits:
    chars: int  # of the annotation
    substituted: int
    deleted: int  # in the annotation, not recognised
    inserted: int  # recognised, not in the annotation

    @property
    def errors(self) -> int:
        return self.substituted + self.deleted + self.inserted


def edits(reference: str, hypothesis: str) -> Edits:
    """The fewest edits that turn the annotation into the result, by kind."""
    width = len(hypothesis) + 1
    # One byte per cell says where the best way came from: 0 match or substitution, 1 deletion,
    # 2 insertion.
    came_from = [bytearray(width) for _ in range(len(reference) + 1)]
    came_from[0] = bytearray([2] * width)
    previous = list(range(width))
    for i, expected in enumerate(reference, start=1):
        row, current = came_from[i], [i] * width
        row[0] = 1
        for j in range(1, width):
            best = previous[j - 1] + (expected != hypothesis[j - 1])
            if previous[j] + 1 < best:
                best, row[j] = previous[j] + 1, 1
            if current[j - 1] + 1 < best:
                best, row[j] = current[j - 1] + 1, 2
            current[j] = best
        previous = current
    i, j = len(reference), len(hypothesis)
    substituted = deleted = inserted = 0
    while i or j:
        step = came_from[i][j]
        if step == 0:
            i, j = i - 1, j - 1
            substituted += reference[i] != hypothesis[j]
        elif step == 1:
            i, deleted = i - 1, deleted + 1
        else:
            j, inserted = j - 1, inserted + 1
    return Edits(len(reference), substituted, deleted, inserted)


def error_rate(pages: Iterable[Edits]) -> float:
    pages = list(pages)
    return sum(page.errors for page in pages) / sum(page.chars for page in pages)


def bootstrap_interval(pages: Sequence[Edits]) -> tuple[float, float]:
    """95% interval of the error rate, resampling whole pages."""
    draw = random.Random(BOOTSTRAP_SEED)  # noqa: S311 - statistics, not cryptography
    rates = sorted(error_rate(draw.choices(pages, k=len(pages))) for _ in range(BOOTSTRAP_ROUNDS))
    return rates[int(0.025 * BOOTSTRAP_ROUNDS)], rates[int(0.975 * BOOTSTRAP_ROUNDS) - 1]


def foreign_chars(reference: str, blocks: Iterable[str], piece: int = 4) -> int:
    """Characters in blocks that have nothing in common with the annotation.

    That is text of the program around the page, a toolbar for example (METRICS section 1).
    """
    expected = re.sub(r"\s", "", normalize_text(reference))
    count = 0
    for block in blocks:
        text = re.sub(r"\s", "", normalize_text(block))
        pieces = {text[start : start + piece] for start in range(max(len(text) - piece + 1, 1))}
        if text and not any(part in expected for part in pieces):
            count += len(normalize_text(block))
    return count


# --- 2. Tables ----------------------------------------------------------------------------------


@dataclass(frozen=True)
class Grid:
    """A table as a full grid: merged cells repeated, texts normalised, and its merges."""

    texts: tuple[tuple[str, ...], ...]
    merges: frozenset[tuple[int, int, int, int]]

    @property
    def filled(self) -> int:
        return sum(bool(text) for row in self.texts for text in row)


def normalize_cell(text: str) -> str:
    text = re.sub(r"\s", "", unify(text))
    return text.replace("✔", "✓").replace("✘", "✗")


def make_grid(cells: Iterable[Cell], rows: int, cols: int) -> Grid:
    texts = [[""] * cols for _ in range(rows)]
    merges = set()
    for cell in cells:
        text = normalize_cell(cell.text)
        for row in range(cell.row, min(cell.row + cell.rowspan, rows)):
            for col in range(cell.col, min(cell.col + cell.colspan, cols)):
                texts[row][col] = text
        if cell.rowspan > 1 or cell.colspan > 1:
            merges.add((cell.row, cell.col, cell.rowspan, cell.colspan))
    return Grid(tuple(map(tuple, texts)), frozenset(merges))


def _common(first: Sequence[str], second: Sequence[str]) -> int:
    """How many non-empty texts two rows share in the same order."""
    previous = [0] * (len(second) + 1)
    for text in first:
        current = [0]
        for j, other in enumerate(second, start=1):
            same = previous[j - 1] + 1 if text and text == other else 0
            current.append(max(same, previous[j], current[j - 1]))
        previous = current
    return previous[-1]


def _align(
    first: Sequence[Sequence[str]], second: Sequence[Sequence[str]]
) -> list[tuple[int, int]]:
    """Pairs of rows, in order, with the greatest total similarity."""
    similar = [[_common(a, b) for b in second] for a in first]
    best = [[0] * (len(second) + 1) for _ in range(len(first) + 1)]
    for i in range(len(first) - 1, -1, -1):
        for j in range(len(second) - 1, -1, -1):
            best[i][j] = max(best[i + 1][j], best[i][j + 1], best[i + 1][j + 1] + similar[i][j])
    pairs, i, j = [], 0, 0
    while i < len(first) and j < len(second):
        if similar[i][j] and best[i][j] == best[i + 1][j + 1] + similar[i][j]:
            pairs.append((i, j))
            i, j = i + 1, j + 1
        elif best[i][j] == best[i + 1][j]:
            i += 1
        else:
            j += 1
    return pairs


def matched_cells(expected: Grid, found: Grid) -> int:
    rows = _align(expected.texts, found.texts)
    cols = _align(list(zip(*expected.texts, strict=True)), list(zip(*found.texts, strict=True)))
    return sum(
        bool(expected.texts[r][c]) and expected.texts[r][c] == found.texts[s][d]
        for r, s in rows
        for c, d in cols
    )


@dataclass(frozen=True)
class TableScore:
    matched: int
    expected: int
    found: int
    exact: bool  # rows, columns, merges and every text
    same_structure: bool  # rows, columns and merges

    @property
    def score(self) -> float:
        return 2 * self.matched / (self.expected + self.found)


def score_table(expected: Grid, found: Grid | None) -> TableScore:
    if found is None:
        return TableScore(0, expected.filled, 0, exact=False, same_structure=False)
    shape = [(len(grid.texts), len(grid.texts[0])) for grid in (expected, found)]
    structure = shape[0] == shape[1] and expected.merges == found.merges
    return TableScore(
        matched=matched_cells(expected, found),
        expected=expected.filled,
        found=found.filled,
        exact=structure and expected.texts == found.texts,
        same_structure=structure,
    )


def pair_tables(expected: Sequence[Grid], found: Sequence[Grid]) -> list[int | None]:
    """For each annotated table of a page the found one it is compared with, the best pair first."""
    scores = sorted(
        (
            (score_table(a, b).score, -i, -j)
            for i, a in enumerate(expected)
            for j, b in enumerate(found)
        ),
        reverse=True,
    )
    result: list[int | None] = [None] * len(expected)
    used = set()
    for score, i, j in scores:
        if score > 0 and result[-i] is None and -j not in used:
            result[-i] = -j
            used.add(-j)
    return result


# --- 3. Is the answer in a chunk? ---------------------------------------------------------------

_HAN = r"\u3400-\u9fff\uf900-\ufaff"
_HAN_CHARACTER = re.compile(rf"[{_HAN}]")
_WORD = re.compile(rf"\d+(?:\.\d+)*%?|[{_HAN}]|[^\W\d_{_HAN}]+")


def words(text: str) -> list[str]:
    """Runs of letters, numbers with their decimal point and percent sign, single Han characters."""
    text = re.sub(r"(?<=\d),(?=\d{3})", "", unify(text).casefold())
    return re.findall(r"\d+(?:\.\d+)*%?|[㐀-鿿豈-﫿]|[^\W\d_㐀-鿿豈-﫿]+", text)


def has_point(point: str, text: str) -> bool:
    """Whether the words of an answer point stand in a text, one after the other.

    Spaces do not count, because OCR loses some: only the start and the end have to be at the
    border of a word. In a point that mixes Chinese and other words, the Chinese was added when
    the question was written; then the other words only have to be there, in any order.
    """
    wanted, there = words(point), words(text)
    if not wanted:
        return False
    foreign = [word for word in wanted if not _HAN_CHARACTER.fullmatch(word)]
    if foreign and len(foreign) < len(wanted):
        return set(foreign) <= set(there)
    borders = [0]
    for word in there:
        borders.append(borders[-1] + len(word))
    joined, target = "".join(there), "".join(wanted)
    ends = set(borders)
    return any(
        joined.startswith(target, start) and start + len(target) in ends for start in borders
    )


# --- Statistics ---------------------------------------------------------------------------------


def wilson(successes: int, total: int) -> tuple[float, float]:
    """95% Wilson interval of a proportion."""
    z = 1.959963984540054
    share = successes / total
    middle = share + z * z / (2 * total)
    spread = z * math.sqrt(share * (1 - share) / total + z * z / (4 * total * total))
    scale = 1 + z * z / total
    return max((middle - spread) / scale, 0.0), min((middle + spread) / scale, 1.0)
