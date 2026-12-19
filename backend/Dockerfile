# Two images: `api` answers requests, `worker` reads documents. The worker is much larger: it
# has the parser, PyTorch and LibreOffice. Both run as the same user, they share the uploads.
# The model service (retrieval/service.py) uses the worker's image, with another command.
FROM python:3.12-slim AS base

COPY --from=ghcr.io/astral-sh/uv:0.7.11 /uv /uvx /bin/

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_HTTP_TIMEOUT=600 \
    PYTHONUNBUFFERED=1 \
    UPLOADS_DIR=/data/uploads \
    PATH="/app/.venv/bin:$PATH"

# A new volume mounted here gets this owner.
RUN useradd --create-home --uid 1000 docmind && install -d -o docmind /data/uploads
WORKDIR /app
# Install dependencies first so they are cached separately from the code.
COPY pyproject.toml uv.lock ./
# From where the packages come, for places where this one is slow (.env.example). uv compares each
# with the checksum in uv.lock, so another address cannot bring another package.
ARG PYPI_FILES=https://files.pythonhosted.org
RUN sed -i "s#https://files.pythonhosted.org#$PYPI_FILES#" uv.lock


FROM base AS worker

# Fonts: Noto for Chinese; the others have the widths of Calibri, Cambria, Arial and Times, so
# that slides keep their layout.
ARG APT_MIRROR=deb.debian.org
RUN sed -i "s#deb.debian.org#$APT_MIRROR#" /etc/apt/sources.list.d/debian.sources \
    && apt-get update && apt-get install -y --no-install-recommends \
        libreoffice-impress \
        fonts-noto-cjk fonts-crosextra-carlito fonts-crosextra-caladea fonts-liberation \
    && rm -rf /var/lib/apt/lists/*
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-install-project --extra ingest

COPY app ./app
# Not for the worker: app.main imports it, and so do the tests that CI runs in this image.
COPY answer ./answer
COPY ingest ./ingest
COPY retrieval ./retrieval

USER docmind
# Model files are mounted at /models, see scripts/download_models.py.
CMD ["python", "-m", "ingest.worker"]


# The last stage is what a build without a target makes.
FROM base AS api

RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-install-project

COPY app ./app
COPY answer ./answer
COPY retrieval ./retrieval
COPY migrations ./migrations

USER docmind
EXPOSE 8000
# Bring the database up to date, then serve. There is one backend container, so migrations
# never run twice at the same time.
CMD ["sh", "-c", "alembic upgrade head && exec uvicorn app.main:create_app --factory --host 0.0.0.0 --port 8000"]
