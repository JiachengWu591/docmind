"""The background worker: python -m ingest.worker

Takes one document at a time; parsing uses all the threads it is given. Logs ids, page counts,
times and error types, never file names or anything from the documents (PROJECT_SPEC section 7).
"""

import asyncio
import logging
import os
import signal
import tempfile
import time
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from pydantic import Field, SecretStr
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.budget import Ledger, Usage, check_budget, record_usage
from app.config import DatabaseSettings
from app.models import FailureReason, FileKind
from app.passages import passage
from app.providers import SERVICES
from app.storage import Storage
from ingest.convert import IngestError
from ingest.pipeline import Pipeline
from ingest.queue import LEASE, Job, Queue
from ingest.vision import VisionDescriber
from retrieval.client import Embedding, HttpModels, Models, ModelsFailed, ModelsUnavailable

log = logging.getLogger("docmind.worker")

POLL_SECONDS = 2.0
SWEEP_SECONDS = 3600.0
# How old something must be before the sweep takes it for a leftover. Longer than any upload.
LEFTOVER_SECONDS = 24 * 3600.0
# After reading, the parser keeps 3 GB (docs/reports/P5.md section 3.2). With nothing to do for this
# long the process ends, which is the only way to give them back, and Docker starts a new one, which
# loads the parser when a document comes. That takes about 10 seconds.
REST_SECONDS = 600.0
# Passages in one request to the model service.
EMBED_AT_ONCE = 16
# How long to wait for the model service in the middle of a document, while it restarts perhaps.
PATIENCE_SECONDS = 600.0
# Touched again and again as long as the worker does something, also while it reads for an hour.
# docker-compose.yml looks how old it is, so that `docker compose ps` can say if it hangs.
ALIVE = Path(tempfile.gettempdir()) / "docmind-worker-alive"


class WorkerSettings(DatabaseSettings):
    uploads_dir: Path = Path("../data/uploads")
    # Docling's folder, see scripts/download_models.py.
    models_dir: Path = Path("/models")
    soffice: str = "soffice"
    # As many cores as the speed was measured with (docs/reports/P3.md).
    threads: int = Field(default=4, ge=1)
    # Where the vectors come from: retrieval/service.py.
    models_url: str = "http://models:8100"
    max_pages: int = Field(default=500, ge=1)
    # Which service describes pictures, see app/providers.py. Empty: none does, and
    # pages with pictures are marked. The key belongs to that service.
    figure_service: str = ""
    docmind_deepseek_api_key: SecretStr = SecretStr("")
    docmind_dashscope_api_key: SecretStr = SecretStr("")
    # One document, all in all. 500 scanned pages take about 40 minutes.
    max_minutes: int = Field(default=120, ge=1)


@dataclass(frozen=True)
class DatabaseLedger:
    """Lets the parsing thread, which is not asynchronous, use the database of the event loop."""

    sessions: async_sessionmaker[AsyncSession]
    loop: asyncio.AbstractEventLoop

    def check(self) -> None:
        asyncio.run_coroutine_threadsafe(check_budget(self.sessions), self.loop).result(30)

    def record(self, usage: Usage) -> None:
        asyncio.run_coroutine_threadsafe(record_usage(self.sessions, usage), self.loop).result(30)


def make_describer(settings: WorkerSettings, ledger: Ledger) -> VisionDescriber | None:
    if not settings.figure_service:
        return None
    service = SERVICES[settings.figure_service]
    key: SecretStr = getattr(settings, service.key_name.lower())
    if not key.get_secret_value():
        raise ValueError(f"{service.key_name} is not set, but FIGURE_SERVICE asks for it")
    return VisionDescriber(service, key.get_secret_value(), ledger)


