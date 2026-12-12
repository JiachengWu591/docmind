from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from conftest import Rows, make_pdf

from evalset.schema import validate

Sample = tuple[Path, dict[str, Rows]]
Rewrite = Callable[[Path, str, Rows], None]


def messages(root: Path, **kwargs: Any) -> list[str]:
    return [str(p) for p in validate(root, **kwargs).errors]


def test_sample_set_is_valid(sample: Sample) -> None:
    root, _ = sample
    result = validate(root)
    assert result.errors == []
    assert result.warnings == []
    assert len(result.records("qa.jsonl")) == 6


def test_messages_name_line_and_id_but_not_the_question(sample: Sample, rewrite: Rewrite) -> None:
    root, files = sample
    files["qa.jsonl"][1]["type"] = "trivia"
    rewrite(root, "qa.jsonl", files["qa.jsonl"])
    [error] = messages(root)
    assert error.startswith("qa.jsonl:2 [qa-002]")
    assert "过拟合" not in error


def test_unknown_and_missing_fields(sample: Sample, rewrite: Rewrite) -> None:
    root, files = sample
    files["qa.jsonl"][0]["answer"] = "typo for answer_points"
    del files["qa.jsonl"][0]["evidence"]
    rewrite(root, "qa.jsonl", files["qa.jsonl"])
    errors = messages(root)
    assert any("未知字段 'answer'" in e for e in errors)
    assert any("缺少字段 'evidence'" in e for e in errors)


def test_bad_json_line(sample: Sample) -> None:
    root, _ = sample
    with (root / "refusal.jsonl").open("a", encoding="utf-8") as handle:
        handle.write('{"id": "rf-002", "question": "unterminated\n')
    assert any(e.startswith("refusal.jsonl:2") and "JSON" in e for e in messages(root))


def test_ids_must_match_pattern_and_be_unique(sample: Sample, rewrite: Rewrite) -> None:
    root, files = sample
    files["qa.jsonl"][0]["id"] = "Q1"
    files["qa.jsonl"][2]["id"] = "qa-002"
    rewrite(root, "qa.jsonl", files["qa.jsonl"])
    errors = messages(root)
    assert any("格式不对" in e for e in errors)
    assert any("编号重复" in e for e in errors)


def test_evidence_must_point_to_a_real_page(sample: Sample, rewrite: Rewrite) -> None:
    root, files = sample
    files["qa.jsonl"][0]["evidence"] = [{"doc": "d01", "page": 4}]
    files["qa.jsonl"][1]["evidence"] = [{"doc": "d99", "page": 1}]
    files["qa.jsonl"][2]["evidence"] = [{"doc": "d01", "page": True}]
    rewrite(root, "qa.jsonl", files["qa.jsonl"])
    errors = messages(root)
    assert any("没有第 4 页" in e for e in errors)
    assert any("'d99' 没有在 docs.jsonl 里登记" in e for e in errors)
    assert any("'page' 应该是整数" in e for e in errors)


def test_multi_needs_two_places(sample: Sample, rewrite: Rewrite) -> None:
    root, files = sample
    files["qa.jsonl"][5]["evidence"] = files["qa.jsonl"][5]["evidence"][:1]
    rewrite(root, "qa.jsonl", files["qa.jsonl"])
    assert any("type=multi" in e for e in messages(root))


def test_duplicate_question_across_files(sample: Sample, rewrite: Rewrite) -> None:
    root, files = sample
    files["refusal.jsonl"][0]["question"] = "第 1 题：过拟合的定义是什么?"  # ASCII ?
    rewrite(root, "refusal.jsonl", files["refusal.jsonl"])
    assert any("和 qa.jsonl 里的 qa-001 重复" in e for e in messages(root))


def test_language_mismatch_is_a_warning(sample: Sample, rewrite: Rewrite) -> None:
    root, files = sample
    files["qa.jsonl"][0]["lang"] = "en"
    rewrite(root, "qa.jsonl", files["qa.jsonl"])
    result = validate(root)
    assert result.errors == []
    assert any("问题里有中文字符" in str(w) for w in result.warnings)


def test_changed_document_is_caught(sample: Sample) -> None:
    root, _ = sample
    make_pdf(root / "docs" / "lecture.pdf", 4)
    errors = messages(root)
    assert any("sha256 和登记的不一样" in e for e in errors)
    assert any("实际有 4 页" in e for e in errors)
    assert messages(root, check_files=False) == []


