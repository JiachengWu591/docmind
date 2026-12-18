"""Searching, and above all: nothing of another space ever comes out (CLAUDE.md).

These tests run after every change to the search. To see that they work, take the space filter out
of `find`, `list_documents` or `read_document`: every test about two spaces has to fail for the
ways that use it.
"""

import asyncio
import uuid
from collections.abc import Sequence
from typing import Any

import pytest
from pgvector import SparseVector
from sqlalchemy import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Chunk, ChunkEmbedding, Document
from app.passages import AI_LABEL
from retrieval.client import DENSE_SIZE, VOCABULARY, Embedding
from retrieval.search import (
    WORDS_WEIGHT,
    Found,
    Listed,
    Method,
    find,
    list_documents,
    read_document,
    rerank,
    search,
)
from tests.conftest import InSession, NewPerson
from tests.fake_models import FakeModels, fake_embedding

REGIONS = [{"page": 1, "x0": 0, "y0": 0, "x1": 1, "y1": 1}]


def add_document(
    in_session: InSession,
    space_id: str,
    texts: Sequence[str],
    vectors: bool = True,
    filename: str = "lecture.pdf",
    status: str = "done",
    **more: Any,
) -> uuid.UUID:
    """A document with one chunk for each text, as a worker would have left it."""
    document_id = uuid.uuid4()

    async def add(session: AsyncSession) -> None:
        session.add(
            Document(
                id=document_id,
                space_id=uuid.UUID(space_id),
                filename=filename,
                kind="pdf",
                size_bytes=1,
                sha256=document_id.hex,
                status=status,
            )
        )
        await session.flush()
        for number, text in enumerate(texts):
            chunk = Chunk(
                id=uuid.uuid4(),
                document_id=document_id,
                space_id=uuid.UUID(space_id),
                ordinal=number,
                **{"kind": "text", "text": text, "regions": REGIONS, **more},
            )
            session.add(chunk)
            await session.flush()
            if vectors:
                await add_vectors(session, chunk.id, fake_embedding(text))

    in_session(add)
    return document_id


async def add_vectors(session: AsyncSession, chunk_id: uuid.UUID, embedding: Embedding) -> None:
    sparse = SparseVector(embedding.sparse, VOCABULARY)
    await session.execute(
        insert(ChunkEmbedding).values(chunk_id=chunk_id, dense=embedding.dense, sparse=sparse)
    )


def searched(
    in_session: InSession, space_id: str, question: str, models: FakeModels, **options: Any
) -> list[Found]:
    if options.pop("whole", False):
        return [found for item in listed(in_session, space_id) for found in item[1]]
    result: Any = in_session(lambda s: search(s, models, uuid.UUID(space_id), question, **options))
    return list(result)


def listed(in_session: InSession, space_id: str) -> list[tuple[Listed, list[Found]]]:
    """Every document of a space and its chunks, as for a question about a whole document."""

    async def work(session: AsyncSession) -> list[tuple[Listed, list[Found]]]:
        space = uuid.UUID(space_id)
        documents = await list_documents(session, space)
        return [(d, await read_document(session, space, d.id)) for d in documents]

    result: Any = in_session(work)
    return list(result)


# --- Two spaces -----------------------------------------------------------------------------------

# Every way there is to search. A new one belongs here.
WAYS = [
    pytest.param({"method": Method.VECTOR}, id="vector"),
    pytest.param({"method": Method.KEYWORDS}, id="keywords"),
    pytest.param({"method": Method.HYBRID}, id="hybrid"),
    pytest.param({"method": Method.VECTOR, "candidates": 50}, id="vector-reranked"),
    pytest.param({"method": Method.HYBRID, "candidates": 50}, id="hybrid-reranked"),
    # Not a search: a whole document, for a question about all of it (answer/whole.py).
    pytest.param({"whole": True}, id="whole"),
]

SHARED = "The learning rate is halved after every third epoch"
MINE = ["Bees store honey in wax cells", "A queen lays most of the eggs", SHARED]
# The same chunk, nearly the same one, and one that answers the question much better than mine.
THEIRS = [
    SHARED,
    "The learning rate is halved after every fourth epoch",
    "When is the learning rate halved",
    "Secret budget of the other group",
]
QUESTION = "When is the learning rate halved"


