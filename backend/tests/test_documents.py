"""Uploading, listing and deleting documents through the API (DECISIONS D-009)."""

import hashlib
import uuid
from collections.abc import Iterator

import pytest
from fastapi import FastAPI
from httpx2 import Response
from pgvector import SparseVector
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import Base
from app.models import (
    Chunk,
    ChunkEmbedding,
    ChunkKind,
    Document,
    DocumentPage,
    DocumentStatus,
    FailureReason,
    FileKind,
    PageStatus,
)
from app.storage import Storage
from app.uploads import clean_filename
from tests.conftest import InSession, NewPerson, Person, new_client
from tests.files import Page, make_image, make_pdf, make_pptx_shell


def add(person: Person, space_id: str, mark: str = "") -> str:
    """Upload a small file and return the id of the document."""
    response = person.upload(space_id, make_image(mark=mark), "photo.png")
    assert response.status_code == 201, response.text
    return str(response.json()["id"])


def files_of(app: FastAPI) -> list[str]:
    storage: Storage = app.state.storage
    paths = [*storage.documents.rglob("*"), *storage.incoming.rglob("*")]
    return sorted(path.name for path in paths if path.is_file())


async def ingest_by_hand(session: AsyncSession, document_id: str, with_file: Storage) -> None:
    """What a worker leaves behind, vectors and the converted PDF included."""
    document = await session.get_one(Document, uuid.UUID(document_id))
    document.status = DocumentStatus.DONE
    session.add(
        DocumentPage(
            document_id=document.id,
            page_no=1,
            width=100,
            height=50,
            status=PageStatus.OK,
            ocr=True,
            problems=["figure_not_described"],
        )
    )
    chunk = Chunk(
        id=uuid.uuid4(),
        document_id=document.id,
        space_id=document.space_id,
        ordinal=0,
        kind=ChunkKind.TEXT,
        text="words",
        regions=[{"page": 1, "x0": 1, "y0": 2, "x1": 3, "y1": 4}],
    )
    session.add(chunk)
    await session.flush()
    session.add(
        ChunkEmbedding(chunk_id=chunk.id, dense=[0.5] * 1024, sparse=SparseVector({7: 0.5}, 250002))
    )
    with_file.pdf(document.id, document.kind).write_bytes(b"converted")


def count_rows(in_session: InSession) -> dict[str, object]:
    names = ["documents", "document_pages", "chunks", "chunk_embeddings"]

    def count(name: str) -> object:
        query = select(func.count()).select_from(Base.metadata.tables[name])
        return in_session(lambda s: s.scalar(query))

    return {name: count(name) for name in names}


@pytest.mark.parametrize(
    ("content", "kind"),
    [
        (make_pdf(Page()), "pdf"),
        (b"\n% something else first\n" + make_pdf(Page()), "pdf"),
        (make_image("PNG"), "png"),
        (make_image("JPEG"), "jpeg"),
        (make_pptx_shell(), "pptx"),
    ],
)
def test_upload(app: FastAPI, new_person: NewPerson, content: bytes, kind: str) -> None:
    person = new_person()
    # The name says nothing about the kind, only the content does.
    response = person.upload(person.personal_space, content, "第三讲 过拟合.bin")
    assert response.status_code == 201, response.text
    document = response.json()
    assert document["filename"] == "第三讲 过拟合.bin"
    assert (document["kind"], document["status"]) == (kind, "queued")
    assert document["size_bytes"] == len(content)
    assert document["can_delete"] is True

    storage: Storage = app.state.storage
    stored = storage.original(uuid.UUID(document["id"]), FileKind(kind))
    assert stored.read_bytes() == content
    assert files_of(app) == [f"original.{kind}"]
    documents = person.client.get(f"/spaces/{person.personal_space}/documents").json()
    assert documents == [document]


@pytest.mark.parametrize(
    "content",
    [b"", b"just text", b"PK\x03\x04 not really a zip", b"\xd0\xcf\x11\xe0 an old .ppt file"],
)
def test_other_files_are_refused(app: FastAPI, new_person: NewPerson, content: bytes) -> None:
    person = new_person()
    response = person.upload(person.personal_space, content, "lecture.pdf")
    assert (response.status_code, response.json()["detail"]) == (415, "UNSUPPORTED_FILE")
    assert files_of(app) == []


def test_files_over_the_limit_are_refused(app: FastAPI, new_person: NewPerson) -> None:
    person = new_person()
    path = f"/spaces/{person.personal_space}/documents"
    content = make_pdf(Page()) + b" " * (1 << 20)

    def pieces() -> Iterator[bytes]:
        yield from (content[start : start + 1000] for start in range(0, len(content), 1000))

    # With a length in the header, and without one.
    for body in (content, pieces()):
        response = person.client.post(path, content=body, headers={"X-Filename": "big.pdf"})
        assert (response.status_code, response.json()["detail"]) == (413, "FILE_TOO_LARGE")
    assert files_of(app) == []


