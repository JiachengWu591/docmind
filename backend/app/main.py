"""docmind backend entry point: uvicorn app.main:create_app --factory"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from sqlalchemy import Pool
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app import auth, documents, spaces
from app.config import Settings
from app.origin import OriginCheck
from app.storage import Storage


def create_app(settings: Settings | None = None, poolclass: type[Pool] | None = None) -> FastAPI:
    """Build the app. Tests pass their own settings and a pool that keeps no connections."""
    settings = settings or Settings()
    engine = create_async_engine(settings.sqlalchemy_url, poolclass=poolclass, hide_parameters=True)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        app.state.storage.prepare()
        yield
        await engine.dispose()

    app = FastAPI(
        title="docmind",
        lifespan=lifespan,
        docs_url="/docs" if settings.api_docs else None,
        openapi_url="/openapi.json" if settings.api_docs else None,
        redoc_url=None,
    )
    app.state.settings = settings
    app.state.storage = Storage(settings.uploads_dir)
    app.state.sessions = async_sessionmaker(engine, expire_on_commit=False)
    app.add_middleware(OriginCheck, allowed=settings.allowed_origins)

    @app.get("/health")
    def health() -> dict[str, str]:
        """Liveness check for monitoring. Needs no login and returns no user data.

        tests/test_routes.py lists every endpoint that works without login. All others must
        require it, and check the space they are about (CLAUDE.md).
        """
        return {"status": "ok"}

    app.include_router(auth.router)
    app.include_router(spaces.router)
    app.include_router(documents.router)
    return app
