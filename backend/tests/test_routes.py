"""Rules for every endpoint, checked on the list of routes the app really has.

A new endpoint is covered as soon as it exists: it must refuse callers who are not logged in,
and answer 404 to everyone outside the space. An endpoint that fits neither PUBLIC nor OWN_DATA
must have `{space_id}` in its path, otherwise test_every_route_is_classified fails.
"""

import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

import pytest
from fastapi import APIRouter, FastAPI, WebSocket
from fastapi.routing import APIRoute, iter_route_contexts
from fastapi.testclient import TestClient
from httpx2 import Response
from sqlalchemy import func, select, update

from app.auth import COOKIE_NAME
from app.main import create_app
from app.models import Feedback, FileKind, User, UserSession
from app.storage import Storage
from tests.conftest import PUBLIC_URL, InSession, NewPerson, Person, make_settings, new_client
from tests.fake_llm import FakeLlm
from tests.fake_models import FakeModels
from tests.files import make_image, make_pdf
from tests.test_search import MINE, QUESTION, add_document

# Work without login, and why. Anybody at all can call these.
PUBLIC = {
    ("GET", "/health"): "for monitoring, no data of anybody",
    ("POST", "/auth/login"): "this is the login",
    ("POST", "/auth/reset-password"): "the link is the proof: whoever has it forgot the password",
    ("POST", "/auth/register"): "the link is the proof: whoever has it has no account yet",
}
# Need login, and only ever touch what belongs to the caller. Adding a route here is a claim that
# no other person's data can be reached through it, so look twice.
OWN_DATA = {
    ("POST", "/auth/logout"),
    ("GET", "/me"),
    ("GET", "/spaces"),
    ("POST", "/spaces"),
    # Adds the caller to the group of a link, see test_invitations.py for links that do not work.
    ("POST", "/invitations/join"),
}


def list_routes(app: FastAPI) -> set[tuple[str, str]]:
    """Every (method, path). Fails on websockets, mounts and other kinds nothing here tests."""
    routes = set()
    # `app.routes` does not show the routes of included routers; iter_route_contexts does.
    for route in iter_route_contexts(app.routes):
        assert isinstance(route.original_route, APIRoute), f"untested kind of route: {route.path}"
        assert route.path and route.methods
        routes |= {(method, route.path) for method in route.methods}
    return routes


def unclassified(routes: set[tuple[str, str]]) -> set[tuple[str, str]]:
    return {
        r for r in routes - PUBLIC.keys() - OWN_DATA if not r[1].startswith("/spaces/{space_id}")
    }


# Building the app does not connect to the database.
ROUTES = sorted(list_routes(create_app(make_settings())))
PROTECTED = [r for r in ROUTES if r not in PUBLIC]
IN_A_SPACE = [r for r in ROUTES if "{space_id}" in r[1]]
CHANGING = [r for r in ROUTES if r[0] not in {"GET", "HEAD", "OPTIONS"}]


def fill(path: str, **values: object) -> str:
    """Put values into a path template; parameters without one get an id that does not exist."""
    while "{" in path:
        name = path[path.index("{") + 1 : path.index("}")]
        path = path.replace(f"{{{name}}}", str(values.get(name, uuid.uuid4())))
    return path


def test_every_route_is_classified(app: FastAPI) -> None:
    routes = list_routes(app)
    assert unclassified(routes) == set(), "check who may call these, then add them to a list"
    assert routes >= PUBLIC.keys() | OWN_DATA, "a listed route no longer exists"
    documented = {
        (method.upper(), path)
        for path, methods in app.openapi()["paths"].items()
        for method in methods
    }
    assert documented == routes


def test_a_forgotten_route_is_noticed() -> None:
    def read(document_id: str) -> str:
        return document_id

    inner, outer = APIRouter(), APIRouter()
    inner.add_api_route("/documents/{document_id}", read)
    outer.include_router(inner)
    app = create_app(make_settings())
    app.include_router(outer)
    assert unclassified(list_routes(app)) == {("GET", "/documents/{document_id}")}


