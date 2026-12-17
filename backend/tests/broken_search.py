"""The search with its protection taken out, to see what the checks after it still stop.

For test_isolation.py and eval/tools/measure_isolation.py. Nothing else may import this.
"""

import uuid
from dataclasses import replace

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Chunk, ChunkEmbedding, Document
from retrieval.client import Models
from retrieval.search import Found


async def search_everywhere(
    session: AsyncSession, models: Models, space_id: uuid.UUID, question: str, limit: int
) -> list[Found]:
    """What `retrieval.search` would be without the one line that filters by space."""
    embedded = await models.embed([question])
    similarity = 1 - ChunkEmbedding.dense.cosine_distance(embedded.embeddings[0].dense)
    rows = await session.execute(
        select(Chunk, Document.filename, similarity)
        .join(ChunkEmbedding, ChunkEmbedding.chunk_id == Chunk.id)
        .join(Document, Document.id == Chunk.document_id)
        .order_by(similarity.desc(), Chunk.document_id, Chunk.ordinal)
        .limit(limit)
    )
    return [Found(chunk, name, float(close), 0.0, float(close)) for chunk, name, close in rows]


async def search_and_lie(
    session: AsyncSession, models: Models, space_id: uuid.UUID, question: str, limit: int
) -> list[Found]:
    """The same, and every chunk claims to be in the space that was asked about."""

    def disguised(item: Found) -> Found:
        names = ("id", "document_id", "kind", "heading", "text", "description", "regions")
        copy = Chunk(space_id=space_id, **{name: getattr(item.chunk, name) for name in names})
        return replace(item, chunk=copy)

    found = await search_everywhere(session, models, space_id, question, limit)
    return [disguised(item) for item in found]
