"""Links into a group (app/invitations.py): who gets in, and that the others learn nothing."""

import hashlib
import logging
import uuid
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from httpx2 import Response
from sqlalchemy import func, select, text, update

from app.invitations import MOST_FAILURES
from app.models import Invitation, Membership, User
from tests.conftest import PASSWORD, PUBLIC_URL, InSession, NewPerson, Person, new_client
from tests.test_search import MINE, THEIRS, add_document
from tests.test_spaces import members_of, spaces_of

NEW = "new.person@example.com"
REFUSED = (404, {"detail": "INVITATION_NOT_VALID"})


def invite(owner: Person, group: str, **body: int) -> str:
    """The secret of a new link."""
    response = owner.client.post(f"/spaces/{group}/invitations", json=body)
    assert response.status_code == 201, response.text
    start, token = str(response.json()["link"]).split("#token=")
    assert start == f"{PUBLIC_URL}/invite"
    return token


def listed(owner: Person, group: str) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = owner.client.get(f"/spaces/{group}/invitations").json()
    return found


def register(
    client: TestClient, token: str, email: str = NEW, password: str = PASSWORD, **more: Any
) -> Response:
    body = {"token": token, "email": email, "password": password} | more
    return client.post("/auth/register", json=body)


def join(person: Person, token: str) -> Response:
    return person.client.post("/invitations/join", json={"token": token})


def said(response: Response) -> tuple[int, object]:
    return response.status_code, response.json()


def accounts(in_session: InSession) -> int:
    number: Any = in_session(lambda s: s.scalar(select(func.count()).select_from(User)))
    return int(number)


# --- Getting in -----------------------------------------------------------------------------------


def test_a_new_account_is_in_the_group_and_nowhere_else(
    app: FastAPI, new_person: NewPerson, in_session: InSession
) -> None:
    admin = new_person(admin=True)
    group = admin.create_group()
    shared = add_document(in_session, group, MINE)
    private = add_document(in_session, admin.personal_space, THEIRS)
    client = new_client(app)
    # What it does not ask for is not looked at: nobody registers as an administrator.
    more: dict[str, Any] = {
        "is_superuser": True,
        "is_active": False,
        "role": "owner",
        "id": str(admin.id),
    }
    response = register(client, invite(admin, group), **more)
    assert (response.status_code, response.content) == (204, b"")
    assert client.cookies.get("docmind_session") is None, "registering is no login"

    login = client.post("/auth/login", data={"username": NEW.upper(), "password": PASSWORD})
    assert login.status_code == 204
    me = client.get("/me").json()
    assert (me["email"], me["is_admin"]) == (NEW, False) and me["id"] != str(admin.id)
    person = Person(uuid.UUID(me["id"]), NEW, client)
    assert spaces_of(person) == [("personal", "owner"), ("group", "member")]
    assert members_of(admin, group) == {admin.email: "owner", NEW: "member"}
    assert [d["id"] for d in client.get(f"/spaces/{group}/documents").json()] == [str(shared)]
    assert client.get(f"/spaces/{person.personal_space}/documents").json() == []
    for path in (f"/spaces/{admin.personal_space}/documents", f"/documents/{private}"):
        assert client.get(path).status_code == 404
    assert client.get(f"/spaces/{group}/invitations").status_code == 403


@pytest.mark.parametrize("admin", [True, False])
def test_somebody_with_an_account_joins(new_person: NewPerson, admin: bool) -> None:
    owner, friend = new_person(admin=admin), new_person()
    group = owner.create_group()
    token = invite(owner, group, max_uses=2)
    response = join(friend, token)
    assert (response.status_code, response.json()) == (
        200,
        {"id": group, "name": "小组", "kind": "group", "role": "member"},
    )
    assert spaces_of(friend) == [("personal", "owner"), ("group", "member")]
    # Once more is no mistake, and does not use the link up. Neither does the owner's own click.
    assert join(friend, token).status_code == 200
    assert join(owner, token).json()["role"] == "owner"
    assert [(i["uses"], i["max_uses"], i["state"]) for i in listed(owner, group)] == [
        (1, 2, "open")
    ]


