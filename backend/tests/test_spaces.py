"""Rules for spaces and their members (DECISIONS D-009)."""

import asyncio
import uuid

import pytest
from sqlalchemy import func, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Membership, Role, Space
from tests.conftest import InSession, NewPerson, Person


def spaces_of(person: Person) -> list[tuple[str, str]]:
    return [(space["kind"], space["role"]) for space in person.client.get("/spaces").json()]


def members_of(person: Person, space_id: str) -> dict[str, str]:
    members = person.client.get(f"/spaces/{space_id}/members").json()
    return {member["email"]: member["role"] for member in members}


def leave(person: Person, space_id: str) -> int:
    return person.client.delete(f"/spaces/{space_id}/members/{person.id}").status_code


def hand_over(owner: Person, space_id: str, user_id: object) -> tuple[int, object]:
    response = owner.client.put(f"/spaces/{space_id}/owner", json={"user_id": str(user_id)})
    return response.status_code, response.json()["detail"] if response.content else None


def test_every_account_has_one_personal_space(new_person: NewPerson) -> None:
    person = new_person()
    [space] = person.client.get("/spaces").json()
    assert (space["name"], space["kind"], space["role"]) == ("个人空间", "personal", "owner")
    assert person.client.get(f"/spaces/{space['id']}").json() == space
    assert members_of(person, space["id"]) == {person.email: "owner"}


def test_database_refuses_a_second_personal_space(
    new_person: NewPerson, in_session: InSession
) -> None:
    person = new_person()

    async def add_another(session: AsyncSession) -> None:
        session.add(Space(name="x", personal_user_id=person.id))
        await session.flush()

    with pytest.raises(IntegrityError, match="uq_spaces_personal_user_id"):
        in_session(add_another)


def test_personal_space_stays_personal(new_person: NewPerson) -> None:
    person, other = new_person(), new_person()
    space = f"/spaces/{person.personal_space}"
    for method, path, body in [
        ("POST", f"{space}/members", {"email": other.email}),
        ("PUT", f"{space}/owner", {"user_id": str(other.id)}),
        ("DELETE", space, None),
    ]:
        response = person.client.request(method, path, json=body)
        assert (response.status_code, response.json()["detail"]) == (409, "PERSONAL_SPACE")
    assert leave(person, person.personal_space) == 409
    assert members_of(person, person.personal_space) == {person.email: "owner"}


def test_creating_a_group(new_person: NewPerson) -> None:
    person, other = new_person(), new_person()
    response = person.client.post("/spaces", json={"name": "  机器学习小组  "})
    assert response.status_code == 201
    space = response.json()
    assert (space["name"], space["kind"], space["role"]) == ("机器学习小组", "group", "owner")
    assert spaces_of(person) == [("personal", "owner"), ("group", "owner")]
    assert spaces_of(other) == [("personal", "owner")]


@pytest.mark.parametrize("name", ["", "   ", "x" * 101])
def test_group_names_are_checked(new_person: NewPerson, name: str) -> None:
    assert new_person().client.post("/spaces", json={"name": name}).status_code == 422


def test_owner_adds_people_who_have_an_account(new_person: NewPerson) -> None:
    owner, friend = new_person(), new_person()
    space_id = owner.create_group()

    def add(email: str) -> tuple[int, str | None]:
        response = owner.client.post(f"/spaces/{space_id}/members", json={"email": email})
        return response.status_code, response.json().get("detail")

    assert add("nobody@example.com") == (404, "USER_NOT_FOUND")
    assert add(friend.email.upper()) == (201, None)
    assert add(friend.email) == (409, "ALREADY_MEMBER")
    assert members_of(friend, space_id) == {owner.email: "owner", friend.email: "member"}
    assert spaces_of(friend) == [("personal", "owner"), ("group", "member")]


def test_members_cannot_manage_the_group(new_person: NewPerson) -> None:
    owner, member, other, stranger = (new_person() for _ in range(4))
    space_id = owner.create_group(member, other)
    space = f"/spaces/{space_id}"
    for method, path, body in [
        ("POST", f"{space}/members", {"email": stranger.email}),
        ("DELETE", f"{space}/members/{other.id}", None),
        ("DELETE", f"{space}/members/{owner.id}", None),
        ("PUT", f"{space}/owner", {"user_id": str(member.id)}),
        ("DELETE", space, None),
    ]:
        response = member.client.request(method, path, json=body)
        assert (response.status_code, response.json()["detail"]) == (403, "OWNER_REQUIRED")
    assert members_of(owner, space_id) == {
        owner.email: "owner",
        member.email: "member",
        other.email: "member",
    }