def test_an_untested_kind_of_route_is_noticed() -> None:
    async def live(websocket: WebSocket) -> None:
        await websocket.accept()

    app = create_app(make_settings())
    app.add_api_websocket_route("/live", live)
    with pytest.raises(AssertionError, match="/live"):
        list_routes(app)


@pytest.mark.parametrize(("method", "path"), PROTECTED)
@pytest.mark.parametrize("cookie", [None, "made-up-session-token"])
def test_login_is_required(app: FastAPI, method: str, path: str, cookie: str | None) -> None:
    client = new_client(app)
    if cookie:
        client.cookies.set(COOKIE_NAME, cookie)
    response = client.request(method, fill(path))
    assert response.status_code == 401
    assert response.json() == {"detail": "Unauthorized"}


@pytest.mark.parametrize(("method", "path"), IN_A_SPACE)
@pytest.mark.parametrize("kind", ["personal", "group"])
@pytest.mark.parametrize("admin", [False, True], ids=["stranger", "administrator"])
def test_other_spaces_do_not_seem_to_exist(
    new_person: NewPerson, method: str, path: str, kind: str, admin: bool
) -> None:
    owner, member, outsider = new_person(), new_person(), new_person(admin=admin)
    space_id = owner.personal_space if kind == "personal" else owner.create_group(member)
    before = owner.client.get(f"/spaces/{space_id}/members").json()

    def ask(space: object) -> tuple[int, object]:
        # No body: the 404 has to come before the body is even looked at.
        answer = outsider.client.request(method, fill(path, space_id=space, user_id=member.id))
        return answer.status_code, answer.json()

    assert ask(space_id) == (404, {"detail": "SPACE_NOT_FOUND"})
    assert ask(space_id) == ask(uuid.uuid4()), "must look the same as a space that does not exist"
    assert owner.client.get(f"/spaces/{space_id}/members").json() == before


# --- The same with requests that would work -------------------------------------------------------
#
# Above, nothing is sent along. Here every request is complete, about things that exist, and works
# for the owner right afterwards. So it was refused because of who asked and for no other reason.


@dataclass
class Group:
    """A group with a document in it, and people who are not, or no longer, in it."""

    id: str
    document_id: str
    invitation_id: str
    owner: Person
    member: Person
    # Has an account and could be added.
    newcomer: Person
    outsiders: dict[str, tuple[TestClient, int]]

    def send(self, client: TestClient, method: str, path: str, **instead: object) -> Response:
        ids = {"space_id": self.id, "document_id": self.document_id, "user_id": self.member.id}
        ids["invitation_id"] = self.invitation_id
        more, _ = COMPLETE[method, path]
        return client.request(method, fill(path, **(ids | instead)), **more(self))

    def state(self) -> list[object]:
        space = f"/spaces/{self.id}"
        paths = (space, f"{space}/members", f"{space}/documents", f"{space}/invitations")
        return [self.owner.client.get(path).json() for path in paths]


