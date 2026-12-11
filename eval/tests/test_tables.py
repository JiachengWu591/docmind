from evalset.tables import Cell, resolve


def test_plain_grid() -> None:
    cells, problems = resolve([["a", "b"], ["c", ""]])
    assert problems == []
    assert cells == [
        Cell(0, 0, 1, 1, "a"),
        Cell(0, 1, 1, 1, "b"),
        Cell(1, 0, 1, 1, "c"),
        Cell(1, 1, 1, 1, ""),
    ]


def test_header_merged_across_columns_and_rows() -> None:
    rows = [["Model", "Score", "<"], ["^", "P", "R"], ["SVM", "0.9", "0.8"]]
    cells, problems = resolve(rows)
    assert problems == []
    assert Cell(0, 0, 2, 1, "Model") in cells
    assert Cell(0, 1, 1, 2, "Score") in cells
    assert len(cells) == 7


def test_two_by_two_block_either_marker_in_the_corner() -> None:
    for corner in ("^", "<"):
        cells, problems = resolve([["A", "<"], ["^", corner]])
        assert problems == []
        assert cells == [Cell(0, 0, 2, 2, "A")]


def test_l_shape_is_rejected() -> None:
    _, problems = resolve([["A", "<"], ["^", "B"]])
    assert any("不是矩形" in p for p in problems)


def test_markers_on_the_edge_are_rejected() -> None:
    _, problems = resolve([["<", "a"], ["b", "c"]])
    assert any("左边没有格子" in p for p in problems)
    _, problems = resolve([["^", "a"]])
    assert any("上面没有格子" in p for p in problems)


def test_ragged_rows_are_rejected() -> None:
    _, problems = resolve([["a", "b"], ["c"]])
    assert any("每行格数要一样" in p for p in problems)


def test_escaped_markers_are_text() -> None:
    cells, problems = resolve([["\\<", "\\^"]])
    assert problems == []
    assert [c.text for c in cells] == ["<", "^"]
