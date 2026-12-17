"""Nothing that decides a result may change before the test questions are asked."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from evalset import frozen

REPO = Path(__file__).resolve().parents[2]
DOCUMENT = """# Decisions

## D-006  How answers are judged (2026-12-15)

- Three weeks is three weeks.

## D-007  Something else

- Text.

## D-028  Four more rules

- The last entry.
"""


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    for pattern in [*frozen.PATTERNS, *frozen.DATA]:
        path = tmp_path / pattern.replace("*", "one")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"{pattern}\n", encoding="utf-8", newline="\n")
    (tmp_path / "docs").mkdir()
    (tmp_path / frozen.DECISIONS).write_text(DOCUMENT, encoding="utf-8")
    return tmp_path


@pytest.fixture
def manifest(repo: Path) -> Path:
    path = repo / "manifest.json"
    path.write_text(json.dumps(frozen.build(repo)), encoding="utf-8")
    return path


def test_unchanged(repo: Path, manifest: Path) -> None:
    assert frozen.check(repo, manifest) == frozen.digest(manifest.read_bytes())
    # Git on Windows may write other line ends. Decisions may be added.
    path = repo / "backend/answer/one.py"
    path.write_bytes(path.read_bytes().replace(b"\n", b"\r\n"))
    with (repo / frozen.DECISIONS).open("a", encoding="utf-8") as file:
        file.write("\n## D-029  New\n\n- Text.\n")
    frozen.check(repo, manifest)


@pytest.mark.parametrize("pattern", frozen.PATTERNS)
def test_each_file_counts(repo: Path, manifest: Path, pattern: str) -> None:
    path = repo / pattern.replace("*", "one")
    path.write_text("changed\n", encoding="utf-8")
    with pytest.raises(ValueError, match=f"改过：{pattern.replace('*', 'one')}"):
        frozen.check(repo, manifest)


def test_new_and_missing_files_rules_and_documents(repo: Path, manifest: Path) -> None:
    (repo / "backend/answer/two.py").write_text("new\n", encoding="utf-8")
    with pytest.raises(ValueError, match="多出来：backend/answer/two.py"):
        frozen.check(repo, manifest)
    (repo / "backend/answer/one.py").unlink()
    with pytest.raises(ValueError, match="没有了：backend/answer/one.py"):
        frozen.check(repo, manifest)


@pytest.mark.parametrize(("old", "name"), [("is three weeks", "D-006"), ("last entry", "D-028")])
def test_the_rules_for_judging(repo: Path, manifest: Path, old: str, name: str) -> None:
    (repo / frozen.DECISIONS).write_text(DOCUMENT.replace(old, "is a month"), encoding="utf-8")
    with pytest.raises(ValueError, match=f"改过：{name}"):
        frozen.check(repo, manifest)


def test_the_documents_that_are_searched(repo: Path, manifest: Path) -> None:
    (repo / frozen.DATA[1].replace("*", "one")).write_text("another chunk\n", encoding="utf-8")
    with pytest.raises(ValueError, match="解析好的文档"):
        frozen.check(repo, manifest)


def test_without_a_manifest_nothing_runs(repo: Path) -> None:
    with pytest.raises(ValueError, match="还没有冻结清单"):
        frozen.check(repo, repo / "missing.json")


def test_the_patterns_fit_this_repository() -> None:
    """Except for the private documents, which are not everywhere."""
    assert all(list(REPO.glob(pattern)) for pattern in frozen.PATTERNS)
    text = (REPO / frozen.DECISIONS).read_text(encoding="utf-8")
    for name in frozen.RULES:
        assert frozen.rule(text, name).startswith(f"## {name}  ")


def test_test_questions_are_not_read_before_the_run_was_released(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sys.path.insert(0, str(REPO / "eval" / "tools"))
    import measure_answers  # type: ignore[import-not-found]

    monkeypatch.setattr(measure_answers, "TEST_NOTES", tmp_path / "missing.json")
    with pytest.raises(SystemExit, match="还没有放行"):
        measure_answers.all_questions(tmp_path, "test")
