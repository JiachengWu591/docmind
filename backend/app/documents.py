"""Documents of a space: upload, list, look at, delete (DECISIONS D-009).

Every endpoint about one document also has the space in its path, and gets the document through
`document_access`. A document of another space does not exist there: the answer is 404.
"""

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated
from urllib.parse import unquote

from anyio import to_thread
from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy import delete, func, select

from app.auth import CurrentUser
from app.config import Settings
from app.db import SessionDep
from app.models import (
    Document,
    DocumentPage,
    DocumentStatus,
    FailureReason,
    FileKind,
    PageStatus,
    Role,
)
from app.spaces import AnyMember, SpaceAccess, find_access, lock_space
from app.storage import Storage
from app.uploads import FileTooLarge, UnsupportedFile, clean_filename, detect_kind, receive

router = APIRouter(prefix="/spaces/{space_id}/documents", tags=["documents"])


def get_storage(request: Request) -> Storage:
    storage: Storage = request.app.state.storage
    return storage


StorageDep = Annotated[Storage, Depends(get_storage)]


@dataclass(frozen=True)
class DocumentAccess:
    """Proof that `document` is in the space the caller is a member of."""

    document: Document
    space: SpaceAccess

    @property
    def can_delete(self) -> bool:
        return may_delete(self.document, self.space)


def may_delete(document: Document, access: SpaceAccess) -> bool:
    """People delete what they uploaded themselves; the owner of a group deletes anything."""
    return access.role is Role.OWNER or document.uploaded_by == access.user.id


async def document_access(
    document_id: uuid.UUID, access: AnyMember, session: SessionDep
) -> DocumentAccess:
    document = await session.scalar(
        select(Document).where(Document.id == document_id, Document.space_id == access.space.id)
    )
    if document is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "DOCUMENT_NOT_FOUND")
    return DocumentAccess(document=document, space=access)


OneDocument = Annotated[DocumentAccess, Depends(document_access)]


class DocumentOut(BaseModel):
    id: uuid.UUID
    filename: str
    kind: FileKind
    size_bytes: int
    created_at: datetime
    status: DocumentStatus
    failure: FailureReason | None
    finished_at: datetime | None
    pages: int
    # Pages on which something may be missing; the details are in GET .../documents/{id}.
    pages_with_problems: int
    can_delete: bool


class PageOut(BaseModel):
    page: int
    width: float
    height: float
    status: PageStatus
    ocr: bool
    problems: list[str]


class DocumentDetails(DocumentOut):
    page_list: list[PageOut]


def _document_out(
    document: Document, access: SpaceAccess, pages: int, pages_with_problems: int
) -> DocumentOut:
    return DocumentOut(
        id=document.id,
        filename=document.filename,
        kind=document.kind,
        size_bytes=document.size_bytes,
        created_at=document.created_at,
        status=document.status,
        failure=document.failure,
        finished_at=document.finished_at,
        pages=pages,
        pages_with_problems=pages_with_problems,
        can_delete=may_delete(document, access),
    )


# The body is the file itself, not a form: FastAPI would read a whole form before it checks who
# is asking. This way nobody can send the server a large file without being logged in.
_FILE_BODY = {
    "requestBody": {
        "required": True,
        "content": {"application/octet-stream": {"schema": {"type": "string", "format": "binary"}}},
    }
}


