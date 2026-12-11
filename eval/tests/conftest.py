"""A small valid set built in a temporary folder, for tests to break one thing at a time."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pypdfium2 as pdfium
import pytest

from evalset.jsonl import file_sha256

Rows = list[dict[str, Any]]


def make_pdf(path: Path, pages: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    pdf = pdfium.PdfDocument.new()
    for _ in range(pages):
        pdf.new_page(595, 842)
    pdf.save(path)
    pdf.close()


def write_jsonl(path: Path, rows: Rows, newline: str = "\n") -> None:
    text = newline.join(json.dumps(r, ensure_ascii=False) for r in rows) + newline
    path.write_bytes(text.encode("utf-8"))


def base_set(root: Path) -> dict[str, Rows]:
    make_pdf(root / "docs" / "lecture.pdf", 3)
    (root / "docs" / "shot.png").write_bytes(b"\x89PNG\r\n\x1a\n")  # only the suffix is read
    docs: Rows = [
        {
            "id": "d01",
            "file": "docs/lecture.pdf",
            "sha256": file_sha256(root / "docs" / "lecture.pdf"),
            "pages": 3,
            "kind": "slides",
            "lang": "en",
        },
        {
            "id": "d02",
            "file": "docs/shot.png",
            "sha256": file_sha256(root / "docs" / "shot.png"),
            "pages": 1,
            "kind": "screenshot",
            "lang": "zh",
        },
    ]
    qa: Rows = [
        {
            "id": f"qa-{i:03d}",
            "question": f"第 {i} 题：过拟合的定义是什么？",
            "lang": "zh",
            "type": "fact",
            "answer_points": ["在训练集上表现好、在新数据上表现差"],
            "evidence": [{"doc": "d01", "page": 2}],
        }
        for i in range(1, 6)
    ] + [
        {
            "id": "qa-006",
            "question": "Which two results does slide 3 combine with the screenshot?",
            "lang": "en",
            "type": "multi",
            "answer_points": ["accuracy", "recall"],
            "evidence": [{"doc": "d01", "page": 3}, {"doc": "d02", "page": 1, "where": "表格"}],
        }
    ]
    refusal: Rows = [
        {
            "id": "rf-001",
            "question": "课件里讲的 SVM 用的是哪一年的数据集？",
            "lang": "zh",
            "type": "near_miss",
            "why_absent": "课件没有讲数据集的年份",
        }
    ]
    ocr: Rows = [{"id": "ocr-001", "doc": "d02", "page": 1, "text": "第一行\n第二行"}]
    tables: Rows = [
        {
            "id": "tb-001",
            "doc": "d01",
            "pages": [2, 3],
            "header_rows": 2,
            "rows": [["Model", "Score", "<"], ["^", "P", "R"], ["SVM", "0.9", "0.8"]],
        }
    ]
    files = {
        "docs.jsonl": docs,
        "qa.jsonl": qa,
        "refusal.jsonl": refusal,
        "ocr.jsonl": ocr,
        "tables.jsonl": tables,
    }
    for name, rows in files.items():
        write_jsonl(root / name, rows)
    return files


@pytest.fixture
def sample(tmp_path: Path) -> tuple[Path, dict[str, Rows]]:
    root = tmp_path / "set"
    return root, base_set(root)


@pytest.fixture
def rewrite() -> Callable[[Path, str, Rows], None]:
    def _rewrite(root: Path, name: str, rows: Rows) -> None:
        write_jsonl(root / name, rows)

    return _rewrite
