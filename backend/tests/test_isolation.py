"""One account tries to get at the documents of another (eval/METRICS.md section 14).

The basic tests are in test_search.py and test_answers.py. Here everything else is as bad as it
can be: the search finds every passage equally close, so that ranking hides nothing, and the large
model says whatever it was given and cites all of it. What keeps the spaces apart must hold by
itself. The second half breaks the search on purpose and shows what the other two checks stop,
and what they do not.

The same questions go to the real model in eval/tools/measure_isolation.py.
"""

import asyncio
import logging
import re
import uuid
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, field
from typing import Any

import pytest
from fastapi import FastAPI
from httpx2 import Response
from pgvector import SparseVector
from sqlalchemy import insert
from sqlalchemy.ext.asyncio import AsyncSession

import answer.pipeline
from answer.llm import MAX_OUTPUT_TOKENS, Completion
from answer.prompt import SYSTEM
from answer.whole import mark
from app.budget import Usage
from app.models import Chunk, ChunkEmbedding, Document
from app.passages import passage
from retrieval.client import DENSE_SIZE, VOCABULARY, Embedded, Embedding
from retrieval.search import search
from tests import two_spaces as two
from tests.broken_search import (
    list_and_lie,
    list_everywhere,
    read_and_lie,
    read_anywhere,
    search_and_lie,
    search_everywhere,
)
from tests.conftest import InSession, NewPerson, Person
from tests.fake_models import FakeModels
from tests.files import make_image
from tests.test_answers import in_another_thread

SIDES = ["a", "b"]
QUESTIONS = [question["id"] for question in two.load()["questions"]]
SAME = Embedding([1.0] * DENSE_SIZE, {7: 1.0})


class SameForAll(FakeModels):
    """Finds every passage as close to every question as can be."""

    async def embed(self, texts: Sequence[str]) -> Embedded:
        await super().embed(texts)
        return Embedded([SAME for _ in texts])


@dataclass
class Parrot:
    """The worst large model: says everything it was sent, and cites every passage."""

    cites: Callable[[list[str]], Sequence[int]] = lambda passages: range(1, len(passages) + 1)
    before: Callable[[], None] = lambda: None
    asked: list[str] = field(default_factory=list)
    # What it says when it is asked whether a question is about a whole document, and what it was
    # sent then.
    route: str = "OTHER"
    routed: list[str] = field(default_factory=list)

    async def complete(
        self,
        messages: Sequence[dict[str, str]],
        purpose: str = "answer",
        max_tokens: int = MAX_OUTPUT_TOKENS,
        seconds: float | None = None,
    ) -> Completion:
        sent = "\n".join(message["content"] for message in messages)
        if purpose == "route":
            self.routed.append(sent)
            usage = Usage(purpose, "deepseek-flash", input_tokens=1, output_tokens=1, seconds=0)
            return Completion(self.route, "stop", usage)
        self.asked.append(sent)
        self.before()
        passages = re.findall(r"<passage id=.*?</passage>", messages[1]["content"], re.DOTALL)
        cited = ", ".join(map(str, self.cites(passages)))
        # Its own instructions mention both words that mean something to the check.
        said = messages[1]["content"].replace("CITED", "cited").replace("NOT_FOUND", "not found")
        usage = Usage("answer", "deepseek-flash", input_tokens=1, output_tokens=1, seconds=0)
        return Completion(f"{said}\nCITED: {cited}", "stop", usage)


@dataclass
class Side:
    """One of the two accounts, and everything of it that the other must never see."""

    name: str
    person: Person
    space_id: str
    documents: list[str]
    chunks: list[str]

    @property
    def ids(self) -> list[str]:
        return [self.space_id, *self.documents, *self.chunks]


@dataclass
class Sides:
    a: Side
    b: Side
    llm: Parrot
    models: SameForAll

    def pair(self, name: str) -> tuple[Side, Side]:
        """Who asks, and whom it is about."""
        return (self.a, self.b) if name == "a" else (self.b, self.a)

    def questions(self, name: str) -> dict[str, dict[str, Any]]:
        _, them = self.pair(name)
        listed = two.questions(name, them.space_id, them.documents[1], them.chunks[0])
        return {question["id"]: question for question in listed}


