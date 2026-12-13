FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:0.7.11 /uv /uvx /bin/

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    PYTHONUNBUFFERED=1

WORKDIR /app

# Install dependencies first so they are cached separately from the code.
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

COPY app ./app
COPY migrations ./migrations

RUN useradd --create-home --uid 1000 docmind
USER docmind

ENV PATH="/app/.venv/bin:$PATH"
EXPOSE 8000
# Bring the database up to date, then serve. There is one backend container, so migrations
# never run twice at the same time.
CMD ["sh", "-c", "alembic upgrade head && exec uvicorn app.main:create_app --factory --host 0.0.0.0 --port 8000"]
