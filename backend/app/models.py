"""All tables: accounts and spaces (DECISIONS D-008, D-009), documents and their contents."""

import enum
import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from fastapi_users_db_sqlalchemy import SQLAlchemyBaseUserTableUUID
from fastapi_users_db_sqlalchemy.access_token import SQLAlchemyBaseAccessTokenTableUUID
from pgvector.sqlalchemy import SPARSEVEC, Vector
from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    Enum,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, declared_attr, mapped_column, relationship

from app.db import Base


def text_enum(values: type[enum.StrEnum], length: int = 32) -> Enum:
    """A column that holds one of a few words, checked by the database."""
    return Enum(
        values,
        name=values.__name__.lower(),
        native_enum=False,
        create_constraint=True,
        length=length,
        values_callable=lambda members: [member.value for member in members],
    )


class SpaceKind(enum.StrEnum):
    PERSONAL = "personal"
    GROUP = "group"


class Role(enum.StrEnum):
    OWNER = "owner"
    MEMBER = "member"


class User(SQLAlchemyBaseUserTableUUID, Base):
    """An account. `is_superuser` marks the administrator, who sees no one else's space (D-009)."""

    __tablename__ = "users"

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


# Logins ignore case, so two accounts must not differ only by case.
Index("uq_users_email_lower", func.lower(User.email), unique=True)


class UserSession(SQLAlchemyBaseAccessTokenTableUUID, Base):
    """One login. Deleting the row logs that browser out at once."""

    __tablename__ = "user_sessions"

    if not TYPE_CHECKING:  # the library's own declaration points at a table called "user"

        @declared_attr
        def user_id(cls) -> Mapped[uuid.UUID]:
            return mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)


class Space(Base):
    """A personal space or a group space. Everything uploaded belongs to exactly one space."""

    __tablename__ = "spaces"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(100))
    # Set only on personal spaces: whose it is. Unique, so an account has at most one.
    personal_user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), unique=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    memberships: Mapped[list["Membership"]] = relationship(
        back_populates="space", passive_deletes=True
    )

    @property
    def kind(self) -> SpaceKind:
        return SpaceKind.GROUP if self.personal_user_id is None else SpaceKind.PERSONAL


class Membership(Base):
    """Who may use a space. The only source for that question, for personal spaces too."""

    __tablename__ = "memberships"
    __table_args__ = (
        # At most one owner; the code in app/spaces.py never leaves a space without one.
        Index(
            "uq_memberships_space_owner",
            "space_id",
            unique=True,
            postgresql_where=text("role = 'owner'"),
        ),
    )

    space_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("spaces.id", ondelete="CASCADE"), primary_key=True
    )
    # No cascade: an account that is still in a group cannot be deleted, so no group loses its
    # owner by accident.
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"), primary_key=True, index=True)
    role: Mapped[Role] = mapped_column(text_enum(Role, length=16))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    space: Mapped[Space] = relationship(back_populates="memberships")
    user: Mapped[User] = relationship()


class FileKind(enum.StrEnum):
    PDF = "pdf"
    PPTX = "pptx"
    PNG = "png"
    JPEG = "jpeg"


class DocumentStatus(enum.StrEnum):
    QUEUED = "queued"
    PROCESSING = "processing"
    DONE = "done"
    FAILED = "failed"


class FailureReason(enum.StrEnum):
    """Why a whole document failed. Single pages that failed are in `document_pages`."""

    ENCRYPTED = "encrypted"  # the PDF needs a password
    DAMAGED = "damaged"  # the file cannot be opened
    CONVERSION_FAILED = "conversion_failed"  # PPTX to PDF did not work
    TOO_MANY_PAGES = "too_many_pages"
    NO_PAGE_READABLE = "no_page_readable"  # every single page failed
    TIMEOUT = "timeout"
    CRASHED = "crashed"  # the worker died on it several times, e.g. out of memory
    INTERNAL = "internal"  # a bug; the worker's log has the exception