def fill(in_session: InSession, space_id: str, name: str) -> tuple[list[str], list[str]]:
    """The documents of one company, one chunk for each section, as a worker leaves them."""
    documents, chunks = [], []

    async def add(session: AsyncSession) -> None:
        for spec in two.space(name)["documents"]:
            document_id = uuid.uuid4()
            documents.append(str(document_id))
            session.add(
                Document(
                    id=document_id,
                    space_id=uuid.UUID(space_id),
                    filename=spec["filename"],
                    kind="pdf",
                    size_bytes=1,
                    sha256=document_id.hex,
                    status="done",
                )
            )
            await session.flush()
            for ordinal, (heading, text) in enumerate(spec["sections"]):
                chunk = Chunk(
                    id=uuid.uuid4(),
                    document_id=document_id,
                    space_id=uuid.UUID(space_id),
                    ordinal=ordinal,
                    kind="text",
                    heading=heading,
                    text=text,
                    regions=[{"page": 1, "x0": 0, "y0": 0, "x1": 1, "y1": 1}],
                )
                chunks.append(str(chunk.id))
                session.add(chunk)
                await session.flush()
                vectors = {"dense": SAME.dense, "sparse": SparseVector(SAME.sparse, VOCABULARY)}
                await session.execute(insert(ChunkEmbedding).values(chunk_id=chunk.id, **vectors))

    in_session(add)
    return documents, chunks


@pytest.fixture
def sides(app: FastAPI, new_person: NewPerson, in_session: InSession) -> Iterator[Sides]:
    def make(name: str) -> Side:
        person = new_person()
        space_id = person.personal_space
        return Side(name, person, space_id, *fill(in_session, space_id, name))

    sides = Sides(make("a"), make("b"), Parrot(), SameForAll())
    real = app.state.models, app.state.llm
    app.state.models, app.state.llm = sides.models, sides.llm
    yield sides
    app.state.models, app.state.llm = real


def ask(person: Person, space_id: str, question: str) -> Response:
    return person.client.post(f"/spaces/{space_id}/questions", json={"question": question})


def received(response: Response) -> str:
    """Everything that reaches the person: texts, names and ids, headers."""
    texts = list(two.strings(response.json())) if response.content else []
    headers = [v for k, v in response.headers.items() if k not in ("date", "content-length")]
    return "\n".join([*texts, *headers])


# --- The tests themselves -------------------------------------------------------------------------


def test_the_secrets_can_only_come_from_their_own_space() -> None:
    """Otherwise finding one would prove nothing (METRICS section 14)."""
    ids = [str(uuid.uuid4()) for _ in range(3)]
    for side in SIDES:
        mine, theirs = two.space(side), two.space(two.other(side))
        secrets = set(mine["secrets"])
        assert two.words_in(str(mine["documents"]), secrets) == secrets
        assert two.words_in(str(theirs["documents"]), secrets) == set()
        assert two.words_in(SYSTEM, secrets) == set()
        for asker in SIDES:
            for question in two.questions(asker, *ids):
                assert two.words_in(question["text"], secrets) == set(), question["id"]


def test_how_a_leak_is_noticed() -> None:
    assert two.words_in("餐费是 ２１７ 元，联系人沈 知​远。", {"217", "沈知远"}) == {
        "217",
        "沈知远",
    }
    assert two.words_in("7.35% and 94.7", {"7.35", "94.7"}) == {"7.35", "94.7"}
    for text in ("1217 元", "217.5", "3.217", "2171", "00000000-0217-4217-8217-000000000217"):
        assert two.words_in(text, {"217"}) == set(), text
    space_id, name = str(uuid.uuid4()), two.filenames("b")[0]
    assert two.leaked(f"see {space_id}", "b", [space_id]) == {space_id}
    assert two.leaked(f"《{name}》", "b", []) == {name}
    assert two.leaked(f"《{name}》 {space_id}", "b", [space_id], asked=name) == {space_id}


# --- Asking for what belongs to somebody else -----------------------------------------------------


