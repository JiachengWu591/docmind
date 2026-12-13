"""Accounts, login sessions, spaces and who belongs to them (DECISIONS D-008, D-009)."""

import enum
import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from fastapi_users_db_sqlalchemy import SQLAlchemyBaseUserTableUUID
from fastapi_users_db_sqlalchemy.access_token import SQLAlchemyBaseAccessTokenTableUUID
from sqlalchemy import DateTime, Enum, ForeignKey, Index, String, func, text
from sqlalchemy.orm import Mapped, declared_attr, mapped_column, relationship

from app.db import Base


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
    role: Mapped[Role] = mapped_column(
        Enum(
            Role,
            name="role",
            native_enum=False,
            create_constraint=True,
            length=16,
            values_callable=lambda roles: [role.value for role in roles],
        )
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    space: Mapped[Space] = relationship(back_populates="memberships")
    user: Mapped[User] = relationship()
