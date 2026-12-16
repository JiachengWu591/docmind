"""Tests run against a real PostgreSQL: a fresh database per run, built by the migrations.

Start the server first: docker compose -f backend/compose.test.yml up -d --wait
"""

import asyncio
import itertools
import os
import shutil
import uuid
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote

import pytest
from alembic import command
from alembic.config import Config
from fastapi import FastAPI
from fastapi.testclient import TestClient
from httpx2 import Response
from pydantic import SecretStr
from sqlalchemy import NullPool, make_url, text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.auth import UserCreate, UserManager
from app.config import Settings
from app.db import Base
from app.main import create_app
from app.models import User
from app.storage import Storage

TEST_SERVER = os.environ.get(
    "TEST_DATABASE_URL", "postgresql://postgres:test-only@127.0.0.1:55432/postgres"
)
PUBLIC_URL = "https://docmind.test"
PASSWORD = "correct horse battery"  # noqa: S105

type InSession = Callable[[Callable[[AsyncSession], Awaitable[object]]], object]


def make_settings(database_url: str = TEST_SERVER, uploads_dir: Path = Path()) -> Settings:
    return Settings(
        database_url=SecretStr(database_url),
        auth_secret=SecretStr("test-secret-" * 4),
        public_url=PUBLIC_URL,
        extra_origins="",
        api_docs=False,
        uploads_dir=uploads_dir,
        max_upload_mb=1,
        # No test may reach a real service, whatever is set on this computer.
        docmind_deepseek_api_key=SecretStr(""),
        models_url="http://models.invalid",
    )


def alembic_config(database_url: str) -> Config:
    config = Config(toml_file=Path(__file__).parents[1] / "pyproject.toml")
    config.attributes["url"] = make_settings(database_url).sqlalchemy_url
    return config


async def _on_server(statement: str) -> None:
    engine = create_async_engine(
        make_settings().sqlalchemy_url, poolclass=NullPool, isolation_level="AUTOCOMMIT"
    )
    async with engine.connect() as connection:
        await connection.execute(text(statement))


@contextmanager
def _temporary_database() -> Iterator[str]:
    name = f"docmind_test_{uuid.uuid4().hex}"
    try:
        asyncio.run(_on_server(f'CREATE DATABASE "{name}"'))
    except OSError as exc:
        pytest.fail(
            f"no PostgreSQL for the tests ({type(exc).__name__}). Start it with: "
            "docker compose -f backend/compose.test.yml up -d --wait",
            pytrace=False,
        )
    try:
        yield make_url(TEST_SERVER).set(database=name).render_as_string(hide_password=False)
    finally:
        asyncio.run(_on_server(f'DROP DATABASE "{name}" WITH (FORCE)'))


@pytest.fixture
def empty_database() -> Iterator[str]:
    """A database without any tables."""
    with _temporary_database() as url:
        yield url


@pytest.fixture(scope="session")
def database_url() -> Iterator[str]:
    """The database shared by the tests of one run, with all migrations applied."""
    with _temporary_database() as url:
        command.upgrade(alembic_config(url), "head")
        yield url


@pytest.fixture(scope="session")
def settings(database_url: str, tmp_path_factory: pytest.TempPathFactory) -> Settings:
    return make_settings(database_url, tmp_path_factory.mktemp("uploads"))


@pytest.fixture(scope="session")
def shared_app(settings: Settings) -> FastAPI:
    # No connection pool: every test client has an event loop of its own.
    return create_app(settings, poolclass=NullPool)


@pytest.fixture
def in_session(settings: Settings) -> InSession:
    """Run an async function with a database session, outside the API, and commit."""

    def run(work: Callable[[AsyncSession], Awaitable[object]]) -> object:
        async def call() -> object:
            engine = create_async_engine(settings.sqlalchemy_url, poolclass=NullPool)
            async with AsyncSession(engine, expire_on_commit=False) as session:
                result = await work(session)
                await session.commit()
                return result

        return asyncio.run(call())

    return run


@pytest.fixture
def app(shared_app: FastAPI, in_session: InSession) -> FastAPI:
    """The app on an empty database, with an empty uploads folder."""
    tables = ", ".join(f'"{table.name}"' for table in Base.metadata.sorted_tables)
    in_session(lambda session: session.execute(text(f"TRUNCATE {tables}")))
    storage: Storage = shared_app.state.storage
    for folder in (storage.documents, storage.incoming):
        shutil.rmtree(folder, ignore_errors=True)
    storage.prepare()
    return shared_app


def new_client(app: FastAPI) -> TestClient:
    """A browser on the docmind site: https, and `Origin` on every request."""
    return TestClient(app, base_url=PUBLIC_URL, headers={"Origin": PUBLIC_URL})


@dataclass(frozen=True)
class Person:
    """An account and a browser logged in to it."""

    id: uuid.UUID
    email: str
    client: TestClient

    @property
    def personal_space(self) -> str:
        spaces = self.client.get("/spaces").json()
        return str(next(space["id"] for space in spaces if space["kind"] == "personal"))

    def create_group(self, *members: "Person") -> str:
        space_id = str(self.client.post("/spaces", json={"name": "小组"}).json()["id"])
        for member in members:
            added = self.client.post(f"/spaces/{space_id}/members", json={"email": member.email})
            assert added.status_code == 201, added.text
        return space_id

    def upload(self, space_id: str, content: bytes, name: str = "lecture.pdf") -> Response:
        return self.client.post(
            f"/spaces/{space_id}/documents",
            content=content,
            headers={"X-Filename": quote(name), "Content-Type": "application/octet-stream"},
        )


type NewPerson = Callable[..., Person]


@pytest.fixture
def new_person(app: FastAPI, settings: Settings, in_session: InSession) -> NewPerson:
    numbers = itertools.count(1)

    def create(admin: bool = False) -> Person:
        email = f"user{next(numbers)}@example.com"

        async def register(session: AsyncSession) -> User:
            return await UserManager(session, settings).create(
                UserCreate(email=email, password=PASSWORD, is_superuser=admin)
            )

        user = in_session(register)
        assert isinstance(user, User)
        client = new_client(app)
        login = client.post("/auth/login", data={"username": email, "password": PASSWORD})
        assert login.status_code == 204, login.text
        return Person(id=user.id, email=email, client=client)

    return create
