"""Account administration on the command line."""

import io

import pytest
from fastapi import FastAPI

from app import cli
from app.config import Settings
from tests.conftest import PASSWORD, PUBLIC_URL, NewPerson, new_client


def create(
    monkeypatch: pytest.MonkeyPatch, settings: Settings, email: str, password: str, *more: str
) -> int:
    monkeypatch.setattr("sys.stdin", io.StringIO(password + "\n"))
    return cli.main(["create-user", "--password-stdin", "--email", email, *more], settings)


def test_first_account(
    app: FastAPI,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert create(monkeypatch, settings, "admin@example.com", PASSWORD, "--admin") == 0
    assert PASSWORD not in capsys.readouterr().out
    client = new_client(app)
    client.post("/auth/login", data={"username": "admin@example.com", "password": PASSWORD})
    assert client.get("/me").json()["is_admin"] is True
    assert [space["kind"] for space in client.get("/spaces").json()] == ["personal"]


@pytest.mark.parametrize(
    ("email", "password", "message"),
    [
        ("USER1@example.com", PASSWORD, "已经有账号"),
        ("new@example.com", "too short", "12 到 128"),
        ("not an address", PASSWORD, "邮箱格式不对"),
    ],
)
def test_accounts_that_cannot_be_created(
    new_person: NewPerson,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    email: str,
    password: str,
    message: str,
) -> None:
    assert new_person().email == "user1@example.com"
    assert create(monkeypatch, settings, email, password) == 1
    assert message in capsys.readouterr().err


def test_password_typed_twice(
    app: FastAPI,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    answers = iter([PASSWORD, PASSWORD + "x", PASSWORD, PASSWORD])
    monkeypatch.setattr("getpass.getpass", lambda prompt: next(answers))
    command = ["create-user", "--email", "typed@example.com"]
    assert cli.main(command, settings) == 1
    assert "不一样" in capsys.readouterr().err
    assert cli.main(command, settings) == 0


def test_reset_link(
    app: FastAPI, new_person: NewPerson, settings: Settings, capsys: pytest.CaptureFixture[str]
) -> None:
    person = new_person()
    assert cli.main(["reset-link", "--email", person.email], settings) == 0
    link, _, token = capsys.readouterr().out.splitlines()[0].partition("#token=")
    assert link == f"{PUBLIC_URL}/reset-password"
    response = new_client(app).post(
        "/auth/reset-password", json={"token": token, "password": "another long password"}
    )
    assert response.status_code == 204
    assert person.client.get("/me").status_code == 401


def test_logout(
    new_person: NewPerson, settings: Settings, capsys: pytest.CaptureFixture[str]
) -> None:
    person, other = new_person(), new_person()
    assert cli.main(["logout", "--email", person.email], settings) == 0
    assert "1 处" in capsys.readouterr().out
    assert person.client.get("/me").status_code == 401
    assert other.client.get("/me").status_code == 200


@pytest.mark.parametrize("command", ["reset-link", "logout"])
def test_unknown_account(
    app: FastAPI, settings: Settings, capsys: pytest.CaptureFixture[str], command: str
) -> None:
    assert cli.main([command, "--email", "nobody@example.com"], settings) == 1
    assert "没有这个账号" in capsys.readouterr().err