# What to send, and what the owner gets for it. An endpoint that is missing here fails a test.
COMPLETE: dict[tuple[str, str], tuple[Callable[[Group], dict[str, Any]], int]] = {
    ("GET", "/spaces/{space_id}"): (lambda _: {}, 200),
    ("DELETE", "/spaces/{space_id}"): (lambda _: {}, 204),
    ("GET", "/spaces/{space_id}/members"): (lambda _: {}, 200),
    ("POST", "/spaces/{space_id}/members"): (lambda g: {"json": {"email": g.newcomer.email}}, 201),
    ("DELETE", "/spaces/{space_id}/members/{user_id}"): (lambda _: {}, 204),
    ("PUT", "/spaces/{space_id}/owner"): (lambda g: {"json": {"user_id": str(g.member.id)}}, 204),
    ("GET", "/spaces/{space_id}/documents"): (lambda _: {}, 200),
    ("POST", "/spaces/{space_id}/documents"): (
        lambda _: {"content": make_image(mark="new"), "headers": {"X-Filename": "new.png"}},
        201,
    ),
    ("GET", "/spaces/{space_id}/documents/{document_id}"): (lambda _: {}, 200),
    ("DELETE", "/spaces/{space_id}/documents/{document_id}"): (lambda _: {}, 204),
    ("GET", "/spaces/{space_id}/documents/{document_id}/pdf"): (lambda _: {}, 200),
    ("POST", "/spaces/{space_id}/questions"): (lambda _: {"json": {"question": QUESTION}}, 200),
    ("PUT", "/spaces/{space_id}/feedback/{answer_id}"): (
        lambda _: {"json": {"useful": False, "share_question": True, "question": QUESTION}},
        204,
    ),
    ("GET", "/spaces/{space_id}/invitations"): (lambda _: {}, 200),
    ("POST", "/spaces/{space_id}/invitations"): (lambda _: {"json": {"max_uses": 2}}, 201),
    ("DELETE", "/spaces/{space_id}/invitations/{invitation_id}"): (lambda _: {}, 204),
}
# What a member may not do, although the group is there for them.
ONLY_THE_OWNER = {
    ("DELETE", "/spaces/{space_id}"),
    ("POST", "/spaces/{space_id}/members"),
    ("PUT", "/spaces/{space_id}/owner"),
    ("GET", "/spaces/{space_id}/invitations"),
    ("POST", "/spaces/{space_id}/invitations"),
    ("DELETE", "/spaces/{space_id}/invitations/{invitation_id}"),
}


@pytest.fixture
def group(app: FastAPI, new_person: NewPerson, in_session: InSession) -> Iterator[Group]:
    owner, member, former, stranger, newcomer = (new_person() for _ in range(5))
    logged_out, expired, inactive = (new_person() for _ in range(3))
    admin = new_person(admin=True)
    space_id = owner.create_group(member, former, logged_out, expired, inactive)
    document_id = add_document(in_session, space_id, MINE)
    storage: Storage = app.state.storage
    file = storage.original(document_id, FileKind.PDF)
    file.parent.mkdir()
    file.write_bytes(make_pdf())

    # Was in the group and left. The next three still are in it, but their login no longer counts.
    path = f"/spaces/{space_id}/members/{former.id}"
    assert former.client.delete(path).status_code == 204
    copy = logged_out.client.cookies[COOKIE_NAME]
    assert logged_out.client.post("/auth/logout").status_code == 204
    logged_out.client.cookies.set(COOKIE_NAME, copy)
    # Nobody may log in after this: that would delete the old session instead of refusing it.
    long_ago = update(UserSession).filter_by(user_id=expired.id)
    started = func.now() - timedelta(days=15)
    in_session(lambda s: s.execute(long_ago.values(created_at=started)))
    in_session(lambda s: s.execute(update(User).filter_by(id=inactive.id).values(is_active=False)))

    invitation = owner.client.post(f"/spaces/{space_id}/invitations", json={}).json()

    real = app.state.models, app.state.llm
    app.state.models, app.state.llm = FakeModels(), FakeLlm("Every third epoch.\nCITED: 1")
    yield Group(
        space_id,
        str(document_id),
        invitation["id"],
        owner,
        member,
        newcomer,
        {
            "nobody": (new_client(app), 401),
            "logged out": (logged_out.client, 401),
            "expired": (expired.client, 401),
            "deactivated": (inactive.client, 401),
            "stranger": (stranger.client, 404),
            "administrator": (admin.client, 404),
            "former member": (former.client, 404),
        },
    )
    app.state.models, app.state.llm = real


def test_every_route_in_a_space_has_a_complete_request() -> None:
    assert COMPLETE.keys() == set(IN_A_SPACE), "add what to send to the new endpoint"


