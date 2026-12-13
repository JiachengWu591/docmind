"""Rules for every endpoint, checked on the list of routes the app really has.

A new endpoint is covered as soon as it exists: it must refuse callers who are not logged in,
and answer 404 to everyone outside the space. An endpoint that fits neither PUBLIC nor OWN_DATA
must have `{space_id}` in its path, otherwise test_every_route_is_classified fails.
"""

import uuid

import pytest
from fastapi import APIRouter, FastAPI, WebSocket
from fastapi.routing import APIRoute, iter_route_contexts

from app.auth import COOKIE_NAME
from app.main import create_app
from tests.conftest import PUBLIC_URL, NewPerson, make_settings, new_client

# Work without login.
PUBLIC = {
    ("GET", "/health"),
    ("POST", "/auth/login"),
    ("POST", "/auth/reset-password"),
}
# Need login, and only ever touch what belongs to the caller. Adding a route here is a claim that
# no other person's data can be reached through it, so look twice.
OWN_DATA = {
    ("POST", "/auth/logout"),
    ("GET", "/me"),
    ("GET", "/spaces"),
    ("POST", "/spaces"),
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
    return {r for r in routes - PUBLIC - OWN_DATA if not r[1].startswith("/spaces/{space_id}")}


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
    assert routes >= PUBLIC | OWN_DATA, "a listed route no longer exists"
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
    ["/docs", "/redoc", "/openapi.json", "/users/me", "/auth/register", "/auth/forgot-password"],
)
def test_routes_that_must_not_exist(new_person: NewPerson, method: str, path: str) -> None:
    assert new_person(admin=True).client.request(method, path).status_code == 404