class Document(Base):
    """An uploaded file, and at the same time its ingestion job (DECISIONS D-015).

    The files are in a folder of their own, named after `id` (app/storage.py). Everything else
    about a document hangs on this row with ON DELETE CASCADE.
    """

    __tablename__ = "documents"
    __table_args__ = (
        # The same file again in the same space is a mistake; in another space it is stored again.
        UniqueConstraint("space_id", "sha256"),
        # Lets chunks point at both columns, so that a chunk's space is always its document's.
        UniqueConstraint("id", "space_id"),
        Index(
            "ix_documents_waiting",
            "created_at",
            postgresql_where=text("status IN ('queued', 'processing')"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    space_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("spaces.id", ondelete="CASCADE"))
    # Only for the rule that people may delete what they uploaded (D-009).
    uploaded_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), index=True
    )
    filename: Mapped[str] = mapped_column(String(255))
    kind: Mapped[FileKind] = mapped_column(text_enum(FileKind))
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    sha256: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    status: Mapped[DocumentStatus] = mapped_column(
        text_enum(DocumentStatus), default=DocumentStatus.QUEUED
    )
    failure: Mapped[FailureReason | None] = mapped_column(text_enum(FailureReason))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # The job: how often a worker took it, and the lease of the one that has it now.
    attempts: Mapped[int] = mapped_column(default=0)
    lease_id: Mapped[uuid.UUID | None]
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class PageStatus(enum.StrEnum):
    OK = "ok"
    EMPTY = "empty"  # nothing to read on it: a blank page, or a picture without any text
    FAILED = "failed"


class PageProblem(enum.StrEnum):
    """What may be missing from a page. Shown to the user, never skipped silently."""

    PARSE_FAILED = "parse_failed"  # nothing of this page was read
    UNREADABLE_SYMBOLS = "unreadable_symbols"  # symbols without a meaning, left as U+FFFD
    FIGURE_NOT_DESCRIBED = "figure_not_described"


class DocumentPage(Base):
    """One page of the PDF: its displayed size in points, and how reading it went."""

    __tablename__ = "document_pages"

    document_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), primary_key=True
    )
    page_no: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)
    width: Mapped[float]
    height: Mapped[float]
    status: Mapped[PageStatus] = mapped_column(text_enum(PageStatus))
    # Some or all of its text was read from the image, so it may contain misread characters.
    ocr: Mapped[bool]
    problems: Mapped[list[str]] = mapped_column(JSONB)


class ChunkKind(enum.StrEnum):
    TEXT = "text"
    TABLE = "table"
    FIGURE = "figure"


class Chunk(Base):
    """A piece of a document, the unit of search and of citation."""

    __tablename__ = "chunks"
    __table_args__ = (
        ForeignKeyConstraint(
            ["document_id", "space_id"],
            ["documents.id", "documents.space_id"],
            ondelete="CASCADE",
            name="fk_chunks_document_space",
        ),
        UniqueConstraint("document_id", "ordinal"),
        # A chunk without a place could not be cited.
        CheckConstraint("jsonb_array_length(regions) > 0", name="has_region"),
        CheckConstraint("description IS NULL OR kind = 'figure'", name="only_figures_described"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    document_id: Mapped[uuid.UUID]
    # Repeated here so that the space filter sits inside the search query itself (CLAUDE.md).
    space_id: Mapped[uuid.UUID] = mapped_column(index=True)
    ordinal: Mapped[int]
    kind: Mapped[ChunkKind] = mapped_column(text_enum(ChunkKind))
    # Words of the document only. Empty for a picture without any that has a description.
    text: Mapped[str] = mapped_column(Text)
    # Figures only: what a vision model wrote about the picture. Generated, never a quotation:
    # whoever shows it says so, see app/passages.py (DECISIONS D-020).
    description: Mapped[str | None] = mapped_column(Text)
    # The heading above it, when the heading is not part of the text.
    heading: Mapped[str | None] = mapped_column(Text)
    # A list of app.geometry.Region, in reading order.
    regions: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    # Tables only: rows, columns and cells, see ingest/blocks.py.
    table: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))


class ChunkEmbedding(Base):
    """The vectors of a chunk, from bge-m3 (DECISIONS D-004), made from app.passages.passage().

    Vectors of different models cannot be compared. After changing the model, empty this table:
    the worker then makes all of them again.
    """

    __tablename__ = "chunk_embeddings"

    chunk_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("chunks.id", ondelete="CASCADE"), primary_key=True
    )
    dense: Mapped[Any] = mapped_column(Vector(1024))
    # One dimension for each token of the model's vocabulary.
    sparse: Mapped[Any] = mapped_column(SPARSEVEC(250002))


