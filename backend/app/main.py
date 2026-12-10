"""docmind backend entry point."""

from fastapi import FastAPI

app = FastAPI(title="docmind")


@app.get("/health")
def health() -> dict[str, str]:
    """Liveness check for monitoring.

    This is the only endpoint that does not require login, and it returns no user data.
    Every other endpoint must require login and check space ownership (CLAUDE.md).
    """
    return {"status": "ok"}
