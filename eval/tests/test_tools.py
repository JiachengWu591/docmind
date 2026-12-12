"""The pieces behind the annotation tool: writing records, the Docling prefill, page images,
keyword search."""

from __future__ import annotations

import json
import struct
import threading
import time
import zlib
from pathlib import Path

import pytest
from conftest import Rows, make_pdf

from evalset import prefill, store
from evalset.render import encode_png, pdf_page_texts, render_pdf_page
from evalset.schema import validate
from evalset.search import normalize, search
from evalset.tables import Cell, resolve, to_rows

# -- tables: cells with spans -> grid with markers --------------------------------------------


@pytest.mark.parametrize(
    "rows",
    [
        [["Model", "Score", "<"], ["^", "P", "R"], ["SVM", "0.9", "0.8"]],
        [["a", "<", "<"], ["^", "<", "<"], ["x", "y", "z"]],
        [["\\<", "\\^"], ["", "b"]],
    ],
)
def test_to_rows_inverts_resolve(rows: list[list[str]]) -> None:
    cells, problems = resolve(rows)
    assert problems == []
    assert to_rows(cells, len(rows), len(rows[0])) == rows


def test_to_rows_keeps_only_the_corner_of_a_cell_that_does_not_fit() -> None:
    cells = [Cell(0, 0, 2, 2, "big"), Cell(1, 1, 1, 2, "overlaps"), Cell(0, 2, 3, 1, "too tall")]
    rows = to_rows(cells, 2, 3)
    assert rows == [["big", "<", "too tall"], ["^", "<", ""]]
    assert resolve(rows)[1] == []


def _cell(
    row: int, col: int, rowspan: int, colspan: int, text: str, header: bool = False
) -> dict[str, object]:
    return {
        "row": row,
        "col": col,
        "rowspan": rowspan,
        "colspan": colspan,
        "text": text,
        "column_header": header,
    }


def test_prefill_table_grid_and_headers() -> None:
    table = {
        "caption": "Table 1:\nscores",
        "num_rows": 3,
        "num_cols": 3,
        "cells": [
            _cell(0, 0, 2, 1, "Model", header=True),
            _cell(0, 1, 1, 2, "Score", header=True),
            _cell(1, 1, 1, 1, "P", header=True),
            _cell(1, 2, 1, 1, "R", header=True),
            _cell(2, 0, 1, 1, "SVM\nlinear"),
            _cell(2, 1, 1, 1, "0.9"),
            _cell(2, 2, 1, 1, "0.8"),
        ],
    }
    grid = prefill.table_grid(table)
    assert grid["rows"] == [["Model", "Score", "<"], ["^", "P", "R"], ["SVM linear", "0.9", "0.8"]]
    assert grid["header_rows"] == 2
    assert grid["header_cols"] == 0
    assert grid["caption"] == "Table 1: scores"


def _write_prefill(root: Path, doc_id: str, sha: str, pages: dict[str, object]) -> None:
    folder = root / prefill.PREFILL_DIR
    folder.mkdir(parents=True, exist_ok=True)
    data = {"tool": "docling test", "doc": doc_id, "sha256": sha, "pages": pages}
    (folder / f"{doc_id}.json").write_text(json.dumps(data), encoding="utf-8")


def test_prefill_is_ignored_when_the_file_changed(sample: tuple[Path, dict[str, Rows]]) -> None:
    root, files = sample
    doc = files["docs.jsonl"][1]
    _write_prefill(root, "d02", "0" * 64, {"1": {"text": "old", "tables": []}})
    assert prefill.page(root, doc, 1) == {"tool": None, "text": None, "tables": []}
    _write_prefill(root, "d02", doc["sha256"], {"1": {"text": "第一行", "tables": []}})
    assert prefill.page(root, doc, 1)["text"] == "第一行"
    assert prefill.texts(root, doc) == ["第一行"]


# -- store ------------------------------------------------------------------------------------


def test_next_id() -> None:
    assert store.next_id("qa-", []) == "qa-001"
    assert store.next_id("qa-", ["qa-001", "qa-010", "rf-099", 5, None, "qa-x"]) == "qa-011"
    assert store.next_id("shot", ["shot05", "photo07"], width=2) == "shot06"
    assert store.next_id("qa-", ["qa-999"]) == "qa-1000"


def test_save_touches_only_its_own_line(tmp_path: Path) -> None:
    path = tmp_path / "qa.jsonl"
    original = [
        '{"id": "qa-002", "question": "旧", "lang": "zh"}',
        "{not json",
        '{"id": "qa-005", "lang": "en", "question": "keep me"}',
    ]
    path.write_bytes(("﻿" + "\r\n".join(original) + "\r\n").encode("utf-8"))

    new_id = store.save(tmp_path, "qa.jsonl", {"type": "fact", "question": "新题"}, new=True)
    assert new_id == "qa-006"
    store.save(tmp_path, "qa.jsonl", {"lang": "zh", "id": "qa-002", "question": "改过"}, new=False)

    raw = path.read_bytes()
    assert not raw.startswith(b"\xef\xbb\xbf") and b"\r" not in raw
    lines = raw.decode("utf-8").splitlines()
    assert lines[1:3] == original[1:3]  # other lines untouched, byte for byte
    assert json.loads(lines[0]) == {"id": "qa-002", "question": "改过", "lang": "zh"}
    assert lines[0].startswith('{"id": "qa-002", "question"')  # FORMAT.md field order
    assert json.loads(lines[3]) == {"id": "qa-006", "question": "新题", "type": "fact"}
    assert not (tmp_path / "qa.jsonl.tmp").exists()