@router.post("", status_code=status.HTTP_201_CREATED, openapi_extra=_FILE_BODY)
async def upload_document(
    access: AnyMember,
    user: CurrentUser,
    request: Request,
    session: SessionDep,
    storage: StorageDep,
    x_filename: Annotated[str, Header(description="File name, percent-encoded UTF-8")],
) -> DocumentOut:
    """Upload a PDF, PPTX, PNG or JPEG file. A background worker then reads it."""
    settings: Settings = request.app.state.settings
    max_bytes = settings.max_upload_mb << 20
    space_id = access.space.id
    too_large = HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, "FILE_TOO_LARGE")
    if int(request.headers.get("content-length") or 0) > max_bytes:
        raise too_large
    # An upload can take minutes. End the transaction: no database connection waits for it.
    await session.commit()

    incoming = storage.new_incoming()
    document_id = uuid.uuid4()
    try:
        received = await receive(request.stream(), incoming, max_bytes)
        kind = await to_thread.run_sync(detect_kind, incoming)

        # Check again: the caller may have left the space in the meantime. With the space locked
        # it cannot be dissolved, and the same file cannot be added twice at the same moment.
        await lock_space(session, space_id)
        access = await find_access(session, space_id, user)
        existing = await session.scalar(
            select(Document.id).filter_by(space_id=space_id, sha256=received.sha256)
        )
        if existing is not None:
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                {"code": "ALREADY_UPLOADED", "document_id": str(existing)},
            )
        document = Document(
            id=document_id,
            space_id=space_id,
            uploaded_by=user.id,
            filename=clean_filename(unquote(x_filename)),
            kind=kind,
            size_bytes=received.size_bytes,
            sha256=received.sha256,
        )
        session.add(document)
        await session.flush()
        # The file is in place before anyone, the worker included, can see the document.
        storage.keep(incoming, storage.original(document_id, kind))
        await session.commit()
    except FileTooLarge as exc:
        raise too_large from exc
    except UnsupportedFile as exc:
        raise HTTPException(status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, "UNSUPPORTED_FILE") from exc
    finally:
        # Only still there if something went wrong. A crash right here is cleaned up by the sweep.
        incoming.unlink(missing_ok=True)
    return _document_out(document, access, pages=0, pages_with_problems=0)


@router.get("")
async def list_documents(access: AnyMember, session: SessionDep) -> list[DocumentOut]:
    """The documents of the space, the newest first."""
    has_problems = func.jsonb_array_length(DocumentPage.problems) > 0
    pages = (
        select(
            DocumentPage.document_id,
            func.count().label("pages"),
            func.count().filter(has_problems).label("with_problems"),
        )
        .group_by(DocumentPage.document_id)
        .subquery()
    )
    rows = await session.execute(
        select(Document, func.coalesce(pages.c.pages, 0), func.coalesce(pages.c.with_problems, 0))
        .outerjoin(pages, pages.c.document_id == Document.id)
        .where(Document.space_id == access.space.id)
        .order_by(Document.created_at.desc(), Document.id)
    )
    return [_document_out(document, access, n, problems) for document, n, problems in rows]


@router.get("/{document_id}")
async def get_document(access: OneDocument, session: SessionDep) -> DocumentDetails:
    """One document with all its pages. Pages that could not be read are marked."""
    rows = await session.scalars(
        select(DocumentPage)
        .where(DocumentPage.document_id == access.document.id)
        .order_by(DocumentPage.page_no)
    )
    pages = [
        PageOut(
            page=page.page_no,
            width=page.width,
            height=page.height,
            status=page.status,
            ocr=page.ocr,
            problems=page.problems,
        )
        for page in rows
    ]
    summary = _document_out(
        access.document, access.space, len(pages), sum(bool(page.problems) for page in pages)
    )
    return DocumentDetails(**summary.model_dump(), page_list=pages)


class PdfResponse(FileResponse):
    media_type = "application/pdf"


# Uploaded files are made by anybody. The web page draws them with pdf.js; should somebody open
# the address itself, the browser saves the file instead of showing it as a page of this site.
# Nothing is cached: after deleting a document no copy of it should stay in the browser.
_PDF_HEADERS = {
    "Content-Disposition": "attachment",
    "Content-Security-Policy": "default-src 'none'; sandbox",
    "X-Content-Type-Options": "nosniff",
    "Cache-Control": "no-store",
}


@router.get("/{document_id}/pdf", response_class=PdfResponse)
async def get_pdf(access: OneDocument, session: SessionDep, storage: StorageDep) -> PdfResponse:
    """The PDF that page numbers and regions refer to: the uploaded one, or the one made from a
    PPTX or an image. Parts of it can be asked for (`Range`)."""
    path = storage.pdf(access.document.id, access.document.kind)
    # A slow download must not hold a database connection.
    await session.commit()
    if not await to_thread.run_sync(path.is_file):
        raise HTTPException(status.HTTP_409_CONFLICT, "PDF_NOT_READY")
    return PdfResponse(path, headers=_PDF_HEADERS)


@router.delete("/{document_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_document(access: OneDocument, session: SessionDep, storage: StorageDep) -> None:
    """Delete a document and everything made from it: files, pages, chunks and vectors."""
    if not access.can_delete:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "NOT_YOUR_DOCUMENT")
    document_id = access.document.id
    # The database deletes the rest along with it. This waits while a worker stores its results.
    await session.execute(delete(Document).where(Document.id == document_id))
    await session.commit()
    await to_thread.run_sync(storage.delete, [document_id])
