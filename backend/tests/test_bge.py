"""The real bge-m3. Not part of the normal run, like tests/test_parsing.py:

BGE_DIR=E:/models/BAAI uv run --extra ingest pytest -m parsing tests/test_bge.py
"""

import os
from pathlib import Path
from typing import Any

import pytest

from retrieval.client import DENSE_SIZE, VOCABULARY, Embedding

pytestmark = pytest.mark.parsing

FOLDER = Path(os.environ.get("BGE_DIR", "/bge"))


@pytest.fixture(scope="module")
def embedder() -> Any:
    from retrieval.bge import Embedder

    return Embedder(FOLDER / "bge-m3")


def similarity(a: Embedding, b: Embedding) -> float:
    return sum(x * y for x, y in zip(a.dense, b.dense, strict=True))


def overlap(a: Embedding, b: Embedding) -> float:
    return sum(weight * b.sparse.get(token, 0) for token, weight in a.sparse.items())


def test_the_numbers_of_the_model_card(embedder: Any) -> None:
    """The example on https://huggingface.co/BAAI/bge-m3, made with the authors' own code."""
    questions = ["What is BGE M3?", "Defination of BM25"]
    passages = [
        "BGE M3 is an embedding model supporting dense retrieval, lexical matching and"
        " multi-vector interaction.",
        "BM25 is a bag-of-words retrieval function that ranks a set of documents based on the"
        " query terms appearing in each document",
    ]
    q = embedder.embed(questions).embeddings
    p = embedder.embed(passages).embeddings
    scores = [similarity(a, b) for a in q for b in p]
    assert scores == pytest.approx([0.6265, 0.3477, 0.3499, 0.678], abs=0.002)
    assert overlap(q[0], p[0]) == pytest.approx(0.1955, abs=0.002)
    assert overlap(q[0], q[1]) == 0
    words = {embedder._tokenizer.decode([token]): w for token, w in q[0].sparse.items()}
    expected = {"What": 0.0836, "is": 0.0814, "B": 0.1296, "GE": 0.252, "M": 0.1702, "3": 0.2695}
    assert words == pytest.approx(expected | {"?": 0.0409}, abs=0.002)


def test_the_batch_does_not_matter(embedder: Any) -> None:
    texts = ["短", "A much longer text, so that the others are filled up with padding. " * 5, "x y"]
    together = embedder.embed(texts).embeddings
    for text, embedding in zip(texts, together, strict=True):
        [alone] = embedder.embed([text]).embeddings
        assert len(embedding.dense) == DENSE_SIZE
        assert max(embedding.sparse) < VOCABULARY
        assert similarity(alone, embedding) == pytest.approx(1, abs=1e-4)
        assert embedding.sparse == pytest.approx(alone.sparse, abs=1e-3)


def test_a_chinese_question_finds_the_english_passage(embedder: Any) -> None:
    passages = [
        "Bees store honey in cells made of wax.",
        "The learning rate is halved after every third epoch.",
        "The contract may be ended with three weeks' notice.",
    ]
    [question] = embedder.embed(["学习率多久减半一次？"]).embeddings
    scores = [similarity(question, item) for item in embedder.embed(passages).embeddings]
    assert scores.index(max(scores)) == 1


def test_a_token_counts_once_with_its_highest_weight(embedder: Any) -> None:
    start, end = embedder._tokenizer.bos_token_id, embedder._tokenizer.eos_token_id
    weights = embedder._by_token([start, 500, 600, 500, 700, end], [0.9, 0.2, 0.3, 0.1, 0.0, 0.9])
    assert weights == {500: 0.2, 600: 0.3}


def test_texts_that_are_too_long_are_counted(
    embedder: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("retrieval.bge.MAX_TOKENS", 16)
    texts = ["short", "one two three " * 20, "also short"]
    assert embedder.embed(texts).cut_off == 1
    assert embedder.embed(texts[:1]).cut_off == 0


def test_batches() -> None:
    from retrieval.bge import batches

    lengths = [5, 600, 100, 120, 130, 500, 4]
    assert list(batches(lengths, 512)) == [[6, 0, 2, 3], [4], [5], [1]]
    assert list(batches([], 512)) == []
