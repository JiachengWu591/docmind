"""Guessing passwords, and not being locked out by somebody else who does (app/throttle.py)."""

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from fastapi_users import BaseUserManager
from httpx2 import Response
from sqlalchemy import NullPool, func, select, text, update

from app.auth import COOKIE_NAME, DEVICE_COOKIE
from app.config import Settings
from app.main import create_app
from app.models import Attempts, KnownDevice, User
from app.throttle import FORGOTTEN_AFTER, FREE
from tests.conftest import PASSWORD, InSession, NewPerson, new_client
from tests.test_auth import NEW_PASSWORD, make_reset_token

WRONG = "not the password"


def log_in(client: TestClient, email: str, password: str = WRONG) -> Response:
    return client.post("/auth/login", data={"username": email, "password": password})


def wait_is_over(in_session: InSession) -> None:
    before = update(Attempts).values(blocked_until=func.now() - timedelta(seconds=1))
    in_session(lambda s: s.execute(before))


def count(in_session: InSession, table: Any) -> int:
    number: Any = in_session(lambda s: s.scalar(select(func.count()).select_from(table)))
    return int(number)


def test_after_a_few_wrong_ones_even_the_right_one_has_to_wait(
    app: FastAPI, new_person: NewPerson, in_session: InSession
) -> None:
    person, stranger = new_person(), new_client(app)
    for _ in range(FREE):
        response = log_in(stranger, person.email)
        assert (response.status_code, response.json()) == (400, {"detail": "LOGIN_BAD_CREDENTIALS"})
    refused = log_in(stranger, person.email, PASSWORD)
    assert refused.status_code == 429
    detail = refused.json()["detail"]
    assert detail["code"] == "TOO_MANY_ATTEMPTS" and 55 <= detail["seconds"] <= 60
    assert refused.headers["Retry-After"] == str(detail["seconds"])
    assert "set-cookie" not in refused.headers
    # From any other strange browser too, and in whatever letters.
    assert log_in(new_client(app), person.email.upper(), PASSWORD).status_code == 429
    # Whoever is logged in stays logged in.
    assert person.client.get("/me").status_code == 200
    wait_is_over(in_session)
    assert log_in(stranger, person.email, PASSWORD).status_code == 204
    assert log_in(new_client(app), person.email).status_code == 400, "and counts from zero again"