def test_only_the_link_of_an_administrator_makes_an_account(
    app: FastAPI, new_person: NewPerson, in_session: InSession
) -> None:
    """Everybody may have groups, so otherwise everybody could let strangers in (D-009)."""
    owner, friend = new_person(), new_person()
    group = owner.create_group()
    token = invite(owner, group)
    before = accounts(in_session)
    assert said(register(new_client(app), token)) == REFUSED
    assert accounts(in_session) == before
    [invitation] = listed(owner, group)
    assert (invitation["for_new_accounts"], invitation["uses"]) == (False, 0)
    assert join(friend, token).status_code == 200


# --- Links that do not work -----------------------------------------------------------------------


type Spoil = Callable[[Person, str, str, InSession, Person], None]


def expire(_: Person, group: str, __: str, in_session: InSession, ___: Person) -> None:
    ago = update(Invitation).values(expires_at=func.now() - timedelta(seconds=1))
    in_session(lambda s: s.execute(ago))


def revoke(owner: Person, group: str, _: str, __: InSession, ___: Person) -> None:
    [invitation] = listed(owner, group)
    path = f"/spaces/{group}/invitations/{invitation['id']}"
    assert owner.client.delete(path).status_code == 204


def use_up(_: Person, __: str, token: str, ___: InSession, other: Person) -> None:
    assert join(other, token).status_code == 200


def try_too_often(_: Person, __: str, ___: str, in_session: InSession, ____: Person) -> None:
    in_session(lambda s: s.execute(update(Invitation).values(failures=MOST_FAILURES)))


def hand_over(owner: Person, group: str, _: str, __: InSession, other: Person) -> None:
    owner.client.post(f"/spaces/{group}/members", json={"email": other.email})
    path = f"/spaces/{group}/owner"
    assert owner.client.put(path, json={"user_id": str(other.id)}).status_code == 204


def deactivate(owner: Person, _: str, __: str, in_session: InSession, ___: Person) -> None:
    gone = update(User).filter_by(id=owner.id).values(is_active=False)
    in_session(lambda s: s.execute(gone))


def dissolve(owner: Person, group: str, _: str, __: InSession, ___: Person) -> None:
    assert owner.client.delete(f"/spaces/{group}").status_code == 204


def remove_somebody(owner: Person, group: str, _: str, __: InSession, other: Person) -> None:
    owner.client.post(f"/spaces/{group}/members", json={"email": other.email})
    assert owner.client.delete(f"/spaces/{group}/members/{other.id}").status_code == 204


@pytest.mark.parametrize(
    "spoil",
    [
        expire,
        revoke,
        use_up,
        try_too_often,
        hand_over,
        deactivate,
        dissolve,
        remove_somebody,
    ],
)
def test_all_links_that_do_not_work_get_the_same_answer(
    app: FastAPI, new_person: NewPerson, in_session: InSession, spoil: Spoil
) -> None:
    owner, other, friend = new_person(admin=True), new_person(), new_person()
    group = owner.create_group()
    token = invite(owner, group)
    spoil(owner, group, token, in_session, other)
    before, client = accounts(in_session), new_client(app)
    answers = [
        # A link that worked once, and three that never did. For an address without an account
        # and for one that has one.
        (said(register(client, t, email)), sorted(register(client, t, email).headers))
        for t in (token, "x" * 43, "", "ä ")
        for email in (NEW, friend.email)
    ]
    assert answers == [answers[0]] * 8 and answers[0][0] == REFUSED
    assert [said(join(friend, t)) for t in (token, "x" * 43, "")] == [REFUSED] * 3
    assert accounts(in_session) == before
    assert spaces_of(friend) == [("personal", "owner")]


