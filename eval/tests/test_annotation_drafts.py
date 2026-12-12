"""Claude's first OCR and table annotations and their review (D-013)."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from conftest import Rows, write_jsonl
from test_drafts import refuse_replacing

from evalset import spotcheck, store
from evalset.annotate import App
from evalset.schema import validate, validate_drafts
from evalset.stats import summarize

Rewrite = Callable[[Path, str, Rows], None]
Sample = tuple[Path, dict[str, Rows]]

OCR = {"id": "do-001", "doc": "d02", "page": 1, "text": "标题\n• 第一条\n[公式]"}
TABLE = {
    "id": "dt-001",
    "doc": "d01",
    "pages": [3],
    "caption": "Table 1",
    "header_rows": 1,
    "rows": [["Model", "F1"], ["SVM", "0.9"], ["^", "0.8"]],
    "note": "不确定：SVM 是否占两行",
}


@pytest.fixture
def drafted(sample: Sample, rewrite: Rewrite) -> Path:
    """The sample set with an OCR record saved empty by mistake, one OCR and one table draft."""
    root, _ = sample
    rewrite(root, "ocr.jsonl", [{"id": "ocr-001", "doc": "d02", "page": 1, "text": ""}])
    (root / "drafts").mkdir()
    write_jsonl(root / "drafts" / "ocr.jsonl", [OCR])
    write_jsonl(root / "drafts" / "tables.jsonl", [TABLE])
    return root


def record(root: Path, name: str, rid: str) -> dict[str, Any]:
    return {str(r["id"]): r for r in validate(root, check_files=False).records(name)}[rid]


def test_drafts_follow_the_same_rules_as_the_set(drafted: Path) -> None:
    assert validate_drafts(drafted).problems == []
    ocr = [OCR | {"page": 2}, OCR | {"id": "ocr-002", "origin": "claude"}]
    broken = [["a", "<"], ["<", "b"]]
    write_jsonl(drafted / "drafts" / "ocr.jsonl", ocr)
    write_jsonl(drafted / "drafts" / "tables.jsonl", [TABLE | {"rows": broken}])
    problems = [str(p) for p in validate_drafts(drafted).errors]
    assert all(p.startswith("drafts/") for p in problems)
    for part in ("do-001", "应该像 do-001", "草稿不写 origin", "左边没有格子"):
        assert any(part in p for p in problems), part


def test_ocr_draft_fills_the_record_saved_empty(drafted: Path) -> None:
    result = store.accept_draft(drafted, "ocr.jsonl", "do-001", OCR)
    assert result == ("ocr-001", "claude")
    saved = record(drafted, "ocr.jsonl", "ocr-001")
    assert (saved["text"], saved["origin"]) == (OCR["text"], "claude")
    assert len(validate(drafted).records("ocr.jsonl")) == 1
    assert validate(drafted).errors == [] and store.read_drafts(drafted, "ocr.jsonl") == []


def test_ocr_draft_gets_a_new_id_when_the_page_is_free(drafted: Path, rewrite: Rewrite) -> None:
    rewrite(drafted, "ocr.jsonl", [])
    edited = OCR | {"text": "标题\n• 第 1 条\n[公式]"}
    assert store.accept_draft(drafted, "ocr.jsonl", "do-001", edited) == (
        "ocr-001",
        "claude_edited",
    )


def test_ocr_draft_never_overwrites_an_annotated_page(drafted: Path, rewrite: Rewrite) -> None:
    mine = {"id": "ocr-001", "doc": "d02", "page": 1, "text": "我标的"}
    rewrite(drafted, "ocr.jsonl", [mine])
    with pytest.raises(store.StoreError, match="已经有标注 ocr-001"):
        store.accept_draft(drafted, "ocr.jsonl", "do-001", OCR)
    assert validate(drafted).records("ocr.jsonl") == [mine]
    assert len(store.read_drafts(drafted, "ocr.jsonl")) == 1


def test_undone_accept_leaves_the_empty_record_as_it_was(
    drafted: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = (drafted / "ocr.jsonl").read_bytes()
    refuse_replacing(monkeypatch, lambda target: target.parent.name == "drafts")
    with pytest.raises(store.StoreError, match="已经撤销"):
        store.accept_draft(drafted, "ocr.jsonl", "do-001", OCR)
    assert (drafted / "ocr.jsonl").read_bytes() == before
    assert len(store.read_drafts(drafted, "ocr.jsonl")) == 1


@pytest.mark.parametrize(
    ("change", "origin"),
    [
        ({}, "claude"),
        ({"header_cols": 0, "note": "看过了"}, "claude"),
        ({"rows": [["Model", " F1 "], ["SVM", "0.9"], ["^", "0.8"]]}, "claude"),
        ({"rows": [["Model", "F1"], ["SVM", "0.9"], ["", "0.8"]]}, "claude_edited"),
        ({"header_cols": 1}, "claude_edited"),
        ({"caption": "Table 2"}, "claude_edited"),
    ],
)
def test_table_draft_knows_what_counts_as_edited(
    drafted: Path, change: dict[str, Any], origin: str
) -> None:
    app = App(drafted)
    body = {"file": "tables.jsonl", "draft_id": "dt-001", "record": TABLE | change}
    result = app.accept_draft(body)
    assert (result["id"], result["origin"], result["problems"]) == ("tb-002", origin, [])


def test_editing_an_accepted_annotation_later(drafted: Path) -> None:
    app = App(drafted)
    assert [r["id"] for r in app.drafts()["ocr"]] == ["do-001"]
    assert [r["id"] for r in app.drafts()["tables"]] == ["dt-001"]
    app.accept_draft({"file": "ocr.jsonl", "draft_id": "do-001", "record": OCR})
    saved = record(drafted, "ocr.jsonl", "ocr-001")
    app.save({"file": "ocr.jsonl", "record": saved | {"note": "核对过"}, "new": False})
    assert record(drafted, "ocr.jsonl", "ocr-001")["origin"] == "claude"
    app.save({"file": "ocr.jsonl", "record": saved | {"text": "标题"}, "new": False})
    assert record(drafted, "ocr.jsonl", "ocr-001")["origin"] == "claude_edited"


def test_stats_and_spot_check_tell_annotations_from_questions(drafted: Path) -> None:
    store.accept_draft(drafted, "tables.jsonl", "dt-001", TABLE)
    evalset = validate(drafted)
    text = summarize(evalset, drafts={"left": {"ocr.jsonl": 1}, "deleted": {"tables.jsonl": 2}})
    assert "| OCR 标注 | 1 | 0 |" in text and "| 表格标注 | 0 | 2 |" in text
    assert "| claude（Claude 起草，原样采纳） | 1 | 50% |" in text
    with pytest.raises(store.StoreError, match="只有 0 道"):  # only questions are drawn
        spotcheck.draw(evalset, size=1)
