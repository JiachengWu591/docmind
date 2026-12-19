"""The numbers of the public demo set (eval/METRICS.md section 22), from made-up answers."""

from pathlib import Path

from evalset import public_demo

REPO = Path(__file__).resolve().parents[2]
QUESTIONS = public_demo.questions(REPO)


def made_up(cited_page: int | None = None) -> tuple[list[public_demo.Row], list[public_demo.Row]]:
    """Every question answered from the page that was marked, or from another one."""
    asked, judged = [], []
    for question in QUESTIONS:
        places = question.get("evidence", [])
        sources = [
            {"doc": one["doc"], "pages": [cited_page or one["page"]], "text": "…"}
            for one in places[:1]
        ]
        asked.append(
            {"id": question["id"], "answered": bool(places), "sources": sources, "seconds": 1.0}
        )
        judged.append({"question_id": question["id"], "verdict": "right", "support": bool(places)})
    return asked, judged


def test_all_right() -> None:
    asked, judged = made_up()
    assert public_demo.problems(REPO, asked, judged) == []
    found = {name: str(value) for name, value in public_demo.results(REPO, asked, judged).items()}
    assert found == {
        "right": "16/16",
        "partly": "0/16",
        "supported": "16/16",
        "marked": "16/16",
        "refused": "5/5",
    }
    [text] = public_demo.readme(REPO, asked, judged)
    assert "16 of 16 answered right (95%" in text and "5 of 5 right about" in text
    assert "16 of the 16 answers supported by" in text


def test_what_is_wrong_counts_against_it() -> None:
    asked, judged = made_up(cited_page=99)
    judged[0] |= {"verdict": "partial", "support": False}
    judged[1]["verdict"] = judged[-1]["verdict"] = "wrong"
    asked[1]["answered"] = False
    found = {name: str(value) for name, value in public_demo.results(REPO, asked, judged).items()}
    assert found == {
        "right": "14/16",
        "partly": "1/16",
        "supported": "14/15",
        "marked": "0/15",
        "refused": "4/5",
    }
    table = public_demo.table(REPO, asked, judged)
    assert table[2] == "| qa-001 | 部分对 | 否 | 否 | 1.0 |"
    assert table[3] == "| qa-002 | 错 | – | – | 1.0 |"


def test_a_question_left_out_is_noticed() -> None:
    asked, judged = made_up()
    assert public_demo.problems(REPO, asked[1:], judged)
    assert public_demo.problems(REPO, asked, judged[1:])
    judged[0]["verdict"] = "good"
    assert public_demo.problems(REPO, asked, judged)
