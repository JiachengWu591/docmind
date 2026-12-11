from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from conftest import Rows, make_pdf, write_jsonl

from evalset.__main__ import main
from evalset.lock import build_lock, compare, read_lock, write_lock
from evalset.schema import validate

Sample = tuple[Path, dict[str, Rows]]
Rewrite = Callable[[Path, str, Rows], None]


def frozen(root: Path, tmp_path: Path, *, split: bool = True) -> Path:
    lock = build_lock(validate(root), name="t", frozen_on="2026-12-11", split=split)
    path = tmp_path / "lock.json"
    write_lock(path, lock)
    return path


def test_fresh_lock_matches(sample: Sample, tmp_path: Path) -> None:
    root, _ = sample
    lock = read_lock(frozen(root, tmp_path))
    assert compare(lock, validate(root)) == []
    assert set(lock["split"]["files"]) == {"qa.jsonl", "refusal.jsonl"}
    assert len(lock["split"]["files"]["qa.jsonl"]["dev"]) == 2  # round(0.4 * 6)


def test_lock_has_no_question_text(sample: Sample, tmp_path: Path) -> None:
    root, _ = sample
    text = frozen(root, tmp_path).read_text(encoding="utf-8")
    assert "过拟合" not in text
    assert "qa-001" in text


def test_formatting_changes_keep_the_lock(sample: Sample, tmp_path: Path) -> None:
    root, files = sample
    path = frozen(root, tmp_path)
    reordered = [dict(reversed(list(r.items()))) for r in reversed(files["qa.jsonl"])]
    write_jsonl(root / "qa.jsonl", reordered, newline="\r\n")
    assert compare(read_lock(path), validate(root)) == []


def test_content_change_breaks_the_lock(sample: Sample, tmp_path: Path, rewrite: Rewrite) -> None:
    root, files = sample
    path = frozen(root, tmp_path)
    files["qa.jsonl"][0]["answer_points"] = ["changed"]
    rewrite(root, "qa.jsonl", files["qa.jsonl"])
    assert compare(read_lock(path), validate(root)) == ["qa.jsonl：编号没变，但内容改过了"]


def test_added_and_removed_questions(sample: Sample, tmp_path: Path, rewrite: Rewrite) -> None:
    root, files = sample
    path = frozen(root, tmp_path)
    files["refusal.jsonl"][0]["id"] = "rf-002"
    rewrite(root, "refusal.jsonl", files["refusal.jsonl"])
    diffs = compare(read_lock(path), validate(root))
    assert "refusal.jsonl：多了 rf-002" in diffs
    assert "refusal.jsonl：少了 rf-001" in diffs


def test_hand_edited_split_is_caught(sample: Sample, tmp_path: Path) -> None:
    root, _ = sample
    path = frozen(root, tmp_path)
    lock = read_lock(path)
    qa = lock["split"]["files"]["qa.jsonl"]
    qa["dev"], qa["test"] = qa["test"][:2], sorted(qa["dev"] + qa["test"][2:])
    assert any("重新切分" in d for d in compare(lock, validate(root)))


def test_unsplit_lock(sample: Sample, tmp_path: Path) -> None:
    root, _ = sample
    lock = read_lock(frozen(root, tmp_path, split=False))
    assert lock["split"] is None
    assert compare(lock, validate(root)) == []


def test_cli_freeze_refuses_errors_and_overwrites(sample: Sample, tmp_path: Path) -> None:
    root, files = sample
    lock = tmp_path / "locks" / "t.json"
    args = ["freeze", str(root), "--lock", str(lock), "--name", "t", "--split"]
    assert main(args) == 0
    assert main(args) == 1  # already frozen
    assert main(["check", str(root), "--lock", str(lock)]) == 0
    files["qa.jsonl"][0]["evidence"] = [{"doc": "d01", "page": 9}]
    write_jsonl(root / "qa.jsonl", files["qa.jsonl"])
    assert main([*args, "--force"]) == 1  # errors: never frozen
    assert main(["check", str(root), "--lock", str(lock)]) == 1


def test_cli_add_doc(sample: Sample) -> None:
    root, _ = sample
    pdf = root / "docs" / "notes.pdf"
    make_pdf(pdf, 2)
    args = ["add-doc", str(root), str(pdf), "--id", "d03", "--kind", "text_pdf", "--lang", "zh"]
    assert main(args) == 0
    docs = validate(root).records("docs.jsonl")
    assert docs[-1]["pages"] == 2
    assert docs[-1]["file"] == "docs/notes.pdf"


def test_stats_counts_without_question_text(sample: Sample, tmp_path: Path) -> None:
    from evalset.stats import summarize

    root, _ = sample
    lock = read_lock(frozen(root, tmp_path))
    text = summarize(validate(root), lock["split"])
    assert "| fact（事实或定义） | 5 | 83% |" in text
    assert "| qa.jsonl | 2 | 4 | 33% |" in text
    assert "有合并单元格的 1 张，跨页的 1 张" in text
    assert "过拟合" not in text