@dataclass
class Worker:
    queue: Queue
    storage: Storage
    pipeline: Pipeline
    models: Models
    max_seconds: float
    # Ends the process. A thread that hangs in native code cannot be stopped in any other way.
    abort: Callable[[int], None] = os._exit
    renew_seconds: float = LEASE.total_seconds() / 4
    patience_seconds: float = PATIENCE_SECONDS
    retry_seconds: float = 5.0
    rest_seconds: float = REST_SECONDS
    alive: Path | None = None
    current: Job | None = None
    # Old documents whose vectors could not be made; tried again after a restart.
    not_indexed: set[uuid.UUID] = field(default_factory=set)

    async def run(self) -> None:
        last_sweep = -SWEEP_SECONDS
        # When the last document was finished. None: not one yet.
        worked: float | None = None
        waiting = False
        while True:
            self._show_alive()
            if time.monotonic() - last_sweep >= SWEEP_SECONDS:
                last_sweep = time.monotonic()
                await self.sweep()
            # Without vectors no document can be finished, so none is started either.
            if not await self.models.ready():
                if not waiting:
                    log.warning("waiting for the model service")
                waiting = True
                await asyncio.sleep(POLL_SECONDS)
                continue
            waiting = False
            if await self.work_once():
                worked = time.monotonic()
                continue
            if worked is not None and time.monotonic() - worked >= self.rest_seconds:
                log.info("nothing to do, starting again without what the parser holds")
                return self.abort(0)
            await asyncio.sleep(POLL_SECONDS)

    async def sweep(self) -> None:
        existing = await self.queue.document_ids()
        count = await asyncio.to_thread(self.storage.sweep, existing, LEFTOVER_SECONDS)
        if count:
            log.info("deleted %d leftover files or folders", count)

    async def work_once(self) -> bool:
        """Take one document and finish it. False if there was nothing to do."""
        job = await self.queue.take()
        if job is None:
            return await self._index_some()
        self.current = job
        renewing = asyncio.create_task(self._keep(job))
        try:
            await self._ingest(job)
        finally:
            renewing.cancel()
            self.current = None
        return True

    async def _ingest(self, job: Job) -> None:
        started = time.monotonic()
        source = self.storage.original(job.document_id, job.kind)
        converted = None if job.kind is FileKind.PDF else self.storage.new_incoming()
        try:
            async with asyncio.timeout(self.max_seconds):
                result = await asyncio.to_thread(
                    self.pipeline.run, source, job.kind, converted or source
                )
                texts = [passage(c.heading, c.text, c.description) for c in result.chunks]
                embeddings = await self._embed(job.document_id, texts)
            stored = await self.queue.finish(job, result, embeddings, self.storage, converted)
        except TimeoutError:
            await self.queue.fail(job, FailureReason.TIMEOUT)
            log.error("%s: timeout, restarting the worker", job.document_id)
            self.abort(1)
        except ModelsUnavailable:
            # This attempt counts: perhaps the service dies of this very document.
            await self.queue.give_back(job, count=True)
            log.error("%s: handed back, the model service is gone", job.document_id)
        except IngestError as exc:
            await self.queue.fail(job, exc.reason)
            log.warning("%s: failed, %s", job.document_id, exc.reason.value)
        except Exception as exc:
            # A document deleted while it was read ends up here too: its file is gone.
            if await self.queue.fail(job, FailureReason.INTERNAL):
                # The type and the place, not the message, which could quote the document.
                log.error("%s: %s at %s", job.document_id, type(exc).__name__, _place(exc))
            else:
                log.info("%s: no longer wanted", job.document_id)
        else:
            log.info(
                "%s: %s, %d pages, %d chunks, %.0f s",
                job.document_id,
                "done" if stored else "no longer wanted",
                len(result.pages),
                len(result.chunks),
                time.monotonic() - started,
            )
        finally:
            if converted is not None:
                converted.unlink(missing_ok=True)

    async def _embed(self, document_id: uuid.UUID, texts: Sequence[str]) -> list[Embedding]:
        """Vectors for the passages of a document. Waits for a service that is restarting."""
        embeddings: list[Embedding] = []
        cut_off = 0
        give_up = time.monotonic() + self.patience_seconds
        while len(embeddings) < len(texts):
            start = len(embeddings)
            try:
                embedded = await self.models.embed(texts[start : start + EMBED_AT_ONCE])
            except ModelsUnavailable as exc:
                if time.monotonic() > give_up:
                    raise
                log.warning("%s: model service: %s", document_id, exc)
                await asyncio.sleep(self.retry_seconds)
                continue
            give_up = time.monotonic() + self.patience_seconds
            embeddings += embedded.embeddings
            cut_off += embedded.cut_off
        if cut_off:
            log.warning("%s: %d chunks too long for the model, cut off", document_id, cut_off)
        return embeddings

    async def _index_some(self) -> bool:
        """Make vectors for chunks that have none, from documents read before P3. A few at a
        time, so that a new document does not wait for all of them. False if there are none."""
        unindexed = await self.queue.unindexed(EMBED_AT_ONCE, self.not_indexed)
        if unindexed is None:
            return False
        document_id, passages = unindexed.document_id, unindexed.passages
        try:
            embeddings = await self._embed(document_id, list(passages.values()))
        except (ModelsUnavailable, ModelsFailed) as exc:
            self.not_indexed.add(document_id)
            log.error("%s: no vectors, %s", document_id, exc)
            return True
        await self.queue.index(document_id, dict(zip(passages, embeddings, strict=True)))
        log.info("%s: vectors for %d older chunks", document_id, len(passages))
        return True

    async def _keep(self, job: Job) -> None:
        while True:
            await asyncio.sleep(self.renew_seconds)
            self._show_alive()
            try:
                await self.queue.renew(job)
            except Exception as exc:  # the database may be restarting; the lease lasts a while
                log.warning("%s: lease not renewed, %s", job.document_id, type(exc).__name__)

    def _show_alive(self) -> None:
        if self.alive is not None:
            self.alive.touch()

    async def stop(self) -> None:
        """On SIGTERM: hand the document back and leave, the parser cannot be interrupted."""
        if self.current is not None:
            await self.queue.give_back(self.current)
            log.info("%s: handed back, shutting down", self.current.document_id)
        self.abort(0)


def _place(exc: BaseException) -> str:
    trace = exc.__traceback__
    while trace is not None and trace.tb_next is not None:
        trace = trace.tb_next
    return f"{trace.tb_frame.f_code.co_filename}:{trace.tb_lineno}" if trace else "?"


async def main() -> None:
    # Imported here: it takes seconds, and needs the `ingest` extra.
    from ingest.parser import DoclingParser

    settings = WorkerSettings()
    storage = Storage(settings.uploads_dir)
    storage.prepare()
    engine = create_async_engine(settings.sqlalchemy_url, hide_parameters=True)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    worker = Worker(
        queue=Queue(sessions),
        storage=storage,
        pipeline=Pipeline(
            parser=DoclingParser(settings.models_dir, settings.threads),
            describer=make_describer(
                settings, DatabaseLedger(sessions, asyncio.get_running_loop())
            ),
            soffice=settings.soffice,
            max_pages=settings.max_pages,
        ),
        models=HttpModels(settings.models_url.rstrip("/")),
        max_seconds=settings.max_minutes * 60,
        alive=ALIVE,
    )
    if os.name != "nt":
        loop = asyncio.get_running_loop()
        loop.add_signal_handler(signal.SIGTERM, lambda: asyncio.ensure_future(worker.stop()))
    log.info("ready")
    await worker.run()


if __name__ == "__main__":
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(levelname)s %(message)s")
    log.setLevel(logging.INFO)
    asyncio.run(main())
