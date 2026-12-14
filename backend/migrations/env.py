"""Alembic environment. Run from backend/: uv run alembic upgrade head"""

import asyncio
from typing import Any, Literal

from alembic import context
from fastapi_users_db_sqlalchemy.generics import GUID, TIMESTAMPAware
from pgvector.sqlalchemy import SPARSEVEC, Vector
from sqlalchemy import Connection, pool
from sqlalchemy.ext.asyncio import create_async_engine

import app.models  # noqa: F401  (registers the tables)
from app.config import DatabaseSettings
from app.db import Base

target_metadata = Base.metadata


def render_item(kind: str, item: Any, autogen: Any) -> str | Literal[False]:
    """How to write the column types of fastapi-users and pgvector in a migration."""
    if kind == "type" and isinstance(item, GUID):
        return "sa.Uuid()"
    if kind == "type" and isinstance(item, TIMESTAMPAware):
        return "sa.DateTime(timezone=True)"
    if kind == "type" and isinstance(item, Vector | SPARSEVEC):
        name = type(item).__name__
        autogen.imports.add(f"from pgvector.sqlalchemy import {name}")
        return f"{name}({item.dim})"
    return False


def run_migrations(connection: Connection) -> None:
    context.configure(
        connection=connection, target_metadata=target_metadata, render_item=render_item
    )
    with context.begin_transaction():
        context.run_migrations()


async def run_online() -> None:
    # Tests pass the address of their own database; otherwise it comes from DATABASE_URL.
    url = context.config.attributes.get("url") or DatabaseSettings().sqlalchemy_url
    engine = create_async_engine(url, poolclass=pool.NullPool)
    async with engine.connect() as connection:
        await connection.run_sync(run_migrations)
    await engine.dispose()


if context.is_offline_mode():
    raise SystemExit("offline mode is not supported; run against a database")
asyncio.run(run_online())