def test_body_is_not_read_before_the_login_is_checked(app: FastAPI) -> None:
    def body() -> Iterator[bytes]:
        pytest.fail("the server read the body")
        yield b""

    client = new_client(app)
    response = client.post(f"/spaces/{uuid.uuid4()}/documents", content=body())
    assert response.status_code == 401


def test_the_same_file_twice(app: FastAPI, new_person: NewPerson) -> None:
    owner, member = new_person(), new_person()
    group = owner.create_group(member)
    document_id = add(owner, group)
    again = member.upload(group, make_image(), "another name.png")
    assert again.status_code == 409
    assert again.json()["detail"] == {"code": "ALREADY_UPLOADED", "document_id": document_id}
    assert len(files_of(app)) == 1
    # Another space keeps a copy of its own.
    assert add(owner, owner.personal_space) != document_id
    assert len(files_of(app)) == 2


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("../../etc/passwd", "passwd"),
        ("C:\\Users\\me\\笔记.pdf", "笔记.pdf"),
        ("a\r\nSet-Cookie: x.pdf", "aSet-Cookie: x.pdf"),
        ("", "未命名"),
        ("长" * 300 + ".pdf", "长" * 251 + ".pdf"),
        ("x" * 300, "x" * 255),
    ],
)
def test_file_names_are_cleaned(name: str, expected: str) -> None:
    assert clean_filename(name) == expected


def test_details_show_problems(app: FastAPI, new_person: NewPerson, in_session: InSession) -> None:
    person = new_person()
    space = f"/spaces/{person.personal_space}/documents"
    document_id = add(person, person.personal_space)
    in_session(lambda s: ingest_by_hand(s, document_id, app.state.storage))
    [listed] = person.client.get(space).json()
    assert (listed["status"], listed["pages"], listed["pages_with_problems"]) == ("done", 1, 1)
    details = person.client.get(f"{space}/{document_id}").json()
    assert details == listed | {
        "page_list": [
            {
                "page": 1,
                "width": 100,
                "height": 50,
                "status": "ok",
                "ocr": True,
                "problems": ["figure_not_described"],
            }
        ]
    }


def test_failures_have_a_reason(new_person: NewPerson, in_session: InSession) -> None:
    person = new_person()
    document_id = add(person, person.personal_space)
    failed = {"status": DocumentStatus.FAILED, "failure": FailureReason.ENCRYPTED}
    in_session(lambda s: s.execute(update(Document).values(failed)))
    path = f"/spaces/{person.personal_space}/documents/{document_id}"
    details = person.client.get(path).json()
    assert (details["status"], details["failure"]) == ("failed", "encrypted")


def test_deleting_a_document_deletes_everything(
    app: FastAPI, new_person: NewPerson, in_session: InSession
) -> None:
    person = new_person()
    doomed, kept = (add(person, person.personal_space, mark) for mark in "ab")
    for document_id in (doomed, kept):
        in_session(lambda s, d=document_id: ingest_by_hand(s, d, app.state.storage))  # type: ignore[misc]
    assert set(count_rows(in_session).values()) == {2}
    assert files_of(app) == ["converted.pdf"] * 2 + ["original.png"] * 2

    path = f"/spaces/{person.personal_space}/documents/{doomed}"
    assert person.client.delete(path).status_code == 204
    assert count_rows(in_session) == dict.fromkeys(count_rows(in_session), 1)
    assert files_of(app) == ["converted.pdf", "original.png"]
    storage: Storage = app.state.storage
    assert [folder.name for folder in storage.documents.iterdir()] == [kept]
    for method in ("GET", "DELETE"):
        assert person.client.request(method, path).status_code == 404


def test_who_may_delete(new_person: NewPerson) -> None:
    owner, member, other = (new_person() for _ in range(3))
    group = owner.create_group(member, other)
    path = f"/spaces/{group}/documents"
    first, second = (add(member, group, mark) for mark in "ab")

    refused = other.client.delete(f"{path}/{first}")
    assert (refused.status_code, refused.json()["detail"]) == (403, "NOT_YOUR_DOCUMENT")
    assert [d["can_delete"] for d in other.client.get(path).json()] == [False, False]
    assert member.client.delete(f"{path}/{first}").status_code == 204
    assert [d["can_delete"] for d in owner.client.get(path).json()] == [True]
    assert owner.client.delete(f"{path}/{second}").status_code == 204
    assert owner.client.get(path).json() == []


def test_documents_stay_when_their_uploader_leaves(app: FastAPI, new_person: NewPerson) -> None:
    owner, leaver = new_person(), new_person()
    group = owner.create_group(leaver)
    document_id = add(leaver, group)
    leaver.client.delete(f"/spaces/{group}/members/{leaver.id}")
    path = f"/spaces/{group}/documents/{document_id}"
    assert leaver.client.delete(path).status_code == 404
    assert owner.client.get(path).status_code == 200
    assert len(files_of(app)) == 1