def test_leaving_and_being_removed_end_access(new_person: NewPerson) -> None:
    owner, leaver, removed = (new_person() for _ in range(3))
    space_id = owner.create_group(leaver, removed)
    assert leave(leaver, space_id) == 204
    path = f"/spaces/{space_id}/members/{removed.id}"
    assert owner.client.delete(path).status_code == 204
    assert owner.client.delete(path).status_code == 404
    for person in (leaver, removed):
        assert person.client.get(f"/spaces/{space_id}").status_code == 404
        assert spaces_of(person) == [("personal", "owner")]
    assert members_of(owner, space_id) == {owner.email: "owner"}


def test_owner_hands_over_before_leaving(new_person: NewPerson) -> None:
    owner, heir, stranger = (new_person() for _ in range(3))
    space_id = owner.create_group(heir)
    assert leave(owner, space_id) == 409
    for nobody in (stranger.id, uuid.uuid4()):
        assert hand_over(owner, space_id, nobody) == (404, "MEMBER_NOT_FOUND")

    assert hand_over(owner, space_id, heir.id) == (204, None)
    assert members_of(heir, space_id) == {owner.email: "member", heir.email: "owner"}
    assert hand_over(owner, space_id, owner.id) == (403, "OWNER_REQUIRED")
    assert leave(owner, space_id) == 204
    assert members_of(heir, space_id) == {heir.email: "owner"}


def test_handing_over_to_yourself_changes_nothing(new_person: NewPerson) -> None:
    owner = new_person()
    space_id = owner.create_group()
    assert hand_over(owner, space_id, owner.id) == (204, None)
    assert members_of(owner, space_id) == {owner.email: "owner"}


def test_dissolving_a_group(new_person: NewPerson, in_session: InSession) -> None:
    owner, member = new_person(), new_person()
    space_id, other_group = owner.create_group(member), owner.create_group(member)
    assert owner.client.delete(f"/spaces/{space_id}").status_code == 204
    for person in (owner, member):
        assert person.client.get(f"/spaces/{space_id}").status_code == 404
        assert person.client.get(f"/spaces/{other_group}").status_code == 200
    count = select(func.count()).select_from(Membership).filter_by(space_id=uuid.UUID(space_id))
    assert in_session(lambda s: s.scalar(count)) == 0


def test_database_refuses_a_second_owner(new_person: NewPerson, in_session: InSession) -> None:
    owner, member = new_person(), new_person()
    owner.create_group(member)
    promote = update(Membership).filter_by(user_id=member.id, role=Role.MEMBER)
    with pytest.raises(IntegrityError, match="uq_memberships_space_owner"):
        in_session(lambda s: s.execute(promote.values(role=Role.OWNER)))


def test_leaving_while_becoming_owner(new_person: NewPerson, in_session: InSession) -> None:
    """The member asks to leave while the group is being handed to them: they have to stay."""
    owner, heir = new_person(), new_person()
    space_id = owner.create_group(heir)
    waiting = text("SELECT count(*) FROM pg_locks WHERE NOT granted")

    async def hand_over_slowly(session: AsyncSession) -> int:
        key = uuid.UUID(space_id)
        await session.execute(select(Space.id).filter_by(id=key).with_for_update())
        request = asyncio.create_task(asyncio.to_thread(leave, heir, space_id))
        async with asyncio.timeout(10):
            while not await session.scalar(waiting):
                assert not request.done(), "the request did not wait for the lock"
                await asyncio.sleep(0.01)
        for person, role in [(owner, Role.MEMBER), (heir, Role.OWNER)]:
            await session.execute(
                update(Membership).filter_by(space_id=key, user_id=person.id).values(role=role)
            )
        await session.commit()
        return await request

    assert in_session(hand_over_slowly) == 409
    assert members_of(heir, space_id) == {owner.email: "member", heir.email: "owner"}