def test_while_one_has_to_wait_the_password_is_not_looked_at(
    app: FastAPI, new_person: NewPerson, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Looking at it is slow on purpose, so a flood of guesses would keep the server busy."""
    looked: list[str] = []
    check = BaseUserManager.authenticate

    async def watched(self: Any, credentials: Any) -> Any:
        looked.append(credentials.password)
        return await check(self, credentials)

    monkeypatch.setattr(BaseUserManager, "authenticate", watched)
    person, stranger = new_person(), new_client(app)
    looked.clear()
    for number in range(FREE + 3):
        log_in(stranger, person.email, f"guess {number}")
    assert looked == [f"guess {number}" for number in range(FREE)]


def test_unusual_letters_are_no_new_set_of_guesses(
    app: FastAPI, new_person: NewPerson, in_session: InSession
) -> None:
    """Postgres makes an `i` of the dotted capital one and finds the account. Python does not."""
    person = new_person()
    in_session(lambda s: s.execute(update(User).filter_by(id=person.id).values(email="vi@b.org")))
    assert log_in(new_client(app), "v\u0130@b.org", PASSWORD).status_code == 204
    for address in ("vi@b.org", "ni@b.org"):  # with an account, and without one
        tries = [address, address.upper(), address.replace("i", "\u0130"), address, address]
        assert [log_in(new_client(app), a).status_code for a in tries] == [400] * FREE
        for address in tries[:3]:
            assert log_in(new_client(app), address).status_code == 429


def test_an_address_without_an_account_looks_the_same(app: FastAPI, new_person: NewPerson) -> None:
    """Or the limit would tell who has an account."""
    answers = []
    for email in (new_person().email, "nobody@example.com"):
        client = new_client(app)
        found = [log_in(client, email) for _ in range(FREE + 1)]
        codes = [response.status_code for response in found]
        refused = found[-1].json()["detail"] | {"seconds": 60}
        answers.append((codes, refused, sorted(found[-1].headers)))
    assert answers[0] == answers[1]
    assert answers[0][0] == [400] * FREE + [429]


def test_each_wrong_one_doubles_the_wait_up_to_a_quarter_of_an_hour(
    app: FastAPI, new_person: NewPerson, in_session: InSession
) -> None:
    email, client = new_person().email, new_client(app)
    for _ in range(FREE - 1):
        log_in(client, email)
    minutes = []
    for _ in range(7):
        assert log_in(client, email).status_code == 400
        refused = log_in(client, email)
        # Trying again and again does not make it longer.
        assert log_in(client, email).json()["detail"]["seconds"] <= 15 * 60
        minutes.append(round(refused.json()["detail"]["seconds"] / 60))
        wait_is_over(in_session)
    assert minutes == [1, 2, 4, 8, 15, 15, 15]


def test_a_restart_forgets_nothing(app: FastAPI, new_person: NewPerson, settings: Settings) -> None:
    email, client = new_person().email, new_client(app)
    for _ in range(FREE):
        log_in(client, email)
    again = new_client(create_app(settings, poolclass=NullPool))
    assert log_in(again, email, PASSWORD).status_code == 429


def test_many_at_the_same_moment_are_no_way_around_it(app: FastAPI, new_person: NewPerson) -> None:
    email = new_person().email
    with ThreadPoolExecutor(15) as pool:
        codes = sorted(pool.map(lambda _: log_in(new_client(app), email).status_code, range(30)))
    assert codes == [400] * FREE + [429] * (30 - FREE)


def test_a_day_later_it_starts_from_zero(
    app: FastAPI, new_person: NewPerson, in_session: InSession
) -> None:
    email, client = new_person().email, new_client(app)
    for _ in range(FREE):
        log_in(client, email)
    long_ago = func.now() - FORGOTTEN_AFTER - timedelta(minutes=1)
    in_session(lambda s: s.execute(update(Attempts).values(updated_at=long_ago)))
    for _ in range(FREE):
        assert log_in(client, email).status_code == 400
    assert log_in(client, email).status_code == 429
    # What others did long ago is cleared away.
    in_session(lambda s: s.execute(update(Attempts).values(updated_at=long_ago)))
    log_in(client, "somebody.else@example.com")
    assert count(in_session, Attempts) == 1


# --- Nobody locks anybody else out ----------------------------------------------------------------


def test_my_own_browser_still_gets_in(app: FastAPI, new_person: NewPerson) -> None:
    """Somebody guesses wrong all the time, on purpose. My browser has been here before."""
    me, stranger = new_person(), new_client(app)
    for _ in range(FREE + 3):
        log_in(stranger, me.email)
    assert log_in(stranger, me.email, PASSWORD).status_code == 429
    assert me.client.post("/auth/logout").status_code == 204
    assert log_in(me.client, me.email, PASSWORD).status_code == 204
    assert log_in(stranger, me.email, PASSWORD).status_code == 429, "that helps nobody else"


def test_my_own_browser_has_its_own_limit(app: FastAPI, new_person: NewPerson) -> None:
    """A browser in a library that I forgot to clear is worth a few guesses, not all of them."""
    me = new_person()
    for _ in range(FREE):
        assert log_in(me.client, me.email).status_code == 400
    assert log_in(me.client, me.email, PASSWORD).status_code == 429
    assert log_in(new_client(app), me.email, PASSWORD).status_code == 204, "others are not affected"


def test_a_browser_of_somebody_else_counts_for_nothing(app: FastAPI, new_person: NewPerson) -> None:
    me, other = new_person(), new_person()
    made_up = new_client(app)
    made_up.cookies.set(DEVICE_COOKIE, "made-up")
    for _ in range(FREE):
        log_in(new_client(app), me.email)
    # Not one guess more for either of them. Everybody can have many browsers like `other`.
    codes = [log_in(c, me.email).status_code for c in (other.client, made_up)]
    assert codes == [429, 429]


def test_a_number_that_the_browser_brings_along_is_not_taken(
    app: FastAPI, new_person: NewPerson, in_session: InSession
) -> None:
    """Somebody could have put it there, to know one that counts for my account."""
    me, browser = new_person(), new_client(app)
    browser.cookies.set(DEVICE_COOKIE, "planted")
    assert log_in(browser, me.email, PASSWORD).status_code == 204
    values = [cookie.value for cookie in browser.cookies.jar if cookie.name == DEVICE_COOKIE]
    assert any(value != "planted" for value in values)
    other = new_client(app)
    other.cookies.set(DEVICE_COOKIE, "planted")
    for _ in range(FREE):
        log_in(other, me.email)
    assert log_in(other, me.email, PASSWORD).status_code == 429
    assert log_in(me.client, me.email, PASSWORD).status_code == 204


def test_two_people_at_one_computer(
    app: FastAPI, new_person: NewPerson, in_session: InSession
) -> None:
    first, second = new_person(), new_person()
    before = count(in_session, KnownDevice)
    assert log_in(first.client, second.email, PASSWORD).status_code == 204
    assert count(in_session, KnownDevice) == before + 1
    for person in (first, second):
        for _ in range(FREE):
            log_in(new_client(app), person.email)
        assert log_in(first.client, person.email, PASSWORD).status_code == 204


def test_a_new_password_by_link_gets_me_in(
    app: FastAPI, new_person: NewPerson, in_session: InSession, settings: Settings
) -> None:
    """From a browser that was never here, while somebody keeps guessing. And whoever had the
    old password has no browser that counts any more."""
    me, stranger, new_browser = new_person(), new_client(app), new_client(app)
    for _ in range(FREE):
        log_in(stranger, me.email)
    body = {"token": make_reset_token(in_session, settings, me), "password": NEW_PASSWORD}
    assert new_browser.post("/auth/reset-password", json=body).status_code == 204
    assert COOKIE_NAME not in new_browser.cookies, "the link is no login"
    assert log_in(new_browser, me.email, NEW_PASSWORD).status_code == 204
    assert log_in(stranger, me.email, NEW_PASSWORD).status_code == 429
    assert log_in(me.client, me.email, NEW_PASSWORD).status_code == 429, "the browser of before"


# --- Links for a new password ---------------------------------------------------------------------


@pytest.mark.parametrize("genuine", [True, False])
def test_a_link_cannot_be_tried_for_ever(
    app: FastAPI,
    new_person: NewPerson,
    in_session: InSession,
    settings: Settings,
    genuine: bool,
) -> None:
    me, other, client = new_person(), new_person(), new_client(app)
    token = make_reset_token(in_session, settings, me) if genuine else "not a token"

    def reset(which: str, password: str) -> int:
        body = {"token": which, "password": password}
        return client.post("/auth/reset-password", json=body).status_code

    assert [reset(token, "short") for _ in range(FREE + 1)] == [400] * FREE + [429]
    assert reset(token, NEW_PASSWORD) == 429
    # Only this link.
    assert reset(make_reset_token(in_session, settings, other), NEW_PASSWORD) == 204


# --- What is stored -------------------------------------------------------------------------------


def test_neither_addresses_nor_secrets_are_stored(
    app: FastAPI, new_person: NewPerson, in_session: InSession
) -> None:
    me = new_person()
    log_in(new_client(app), me.email)
    log_in(new_client(app), "typed.wrong@example.com")
    tables: Any = in_session(
        lambda s: s.scalar(
            text(
                "SELECT (SELECT string_agg(a::text, ' ') FROM attempts a) || "
                "(SELECT string_agg(k::text, ' ') FROM known_devices k)"
            )
        )
    )
    device = me.client.cookies[DEVICE_COOKIE]
    for secret in (me.email, "typed.wrong", "example.com", device):
        assert secret not in tables