def test_dissolving_a_group_deletes_its_documents(
    app: FastAPI, new_person: NewPerson, in_session: InSession
) -> None:
    owner, member = new_person(), new_person()
    group = owner.create_group(member)
    in_group, private = add(member, group), add(owner, owner.personal_space)
    for document_id in (in_group, private):
        in_session(lambda s, d=document_id: ingest_by_hand(s, d, app.state.storage))  # type: ignore[misc]
    assert owner.client.delete(f"/spaces/{group}").status_code == 204
    assert set(count_rows(in_session).values()) == {1}
    storage: Storage = app.state.storage
    assert [folder.name for folder in storage.documents.iterdir()] == [private]


def test_a_document_cannot_be_reached_through_another_space(
    app: FastAPI, new_person: NewPerson
) -> None:
    """Also covers two spaces of the same person: the space in the path counts."""
    owner, stranger = new_person(), new_person()
    group = owner.create_group()
    document_id = add(owner, group)
    for person in (owner, stranger):
        for method in ("GET", "DELETE"):

            def ask(
                target: object, person: Person = person, method: str = method
            ) -> tuple[int, object]:
                path = f"/spaces/{person.personal_space}/documents/{target}"
                response = person.client.request(method, path)
                return response.status_code, response.json()

            assert ask(document_id) == (404, {"detail": "DOCUMENT_NOT_FOUND"})
            assert ask(document_id) == ask(uuid.uuid4())
    assert owner.client.get(f"/spaces/{group}/documents/{document_id}").status_code == 200
    assert len(files_of(app)) == 1


def test_the_database_keeps_chunks_in_the_space_of_their_document(
    app: FastAPI, new_person: NewPerson, in_session: InSession
) -> None:
    person = new_person()
    document_id = add(person, person.personal_space)
    in_session(lambda s: ingest_by_hand(s, document_id, app.state.storage))
    other = uuid.UUID(person.create_group())
    with pytest.raises(Exception, match="fk_chunks_document_space"):
        in_session(lambda s: s.execute(update(Chunk).values(space_id=other)))


def test_checksum_is_of_the_content(new_person: NewPerson, in_session: InSession) -> None:
    person = new_person()
    add(person, person.personal_space)
    stored = in_session(lambda s: s.scalar(select(Document.sha256)))
    assert stored == hashlib.sha256(make_image()).hexdigest()


# --- The PDF to look at ---------------------------------------------------------------------------


def pdf_of(person: Person, space_id: str, document_id: str, **headers: str) -> Response:
    path = f"/spaces/{space_id}/documents/{document_id}/pdf"
    return person.client.get(path, headers=headers)


def test_the_pdf_that_the_regions_refer_to(
    app: FastAPI, new_person: NewPerson, in_session: InSession
) -> None:
    me = new_person()
    content = make_pdf(Page(), Page())
    uploaded = me.upload(me.personal_space, content, "text.pdf").json()["id"]
    response = pdf_of(me, me.personal_space, uploaded)
    assert (response.status_code, response.content) == (200, content), "at once, it is a PDF"

    # Of a picture only once it has been converted.
    picture = add(me, me.personal_space)
    waiting = pdf_of(me, me.personal_space, picture)
    assert (waiting.status_code, waiting.json()) == (409, {"detail": "PDF_NOT_READY"})
    in_session(lambda s: ingest_by_hand(s, picture, app.state.storage))
    assert pdf_of(me, me.personal_space, picture).content == b"converted"


def test_an_uploaded_file_is_never_a_page_of_this_site(new_person: NewPerson) -> None:
    """Somebody made it. It must not run or be shown as if it were ours, nor stay behind."""
    me = new_person()
    name = 'x"; filename="evil.html'
    uploaded = me.upload(me.personal_space, make_pdf(), name).json()["id"]
    headers = pdf_of(me, me.personal_space, uploaded).headers
    assert headers["content-type"] == "application/pdf"
    assert headers["content-disposition"] == "attachment"
    assert headers["x-content-type-options"] == "nosniff"
    assert headers["content-security-policy"] == "default-src 'none'; sandbox"
    assert headers["cache-control"] == "no-store"


def test_a_part_of_the_pdf(new_person: NewPerson) -> None:
    """pdf.js reads the pages it needs, not the whole file."""
    me = new_person()
    content = make_pdf()
    uploaded = me.upload(me.personal_space, content, "text.pdf").json()["id"]
    response = pdf_of(me, me.personal_space, uploaded, Range="bytes=5-14")
    assert (response.status_code, response.content) == (206, content[5:15])
    assert response.headers["content-range"] == f"bytes 5-14/{len(content)}"


def test_a_deleted_document_has_no_pdf(new_person: NewPerson) -> None:
    me = new_person()
    uploaded = me.upload(me.personal_space, make_pdf(), "text.pdf").json()["id"]
    path = f"/spaces/{me.personal_space}/documents/{uploaded}"
    assert me.client.delete(path).status_code == 204
    response = pdf_of(me, me.personal_space, uploaded)
    assert (response.status_code, response.json()) == (404, {"detail": "DOCUMENT_NOT_FOUND"})
