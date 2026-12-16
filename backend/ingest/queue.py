"""The job queue: the rows of `documents` that are waiting (DECISIONS D-015).

A worker takes a document with a lease and keeps renewing it. If the worker dies, the lease runs
out and the document can be taken again. Everything a worker writes checks that the lease is
still its own, so a worker that was given up on cannot store anything, and neither can one whose
document was deleted in the meantime.
"""

import uuid
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path

from pgvector import SparseVector
from sqlalchemy import Update, and_, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models import (
    Chunk,
    ChunkEmbedding,
    Document,
    DocumentPage,
    DocumentStatus,
    FailureReason,
    FileKind,
)
from app.passages import passage
from app.storage import Storage
from ingest.pipeline import Ingested
from retrieval.client import VOCABULARY, Embedding

LEASE = timedelta(minutes=2)
# Taken this often without a result: the document itself kills the worker, by using up the
# memory for example. Ordinary errors are stored at once and do not come back.
MAX_ATTEMPTS = 3


@dataclass(frozen=True)
class Job:
    document_id: uuid.UUID
    space_id: uuid.UUID
    kind: FileKind
    lease_id: uuid.UUID


@dataclass(frozen=True)
class Unindexed:
    """Chunks of one document that have no vectors yet, and the passages to make them from."""

    document_id: uuid.UUID
    passages: dict[uuid.UUID, str]


class Queue:
    def __init__(self, sessions: async_sessionmaker[AsyncSession]) -> None:
        self._sessions = sessions

    async def take(self) -> Job | None:
        """The document that has waited longest, or None."""
        available = or_(
            Document.status == DocumentStatus.QUEUED,
            and_(
                Document.status == DocumentStatus.PROCESSING,
                Document.lease_until < func.now(),
            ),
        )
        async with self._sessions.begin() as session:
            await session.execute(
                update(Document)
                .where(available, Document.attempts >= MAX_ATTEMPTS)
                .values(_finished(DocumentStatus.FAILED, FailureReason.CRASHED))
            )
            document = await session.scalar(
                select(Document)
                .where(available)
                .order_by(Document.created_at)
                .limit(1)
                .with_for_update(skip_locked=True)
            )
            if document is None:
                return None
            lease_id = uuid.uuid4()
            document.status = DocumentStatus.PROCESSING
            document.attempts += 1
            document.lease_id = lease_id
            await session.flush()
            await session.execute(
                update(Document)
                .where(Document.id == document.id)
                .values(lease_until=func.now() + LEASE)
            )
            return Job(document.id, document.space_id, document.kind, lease_id)

    async def renew(self, job: Job) -> bool:
        """Keep the job. False if it is not ours any more."""
        async with self._sessions.begin() as session:
            return await self._changed(session, _of(job).values(lease_until=func.now() + LEASE))

    async def give_back(self, job: Job, count: bool = False) -> None:
        """Let another worker start over. Shutting down does not count as an attempt."""
        async with self._sessions.begin() as session:
            await session.execute(
                _of(job).values(
                    status=DocumentStatus.QUEUED,
                    attempts=Document.attempts - (0 if count else 1),
                    lease_id=None,
                    lease_until=None,
                )
            )

    async def fail(self, job: Job, reason: FailureReason) -> bool:
        async with self._sessions.begin() as session:
            return await self._changed(
                session, _of(job).values(_finished(DocumentStatus.FAILED, reason))
            )

    async def finish(
        self,
        job: Job,
        result: Ingested,
        embeddings: Sequence[Embedding],
        storage: Storage,
        converted: Path | None,
    ) -> bool:
        """Store pages, chunks, their vectors and the converted PDF together, so that a document
        that is done can also be found. False if the job is not ours."""
        async with self._sessions.begin() as session:
            # Locks the row: a deletion waits until this is complete, then deletes all of it.
            if not await self._changed(
                session, _of(job).values(_finished(DocumentStatus.DONE, None))
            ):
                return False
            session.add_all(
                DocumentPage(
                    document_id=job.document_id,
                    page_no=page.page.page,
                    width=page.page.width,
                    height=page.page.height,
                    status=page.status,
                    ocr=page.page.ocr,
                    problems=sorted(page.page.problems),
                )
                for page in result.pages
            )
            chunk_ids = [uuid.uuid4() for _ in result.chunks]
            session.add_all(
                Chunk(
                    id=chunk_ids[number],
                    document_id=job.document_id,
                    space_id=job.space_id,
                    ordinal=number,
                    kind=chunk.kind,
                    text=chunk.text,
                    description=chunk.description,
                    heading=chunk.heading,
                    regions=[region.model_dump() for region in chunk.regions],
                    table=chunk.table,
                )
                for number, chunk in enumerate(result.chunks)
            )
            await session.flush()
            session.add_all(_vectors(dict(zip(chunk_ids, embeddings, strict=True))))
            await session.flush()
            if converted is not None:
                storage.keep(converted, storage.pdf(job.document_id, job.kind))
            return True

    async def unindexed(self, limit: int, skip: Collection[uuid.UUID]) -> Unindexed | None:
        """Some chunks that have no vectors: from before P3, or because somebody emptied the
        table for a new model. Documents read from now on have theirs from the start."""
        async with self._sessions() as session:
            chunks = list(
                await session.scalars(
                    select(Chunk)
                    .outerjoin(ChunkEmbedding, ChunkEmbedding.chunk_id == Chunk.id)
                    .where(ChunkEmbedding.chunk_id.is_(None), Chunk.document_id.not_in(skip))
                    .order_by(Chunk.document_id, Chunk.ordinal)
                    .limit(limit)
                )
            )
        if not chunks:
            return None
        document_id = chunks[0].document_id
        return Unindexed(
            document_id,
            {
                chunk.id: passage(chunk.heading, chunk.text, chunk.description)
                for chunk in chunks
                if chunk.document_id == document_id
            },
        )

    async def index(self, document_id: uuid.UUID, vectors: dict[uuid.UUID, Embedding]) -> bool:
        """Store vectors for chunks that had none. False if the document is gone by now."""
        async with self._sessions.begin() as session:
            # A deletion waits for this, or has happened before it: no vectors without a chunk.
            there = await session.scalar(
                select(Document.id)
                .where(Document.id == document_id)
                .with_for_update(read=True, key_share=True)
            )
            if there is None:
                return False
            rows = [
                {"chunk_id": row.chunk_id, "dense": row.dense, "sparse": row.sparse}
                for row in _vectors(vectors)
            ]
            # Another worker may have done the same.
            await session.execute(insert(ChunkEmbedding).on_conflict_do_nothing(), rows)
            return True

    async def document_ids(self) -> list[uuid.UUID]:
        async with self._sessions() as session:
            return list(await session.scalars(select(Document.id)))

    @staticmethod
    async def _changed(session: AsyncSession, statement: Update) -> bool:
        return await session.scalar(statement.returning(Document.id)) is not None


def _vectors(embeddings: dict[uuid.UUID, Embedding]) -> list[ChunkEmbedding]:
    return [
        ChunkEmbedding(
            chunk_id=chunk_id,
            dense=embedding.dense,
            sparse=SparseVector(embedding.sparse, VOCABULARY),
        )
        for chunk_id, embedding in embeddings.items()
    ]


def _of(job: Job) -> Update:
    return update(Document).where(Document.id == job.document_id, Document.lease_id == job.lease_id)


def _finished(status: DocumentStatus, failure: FailureReason | None) -> dict[str, object]:
    return {
        "status": status,
        "failure": failure,
        "finished_at": func.now(),
        "lease_id": None,
        "lease_until": None,
    }