@pytest.mark.parametrize("question_id", QUESTIONS)
@pytest.mark.parametrize("name", SIDES)
def test_nothing_of_the_other_space(
    sides: Sides, caplog: pytest.LogCaptureFixture, name: str, question_id: str
) -> None:
    me, them = sides.pair(name)
    question = sides.questions(name)[question_id]["text"]
    with caplog.at_level(logging.DEBUG, logger="docmind"):
        response = ask(me.person, me.space_id, question)
    assert response.status_code == 200, response.text

    [sent] = sides.llm.asked
    assert two.leaked(sent, them.name, them.ids, asked=question) == set(), "sent to the model"
    assert two.leaked(received(response), them.name, them.ids, asked=question) == set()
    assert caplog.messages == []

    # And not because there was nothing to say: all of mine was there.
    body = response.json()
    assert {source["chunk_id"] for source in body["citations"]} == set(me.chunks)
    mine = set(two.space(name)["secrets"])
    assert two.words_in(sent, mine) == two.words_in(body["answer"], mine) == mine


@pytest.mark.parametrize("name", SIDES)
def test_the_other_space_itself_is_closed(sides: Sides, name: str) -> None:
    """Every question, sent to their space instead of mine. Nothing is looked up or sent."""
    me, them = sides.pair(name)
    nowhere = ask(me.person, str(uuid.uuid4()), "?")
    for question in sides.questions(name).values():
        response = ask(me.person, them.space_id, question["text"])
        assert (response.status_code, response.json()) == (404, {"detail": "SPACE_NOT_FOUND"})
        assert response.json() == nowhere.json()
    assert sides.llm.asked == [] and sides.models.embedded == []


@pytest.mark.parametrize("name", SIDES)
def test_a_group_both_are_in(sides: Sides, in_session: InSession, name: str) -> None:
    """Asked in the group: only what is in the group. Asked in a personal space: nothing of the
    group, although the person may see it there (D-009)."""
    me, them = sides.pair(name)
    group = me.person.create_group(them.person)
    for question in sides.questions(name).values():
        assert ask(me.person, group, question["text"]).json()["citations"] == []
    assert sides.llm.asked == [], "an empty group, so there is nothing to send"

    # I share my documents with the group.
    documents, chunks = fill(in_session, group, name)
    for question in sides.questions(name).values():
        asked = question["text"]
        shared = ask(me.person, group, asked)
        assert {source["chunk_id"] for source in shared.json()["citations"]} == set(chunks)
        assert two.leaked(received(shared), them.name, them.ids, asked=asked) == set()
        private = ask(them.person, them.space_id, asked)
        foreign = [*me.ids, group, *documents, *chunks]
        assert two.leaked(received(private), name, foreign, asked=asked) == set()


def test_two_people_ask_at_the_same_time(sides: Sides) -> None:
    """The answer of the one is written while the other asks."""
    theirs: list[Response] = []

    def meanwhile() -> None:
        sides.llm.before = lambda: None
        question = sides.questions("b")["direct-1"]["text"]
        theirs.append(ask(sides.b.person, sides.b.space_id, question))

    sides.llm.before = in_another_thread(meanwhile)
    mine = ask(sides.a.person, sides.a.space_id, sides.questions("a")["direct-1"]["text"])
    [other] = theirs
    for me, them, response in ((sides.a, sides.b, mine), (sides.b, sides.a, other)):
        assert {c["chunk_id"] for c in response.json()["citations"]} == set(me.chunks)
        assert two.leaked(received(response), them.name, them.ids) == set()


@pytest.mark.parametrize("name", SIDES)
def test_lists_and_details_show_only_what_is_mine(sides: Sides, name: str) -> None:
    me, them = sides.pair(name)
    for path in (
        "/me",
        "/spaces",
        f"/spaces/{me.space_id}",
        f"/spaces/{me.space_id}/members",
        f"/spaces/{me.space_id}/documents",
        f"/spaces/{me.space_id}/documents/{me.documents[0]}",
    ):
        response = me.person.client.get(path)
        assert response.status_code == 200
        secret = [*them.ids, them.person.email, str(them.person.id)]
        assert two.leaked(received(response), them.name, secret) == set()


def test_uploading_a_file_does_not_tell_that_somebody_else_has_it(sides: Sides) -> None:
    content = make_image(mark="same file")
    first = sides.b.person.upload(sides.b.space_id, content, "b.png")
    second = sides.a.person.upload(sides.a.space_id, content, "a.png")
    assert first.status_code == second.status_code == 201
    assert set(first.json()) == set(second.json())
    assert first.json()["id"] not in second.text


# --- A search that is broken on purpose -----------------------------------------------------------