def test_document_paths(sample: Sample, rewrite: Rewrite) -> None:
    root, files = sample
    files["docs.jsonl"][0]["file"] = "docs\\lecture.pdf"
    files["docs.jsonl"][1]["file"] = "docs/missing.png"
    rewrite(root, "docs.jsonl", files["docs.jsonl"])
    errors = messages(root)
    assert any("相对路径" in e for e in errors)
    assert any("文件不存在" in e for e in errors)


def test_unregistered_file_is_a_warning(sample: Sample) -> None:
    root, _ = sample
    make_pdf(root / "docs" / "extra.pdf", 1)
    warnings = [str(w) for w in validate(root).warnings]
    assert any("docs/extra.pdf" in w for w in warnings)


def test_public_set_needs_source_and_license(sample: Sample, rewrite: Rewrite) -> None:
    root, files = sample
    assert any("'license'" in e for e in messages(root, public=True))
    for doc in files["docs.jsonl"]:
        doc.update(source_url="https://example.org", license="CC-BY-NC-4.0", attribution="x")
    rewrite(root, "docs.jsonl", files["docs.jsonl"])
    assert any("license 只能是" in e for e in messages(root, public=True))
    for doc in files["docs.jsonl"]:
        doc["license"] = "CC-BY-4.0"
    rewrite(root, "docs.jsonl", files["docs.jsonl"])
    assert messages(root, public=True) == []


def test_imported_questions_need_license(sample: Sample, rewrite: Rewrite) -> None:
    root, files = sample
    files["qa.jsonl"][0]["source"] = "some-dataset"
    rewrite(root, "qa.jsonl", files["qa.jsonl"])
    errors = messages(root)
    assert any("'source_license'" in e for e in errors)
    assert any("'source_ref'" in e for e in errors)


def test_ocr_page_annotated_once(sample: Sample, rewrite: Rewrite) -> None:
    root, files = sample
    files["ocr.jsonl"].append({"id": "ocr-002", "doc": "d02", "page": 1, "text": "x"})
    files["ocr.jsonl"].append({"id": "ocr-003", "doc": "d01", "page": 1, "text": "y"})
    rewrite(root, "ocr.jsonl", files["ocr.jsonl"])
    result = validate(root)
    assert any("已经由 ocr-001 标过" in str(e) for e in result.errors)
    assert any("确定要做 OCR 标注" in str(w) for w in result.warnings)


def test_table_checks(sample: Sample, rewrite: Rewrite) -> None:
    root, files = sample
    files["tables.jsonl"] += [
        {"id": "tb-002", "doc": "d01", "pages": [1, 3], "header_rows": 1, "rows": [["a"], ["b"]]},
        {"id": "tb-003", "doc": "d01", "pages": [1], "header_rows": 5, "rows": [["a"], ["b"]]},
        {
            "id": "tb-004",
            "doc": "d01",
            "pages": [1],
            "header_rows": 0,
            "rows": [["A", "<"], ["^", "B"]],
        },
        {"id": "tb-005", "doc": "d01", "pages": [1], "header_rows": 0, "rows": [["a", 1]]},
        {
            "id": "tb-006",
            "doc": "d01",
            "pages": [1],
            "header_rows": 1,
            "rows": [["", ""], [" ", ""]],
        },
    ]
    rewrite(root, "tables.jsonl", files["tables.jsonl"])
    errors = messages(root)
    assert any("[tb-002]" in e and "连续" in e for e in errors)
    assert any("[tb-003]" in e and "header_rows=5" in e for e in errors)
    assert any("[tb-004]" in e and "不是矩形" in e for e in errors)
    assert any("[tb-005]" in e and "二维列表" in e for e in errors)
    assert any("[tb-006]" in e and "空的" in e for e in errors)


def test_bom_and_crlf_are_accepted(sample: Sample) -> None:
    root, _ = sample
    path = root / "qa.jsonl"
    path.write_bytes(b"\xef\xbb\xbf" + path.read_bytes().replace(b"\n", b"\r\n"))
    result = validate(root)
    assert result.errors == []
    assert any("BOM" in str(w) for w in result.warnings)


def test_missing_docs_file(tmp_path: Path) -> None:
    (tmp_path / "qa.jsonl").write_text("", encoding="utf-8")
    assert any("缺少 docs.jsonl" in e for e in messages(tmp_path))
