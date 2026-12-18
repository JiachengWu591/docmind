"""Login, logout, expiry and password reset (DECISIONS D-008)."""

from datetime import timedelta
from http.cookies import SimpleCookie
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import COOKIE_NAME, DEVICE_COOKIE, UserManager
from app.config import Settings
from app.models import User, UserSession
from tests.conftest import PASSWORD, InSession, NewPerson, Person, new_client

NEW_PASSWORD = "another long password"  # noqa: S105


def log_in(client: TestClient, email: str, password: str = PASSWORD) -> int:
    response = client.post("/auth/login", data={"username": email, "password": password})
    return response.status_code


def make_reset_token(
    in_session: InSession, settings: Settings, person: Person, lifetime: int | None = None
) -> str:
    async def make(session: AsyncSession) -> str | None:
        users = UserManager(session, settings)
        if lifetime is not None:
            users.reset_password_token_lifetime_seconds = lifetime
        await users.forgot_password(await users.get(person.id))
        return users.reset_token

    token = in_session(make)
    assert isinstance(token, str)
    return token


def reset(client: TestClient, token: str, password: str = NEW_PASSWORD) -> tuple[int, object]:
    response = client.post("/auth/reset-password", json={"token": token, "password": password})
    return response.status_code, response.json()["detail"] if response.content else None


def test_login_cookie(app: FastAPI, new_person: NewPerson) -> None:
    person = new_person()
    client = new_client(app)
    response = client.post("/auth/login", data={"username": person.email, "password": PASSWORD})
    assert response.status_code == 204
    cookies: dict[str, Any] = {}
    for line in response.headers.get_list("set-cookie"):
        cookies |= SimpleCookie(line)
    cookie = cookies[COOKIE_NAME]
    assert cookie["httponly"] is True
    assert cookie["secure"] is True
    assert cookie["samesite"] == "lax"
    assert cookie["path"] == "/"
    assert cookie["domain"] == ""
    assert int(cookie["max-age"]) == timedelta(days=14).total_seconds()
    # The other one opens nothing, see test_throttle.py, but a script has no business with it.
    device = cookies[DEVICE_COOKIE]
    assert (device["httponly"], device["secure"], device["samesite"]) == (True, True, "lax")
    assert client.get("/me").json() == {
        "id": str(person.id),
        "email": person.email,
        "is_admin": False,
        "max_upload_mb": 1,
        "questions_per_day": 100,
        "questions_left": 100,
    }


def test_failed_logins_look_the_same(
    app: FastAPI, new_person: NewPerson, in_session: InSession
) -> None:
    person, inactive = new_person(), new_person()
    in_session(lambda s: s.execute(update(User).filter_by(id=inactive.id).values(is_active=False)))
    answers = []
    for email, password in [
        (person.email, "wrong password"),
        ("nobody@example.com", PASSWORD),
        (inactive.email, PASSWORD),
    ]:
        client = new_client(app)
        response = client.post("/auth/login", data={"username": email, "password": password})
        assert COOKIE_NAME not in client.cookies
        answers.append((response.status_code, response.json()))
    assert answers == [(400, {"detail": "LOGIN_BAD_CREDENTIALS"})] * 3


def test_email_case_does_not_matter(app: FastAPI, new_person: NewPerson) -> None:
    assert log_in(new_client(app), new_person().email.upper()) == 204


def test_logout_ends_this_session_at_once(app: FastAPI, new_person: NewPerson) -> None:
    person = new_person()
    other_browser = new_client(app)
    assert log_in(other_browser, person.email) == 204
    token = person.client.cookies[COOKIE_NAME]

    assert person.client.post("/auth/logout").status_code == 204
    assert COOKIE_NAME not in person.client.cookies
    person.client.cookies.set(COOKIE_NAME, token)  # someone kept a copy of the cookie
    assert person.client.get("/me").status_code == 401
    assert other_browser.get("/me").status_code == 200


@pytest.mark.parametrize(("days", "status"), [(13, 200), (15, 401)])
def test_sessions_last_14_days(
    new_person: NewPerson, in_session: InSession, days: int, status: int
) -> None:
    person = new_person()
    started = func.now() - timedelta(days=days)
    in_session(lambda s: s.execute(update(UserSession).values(created_at=started)))
    assert person.client.get("/me").status_code == status


def test_expired_sessions_are_deleted_at_the_next_login(
    app: FastAPI, new_person: NewPerson, in_session: InSession
) -> None:
    person = new_person()
    started = func.now() - timedelta(days=15)
    in_session(lambda s: s.execute(update(UserSession).values(created_at=started)))
    assert log_in(new_client(app), person.email) == 204
    assert in_session(lambda s: s.scalar(select(func.count()).select_from(UserSession))) == 1


def test_deactivating_an_account_works_at_once(
    new_person: NewPerson, in_session: InSession
) -> None:
    person = new_person()
    in_session(lambda s: s.execute(update(User).values(is_active=False)))
    assert person.client.get("/me").status_code == 401


def test_password_is_stored_with_argon2id(new_person: NewPerson, in_session: InSession) -> None:
    person = new_person()
    stored = in_session(lambda s: s.get_one(User, person.id))
    assert isinstance(stored, User)
    assert stored.hashed_password.startswith("$argon2id$")


def test_reset_link_works_once_and_logs_out_everywhere(
    app: FastAPI, new_person: NewPerson, in_session: InSession, settings: Settings
) -> None:
    person, bystander = new_person(), new_person()
    earlier, token = (make_reset_token(in_session, settings, person) for _ in range(2))
    anyone = new_client(app)

    assert reset(anyone, token) == (204, None)
    assert person.client.get("/me").status_code == 401
    assert bystander.client.get("/me").status_code == 200
    assert log_in(anyone, person.email, PASSWORD) == 400
    assert log_in(anyone, person.email, NEW_PASSWORD) == 204
    # The used link, and any other made before it, no longer work.
    for used in (token, earlier):
        assert reset(anyone, used, "yet another password") == (400, "RESET_PASSWORD_BAD_TOKEN")
    assert anyone.get("/me").status_code == 200


def test_reset_link_expires(
    app: FastAPI, new_person: NewPerson, in_session: InSession, settings: Settings
) -> None:
    person = new_person()
    assert UserManager.reset_password_token_lifetime_seconds == 24 * 3600
    token = make_reset_token(in_session, settings, person, lifetime=-1)
    assert reset(new_client(app), token) == (400, "RESET_PASSWORD_BAD_TOKEN")


def test_reset_needs_a_genuine_link(
    app: FastAPI, new_person: NewPerson, in_session: InSession, settings: Settings
) -> None:
    person = new_person()
    other_site = settings.model_copy(update={"auth_secret": SecretStr("another secret " * 4)})
    forged = make_reset_token(in_session, other_site, person)
    for token in ("", "not a token", forged):
        assert reset(new_client(app), token) == (400, "RESET_PASSWORD_BAD_TOKEN")
    assert log_in(new_client(app), person.email, PASSWORD) == 204


def test_unsuitable_new_password_does_not_use_up_the_link(
    app: FastAPI, new_person: NewPerson, in_session: InSession, settings: Settings
) -> None:
    person = new_person()
    token = make_reset_token(in_session, settings, person)
    client = new_client(app)
    for bad in ("", "elevenchars", "x" * 129, person.email.upper()):
        status, detail = reset(client, token, bad)
        assert status == 400
        assert isinstance(detail, dict)
        assert detail["code"] == "RESET_PASSWORD_INVALID_PASSWORD"
    assert person.client.get("/me").status_code == 200
    assert reset(client, token) == (204, None)
