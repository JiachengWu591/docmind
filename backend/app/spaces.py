"""Spaces and their members (DECISIONS D-009).

Every endpoint about one space takes `{space_id}` in its path and gets the space through
`space_access` or a dependency built on it. That is where membership is checked. Someone who is
not a member gets the same 404 as for a space that does not exist, the administrator included.
"""

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated

from anyio import to_thread
from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, EmailStr, StringConstraints
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import CurrentUser
from app.db import SessionDep
from app.models import Document, Invitation, Membership, Role, Space, SpaceKind, User
from app.storage import Storage

router = APIRouter(prefix="/spaces", tags=["spaces"])


@dataclass(frozen=True)
class SpaceAccess:
    """Proof that `user` is a member of `space`, with the role they have in it."""

    space: Space
    user: User
    role: Role


async def find_access(session: AsyncSession, space_id: uuid.UUID, user: User) -> SpaceAccess:
    row = (
        await session.execute(
            select(Space, Membership.role)
            .join(Membership, Membership.space_id == Space.id)
            .where(Space.id == space_id, Membership.user_id == user.id)
        )
    ).one_or_none()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "SPACE_NOT_FOUND")
    return SpaceAccess(space=row[0], user=user, role=row[1])


async def lock_space(session: AsyncSession, space_id: uuid.UUID) -> None:
    await session.execute(select(Space.id).where(Space.id == space_id).with_for_update())


async def space_access(space_id: uuid.UUID, user: CurrentUser, session: SessionDep) -> SpaceAccess:
    """Any member of the space."""
    return await find_access(session, space_id, user)


async def locked_space_access(
    space_id: uuid.UUID, user: CurrentUser, session: SessionDep
) -> SpaceAccess:
    """Any member, with the space locked until the transaction ends.

    Changes to the members of one space therefore happen one after another. Without this, a
    member could leave at the moment ownership is handed to them, and the group would have no
    owner. The role is read after the lock is held, so it is the current one.
    """
    await lock_space(session, space_id)
    return await find_access(session, space_id, user)


async def owned_group(
    access: Annotated[SpaceAccess, Depends(locked_space_access)],
) -> SpaceAccess:
    """The owner of a group space, with the space locked."""
    if access.role is not Role.OWNER:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "OWNER_REQUIRED")
    if access.space.kind is SpaceKind.PERSONAL:
        raise HTTPException(status.HTTP_409_CONFLICT, "PERSONAL_SPACE")
    return access


AnyMember = Annotated[SpaceAccess, Depends(space_access)]
AnyMemberLocked = Annotated[SpaceAccess, Depends(locked_space_access)]
GroupOwner = Annotated[SpaceAccess, Depends(owned_group)]


class SpaceOut(BaseModel):
    id: uuid.UUID
    name: str
    kind: SpaceKind
    role: Role


class SpaceCreate(BaseModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]


class MemberOut(BaseModel):
    user_id: uuid.UUID
    email: str
    role: Role
    joined_at: datetime


class MemberAdd(BaseModel):
    email: EmailStr


class OwnerChange(BaseModel):
    user_id: uuid.UUID


def space_out(space: Space, role: Role) -> SpaceOut:
    return SpaceOut(id=space.id, name=space.name, kind=space.kind, role=role)


@router.get("")
async def list_spaces(user: CurrentUser, session: SessionDep) -> list[SpaceOut]:
    """The spaces the caller belongs to, the personal one first."""
    rows = await session.execute(
        select(Space, Membership.role)
        .join(Membership, Membership.space_id == Space.id)
        .where(Membership.user_id == user.id)
        .order_by(Space.personal_user_id.is_(None), Space.created_at, Space.id)
    )
    return [space_out(space, role) for space, role in rows]


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_group(body: SpaceCreate, user: CurrentUser, session: SessionDep) -> SpaceOut:
    """Create a group space. Whoever creates it is its owner."""
    space = Space(name=body.name, memberships=[Membership(user_id=user.id, role=Role.OWNER)])
    session.add(space)
    await session.commit()
    return space_out(space, Role.OWNER)


@router.get("/{space_id}")
async def get_space(access: AnyMember) -> SpaceOut:
    return space_out(access.space, access.role)


@router.delete("/{space_id}", status_code=status.HTTP_204_NO_CONTENT)
async def dissolve_group(access: GroupOwner, session: SessionDep, request: Request) -> None:
    """Dissolve a group and delete all its documents."""
    # Uploads lock the space too, so no document can be added after this line.
    ids = await session.scalars(select(Document.id).where(Document.space_id == access.space.id))
    document_ids = ids.all()
    await session.execute(delete(Space).where(Space.id == access.space.id))
    await session.commit()
    storage: Storage = request.app.state.storage
    await to_thread.run_sync(storage.delete, document_ids)


@router.get("/{space_id}/members")
async def list_members(access: AnyMember, session: SessionDep) -> list[MemberOut]:
    rows = await session.execute(
        select(Membership, User)
        .join(Membership.user)
        .where(Membership.space_id == access.space.id)
        .order_by(Membership.created_at, User.email)
    )
    return [
        MemberOut(user_id=user.id, email=user.email, role=m.role, joined_at=m.created_at)
        for m, user in rows
    ]


@router.post("/{space_id}/members", status_code=status.HTTP_201_CREATED)
async def add_member(body: MemberAdd, access: GroupOwner, session: SessionDep) -> MemberOut:
    """Add someone who already has an account. New accounts come from the administrator."""
    user = await session.scalar(select(User).where(func.lower(User.email) == body.email.lower()))
    if user is None or not user.is_active:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "USER_NOT_FOUND")
    if await session.get(Membership, (access.space.id, user.id)) is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "ALREADY_MEMBER")
    membership = Membership(space_id=access.space.id, user_id=user.id, role=Role.MEMBER)
    session.add(membership)
    await session.commit()
    await session.refresh(membership)
    return MemberOut(
        user_id=user.id, email=user.email, role=membership.role, joined_at=membership.created_at
    )


@router.delete("/{space_id}/members/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_member(user_id: uuid.UUID, access: AnyMemberLocked, session: SessionDep) -> None:
    """Leave a group, or remove someone from a group you own. Their files stay in the group.

    When the owner removes somebody, the open invitations go as well, or an old link would let
    the person in again a minute later.
    """
    if user_id == access.user.id:
        if access.role is Role.OWNER:
            # Hand the group over or dissolve it first. Also covers personal spaces.
            raise HTTPException(status.HTTP_409_CONFLICT, "OWNER_CANNOT_LEAVE")
    elif access.role is not Role.OWNER:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "OWNER_REQUIRED")
    membership = await session.get(Membership, (access.space.id, user_id))
    if membership is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "MEMBER_NOT_FOUND")
    await session.delete(membership)
    if user_id != access.user.id:
        await session.execute(delete(Invitation).where(Invitation.space_id == access.space.id))
    await session.commit()


@router.put("/{space_id}/owner", status_code=status.HTTP_204_NO_CONTENT)
async def change_owner(body: OwnerChange, access: GroupOwner, session: SessionDep) -> None:
    """Hand the group to another member. The old owner stays as a member."""
    new_owner = await session.get(Membership, (access.space.id, body.user_id))
    if new_owner is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "MEMBER_NOT_FOUND")
    old_owner = await session.get_one(Membership, (access.space.id, access.user.id))
    # In this order, with a flush in between: there is never more than one owner.
    old_owner.role = Role.MEMBER
    await session.flush()
    new_owner.role = Role.OWNER
    await session.commit()