def test_save_waits_for_a_program_that_has_the_file_open(tmp_path: Path) -> None:
    """Windows refuses to replace an open file; a virus scanner keeps new files open a moment."""
    path = tmp_path / "qa.jsonl"
    path.write_text('{"id": "qa-001"}\n', encoding="utf-8")
    reader = path.open(encoding="utf-8")
    release = threading.Timer(0.3, reader.close)
    release.start()
    try:
        assert store.save(tmp_path, "qa.jsonl", {"question": "q"}, new=True) == "qa-002"
    finally:
        release.join()
    assert store.ids(tmp_path, "qa.jsonl") == ["qa-001", "qa-002"]


def test_save_that_stays_refused_keeps_the_old_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "qa.jsonl"
    path.write_bytes(b'{"id": "qa-001", "question": "kept"}\n')
    waits: list[float] = []
    sleep = time.sleep

    def record_wait(seconds: float) -> None:
        waits.append(seconds)
        sleep(seconds)  # a scanner may really have the temporary file open; let it finish

    monkeypatch.setattr("evalset.store.time.sleep", record_wait)

    def refuse(self: Path, target: Path) -> Path:
        raise PermissionError(13, "refused")

    monkeypatch.setattr(Path, "replace", refuse)
    with pytest.raises(store.StoreError, match=r"qa\.jsonl 正被别的程序占用"):
        store.save(tmp_path, "qa.jsonl", {"id": "qa-001", "question": "new"}, new=False)
    assert waits == list(store.RETRY_DELAYS)
    assert path.read_bytes() == b'{"id": "qa-001", "question": "kept"}\n'
    assert list(tmp_path.iterdir()) == [path]  # no temporary file left


def test_save_and_delete_refuse_unknown_ids(tmp_path: Path) -> None:
    with pytest.raises(store.StoreError):
        store.save(tmp_path, "qa.jsonl", {"id": "qa-001"}, new=False)
    store.save(tmp_path, "qa.jsonl", {"question": "q"}, new=True)
    with pytest.raises(store.StoreError):
        store.delete(tmp_path, "qa.jsonl", "qa-404")
    with pytest.raises(store.StoreError):
        store.save(tmp_path, "docs.jsonl", {"id": "d01"}, new=True)
    store.delete(tmp_path, "qa.jsonl", "qa-001")
    assert store.ids(tmp_path, "qa.jsonl") == []


def test_add_doc(sample: tuple[Path, dict[str, Rows]]) -> None:
    root, _ = sample
    make_pdf(root / "docs" / "new" / "extra.pdf", 4)
    record = store.add_doc(
        root, root / "docs" / "new" / "extra.pdf", doc_id="d03", kind="text_pdf", lang="en"
    )
    assert record["file"] == "docs/new/extra.pdf" and record["pages"] == 4
    assert validate(root).problems == []
    with pytest.raises(store.StoreError):
        store.add_doc(root, root.parent / "outside.pdf", doc_id="d04", kind="text_pdf", lang="en")


# -- page images and text ---------------------------------------------------------------------


def _png_rows(png: bytes) -> tuple[int, int, int, list[bytes]]:
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    pos, idat = 8, b""
    width = height = color = 0
    while pos < len(png):
        (length,) = struct.unpack(">I", png[pos : pos + 4])
        kind, data = png[pos + 4 : pos + 8], png[pos + 8 : pos + 8 + length]
        (crc,) = struct.unpack(">I", png[pos + 8 + length : pos + 12 + length])
        assert crc == zlib.crc32(kind + data) & 0xFFFFFFFF
        if kind == b"IHDR":
            width, height, _depth, color = struct.unpack(">IIBB", data[:10])
        elif kind == b"IDAT":
            idat += data
        pos += 12 + length
    raw = zlib.decompress(idat)
    size = len(raw) // height
    return width, height, color, [raw[i * size : (i + 1) * size] for i in range(height)]


def test_encode_png_drops_row_padding() -> None:
    pixels = bytes([1, 2, 3, 4, 5, 6, 99, 99]) + bytes([7, 8, 9, 10, 11, 12, 99, 99])
    width, height, color, rows = _png_rows(encode_png(2, 2, 3, pixels, stride=8))
    assert (width, height, color) == (2, 2, 2)
    assert rows == [b"\x00\x01\x02\x03\x04\x05\x06", b"\x00\x07\x08\x09\x0a\x0b\x0c"]


def test_render_pdf_page(tmp_path: Path) -> None:
    make_pdf(tmp_path / "a.pdf", 2)
    width, height, color, rows = _png_rows(render_pdf_page(tmp_path / "a.pdf", 2, 0.5))
    assert (abs(width - 298) <= 1, abs(height - 421) <= 1, color) == (True, True, 2)
    assert set(rows[0][1:]) == {255}  # a blank page renders white
    assert pdf_page_texts(tmp_path / "a.pdf") == ["", ""]


# -- keyword search ---------------------------------------------------------------------------


def test_normalize() -> None:
    assert normalize("  Ｄｅｃｉｓｉｏｎ\r\nSURFACE  ") == "decision surface"


def test_search_finds_pages_not_answers() -> None:
    pages = {
        "d01": ["nothing here", "The decision\nsurface is a hyperplane. Decision surface again."],
        "d02": ["决策面"],
    }
    hits = search(pages, "Decision Surface")
    assert [(h.doc, h.page, h.count) for h in hits] == [("d01", 2, 2)]
    assert "decision surface" in hits[0].snippet
    assert [h.doc for h in search(pages, "决策面")] == ["d02"]
    assert search(pages, "   ") == []
    assert len(search({"d": ["x"] * 10}, "x", limit=3)) == 3
