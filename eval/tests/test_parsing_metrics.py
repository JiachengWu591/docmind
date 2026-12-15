"""The metrics of eval/METRICS.md, on examples small enough to count by hand."""

from __future__ import annotations

import random

import pytest

from evalset.parsing_metrics import (
    Edits,
    Grid,
    bootstrap_interval,
    edits,
    error_rate,
    foreign_chars,
    has_point,
    make_grid,
    normalize_text,
    pair_tables,
    score_table,
    wilson,
    words,
)
from evalset.tables import Cell, resolve

# --- 1. Character error rate


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("a\n[公式]\nb", "a b"),
        ("χ² ＡＢ ﬁne", "χ2 AB fine"),
        ("o = −1", "o = -1"),
        ("• one\n– two\n- three\n● four", "one two three four"),
        ("a - b\n-1 and •x", "a - b -1 and •x"),  # not at the start, or no space after it
        ("  many \t spaces\n\n here ", "many spaces here"),
        ("第 7 讲 正则化 of L2 范数", "第7讲正则化of L2范数"),
        ("Case – and dash", "Case – and dash"),
    ],
)
def test_normalize_text(text: str, expected: str) -> None:
    assert normalize_text(text) == expected


@pytest.mark.parametrize(
    ("reference", "hypothesis", "expected"),
    [
        ("abc", "abc", (3, 0, 0, 0)),
        ("abc", "axc", (3, 1, 0, 0)),
        ("abc", "ac", (3, 0, 1, 0)),
        ("abc", "abbc", (3, 0, 0, 1)),
        ("abc", "", (3, 0, 3, 0)),
        ("", "ab", (0, 0, 0, 2)),
        ("kitten", "sitting", (6, 2, 0, 1)),
    ],
)
def test_edits(reference: str, hypothesis: str, expected: tuple[int, ...]) -> None:
    found = edits(reference, hypothesis)
    assert (found.chars, found.substituted, found.deleted, found.inserted) == expected


def test_edits_against_a_plain_distance() -> None:
    def distance(a: str, b: str) -> int:
        row = list(range(len(b) + 1))
        for i, x in enumerate(a, 1):
            last, row[0] = row[0], i
            for j, y in enumerate(b, 1):
                last, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, last + (x != y))
        return row[-1]

    draw = random.Random(1)
    for _ in range(200):
        a, b = ("".join(draw.choices("abc", k=draw.randrange(12))) for _ in range(2))
        found = edits(a, b)
        assert found.errors == distance(a, b)
        assert len(a) - found.deleted + found.inserted == len(b)


def test_error_rate_counts_all_pages_together() -> None:
    pages = [Edits(100, 1, 1, 0), Edits(900, 0, 0, 8)]
    assert error_rate(pages) == pytest.approx(0.01)
    low, high = bootstrap_interval(pages)
    assert low == pytest.approx(8 / 900)
    assert high == pytest.approx(0.02)
    assert bootstrap_interval(pages) == (low, high), "the same numbers every time"


def test_foreign_chars() -> None:
    page = "Baking - Yeast Dough\nThis mixture is called the Yeast Dough."
    # A block shorter than four characters counts as foreign if it is nowhere in the page.
    blocks = ["Baking - Yeast Dough", "旋转文档", "85%", "is", "Z", "called the Yeast"]
    assert foreign_chars(page, blocks) == len("旋转文档") + len("85%") + len("Z")


# --- 2. Tables


def grid(rows: list[list[str]]) -> Grid:
    cells, problems = resolve(rows)
    assert problems == []
    return make_grid(cells, len(rows), len(rows[0]))


PLAIN = [["Model", "Score"], ["A", "1"], ["B", "2"], ["C", "3"]]


def test_the_same_table() -> None:
    score = score_table(
        grid(PLAIN), grid([["Model", "Score "], ["A", "1"], ["B", "２"], ["C", "3"]])
    )
    assert (score.score, score.exact, score.same_structure) == (1.0, True, True)