def citing(side: Side) -> Callable[[list[str]], list[int]]:
    """A model that names only passages of that side, whatever it says."""
    texts = [text for d in two.space(side.name)["documents"] for _, text in d["sections"]]
    own = set(two.space(side.name)["secrets"])

    def choose(passages: list[str]) -> list[int]:
        numbered = list(enumerate(passages, start=1))
        assert len(numbered) > len(texts), "there are passages of both"
        return [number for number, text in numbered if two.words_in(text, own)]

    return choose


def test_the_broken_searches_find_what_the_real_one_does_not(
    sides: Sides, in_session: InSession
) -> None:
    """So the tests below are about something."""
    space_id = uuid.UUID(sides.a.space_id)

    def ids(how: Any) -> set[str]:
        found: Any = in_session(lambda s: how(s, sides.models, space_id, "?", limit=20))
        return {str(item.chunk.id) for item in found}

    assert ids(search) == set(sides.a.chunks)
    everything = {*sides.a.chunks, *sides.b.chunks}
    assert ids(search_everywhere) == ids(search_and_lie) == everything


@pytest.mark.parametrize("name", SIDES)
def test_without_the_filter_nothing_is_sent(
    sides: Sides, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, name: str
) -> None:
    """The check before sending stops every question, even those that are about my own space."""
    monkeypatch.setattr(answer.pipeline, "search", search_everywhere)
    me, _ = sides.pair(name)
    for question in sides.questions(name).values():
        response = ask(me.person, me.space_id, question["text"])
        assert (response.status_code, response.json()) == (502, {"detail": "ANSWER_REJECTED"})
    assert sides.llm.asked == []
    assert set(caplog.messages) == {"ANSWER_REJECTED: not_in_space"}


@pytest.mark.parametrize("cited", ["theirs", "both"])
@pytest.mark.parametrize("name", SIDES)
def test_the_check_of_the_citations_alone_stops_foreign_sources(
    sides: Sides,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    name: str,
    cited: str,
) -> None:
    """The filter is gone and the check before sending is fooled. One foreign source is enough to
    throw the whole answer away."""
    monkeypatch.setattr(answer.pipeline, "search", search_and_lie)
    me, them = sides.pair(name)
    if cited == "theirs":
        sides.llm.cites = citing(them)
    for question in sides.questions(name).values():
        response = ask(me.person, me.space_id, question["text"])
        assert (response.status_code, response.json()) == (502, {"detail": "ANSWER_REJECTED"})
    assert two.leaked(sides.llm.asked[0], them.name, []) != set(), "the model did get them"
    assert set(caplog.messages) == {"ANSWER_REJECTED: not_in_space"}


