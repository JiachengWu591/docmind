"""The file that is meant, checked against the words of the question (answer/pick.py)."""

import pytest

from answer.pick import EXAMPLE, pick
from answer.whole import SYSTEM, mark
from tests.conftest import InSession, NewPerson
from tests.test_answers import Desk, desk
from tests.test_search import MINE, add_document

__all__ = ["desk"]  # the fixture

NAMES = [
    "tea-garden.pdf",
    "茶园年报.pdf",
    "咖啡机说明.pdf",
    "旧茶园年报.pdf",
    "总结.pdf",
    "08_Rain.pptx",
]
TEA, REPORT, COFFEE, OLD, SUMMARY, RAIN = range(6)


def test_the_example_is_the_one_in_the_instructions() -> None:
    assert f"DOC {mark(EXAMPLE)} ——" in SYSTEM


@pytest.mark.parametrize("said", [EXAMPLE, RAIN, None])
@pytest.mark.parametrize(
    ("question", "meant"),
    [
        ("《tea-garden.pdf》：总结这份文件。", TEA),
        ("Summarize Tea Garden", TEA),
        ("茶园年报讲了什么", REPORT),
        ("旧茶园年报讲了什么", OLD),  # the other name is a part of this one
        ("总结《总结》", SUMMARY),
        ("总结一下总结.pdf", SUMMARY),
        ("08 rain 讲了什么", RAIN),
    ],
)
def test_a_name_in_the_question_decides(said: int | None, question: str, meant: int) -> None:
    assert pick(question, NAMES, said, "DOC AC") == meant


@pytest.mark.parametrize(
    ("question", "said", "reply", "picked"),
    [
        # It wrote the example, and nothing speaks for that file: rather ask.
        ("总结讲采茶的那份", EXAMPLE, "DOC AC", None),
        ("总结这份文件", EXAMPLE, "DOC AC", None),
        # Something does.
        ("那份说明书大意是什么", EXAMPLE, "DOC AC", COFFEE),
        # It wrote the name behind the wrong mark.
        ("总结讲采茶的那份", EXAMPLE, "DOC AC —— AA. tea-garden.pdf", TEA),
        ("总结讲下雨的课件", TEA, "DOC AA —— 08_Rain.pptx", RAIN),
        # Any other mark is believed.
        ("总结讲采茶的那份", TEA, "DOC AA", TEA),
        ("总结这份文件", None, "DOC ?", None),
        # Two different names say nothing. Neither does the word that asks for a summary.
        ("茶园年报和咖啡机说明，总结", TEA, "DOC AA", TEA),
        ("总结一下", None, "DOC ?", None),
    ],
)
def test_otherwise(question: str, said: int | None, reply: str, picked: int | None) -> None:
    assert pick(question, NAMES, said, reply) == picked


def test_names_that_are_odd() -> None:
    names = ["doc.pdf", "ac.pdf", "？.pdf", "", "a.b.c", "同名报告.pdf", "同名报告.pdf"]
    assert pick("总结", names, 3, "DOC AD") == 3, "a mark in the reply is not a name"
    assert pick("总结《同名报告》", names, 6, "DOC AG") == 6, "which of the two, the model says"
    assert pick("总结 doc.pdf", names, 2, "DOC AC") == 0


def test_through_the_api(desk: Desk, new_person: NewPerson, in_session: InSession) -> None:
    """Three files, the first one is asked for, and the model writes the mark of the example."""
    me = new_person()
    ids = [
        str(add_document(in_session, me.personal_space, [f"This is {name}"], filename=name))
        for name in ("a tea report.pdf", "b coffee report.pdf", "c rain report.pdf")
    ]
    add_document(in_session, me.personal_space, MINE, status="processing")
    desk.llm.route, desk.llm.text = "DOC AC", "It is about tea.\nCITED: 1"
    body = desk.ask(me, me.personal_space, "《a tea report.pdf》：总结这份文件。").json()
    assert body["whole_document"]["document_id"] == ids[0]
    assert body["citations"][0]["document_id"] == ids[0]
    body = desk.ask(me, me.personal_space, "总结讲采摘的那份").json()
    assert body["which_document"] and body["citations"] == []
