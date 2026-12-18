"""Links that let somebody into a group (DECISIONS D-038).

The owner of the group makes them. Whoever has an account joins with one; a new account comes only
with the link of an administrator (D-009), because nobody else may open the door to strangers.

The secret in a link is random, 256 bits, from Python's `secrets`. Only its hash is stored, and it
is shown once. It stands after `#` in the link and later in the body of a request, never in an
address, so it does not get into a log or a `Referer`. A link that ran out, was used up or taken
back, and one that never existed, all get the same answer.
"""

import enum
import secrets
import uuid
from datetime import datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi_users.exceptions import InvalidPasswordException, UserAlreadyExists
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import ColumnElement, and_, case, delete, exists, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import CurrentUser, UserCreate, UserManager, get_user_manager
from app.config import Settings, origin_of
from app.db import SessionDep
from app.models import Invitation, Membership, Role, Space, User
from app.spaces import GroupOwner, SpaceOut, lock_space, space_out
from app.throttle import digest

MOST_DAYS = 30
MOST_USES = 50
# Registrations with one link that failed because the address has an account. Whoever was invited
# could otherwise try out addresses with it; after so many the link is dead.
MOST_FAILURES = 10
# Links that no longer work are listed for a while, then forgotten.
KEPT = timedelta(days=30)

in_space = APIRouter(prefix="/spaces/{space_id}/invitations", tags=["invitations"])
anywhere = APIRouter(tags=["invitations"])

# The library declares the fields of an account for the type checker as plain values.
_users = User.__table__.c

# The only answer to a link that does not work, whatever the reason.
NOT_VALID = "INVITATION_NOT_VALID"


class State(enum.StrEnum):
    OPEN = "open"
    USED_UP = "used_up"
    EXPIRED = "expired"
    # Too many failed registrations, or whoever made it is no longer the owner.
    STOPPED = "stopped"


class InvitationIn(BaseModel):
    days: int = Field(default=7, ge=1, le=MOST_DAYS)
    max_uses: int = Field(default=1, ge=1, le=MOST_USES)


class InvitationOut(BaseModel):
    id: uuid.UUID
    created_at: datetime
    expires_at: datetime
    uses: int
    max_uses: int
    state: State
    # Whether somebody without an account can register with it.
    for_new_accounts: bool


class NewInvitation(InvitationOut):
    # Only now. Nobody can look it up later.
    link: str


class Token(BaseModel):
    token: str = Field(max_length=200)


class Registration(Token):
    email: EmailStr
    password: str


def _made_by_the_owner() -> ColumnElement[bool]:
    """Whoever made it still owns the group and may still log in."""
    return exists().where(
        Membership.space_id == Invitation.space_id,
        Membership.user_id == Invitation.created_by,
        Membership.role == Role.OWNER,
        _users.id == Invitation.created_by,
        _users.is_active,
    )


def _made_by_an_administrator() -> ColumnElement[bool]:
    return exists().where(_users.id == Invitation.created_by, _users.is_superuser)


def _usable() -> ColumnElement[bool]:
    return and_(
        Invitation.expires_at > func.now(),
        Invitation.uses < Invitation.max_uses,
        Invitation.failures < MOST_FAILURES,
        _made_by_the_owner(),
    )


# --- For the owner of the group -------------------------------------------------------------------


@in_space.get("")
async def list_invitations(access: GroupOwner, session: SessionDep) -> list[InvitationOut]:
    """The links of the group, the newest first. Without their secrets, which nobody has."""
    state = case(
        (Invitation.uses >= Invitation.max_uses, State.USED_UP.value),
        (Invitation.expires_at <= func.now(), State.EXPIRED.value),
        (_usable(), State.OPEN.value),
        else_=State.STOPPED.value,
    )
    rows = await session.execute(
        select(Invitation, state, _made_by_an_administrator())
        .where(Invitation.space_id == access.space.id)
        .order_by(Invitation.created_at.desc(), Invitation.id)
    )
    return [_out(invitation, state, new) for invitation, state, new in rows]


@in_space.post("", status_code=status.HTTP_201_CREATED)
async def create_invitation(
    body: InvitationIn, access: GroupOwner, session: SessionDep, request: Request
) -> NewInvitation:
    settings: Settings = request.app.state.settings
    token = secrets.token_urlsafe(32)
    ended = Invitation.expires_at < func.now() - KEPT
    await session.execute(delete(Invitation).where(Invitation.space_id == access.space.id, ended))
    invitation = Invitation(
        space_id=access.space.id,
        created_by=access.user.id,
        token_hash=digest(token),
        expires_at=func.now() + timedelta(days=body.days),
        max_uses=body.max_uses,
    )
    session.add(invitation)
    await session.commit()
    await session.refresh(invitation)
    shown = _out(invitation, State.OPEN, access.user.is_superuser)
    link = f"{origin_of(settings.public_url)}/invite#token={token}"
    return NewInvitation(**shown.model_dump(), link=link)