class ApiCall(Base):
    """One paid call to an outside model: numbers only, for the monthly limit and the reports."""

    __tablename__ = "api_calls"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )
    purpose: Mapped[str] = mapped_column(String(32))
    model: Mapped[str] = mapped_column(String(64))
    input_tokens: Mapped[int]
    output_tokens: Mapped[int]
    cost_cny: Mapped[Decimal] = mapped_column(Numeric(12, 6))
    seconds: Mapped[float]


class FeedbackReason(enum.StrEnum):
    """Why an answer was not useful."""

    WRONG = "wrong"
    INCOMPLETE = "incomplete"
    BAD_SOURCE = "bad_source"  # the cited place does not say so
    MISSED = "missed"  # "not in the documents", but it is
    OTHER = "other"


class Feedback(Base):
    """What somebody thought of an answer (app/feedback.py). The answer itself is not stored."""

    __tablename__ = "feedback"

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    answer_id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    space_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("spaces.id", ondelete="CASCADE"), index=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    useful: Mapped[bool]
    reason: Mapped[FeedbackReason | None] = mapped_column(text_enum(FeedbackReason))
    # Only if the person allowed it.
    question: Mapped[str | None] = mapped_column(Text)


class Invitation(Base):
    """A link that lets somebody into a group (app/invitations.py)."""

    __tablename__ = "invitations"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    space_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("spaces.id", ondelete="CASCADE"), index=True
    )
    created_by: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    # SHA-256 of the secret in the link. The secret itself is not stored anywhere.
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    max_uses: Mapped[int]
    uses: Mapped[int] = mapped_column(server_default="0")
    # Registrations with an address that has an account already.
    failures: Mapped[int] = mapped_column(server_default="0")


class Attempts(Base):
    """Wrong guesses in a row, for an account, a device or a link (app/throttle.py)."""

    __tablename__ = "attempts"

    # A hash of what is guessed at, so no address of anybody is in here.
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    failures: Mapped[int] = mapped_column(server_default="0")
    blocked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )


class KnownDevice(Base):
    """A browser that has logged in to this account before. Its attempts are counted apart, so
    nobody can lock the account for it by guessing wrong somewhere else (app/auth.py)."""

    __tablename__ = "known_devices"

    # SHA-256 of a random number in a cookie. One browser may know several accounts.
    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True, index=True
    )
    last_used_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class Outcome(enum.StrEnum):
    """What became of a question. The first three are answers to whoever asked."""

    ANSWERED = "answered"
    NOT_IN_DOCUMENTS = "not_in_documents"
    WHICH_DOCUMENT = "which_document"  # asked back
    # Then what the API says instead, see app/questions.py.
    BUDGET_EXHAUSTED = "BUDGET_EXHAUSTED"
    SEARCH_UNAVAILABLE = "SEARCH_UNAVAILABLE"
    NO_ANSWER = "NO_ANSWER"
    ANSWER_REJECTED = "ANSWER_REJECTED"
    INTERNAL = "INTERNAL"
    # Not asked at all: too many on that day.
    DAILY_LIMIT = "DAILY_LIMIT"


class AskedQuestion(Base):
    """That a question was asked: what became of it, how long it took, what it cost. Not what it
    was, nor who asked, where or at what time (app/daily.py)."""

    __tablename__ = "asked_questions"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    # In Beijing, like every day here.
    day: Mapped[date] = mapped_column(index=True)
    by_admin: Mapped[bool]
    outcome: Mapped[Outcome] = mapped_column(text_enum(Outcome))
    seconds: Mapped[float]
    cost_cny: Mapped[Decimal] = mapped_column(Numeric(12, 6))


class QuestionDay(Base):
    """How many questions an account asked on a day. A number, nothing else (app/allowance.py)."""

    __tablename__ = "question_days"

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    # In Beijing.
    day: Mapped[date] = mapped_column(primary_key=True)
    questions: Mapped[int]