def test_the_owner_sees_why_a_link_no_longer_works(
    new_person: NewPerson, in_session: InSession
) -> None:
    owner, friend = new_person(admin=True), new_person()
    group = owner.create_group()
    tokens = [invite(owner, group, days=days, max_uses=uses) for days, uses in ((1, 1), (30, 50))]
    join(friend, tokens[0])
    newest, oldest = listed(owner, group)
    assert (newest["state"], newest["uses"], newest["max_uses"]) == ("open", 0, 50)
    assert (oldest["state"], oldest["uses"], oldest["max_uses"]) == ("used_up", 1, 1)
    lasts = [
        datetime.fromisoformat(i["expires_at"]) - datetime.fromisoformat(i["created_at"])
        for i in (newest, oldest)
    ]
    assert lasts == [timedelta(days=30), timedelta(days=1)]
    ago = func.now() - timedelta(days=1)
    this = update(Invitation).where(Invitation.max_uses == 50)
    in_session(lambda s: s.execute(this.values(expires_at=ago)))
    assert listed(owner, group)[0]["state"] == "expired"
    ahead = func.now() + timedelta(days=1)
    values = {"expires_at": ahead, "failures": MOST_FAILURES}
    in_session(lambda s: s.execute(this.values(**values)))
    assert listed(owner, group)[0]["state"] == "stopped"
    # Long gone ones are cleared away when the next one is made.
    long_ago = func.now() - timedelta(days=31)
    in_session(lambda s: s.execute(update(Invitation).values(expires_at=long_ago)))
    invite(owner, group)
    assert [i["state"] for i in listed(owner, group)] == ["open"]


# --- Who has an account is nobody's business ------------------------------------------------------


def test_an_address_that_is_taken_is_not_told(
    app: FastAPI, new_person: NewPerson, in_session: InSession
) -> None:
    """The same answer as for a dead link, and the link dies of it after a few."""
    admin, friend = new_person(admin=True), new_person()
    group = admin.create_group()
    token, client = invite(admin, group), new_client(app)
    for number in range(MOST_FAILURES):
        email = friend.email.upper() if number % 2 else friend.email
        assert said(register(client, token, email)) == REFUSED
        assert listed(admin, group)[0]["uses"] == 0
    assert said(register(client, token)) == REFUSED, "no more tries with this link"
    assert listed(admin, group)[0]["state"] == "stopped"
    # And the account that was tried is as it was.
    assert friend.client.get("/me").status_code == 200
    assert accounts(in_session) == 2


def test_a_password_that_is_too_short_costs_nothing(
    app: FastAPI, new_person: NewPerson, in_session: InSession
) -> None:
    admin = new_person(admin=True)
    group = admin.create_group()
    token, client = invite(admin, group), new_client(app)
    for password in ("short", "x" * 129, NEW.upper()):
        # The same for a link that does not exist: it says nothing about the link either.
        for which in (token, "x" * 43):
            response = register(client, which, password=password)
            assert response.status_code == 400
            assert response.json()["detail"]["code"] == "REGISTER_INVALID_PASSWORD"
    assert register(client, token, email="not an address").status_code == 422
    assert listed(admin, group)[0]["uses"] == 0
    assert register(client, token).status_code == 204


# --- At the same moment ---------------------------------------------------------------------------


def test_the_last_use_is_for_one_of_them(new_person: NewPerson) -> None:
    owner, *people = [new_person() for _ in range(7)]
    group = owner.create_group()
    token = invite(owner, group, max_uses=2)
    with ThreadPoolExecutor(6) as pool:
        codes = sorted(pool.map(lambda person: join(person, token).status_code, people))
    assert codes == [200, 200, 404, 404, 404, 404]
    assert len(members_of(owner, group)) == 3
    assert listed(owner, group)[0]["uses"] == 2


def test_the_same_address_twice(app: FastAPI, new_person: NewPerson, in_session: InSession) -> None:
    admin = new_person(admin=True)
    tokens = [invite(admin, admin.create_group(), max_uses=3) for _ in range(4)]
    before = accounts(in_session)
    with ThreadPoolExecutor(4) as pool:
        answers = list(pool.map(lambda token: register(new_client(app), token), tokens))
    assert sorted(answer.status_code for answer in answers) == [204, 404, 404, 404]
    assert accounts(in_session) == before + 1
    used = select(func.sum(Invitation.uses))
    assert in_session(lambda s: s.scalar(used)) == 1


# --- Leaving and being asked to leave -------------------------------------------------------------


