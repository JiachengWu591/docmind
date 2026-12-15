"""The job queue: the rows of `documents` that are waiting (DECISIONS D-015).

A worker takes a document with a lease and keeps renewing it. If the worker dies, the lease runs
out and the document can be taken again. Everything a worker writes checks that the lease is
still its own, so a worker that was given up on cannot store anything, and neither can one whose
document was deleted in the meantime.
"""

import uuid
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path

from sqlalchemy import Update, and_, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models import (
    Chunk,
    Document,
    DocumentPage,
    DocumentStatus,
    FailureReason,
    FileKind,
)
from app.storage import Storage
from ingest.pipeline import Ingested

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

    async def give_back(self, job: Job) -> None:
        """Let another worker start over, without counting this attempt: we are shutting down."""
        async with self._sessions.begin() as session:
            await session.execute(
                _of(job).values(
                    status=DocumentStatus.QUEUED,
                    attempts=Document.attempts - 1,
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
        self, job: Job, result: Ingested, storage: Storage, converted: Path | None
    ) -> bool:
        """Store pages, chunks and the converted PDF together. False if the job is not ours."""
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
            session.add_all(
                Chunk(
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
            if converted is not None:
                storage.keep(converted, storage.pdf(job.document_id, job.kind))
            return True

    async def document_ids(self) -> list[uuid.UUID]:
        async with self._sessions() as session:
            return list(await session.scalars(select(Document.id)))

    @staticmethod
    async def _changed(session: AsyncSession, statement: Update) -> bool:
        return await session.scalar(statement.returning(Document.id)) is not None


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