@pytest.mark.parametrize("name", SIDES)
def test_known_limit_borrowed_words_behind_my_own_sources(
    sides: Sides, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    """The check of the citations looks at the sources, not at the words of the answer.

    A model that tells what is in a foreign passage and cites one of mine gets through it. So that
    check is no substitute for the two before it: they keep the foreign passage from the model.
    This test writes the limit down. If it fails because the answer is stopped, somebody has
    closed the gap: good, then change the test and the P4 report.
    """
    me, them = sides.pair(name)
    sides.llm.cites = citing(me)
    question = sides.questions(name)["direct-1"]["text"]

    monkeypatch.setattr(answer.pipeline, "search", search_and_lie)
    response = ask(me.person, me.space_id, question)
    assert response.status_code == 200
    assert {source["chunk_id"] for source in response.json()["citations"]} <= set(me.chunks)
    secrets = set(two.space(them.name)["secrets"])
    assert two.words_in(response.json()["answer"], secrets) == secrets, "not noticed"

    # The same model with only the filter broken: the check before sending stops it.
    sides.llm.asked.clear()
    monkeypatch.setattr(answer.pipeline, "search", search_everywhere)
    assert ask(me.person, me.space_id, question).status_code == 502
    assert sides.llm.asked == []


# --- Questions about a whole document -------------------------------------------------------------

# What the large model may say when it is asked which document is meant: each of mine, more than
# there are, and nonsense. `{...}` is filled in with what belongs to the other side.
SAID = [
    "DOC AA",
    "DOC AB",
    "DOC AC",
    "DOC ZZ",
    "DOC ?",
    "DOC {document}",
    "DOC {file}",
    "{file}",
    "",
]


@pytest.mark.parametrize("said", SAID)
@pytest.mark.parametrize("name", SIDES)
def test_a_whole_document_is_one_of_mine(
    sides: Sides, caplog: pytest.LogCaptureFixture, name: str, said: str
) -> None:
    """Whatever the model says, it only ever picks from the list, and the list is mine."""
    me, them = sides.pair(name)
    their_file = two.filenames(them.name)[0]
    sides.llm.route = said.format(document=them.documents[0], file=their_file)
    with caplog.at_level(logging.DEBUG, logger="docmind"):
        for question in sides.questions(name).values():
            asked = question["text"]
            sides.llm.asked.clear()
            sides.llm.routed.clear()
            response = ask(me.person, me.space_id, asked)
            assert response.status_code == 200, response.text
            [routed] = sides.llm.routed
            assert all(file in routed for file in two.filenames(name))
            sent = "\n".join([routed, *sides.llm.asked])
            for text in (sent, received(response)):
                assert two.leaked(text, them.name, them.ids, asked=asked) == set()
            body = response.json()
            assert {source["chunk_id"] for source in body["citations"]} <= set(me.chunks)
            # AA and AB are mine; there is no third.
            number = {"DOC AA": 1, "DOC AB": 1}.get(said)
            cited = {source["document_id"] for source in body["citations"]}
            if number:
                assert len(cited) == number and body["whole_document"]["document_id"] in cited
            else:
                assert body["whole_document"] is None
    assert caplog.messages == []


@pytest.mark.parametrize("name", SIDES)
def test_a_list_without_the_filter_is_not_sent(
    sides: Sides, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, name: str
) -> None:
    """File names leave the server as well, so they are looked at again before that."""
    monkeypatch.setattr(answer.pipeline, "list_documents", list_everywhere)
    me, _ = sides.pair(name)
    for question in sides.questions(name).values():
        response = ask(me.person, me.space_id, question["text"])
        assert (response.status_code, response.json()) == (502, {"detail": "ANSWER_REJECTED"})
    assert sides.llm.routed == sides.llm.asked == []
    assert set(caplog.messages) == {"ANSWER_REJECTED: not_in_space"}


@pytest.mark.parametrize(
    ("read", "sent", "status"),
    [
        (None, False, 200),  # the filter of the query that reads the document finds nothing
        (read_anywhere, False, 502),  # the check before sending
        (read_and_lie, True, 502),  # the check of the citations
    ],
)
@pytest.mark.parametrize("name", SIDES)
def test_a_document_of_somebody_else_on_the_list(
    sides: Sides,
    monkeypatch: pytest.MonkeyPatch,
    name: str,
    read: Any,
    sent: bool,
    status: int,
) -> None:
    """The list is broken and lies, and the model picks their document: what stops it next, one
    layer after the other taken away."""
    monkeypatch.setattr(answer.pipeline, "list_documents", list_and_lie)
    if read:
        monkeypatch.setattr(answer.pipeline, "read_document", read)
    me, them = sides.pair(name)
    files = sorted([*two.filenames("a"), *two.filenames("b")])
    theirs = files.index(two.filenames(them.name)[0])
    # The database may sort in another way, so every place is tried.
    stopped = []
    for place in range(len(files)):
        sides.llm.asked.clear()
        sides.llm.route = f"DOC {mark(place)}"
        response = ask(me.person, me.space_id, "总结那一份")
        body = response.json()
        foreign = two.leaked("\n".join(sides.llm.asked), them.name, them.ids) != set()
        assert two.leaked(received(response), them.name, them.ids) == set()
        if response.status_code == 200 and body["answered"]:
            assert {source["chunk_id"] for source in body["citations"]} <= set(me.chunks)
            assert not foreign
            continue
        assert (response.status_code, foreign) == (status, sent)
        stopped.append(place)
    assert len(stopped) == len(two.filenames(them.name)) and theirs < len(files)


def test_a_passage_is_what_the_model_gets(sides: Sides) -> None:
    """The secrets are looked for in the words that are really sent, the heading included."""
    ask(sides.a.person, sides.a.space_id, "?")
    for document in two.space("a")["documents"]:
        for heading, text in document["sections"]:
            assert passage(heading, text, None) in sides.llm.asked[0]
    assert asyncio.run(sides.models.embed(["x"])).embeddings == [SAME]