@pytest.mark.parametrize(("method", "path"), IN_A_SPACE)
def test_only_who_asks_makes_the_difference(
    app: FastAPI, group: Group, in_session: InSession, method: str, path: str
) -> None:
    before = group.state()
    for who, (client, status) in group.outsiders.items():
        response = group.send(client, method, path)
        detail = {401: "Unauthorized", 404: "SPACE_NOT_FOUND"}[status]
        assert (response.status_code, response.json()) == (status, {"detail": detail}), who
        assert COOKIE_NAME not in response.headers.get("set-cookie", ""), who
    assert group.state() == before
    assert app.state.models.embedded == [] and app.state.llm.asked == []
    assert in_session(lambda s: s.scalar(select(func.count()).select_from(Feedback))) == 0

    worked = group.send(group.owner.client, method, path)
    assert worked.status_code == COMPLETE[method, path][1], worked.text


@pytest.mark.parametrize(("method", "path"), sorted(ONLY_THE_OWNER))
def test_a_member_is_not_the_owner(group: Group, method: str, path: str) -> None:
    before = group.state()
    response = group.send(group.member.client, method, path)
    assert (response.status_code, response.json()) == (403, {"detail": "OWNER_REQUIRED"})
    assert group.state() == before


@pytest.mark.parametrize(("method", "path"), sorted(OWN_DATA))
def test_a_login_that_no_longer_counts(group: Group, method: str, path: str) -> None:
    for who in ("nobody", "logged out", "expired", "deactivated"):
        client, status = group.outsiders[who]
        assert client.request(method, path, json={"name": "x"}).status_code == status == 401, who


@pytest.mark.parametrize(("method", "path"), [r for r in ROUTES if "{document_id}" in r[1]])
def test_a_document_is_not_there_in_a_space_of_my_own(
    group: Group, new_person: NewPerson, method: str, path: str
) -> None:
    """Somebody who knows the id of a document tries it with a space they are allowed into."""
    before, stranger = group.state(), new_person()
    for person in (stranger, group.owner):
        response = group.send(person.client, method, path, space_id=person.personal_space)
        assert (response.status_code, response.json()) == (404, {"detail": "DOCUMENT_NOT_FOUND"})
    assert group.state() == before


@pytest.mark.parametrize(("method", "path"), CHANGING)
@pytest.mark.parametrize(
    "origin",
    [
        None,
        "null",
        "https://evil.example",
        "http://docmind.test",
        "https://docmind.test:8443",
        "https://docmind.test.evil.example",
        "https://sub.docmind.test",
    ],
)
def test_requests_from_other_sites_are_refused(
    new_person: NewPerson, method: str, path: str, origin: str | None
) -> None:
    person = new_person()
    del person.client.headers["Origin"]
    headers = {} if origin is None else {"Origin": origin}
    response = person.client.request(method, fill(path), headers=headers)
    assert response.status_code == 403
    assert response.json() == {"detail": "ORIGIN_NOT_ALLOWED"}


def test_two_origins_are_refused(new_person: NewPerson) -> None:
    client = new_person().client
    del client.headers["Origin"]
    response = client.request(
        "POST", "/auth/logout", headers=[("Origin", PUBLIC_URL), ("Origin", "https://evil.example")]
    )
    assert response.status_code == 403


def test_reading_needs_no_origin(new_person: NewPerson) -> None:
    client = new_person().client
    del client.headers["Origin"]
    assert client.get("/me").status_code == 200


@pytest.mark.parametrize("method", ["GET", "POST", "PATCH"])
@pytest.mark.parametrize(
    "path",
    ["/docs", "/redoc", "/openapi.json", "/users/me", "/auth/forgot-password"],
)
def test_routes_that_must_not_exist(new_person: NewPerson, method: str, path: str) -> None:
    assert new_person(admin=True).client.request(method, path).status_code == 404