def test_every_way_to_search_is_tested() -> None:
    ways = [dict(way.values[0]) for way in WAYS]  # type: ignore[call-overload]
    assert {way["method"] for way in ways if "method" in way} == set(Method)
    assert {"whole": True} in ways


@pytest.mark.parametrize("way", WAYS)
@pytest.mark.parametrize("limit", [1, 5, 100])
def test_nothing_of_another_space_is_found(
    new_person: NewPerson, in_session: InSession, way: dict[str, Any], limit: int
) -> None:
    me, other = new_person(), new_person()
    group = other.create_group()  # I am not in it
    mine = add_document(in_session, me.personal_space, MINE)
    theirs = add_document(in_session, other.personal_space, THEIRS)
    add_document(in_session, group, THEIRS)

    for question in (QUESTION, *MINE, *THEIRS):
        models = FakeModels()
        found = searched(in_session, me.personal_space, question, models, limit=limit, **way)
        assert {item.chunk.document_id for item in found} <= {mine}
        assert {str(item.chunk.space_id) for item in found} <= {me.personal_space}
        # And the reranker never got to read them either.
        for _, passages in models.judged:
            assert set(passages) <= set(MINE)

    # The question does have answers on both sides, so finding nothing would prove nothing.
    for space_id, document_id in ((me.personal_space, mine), (other.personal_space, theirs)):
        found = searched(in_session, space_id, QUESTION, FakeModels(), limit=limit, **way)
        assert {item.chunk.document_id for item in found} == {document_id}
        assert "learning rate" in found[0].chunk.text or "whole" in way


def test_a_document_is_only_read_in_its_own_space(
    new_person: NewPerson, in_session: InSession
) -> None:
    """Whatever id is asked for, and even if the person may see the other space too."""
    me, other = new_person(), new_person()
    shared = other.create_group(me)
    ids = {
        space: add_document(in_session, space, texts)
        for space, texts in (
            (me.personal_space, MINE),
            (other.personal_space, THEIRS),
            (shared, THEIRS),
        )
    }
    for space in ids:
        assert [(d.id, d.space_id) for d, _ in listed(in_session, space)] == [
            (ids[space], uuid.UUID(space))
        ]
        for home, document_id in ids.items():

            async def read(
                session: AsyncSession, space: str = space, document_id: uuid.UUID = document_id
            ) -> list[Found]:
                return await read_document(session, uuid.UUID(space), document_id)

            found: Any = in_session(read)
            assert bool(found) == (home == space)


def test_a_document_is_read_in_its_own_order(new_person: NewPerson, in_session: InSession) -> None:
    space_id = new_person().personal_space
    texts = [f"Part {number}" for number in (3, 1, 2, 10, 4)]
    # Without vectors too: nothing is searched for.
    add_document(in_session, space_id, texts, vectors=False)
    [(document, found)] = listed(in_session, space_id)
    assert [item.chunk.text for item in found] == texts
    assert (document.filename, document.done) == ("lecture.pdf", True)
    assert {item.filename for item in found} == {"lecture.pdf"}


@pytest.mark.parametrize("way", WAYS)
def test_an_empty_space_finds_nothing(
    new_person: NewPerson, in_session: InSession, way: dict[str, Any]
) -> None:
    me, other = new_person(), new_person()
    add_document(in_session, other.personal_space, THEIRS)
    assert searched(in_session, me.personal_space, QUESTION, FakeModels(), **way) == []


@pytest.mark.parametrize("way", WAYS)
def test_the_same_member_in_two_spaces(
    new_person: NewPerson, in_session: InSession, way: dict[str, Any]
) -> None:
    """A question is about one space only, even if the person may see both (D-009)."""
    me = new_person()
    group = me.create_group()
    ids = {space: add_document(in_session, space, MINE) for space in (me.personal_space, group)}
    for space, document_id in ids.items():
        found = searched(in_session, space, SHARED, FakeModels(), limit=100, **way)
        assert {item.chunk.document_id for item in found} == {document_id}


# --- One space ------------------------------------------------------------------------------------


def unit(direction: int, other: int | None = None) -> list[float]:
    """A dense vector along one axis, or halfway between two."""
    vector = [0.0] * DENSE_SIZE
    vector[direction] = 1.0
    if other is not None:
        vector[other] = 1.0
    return vector