@in_space.delete("/{invitation_id}", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_invitation(
    invitation_id: uuid.UUID, access: GroupOwner, session: SessionDep
) -> None:
    """Take a link back. Whoever joined with it stays in the group."""
    gone = await session.scalar(
        delete(Invitation)
        .where(Invitation.id == invitation_id, Invitation.space_id == access.space.id)
        .returning(Invitation.id)
    )
    if gone is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "INVITATION_NOT_FOUND")
    await session.commit()


def _out(invitation: Invitation, state: str, for_new_accounts: bool) -> InvitationOut:
    return InvitationOut(
        id=invitation.id,
        created_at=invitation.created_at,
        expires_at=invitation.expires_at,
        uses=invitation.uses,
        max_uses=invitation.max_uses,
        state=State(state),
        for_new_accounts=for_new_accounts,
    )


# --- For whoever has a link -----------------------------------------------------------------------


async def _space_of(session: AsyncSession, token: str) -> uuid.UUID | None:
    space_id: uuid.UUID | None = await session.scalar(
        select(Invitation.space_id).where(Invitation.token_hash == digest(token))
    )
    return space_id


async def _claim(
    session: AsyncSession, token: str, space_id: uuid.UUID, *conditions: ColumnElement[bool]
) -> Invitation | None:
    """The invitation, if it works now.

    The space is locked until the transaction ends, as for every change to its members. So nobody
    else can use the invitation in the meantime, take it back, or dissolve the group.
    """
    await lock_space(session, space_id)
    invitation: Invitation | None = await session.scalar(
        select(Invitation).where(Invitation.token_hash == digest(token), _usable(), *conditions)
    )
    return invitation


def _refused() -> HTTPException:
    return HTTPException(status.HTTP_404_NOT_FOUND, NOT_VALID)


@anywhere.post("/invitations/join")
async def join_group(body: Token, user: CurrentUser, session: SessionDep) -> SpaceOut:
    """Join the group of a link. Joining twice is no mistake and does not use it up."""
    space_id = await _space_of(session, body.token)
    if space_id is None:
        raise _refused()
    invitation = await _claim(session, body.token, space_id)
    # Looked up with the space locked: the owner may be adding or removing this person right now.
    there = await session.get(Membership, (space_id, user.id))
    if there is None:
        if invitation is None:
            raise _refused()
        invitation.uses += 1
        there = Membership(space_id=space_id, user_id=user.id, role=Role.MEMBER)
        session.add(there)
        await session.commit()
    return space_out(await session.get_one(Space, space_id), there.role)


@anywhere.post("/auth/register", status_code=status.HTTP_204_NO_CONTENT)
async def register(
    body: Registration,
    session: SessionDep,
    manager: Annotated[UserManager, Depends(get_user_manager)],
) -> None:
    """A new account with a link, which is the proof, so no login. In the group from the start.

    Says nothing about an address without a link that works: the link is looked at first. With
    one, an address that has an account gets the same answer as a link that does not work, and
    only a few can be tried before the link is dead.
    """
    new = UserCreate(email=body.email, password=body.password)
    try:
        await manager.validate_password(body.password, new)
    except InvalidPasswordException as exc:
        detail = {"code": "REGISTER_INVALID_PASSWORD", "reason": exc.reason}
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail) from exc
    space_id = await _space_of(session, body.token)
    if space_id is None:
        raise _refused()
    invitation = await _claim(session, body.token, space_id, _made_by_an_administrator())
    if invitation is None:
        raise _refused()
    taken = select(_users.id).where(func.lower(_users.email) == func.lower(body.email))
    if await session.scalar(taken) is not None:
        invitation.failures += 1
        await session.commit()
        raise _refused()
    invitation.uses += 1
    try:
        # Account, personal space, group and the use of the link: all of it or nothing.
        await manager.create_in_group(new, space_id)
    except (UserAlreadyExists, IntegrityError) as exc:  # the same address at the same moment
        await session.rollback()
        this = update(Invitation).where(Invitation.token_hash == digest(body.token))
        await session.execute(this.values(failures=Invitation.failures + 1))
        await session.commit()
        raise _refused() from exc
