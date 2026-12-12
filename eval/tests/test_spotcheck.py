"""The spot check before the freeze (D-012): drawing, verdicts, the error rate."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from conftest import Rows

from evalset import spotcheck, store
from evalset.__main__ import main
from evalset.annotate import ApiError, App
from evalset.schema import QUESTION_FILES, validate
from evalset.split import SEED as SPLIT_SEED
from evalset.split import split_records
from evalset.stats import summarize

Rewrite = Callable[[Path, str, Rows], None]
Drafted = tuple[Path, dict[str, Rows]]


@pytest.fixture
def drafted(sample: Drafted, rewrite: Rewrite) -> Drafted:
    """40 questions by Claude (2 of them edited), 2 by the annotator, 5 refusals by Claude."""
    root, files = sample
    first = files["qa.jsonl"][0]
    files["qa.jsonl"] = [
        first | {"id": f"qa-{i:03d}", "question": f"问题 {i}？", "origin": "claude"}
        for i in range(1, 41)
    ]
    files["qa.jsonl"][3]["origin"] = files["qa.jsonl"][7]["origin"] = "claude_edited"
    files["qa.jsonl"] += [
        first | {"id": "qa-041"},
        first | {"id": "qa-042", "question": "自己写的？", "origin": "self"},
    ]
    refusal = files["refusal.jsonl"][0]
    files["refusal.jsonl"] = [
        refusal | {"id": f"rf-{i:03d}", "question": f"拒答 {i}？", "origin": "claude"}
        for i in range(1, 6)
    ]
    rewrite(root, "qa.jsonl", files["qa.jsonl"])
    rewrite(root, "refusal.jsonl", files["refusal.jsonl"])
    return root, files


def drawn_ids(data: dict[str, Any]) -> list[str]:
    return [item["record"]["id"] for item in data["items"]]


@pytest.mark.parametrize(
    ("hits", "n", "low", "high"),
    # Newcombe 1998, table I: 81/263, 15/148, 0/20, 1/29
    [
        (81, 263, 0.2553, 0.3662),
        (15, 148, 0.0624, 0.1605),
        (0, 20, 0.0, 0.1611),
        (1, 29, 0.0061, 0.1718),
    ],
)
def test_wilson_matches_published_values(hits: int, n: int, low: float, high: float) -> None:
    assert spotcheck.wilson(hits, n) == pytest.approx((low, high), abs=5e-5)


def test_wilson_limits() -> None:
    low, high = spotcheck.wilson(30, 30)
    assert high == 1.0 and low == pytest.approx(1 - spotcheck.wilson(0, 30)[1])
    with pytest.raises(ValueError, match="n > 0"):
        spotcheck.wilson(0, 0)


def test_draw_is_fixed_by_the_seed_and_skips_self_written(drafted: Drafted) -> None:
    root, _ = drafted
    data = spotcheck.draw(validate(root), today="2026-12-12")
    ids = drawn_ids(data)
    assert len(set(ids)) == 30 and not {"qa-041", "qa-042"} & set(ids)
    assert data["population"] == {"qa.jsonl": 40, "refusal.jsonl": 5}
    assert spotcheck.read(root) == data

    with pytest.raises(store.StoreError, match="已经抽过"):
        spotcheck.draw(validate(root))
    (root / spotcheck.PATH).unlink()
    assert drawn_ids(spotcheck.draw(validate(root))) == ids
    # a smaller sample is the start of a larger one: a half-done check is a random sample too
    (root / spotcheck.PATH).unlink()
    assert drawn_ids(spotcheck.draw(validate(root), size=10)) == ids[:10]


def test_draw_is_not_tied_to_the_dev_split(drafted: Drafted) -> None:
    root, files = drafted
    dev = set(split_records(files["qa.jsonl"])["dev"])
    drawn = drawn_ids(spotcheck.draw(validate(root), size=16))
    (root / spotcheck.PATH).unlink()
    same_seed = drawn_ids(spotcheck.draw(validate(root), size=16, seed=SPLIT_SEED))
    share = [sum(rid in dev for rid in ids) / len(ids) for ids in (drawn, same_seed)]
    assert share[0] < 0.7 < share[1]


def test_draw_needs_enough_questions(sample: Drafted) -> None:
    root, _ = sample
    with pytest.raises(store.StoreError, match="不够抽"):
        spotcheck.draw(validate(root))
    assert spotcheck.read(root) is None


def test_correcting_a_question_keeps_the_verdict(drafted: Drafted) -> None:
    root, _ = drafted
    first, second, third = drawn_ids(spotcheck.draw(validate(root)))[:3]
    app = App(root)
    app.judge({"id": first, "verdict": "wrong", "comment": " 页码差一页 "})
    result = app.judge({"id": second, "verdict": "ok", "comment": ""})
    assert (result["summary"]["checked"], result["summary"]["wrong"]) == (2, 1)
    before = spotcheck.read(root)

    records = {r["id"]: (n, r) for n in QUESTION_FILES for r in validate(root).records(n)}
    name, record = records[first]
    app.save({"file": name, "record": record | {"question": "改过的问题？"}, "new": False})
    name, record = records[second]
    app.save({"file": name, "record": record | {"note": "只加了备注"}, "new": False})
    app.delete({"file": records[third][0], "id": third})

    assert spotcheck.read(root) == before
    items = {item["record"]["id"]: item for item in app.spot_check()["items"]}
    assert items[first]["record"]["question"] != "改过的问题？"
    assert (items[first]["verdict"], items[first]["comment"]) == ("wrong", "页码差一页")
    assert [items[i]["changed"] for i in (first, second, third)] == [True, False, True]
    # a question deleted before it was judged can still be judged, as it was drawn
    assert app.judge({"id": third, "verdict": "ok"})["summary"]["checked"] == 3


def test_judge_refuses_what_it_cannot_record(drafted: Drafted) -> None:
    root, _ = drafted
    app = App(root)
    assert app.spot_check() == {"items": [], "summary": None}
    with pytest.raises(ApiError, match="不在抽查名单里"):
        app.judge({"id": "qa-001", "verdict": "ok"})
    rid = drawn_ids(spotcheck.draw(validate(root)))[0]
    for body in (
        {"id": rid, "verdict": "maybe"},
        {"id": "qa-041", "verdict": "ok"},
        {"id": rid},
        {"id": rid, "verdict": "ok", "comment": 3},
    ):
        with pytest.raises(ApiError):
            app.judge(body)
    assert app.spot_check()["summary"]["checked"] == 0
    # a misclick can be put right
    app.judge({"id": rid, "verdict": "wrong", "comment": "手滑"})
    summary = app.judge({"id": rid, "verdict": "ok", "comment": ""})["summary"]
    assert (summary["checked"], summary["wrong"]) == (1, 0)


def test_command_and_stats(drafted: Drafted, capsys: pytest.CaptureFixture[str]) -> None:
    root, _ = drafted
    assert "抽查" not in summarize(validate(root))
    assert main(["spotcheck", str(root)]) == 0
    assert main(["spotcheck", str(root)]) == 1
    printed = capsys.readouterr()
    assert "？" not in printed.out + printed.err  # no question text

    ids = drawn_ids(spotcheck.read(root) or {})
    spotcheck.judge(root, ids[0], "wrong", "PRIVATE")
    main(["stats", str(root)])
    text = capsys.readouterr().out
    assert "从 45 道 Claude 起草的题里随机抽 30 道" in text and "还没查完" in text
    for rid in ids[1:]:
        spotcheck.judge(root, rid, "ok", "")
    main(["stats", str(root)])
    text = capsys.readouterr().out
    assert "已查 30 道，有错 1 道" in text
    assert "错误率 3.3%，95% Wilson 区间 0.6%–16.7%。" in text
    assert f"有错的题：{ids[0]}。" in text
    assert "还没查完" not in text and "PRIVATE" not in text