def test_scores(new_person: NewPerson, in_session: InSession) -> None:
    space_id = new_person().personal_space
    texts = ["same meaning", "half of it", "same words", "nothing"]
    document_id = add_document(in_session, space_id, texts, vectors=False)
    vectors = {
        "same meaning": Embedding(unit(0), {}),
        "half of it": Embedding(unit(0, 1), {7: 0.2}),
        "same words": Embedding(unit(2), {7: 0.5, 8: 3.0}),
        "nothing": Embedding(unit(3), {9: 1.0}),
    }

    async def work(session: AsyncSession) -> dict[Method, list[Found]]:
        for chunk in (await session.scalars(Chunk.__table__.select())).all():
            text = (await session.get_one(Chunk, chunk)).text
            await add_vectors(session, chunk, vectors[text])
        question = Embedding(unit(0), {7: 2.0})
        space = uuid.UUID(space_id)
        return {method: await find(session, space, question, method) for method in Method}

    results: Any = in_session(work)
    half = 0.5**0.5
    meaning = {"same meaning": 1, "half of it": half, "same words": 0, "nothing": 0}
    words = {"same meaning": 0, "half of it": 0.4, "same words": 1.0, "nothing": 0}
    expected = {
        Method.VECTOR: (texts, meaning),
        Method.KEYWORDS: (["same words", "half of it", "same meaning", "nothing"], words),
        Method.HYBRID: (
            ["same meaning", "half of it", "same words", "nothing"],
            {text: meaning[text] + WORDS_WEIGHT * words[text] for text in texts},
        ),
    }
    for method, (order, scores) in expected.items():
        found = results[method]
        assert {item.chunk.document_id for item in found} == {document_id}
        assert [item.chunk.text for item in found] == order, method
        for item in found:
            assert item.score == pytest.approx(scores[item.chunk.text], abs=1e-6)
            assert item.similarity == pytest.approx(meaning[item.chunk.text], abs=1e-6)
            assert item.overlap == pytest.approx(words[item.chunk.text], abs=1e-6)


@pytest.mark.parametrize("method", Method)
def test_a_question_without_any_known_word(
    new_person: NewPerson, in_session: InSession, method: Method
) -> None:
    space_id = new_person().personal_space
    add_document(in_session, space_id, MINE)
    assert len(searched(in_session, space_id, "?!", FakeModels(), method=method)) == 3


def test_chunks_without_vectors_yet_are_left_out(
    new_person: NewPerson, in_session: InSession
) -> None:
    space_id = new_person().personal_space
    add_document(in_session, space_id, [SHARED], vectors=False)
    assert searched(in_session, space_id, SHARED, FakeModels()) == []
    ready = add_document(in_session, space_id, MINE)
    found = searched(in_session, space_id, SHARED, FakeModels())
    assert {item.chunk.document_id for item in found} == {ready}


# --- Reranking ------------------------------------------------------------------------------------


def test_the_reranker_decides_among_the_candidates(
    new_person: NewPerson, in_session: InSession
) -> None:
    space_id = new_person().personal_space
    texts = [f"{'rate ' * n}and more" for n in range(1, 8)]
    add_document(in_session, space_id, texts)
    models = FakeModels()
    found = searched(in_session, space_id, "rate rate rate and", models, candidates=4, limit=2)
    [(question, passages)] = models.judged
    assert question == "rate rate rate and"
    assert len(passages) == 4
    assert len(found) == 2
    assert [item.score for item in found] == [4.0, 4.0]
    plain = searched(in_session, space_id, "rate rate rate and", FakeModels(), limit=4)
    assert passages == [item.chunk.text for item in plain]
    assert {item.chunk.id for item in found} < {item.chunk.id for item in plain}


def test_the_reranker_reads_the_labelled_passage() -> None:
    chunk = Chunk(heading="3 Trees", text="Figure 1", description="Two leaves.")
    models = FakeModels()
    found = [Found(chunk, "a.pdf", similarity=0.5, overlap=0.1, score=0.55)]

    [item] = asyncio.run(rerank(models, "Which leaves?", found))
    assert models.judged == [("Which leaves?", [f"3 Trees\nFigure 1\n{AI_LABEL}\nTwo leaves."])]
    assert (item.similarity, item.overlap) == (0.5, 0.1), "the first scores are kept"
    assert item.score == 1.0
