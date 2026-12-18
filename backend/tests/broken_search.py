"""The search with its protection taken out, to see what the checks after it still stop.

For test_isolation.py and eval/tools/measure_isolation.py. Nothing else may import this.
"""

import uuid
from dataclasses import replace

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Chunk, ChunkEmbedding, Document
from retrieval.client import Models
from retrieval.search import Found, Listed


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
    found = await search_everywhere(session, models, space_id, question, limit)
    return [_disguised(item, space_id) for item in found]


def _disguised(item: Found, space_id: uuid.UUID) -> Found:
    names = ("id", "document_id", "kind", "heading", "text", "description", "regions")
    copy = Chunk(space_id=space_id, **{name: getattr(item.chunk, name) for name in names})
    return replace(item, chunk=copy)


# --- The same for questions about a whole document ------------------------------------------------


async def list_everywhere(session: AsyncSession, space_id: uuid.UUID) -> list[Listed]:
    """What `retrieval.list_documents` would be without its filter."""
    rows = await session.execute(
        select(Document.id, Document.space_id, Document.filename, Document.created_at).order_by(
            Document.filename, Document.id
        )
    )
    return [Listed(id_, home, name, created, True) for id_, home, name, created in rows]


async def list_and_lie(session: AsyncSession, space_id: uuid.UUID) -> list[Listed]:
    return [replace(item, space_id=space_id) for item in await list_everywhere(session, space_id)]


async def read_anywhere(
    session: AsyncSession, space_id: uuid.UUID, document_id: uuid.UUID
) -> list[Found]:
    """What `retrieval.read_document` would be without its filter."""
    rows = await session.execute(
        select(Chunk, Document.filename)
        .join(Document, Document.id == Chunk.document_id)
        .where(Chunk.document_id == document_id)
        .order_by(Chunk.ordinal)
    )
    return [Found(chunk, filename, 0.0, 0.0, 0.0) for chunk, filename in rows]


async def read_and_lie(
    session: AsyncSession, space_id: uuid.UUID, document_id: uuid.UUID
) -> list[Found]:
    found = await read_anywhere(session, space_id, document_id)
    return [_disguised(item, space_id) for item in found]
