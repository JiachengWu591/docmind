import asyncio

from alembic import command
from sqlalchemy import NullPool, inspect
from sqlalchemy.ext.asyncio import create_async_engine

from app.db import Base
from tests.conftest import alembic_config, make_settings


def tables(database_url: str) -> set[str]:
    async def read() -> set[str]:
        engine = create_async_engine(make_settings(database_url).sqlalchemy_url, poolclass=NullPool)
        async with engine.connect() as connection:
            return set(await connection.run_sync(lambda c: inspect(c).get_table_names()))

    return asyncio.run(read())


def test_migrations_build_what_the_models_describe(database_url: str) -> None:
    command.check(alembic_config(database_url))  # raises if a migration is missing
    assert tables(database_url) == set(Base.metadata.tables) | {"alembic_version"}


def test_migrations_can_be_undone(empty_database: str) -> None:
    config = alembic_config(empty_database)
    command.upgrade(config, "head")
    command.downgrade(config, "base")
    assert tables(empty_database) == {"alembic_version"}
    command.upgrade(config, "head")