def test_whoever_is_removed_sees_nothing_any_more_and_cannot_come_back(
    app: FastAPI, new_person: NewPerson, in_session: InSession
) -> None:
    owner, friend, other = new_person(), new_person(), new_person()
    group = owner.create_group()
    document = add_document(in_session, group, MINE)
    token = invite(owner, group, max_uses=5)
    for person in (friend, other):
        assert join(person, token).status_code == 200
    paths = [f"/spaces/{group}{rest}" for rest in ("", "/members", "/documents")]
    paths += [f"/spaces/{group}/documents/{document}", f"/spaces/{group}/documents/{document}/pdf"]
    assert friend.client.get(paths[2]).status_code == 200
    assert owner.client.delete(f"/spaces/{group}/members/{friend.id}").status_code == 204
    for path in paths:
        response = friend.client.get(path)
        assert (response.status_code, response.json()) == (404, {"detail": "SPACE_NOT_FOUND"})
    assert spaces_of(friend) == [("personal", "owner")]
    assert said(join(friend, token)) == REFUSED, "with the link of before"
    assert listed(owner, group) == []
    assert other.client.get(paths[2]).status_code == 200, "nothing changes for the others"
    assert join(friend, invite(owner, group)).status_code == 200, "with a new one"


def test_leaving_by_oneself_leaves_the_links_alone(new_person: NewPerson) -> None:
    owner, friend = new_person(), new_person()
    group = owner.create_group()
    token = invite(owner, group, max_uses=5)
    join(friend, token)
    assert friend.client.delete(f"/spaces/{group}/members/{friend.id}").status_code == 204
    assert [i["state"] for i in listed(owner, group)] == ["open"]


# --- What is made, and what is kept ---------------------------------------------------------------


def test_the_secret_is_shown_once_and_stored_nowhere(
    app: FastAPI,
    new_person: NewPerson,
    in_session: InSession,
    caplog: pytest.LogCaptureFixture,
) -> None:
    admin = new_person(admin=True)
    group = admin.create_group()
    with caplog.at_level(logging.DEBUG):
        token = invite(admin, group, max_uses=3)
        register(new_client(app), token)
        register(new_client(app), token)
        join(admin, token)
        shown = admin.client.get(f"/spaces/{group}/invitations").text
    rows: Any = in_session(lambda s: s.scalar(text("SELECT i::text FROM invitations i")))
    assert token not in rows and hashlib.sha256(token.encode()).hexdigest() in rows
    assert token not in shown and "link" not in shown and "hash" not in shown
    assert token not in caplog.text and NEW not in caplog.text
    assert len(token) >= 43 and token != invite(admin, group)


@pytest.mark.parametrize(
    "body", [{"days": 0}, {"days": 31}, {"max_uses": 0}, {"max_uses": 51}, {"days": "soon"}]
)
def test_limits_of_a_link(new_person: NewPerson, body: dict[str, Any]) -> None:
    owner = new_person()
    group = owner.create_group()
    path = f"/spaces/{group}/invitations"
    assert owner.client.post(path, json=body).status_code == 422
    assert listed(owner, group) == []


def test_there_are_no_links_into_a_personal_space(new_person: NewPerson) -> None:
    me = new_person(admin=True)
    path = f"/spaces/{me.personal_space}/invitations"
    for response in (me.client.post(path, json={}), me.client.get(path)):
        assert said(response) == (409, {"detail": "PERSONAL_SPACE"})


def test_a_link_is_only_revoked_in_its_own_group(new_person: NewPerson) -> None:
    owner, other = new_person(), new_person()
    group, elsewhere = owner.create_group(), other.create_group()
    invite(owner, group)
    [invitation] = listed(owner, group)
    path = f"/spaces/{elsewhere}/invitations/{invitation['id']}"
    assert said(other.client.delete(path)) == (404, {"detail": "INVITATION_NOT_FOUND"})
    assert len(listed(owner, group)) == 1


def test_everything_goes_with_the_group(new_person: NewPerson, in_session: InSession) -> None:
    owner, friend = new_person(), new_person()
    group = owner.create_group()
    join(friend, invite(owner, group, max_uses=2))
    assert owner.client.delete(f"/spaces/{group}").status_code == 204
    for table in (Invitation, Membership):
        query = select(func.count()).select_from(table).filter_by(space_id=uuid.UUID(group))
        assert in_session(lambda s, query=query: s.scalar(query)) == 0  # type: ignore[misc]
