"""Searching the chunks of one space.

Every way of searching goes through `find`, the only query that reads vectors, and the space
filter is in that query (CLAUDE.md). It compares the question with every chunk of the space. There
is no approximate index: that would first look for neighbours in all spaces and filter then, and
so find too few. tests/test_search.py checks that nothing of another space ever comes out.
"""

import enum
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, replace

from pgvector import SparseVector
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Chunk, ChunkEmbedding, Document
from app.passages import passage
from retrieval.client import VOCABULARY, Embedding, Models

# Recall@5 is measured on so many (PROJECT_SPEC section 5). An answer is made from more, see
# answer/pipeline.py.
LIMIT = 5
# What the words count next to the meaning, in `HYBRID`: the authors of bge-m3 use 0.4 and 0.2 in
# their example (eval/METRICS.md section 6).
WORDS_WEIGHT = 0.5


class Method(enum.StrEnum):
    VECTOR = "vector"  # by meaning: bge-m3's dense vectors
    KEYWORDS = "keywords"  # by words: its sparse vectors
    HYBRID = "hybrid"  # both


@dataclass(frozen=True)
class Found:
    chunk: Chunk
    filename: str
    # How close it is to the question by meaning (a cosine) and by words, whatever the method was.
    similarity: float
    overlap: float
    # What the results are sorted by.
    score: float

    @property
    def passage(self) -> str:
        return passage(self.chunk.heading, self.chunk.text, self.chunk.description)


async def find(
    session: AsyncSession,
    space_id: uuid.UUID,
    question: Embedding,
    method: Method,
    limit: int = LIMIT,
) -> list[Found]:
    """The closest chunks of the space, the best first."""
    similarity = 1 - ChunkEmbedding.dense.cosine_distance(question.dense)
    # The operator gives the negative inner product, so that the closest comes first.
    overlap = -ChunkEmbedding.sparse.max_inner_product(SparseVector(question.sparse, VOCABULARY))
    score = {
        Method.VECTOR: similarity,
        Method.KEYWORDS: overlap,
        Method.HYBRID: similarity + WORDS_WEIGHT * overlap,
    }[method]
    rows = await session.execute(
        select(Chunk, Document.filename, similarity, overlap, score.label("score"))
        .join(ChunkEmbedding, ChunkEmbedding.chunk_id == Chunk.id)
        .join(Document, Document.id == Chunk.document_id)
        .where(Chunk.space_id == space_id)
        .order_by(score.desc(), Chunk.document_id, Chunk.ordinal)
        .limit(limit)
    )
    return [Found(chunk, filename, *map(float, numbers)) for chunk, filename, *numbers in rows]


async def rerank(
    models: Models, question: str, found: Sequence[Found], limit: int = LIMIT
) -> list[Found]:
    """The same chunks, judged again by a model that reads question and passage together."""
    scores = await models.relevance(question, [item.passage for item in found])
    judged = [replace(item, score=score) for item, score in zip(found, scores, strict=True)]
    return sorted(judged, key=lambda item: item.score, reverse=True)[:limit]


async def search(
    session: AsyncSession,
    models: Models,
    space_id: uuid.UUID,
    question: str,
    method: Method = Method.VECTOR,
    candidates: int = 0,
    limit: int = LIMIT,
) -> list[Found]:
    """The chunks to answer a question from. With `candidates`, so many are found first and the
    reranker picks the best of them.

    By meaning alone and without reranking, because on the dev questions neither the words nor the
    reranker made a difference that can be told from chance (DECISIONS D-023).
    """
    embedded = await models.embed([question])
    found = await find(session, space_id, embedded.embeddings[0], method, candidates or limit)
    return await rerank(models, question, found, limit) if candidates else found