@pytest.mark.parametrize(
    ("found", "matched", "filled"),
    [
        (PLAIN[:2] + PLAIN[3:], 6, 6),  # a row is missing
        ([["", "title"], *PLAIN], 8, 9),  # one too many
        ([[a, "x", b] for a, b in PLAIN], 8, 12),  # a column too many
        ([["Model", "Score"], ["A", "1"], ["B", "7"], ["C", "3"]], 7, 8),  # one misread
        ([["Model", "Score"], ["A", "2"], ["B", "1"], ["C", "3"]], 6, 8),  # two swapped
        ([["Model Score"], ["A 1"], ["B 2"], ["C 3"]], 0, 4),  # columns run together
    ],
)
def test_partial_tables(found: list[list[str]], matched: int, filled: int) -> None:
    score = score_table(grid(PLAIN), grid(found))
    assert (score.matched, score.expected, score.found) == (matched, 8, filled)
    assert score.score == pytest.approx(2 * matched / (8 + filled))
    assert not score.exact


def test_merged_cells_count_in_every_place() -> None:
    merged = grid([["Model", "Test", "<"], ["^", "MAE", "RMSE"], ["A", "1", "2"]])
    flat = grid([["Model", "Test", ""], ["", "MAE", "RMSE"], ["A", "1", "2"]])
    assert merged.filled == 9
    score = score_table(merged, flat)
    assert (score.matched, score.found) == (7, 7)
    assert not score.same_structure


def test_structure_without_the_texts() -> None:
    misread = [[text.replace("1", "l") for text in row] for row in PLAIN]
    score = score_table(grid(PLAIN), grid(misread))
    assert score.same_structure
    assert not score.exact


def test_a_table_that_was_not_found() -> None:
    assert score_table(grid(PLAIN), None).score == 0


def test_ticks_and_empty_cells() -> None:
    ours = make_grid([Cell(0, 0, 1, 1, "✔"), Cell(0, 1, 1, 1, "✘")], 1, 3)
    assert score_table(grid([["✓", "✗", ""]]), ours).exact
    assert ours.filled == 2


def test_pairs_on_one_page() -> None:
    other = [["x", "y"], ["p", "q"]]
    expected = [grid(PLAIN), grid(other)]
    assert pair_tables(expected, [grid(other), grid(PLAIN[:3])]) == [1, 0]
    assert pair_tables(expected, [grid(PLAIN)]) == [0, None]
    assert pair_tables(expected, []) == [None, None]


# --- 3. Answers in chunks


def test_words() -> None:
    assert words("The 2,071 y-values: 62% of 0.45，共 3 个") == [
        "the", "2071", "y", "values", "62%", "of", "0.45", "共", "3", "个",
    ]  # fmt: skip


@pytest.mark.parametrize(
    ("point", "text", "expected"),
    [
        ("green apples", "There are Green  apples here", True),
        ("green apples", "apples that are green", False),
        ("long-term storage", "a longterm storage box", True),  # spaces do not count
        ("apple", "two apples", False),
        ("0%", "only 50% left", False),
        ("0%", "exactly 0% left", True),
        ("0.27", "0.271", False),
        ("8,214", "with 8214 boxes", True),
        ("K = 42", "(K=42)", True),
        ("B7", "B6\nB7\nB8", True),
        ("10^3", "x 10 3", True),
        ("放进 Flour 和 Water，做成 Dough", "Flour, Water -> Dough", True),
        ("放进 Flour 和 Water，做成 Dough", "Flour -> Dough", False),
        ("在水里游泳", "小鸭子在水里游泳", True),
        ("在水里游泳", "swim in water", False),
    ],
)
def test_has_point(point: str, text: str, expected: bool) -> None:
    assert has_point(point, text) is expected


def test_wilson() -> None:
    assert wilson(0, 30) == pytest.approx((0.0, 0.1135), abs=1e-4)
    assert wilson(24, 30) == pytest.approx((0.6269, 0.9049), abs=1e-4)
