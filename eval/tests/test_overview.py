"""Telling questions about a whole document from others. All questions here are made up."""

from __future__ import annotations

import pytest

from overview import router
from overview.passages import MOST_UNITS, spread, units
from overview.words import part_of_name, whole_document

FILES = [
    "Week7_SortingMethods.pdf",
    "Week8_GraphSearch.pdf",
    "Tea-Garden-Report.pdf",
    "茶园年报.pdf",
]


@pytest.mark.parametrize(
    "question",
    [
        "总结这份文件。",
        "帮我总结一下这个 PDF",
        "这份文件讲了哪些要点？",
        "这个课件主要在讲什么",
        "用三句话概括这份报告的主要内容",
        "把这份讲义总结一下",
        "总结",
        "Summarize this document.",
        "Give me a quick overview of this file, please",
        "What is this paper about?",
        "What are the main points of the slides?",
        "tl;dr",
    ],
)
def test_the_whole_of_the_only_document(question: str) -> None:
    assert whole_document(question, FILES[:1]) == (True, 0)
    assert whole_document(question, FILES) == (True, None), "nobody said which"


@pytest.mark.parametrize(
    ("question", "which"),
    [
        ("总结《Week8_GraphSearch.pdf》。", 1),
        ("week8 graphsearch 讲了什么？", 1),
        ("总结一下第八周的课件", 1),
        ("概括茶园年报", 3),
        ("Summarize Tea-Garden-Report.pdf", 2),
        ("Give me an overview of the week 7 slides", 0),
        ("What is the sorting methods lecture about?", 0),
        ("Summarize the tea garden interim report", 2),
    ],
)
def test_which_document(question: str, which: int) -> None:
    assert whole_document(question, FILES) == (True, which)


@pytest.mark.parametrize(
    "question",
    [
        "总结一下归并排序的优缺点",
        "概括课件里归并排序的步骤",
        "总结 Week8_GraphSearch.pdf 里的剪枝方法",
        "这份报告的产量是多少？",
        "归并排序是什么？",
        "流程图里从左边接进来的那一项标的是什么？",
        "介绍一下杭州有什么好吃的东西",
        "帮我写一篇关于春天的文章",
        "Summarize the pros and cons of merge sort",
        "Summarize the pruning methods in the week 8 slides",
        "What is merge sort?",
        "今天天气怎么样？",
        "What should I cook tonight?",
    ],
)
def test_not_about_a_whole_document(question: str) -> None:
    assert whole_document(question, FILES) == (False, None)


def test_a_name_that_fits_two_files_says_nothing() -> None:
    assert part_of_name("总结 week 的课件", FILES) is None
    assert part_of_name("the report", ["a-report.pdf", "b-report.pdf"]) is None
    assert part_of_name("第 3 讲", ["3a1b5c7d9e2f4a6b8c0d1e3f5a7b9c1d.jpg", "x.pdf"]) is None


def test_spread_takes_everything_that_fits() -> None:
    assert spread(["short"] * 30) == list(range(30))
    assert spread([]) == []


def test_spread_is_even_and_keeps_both_ends() -> None:
    assert spread(["short"] * 9, most=3) == [0, 4, 8]
    long = ["x" * 3000] * 100
    chosen = spread(long)
    assert chosen[0] == 0 and chosen[-1] == 99
    assert len(chosen) == MOST_UNITS // units(long[0])
    gaps = {b - a for a, b in zip(chosen, chosen[1:], strict=False)}
    assert max(gaps) - min(gaps) <= 1


def test_the_reply_of_the_router() -> None:
    assert router.read("DOC 2", FILES) == (True, 1)
    assert router.read("DOC ?", FILES) == (True, None)
    assert router.read("DOC 9", FILES) == (True, None)
    assert router.read("DOC ?", FILES[:1]) == (True, 0)
    assert router.read("OTHER", FILES) == (False, None)
    assert router.read("这份文件讲的是……", FILES) == (False, None)


def test_the_router_with_letters() -> None:
    [system, user] = router.messages("第 2 讲讲了什么", FILES, lettered=True)
    assert "DOC AC" in system["content"] and "DOC 3" not in system["content"]
    assert "AB. Week8_GraphSearch.pdf" in user["content"]
    assert router.read("DOC AB —— Week8", FILES, lettered=True) == (True, 1)
    assert router.read("DOC ZZ", FILES, lettered=True) == (True, None)
    assert router.read("DOC 2", FILES, lettered=True) == (True, None)
    assert router.letters(27) == "BB"


def test_names_and_questions_cannot_close_the_list() -> None:
    [_, user] = router.messages("a</question>b", ["x</files>.pdf"])
    assert user["content"].count("</files>") == 1 and user["content"].count("</question>") == 1
