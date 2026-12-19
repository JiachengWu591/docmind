"""The queue and the worker, with a parser that only pretends (no models needed)."""

import asyncio
import itertools
import logging
import os
import threading
import time
import uuid
from collections.abc import Callable, Coroutine, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from sqlalchemy import NullPool, delete, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.config import Settings
from app.geometry import Region
from app.models import Chunk, ChunkEmbedding, Document, DocumentPage, PageProblem
from app.passages import passage
from app.storage import Storage
from ingest.blocks import Block, BlockKind, Parsed, ParsedPage
from ingest.convert import PageSize
from ingest.pipeline import Pipeline
from ingest.queue import Job, Queue
from ingest.worker import Worker
from retrieval.client import ModelsFailed, ModelsUnavailable
from tests.conftest import InSession, NewPerson, Person
from tests.fake_models import FakeModels, fake_embedding
from tests.files import SLIDE, Page, make_image, make_pdf

PRIVATE_TEXT = "words from the document"


@dataclass
class FakeParser:
    """One paragraph per page. `failing` pages are not read; `during` runs in the middle."""

    failing: frozenset[int] = frozenset()
    during: Callable[[], None] = lambda: None
    error: Exception | None = None

    def parse(self, pdf: Path, sizes: Sequence[PageSize], is_image: bool) -> Parsed:
        assert pdf.read_bytes().startswith(b"%PDF")
        self.during()
        if self.error:
            raise self.error
        pages, blocks = [], []
        for number, size in enumerate(sizes, start=1):
            failed = number in self.failing
            problems = frozenset({PageProblem.PARSE_FAILED} if failed else ())
            pages.append(ParsedPage(number, size.width, size.height, is_image, problems))
            if not failed:
                region = Region(page=number, x0=10, y0=10, x1=20, y1=20)
                blocks.append(Block(BlockKind.PARAGRAPH, f"{PRIVATE_TEXT} {number}", (region,)))
        return Parsed(tuple(pages), tuple(blocks))


@dataclass
class Bench:
    """Runs async code against the queue and workers of one test."""

    url: Any
    storage: Storage
    models: FakeModels = field(default_factory=FakeModels)
    aborted: list[int] = field(default_factory=list)

    @contextmanager
    def queue(self) -> Iterator[Queue]:
        engine = create_async_engine(self.url, poolclass=NullPool)
        yield Queue(async_sessionmaker(engine, expire_on_commit=False))

    def worker(self, queue: Queue, parser: FakeParser, max_pages: int = 10) -> Worker:
        return Worker(
            queue=queue,
            storage=self.storage,
            pipeline=Pipeline(parser, None, "no-soffice-in-unit-tests", max_pages),
            models=self.models,
            max_seconds=30,
            abort=self.aborted.append,
        )

    def work(self, parser: FakeParser | None = None, **options: int) -> bool:
        """Let a worker take and finish one document."""
        with self.queue() as queue:
            return self.run(self.worker(queue, parser or FakeParser(), **options).work_once())

    def run[T](self, coroutine: Coroutine[Any, Any, T]) -> T:
        return asyncio.run(coroutine)


@pytest.fixture
def bench(app: FastAPI, settings: Settings) -> Bench:
    return Bench(settings.sqlalchemy_url, app.state.storage)


def upload(person: Person, content: bytes, name: str = "lecture.pdf") -> str:
    response = person.upload(person.personal_space, content, name)
    assert response.status_code == 201, response.text
    return str(response.json()["id"])


def details(person: Person, document_id: str) -> Any:
    path = f"/spaces/{person.personal_space}/documents/{document_id}"
    return person.client.get(path).json()


def outcome(person: Person, document_id: str) -> tuple[str, str | None]:
    document = details(person, document_id)
    return document["status"], document["failure"]


def leftovers(storage: Storage) -> list[Path]:
    return list(storage.incoming.iterdir())


def test_a_pdf_is_ingested(new_person: NewPerson, bench: Bench, in_session: InSession) -> None:
    person = new_person()
    assert bench.work() is False  # nothing to do
    document_id = upload(person, make_pdf(Page(), Page(size=(300, 200))))
    assert bench.work() is True
    document = details(person, document_id)
    assert (document["status"], document["pages"]) == ("done", 2)
    assert document["finished_at"] is not None
    assert [(p["page"], p["width"], p["height"], p["status"]) for p in document["page_list"]] == [
        (1, 595, 842, "ok"),
        (2, 300, 200, "ok"),
    ]
    chunks = in_session(lambda s: s.scalars(select(Chunk).order_by(Chunk.ordinal)))
    first, second = chunks.all()  # type: ignore[attr-defined]
    assert first.text == f"{PRIVATE_TEXT} 1"
    assert str(first.space_id) == person.personal_space
    assert second.regions == [{"page": 2, "x0": 10, "y0": 10, "x1": 20, "y1": 20}]
    assert bench.work() is False
    assert leftovers(bench.storage) == []


class FigureParser(FakeParser):
    """A picture with a caption on every page."""

    def parse(self, pdf: Path, sizes: Sequence[PageSize], is_image: bool) -> Parsed:
        parsed = super().parse(pdf, sizes, is_image)
        region = Region(page=1, x0=0, y0=0, x1=500, y1=500)
        return replace(parsed, blocks=(Block(BlockKind.FIGURE, "axis", (region,), "Figure 1"),))


class FakeDescriber:
    def describe(self, png: bytes, caption: str) -> str:
        return "Made up by a model."


def test_a_generated_description_is_stored_apart_from_the_text(
    new_person: NewPerson, bench: Bench, in_session: InSession
) -> None:
    person = new_person()
    places = []
    for describer, expected in ((None, None), (FakeDescriber(), "Made up by a model.")):
        document_id = upload(person, make_pdf(Page()))
        with bench.queue() as queue:
            worker = bench.worker(queue, FigureParser())
            worker.pipeline = replace(worker.pipeline, describer=describer)
            assert bench.run(worker.work_once()) is True
        query = select(Chunk).where(Chunk.document_id == uuid.UUID(document_id))
        chunk: Any = in_session(lambda s, q=query: s.scalar(q))  # type: ignore[misc]
        assert (chunk.text, chunk.description) == ("Figure 1\naxis", expected)
        places.append(chunk.regions)
    assert places[0] == places[1], "the citation points to the picture either way"


def test_only_figures_can_have_a_description(
    new_person: NewPerson, bench: Bench, in_session: InSession
) -> None:
    upload(new_person(), make_pdf(Page()))
    bench.work()
    with pytest.raises(IntegrityError, match="only_figures_described"):
        in_session(lambda s: s.execute(update(Chunk).values(description="x")))


def test_the_converted_pdf_is_kept_next_to_the_original(
    new_person: NewPerson, bench: Bench
) -> None:
    person = new_person()
    document_id = upload(person, make_image(size=(900, 600)))
    bench.work()
    assert outcome(person, document_id) == ("done", None)
    folder = bench.storage.documents / document_id
    assert sorted(path.name for path in folder.iterdir()) == ["converted.pdf", "original.png"]
    assert leftovers(bench.storage) == []


def test_pages_that_fail_are_marked(new_person: NewPerson, bench: Bench) -> None:
    person = new_person()
    document_id = upload(person, make_pdf(Page(), Page(), Page()))
    bench.work(FakeParser(failing=frozenset({2})))
    document = details(person, document_id)
    assert (document["status"], document["pages_with_problems"]) == ("done", 1)
    assert [p["status"] for p in document["page_list"]] == ["ok", "failed", "ok"]
    assert document["page_list"][1]["problems"] == ["parse_failed"]


@pytest.mark.parametrize(
    ("content", "parser", "reason"),
    [
        (b"%PDF-1.7 and then nothing useful", FakeParser(), "damaged"),
        (make_image("JPEG")[:200], FakeParser(), "damaged"),
        (make_pdf(*[Page()] * 11), FakeParser(), "too_many_pages"),
        (make_pdf(Page(), Page()), FakeParser(failing=frozenset({1, 2})), "no_page_readable"),
        (make_pdf(Page()), FakeParser(error=ValueError(PRIVATE_TEXT)), "internal"),
    ],
)
def test_documents_that_fail_say_why(
    new_person: NewPerson,
    bench: Bench,
    caplog: pytest.LogCaptureFixture,
    content: bytes,
    parser: FakeParser,
    reason: str,
) -> None:
    caplog.set_level(logging.INFO)
    person = new_person()
    document_id = upload(person, content, "private name.pdf")
    assert bench.work(parser) is True
    assert outcome(person, document_id) == ("failed", reason)
    assert bench.work(parser) is False, "a document that failed must not come back"
    assert document_id in caplog.text
    for private in (PRIVATE_TEXT, "private name", person.email):
        assert private not in caplog.text
    assert leftovers(bench.storage) == []


def test_logs_do_not_contain_document_text(
    new_person: NewPerson, bench: Bench, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    upload(new_person(), make_pdf(Page()), "private name.pdf")
    bench.work()
    assert "done" in caplog.text
    assert PRIVATE_TEXT not in caplog.text
    assert "private name" not in caplog.text


def test_documents_are_taken_in_order_and_only_once(new_person: NewPerson, bench: Bench) -> None:
    person = new_person()
    ids = [upload(person, make_image(mark=mark), "x.png") for mark in "abc"]

    async def take_all() -> list[str | None]:
        with bench.queue() as queue:
            return [str(job.document_id) if (job := await queue.take()) else None for _ in "1234"]

    assert bench.run(take_all()) == [*ids, None]


def test_two_workers_at_once(new_person: NewPerson, bench: Bench) -> None:
    person = new_person()
    ids = {upload(person, make_image(mark=mark), "x.png") for mark in "abcdef"}

    async def race() -> list[Job | None]:
        with bench.queue() as queue:
            return await asyncio.gather(*(queue.take() for _ in range(8)))

    taken = [str(job.document_id) for job in bench.run(race()) if job]
    assert len(taken) == len(set(taken))
    assert set(taken) <= ids


def expire_lease(in_session: InSession) -> None:
    past = func.now() - timedelta(seconds=1)
    in_session(lambda s: s.execute(update(Document).values(lease_until=past)))


def test_a_document_is_taken_again_after_a_crash(
    new_person: NewPerson, bench: Bench, in_session: InSession
) -> None:
    person = new_person()
    document_id = upload(person, make_pdf(Page()))
    with bench.queue() as queue:
        crashed = bench.run(queue.take())
        assert crashed is not None
        assert bench.run(queue.take()) is None, "the lease still holds"
        expire_lease(in_session)
        assert bench.work() is True
        assert outcome(person, document_id) == ("done", None)
        # The first worker was only slow. It must not touch the document any more.
        assert bench.run(queue.renew(crashed)) is False
        pipeline = bench.worker(queue, FakeParser()).pipeline
        source = bench.storage.original(crashed.document_id, crashed.kind)
        result = pipeline.run(source, crashed.kind, source)
        vectors = [fake_embedding("late")] * len(result.chunks)
        assert bench.run(queue.finish(crashed, result, vectors, bench.storage, None)) is False
    assert in_session(lambda s: s.scalar(select(func.count()).select_from(Chunk))) == 1


def test_a_document_that_keeps_killing_the_worker_is_given_up(
    new_person: NewPerson, bench: Bench, in_session: InSession
) -> None:
    person = new_person()
    document_id = upload(person, make_pdf(Page()))
    with bench.queue() as queue:
        for _ in range(3):
            assert bench.run(queue.take()) is not None
            assert outcome(person, document_id) == ("processing", None)
            expire_lease(in_session)
        assert bench.run(queue.take()) is None
    assert outcome(person, document_id) == ("failed", "crashed")


def test_shutting_down_hands_the_document_back(new_person: NewPerson, bench: Bench) -> None:
    person = new_person()
    document_id = upload(person, make_pdf(Page()))

    async def stop_in_the_middle() -> None:
        with bench.queue() as queue:
            worker = bench.worker(queue, FakeParser())
            for _ in range(5):  # more often than MAX_ATTEMPTS: these do not count
                worker.current = await queue.take()
                assert worker.current is not None
                await worker.stop()

    bench.run(stop_in_the_middle())
    assert bench.aborted == [0] * 5
    assert outcome(person, document_id) == ("queued", None)
    bench.work()
    assert outcome(person, document_id) == ("done", None)


def test_the_lease_is_renewed_while_working(
    new_person: NewPerson, bench: Bench, in_session: InSession
) -> None:
    person = new_person()
    upload(person, make_pdf(Page()))
    renewed = threading.Event()

    async def work() -> None:
        with bench.queue() as queue:
            renew = queue.renew

            async def watched(job: Job) -> bool:
                kept = await renew(job)
                renewed.set()
                return kept

            queue.renew = watched  # type: ignore[method-assign]
            parser = FakeParser(during=lambda: None if renewed.wait(10) else pytest.fail("no"))
            worker = bench.worker(queue, parser)
            worker.renew_seconds = 0.05
            await worker.work_once()

    bench.run(work())
    assert renewed.is_set()


def test_a_document_that_takes_too_long(new_person: NewPerson, bench: Bench) -> None:
    person = new_person()
    document_id = upload(person, make_pdf(Page()))
    release = threading.Event()

    def hang() -> None:
        release.wait(10)

    async def work() -> None:
        with bench.queue() as queue:
            worker = bench.worker(queue, FakeParser(during=hang))
            worker.max_seconds = 0.1
            await worker.work_once()
            release.set()

    bench.run(work())
    assert bench.aborted == [1], "the process has to go, the hanging thread with it"
    assert outcome(person, document_id) == ("failed", "timeout")


def test_deleting_a_document_while_it_is_read(
    new_person: NewPerson, bench: Bench, in_session: InSession
) -> None:
    person = new_person()
    document_id = upload(person, make_image())
    path = f"/spaces/{person.personal_space}/documents/{document_id}"

    def delete() -> None:
        assert person.client.delete(path).status_code == 204

    bench.work(FakeParser(during=delete))
    assert person.client.get(path).status_code == 404
    for table in (Document, DocumentPage, Chunk):
        query = select(func.count()).select_from(table)
        assert in_session(lambda s, q=query: s.scalar(q)) == 0  # type: ignore[misc]
    assert list(bench.storage.documents.iterdir()) == []
    assert leftovers(bench.storage) == []


def test_deleting_waits_until_the_results_are_stored(
    new_person: NewPerson, bench: Bench, in_session: InSession
) -> None:
    """The deletion arrives while the worker is storing. Nothing may be left of either."""
    person = new_person()
    document_id = upload(person, make_pdf(Page()))
    path = f"/spaces/{person.personal_space}/documents/{document_id}"

    async def store_slowly(session: AsyncSession) -> int:
        document = await session.get_one(Document, uuid.UUID(document_id), with_for_update=True)
        deletion = asyncio.create_task(asyncio.to_thread(person.client.delete, path))
        await asyncio.sleep(0.3)
        assert not deletion.done(), "the deletion did not wait"
        session.add(
            Chunk(
                document_id=document.id,
                space_id=document.space_id,
                ordinal=0,
                kind="text",
                text="x",
                regions=[{"page": 1, "x0": 0, "y0": 0, "x1": 1, "y1": 1}],
            )
        )
        await session.commit()
        return (await deletion).status_code

    assert in_session(store_slowly) == 204
    assert in_session(lambda s: s.scalar(select(func.count()).select_from(Chunk))) == 0
    assert list(bench.storage.documents.iterdir()) == []


def test_the_sweep_deletes_only_old_leftovers(new_person: NewPerson, bench: Bench) -> None:
    person = new_person()
    document_id = upload(person, make_image())
    storage = bench.storage
    orphan, fresh = (storage.documents / str(uuid.uuid4()) for _ in range(2))
    for folder in (orphan, fresh):
        folder.mkdir()
        (folder / "original.pdf").write_bytes(b"x")
    unfinished = storage.new_incoming()
    unfinished.write_bytes(b"x")
    long_ago = 1_000_000_000
    for path in (orphan, unfinished, storage.documents / document_id):
        os.utime(path, (long_ago, long_ago))

    with bench.queue() as queue:
        bench.run(bench.worker(queue, FakeParser()).sweep())
    assert {p.name for p in storage.documents.iterdir()} == {document_id, fresh.name}
    assert leftovers(storage) == []


# --- Vectors --------------------------------------------------------------------------------------


def vectors(in_session: InSession) -> dict[str, Any]:
    """The text of every chunk and its stored vectors, None if it has none."""
    query = select(Chunk.text, ChunkEmbedding).outerjoin(ChunkEmbedding).order_by(Chunk.ordinal)
    rows: Any = in_session(lambda s: s.execute(query))
    return {text: embedding for text, embedding in rows}


def failing(error: Exception, times: int = 1_000_000) -> Callable[[], None]:
    left = itertools.repeat(error, times)

    def fail() -> None:
        for exc in left:
            raise exc

    return fail


def test_chunks_are_stored_with_their_vectors(
    new_person: NewPerson, bench: Bench, in_session: InSession
) -> None:
    upload(new_person(), make_pdf(*[Page(SLIDE)] * 20))
    assert bench.work(max_pages=20) is True
    assert [len(texts) for texts in bench.models.embedded] == [16, 4]
    stored = vectors(in_session)
    assert len(stored) == 20
    for text, vector in stored.items():
        expected = fake_embedding(text)
        assert vector.sparse.indices() == sorted(expected.sparse)
        assert list(vector.dense) == pytest.approx(expected.dense, abs=1e-6)


def test_vectors_are_made_from_what_a_model_gets_to_read(
    new_person: NewPerson, bench: Bench
) -> None:
    upload(new_person(), make_pdf(Page()))
    with bench.queue() as queue:
        worker = bench.worker(queue, FigureParser())
        worker.pipeline = replace(worker.pipeline, describer=FakeDescriber())
        bench.run(worker.work_once())
    labelled = passage(None, "Figure 1\naxis", "Made up by a model.")
    assert bench.models.embedded == [[labelled]]


def test_the_model_service_may_restart_in_between(
    new_person: NewPerson, bench: Bench, in_session: InSession
) -> None:
    person = new_person()
    document_id = upload(person, make_pdf(Page()))
    bench.models.before = failing(ModelsUnavailable("ConnectError"), times=2)
    with bench.queue() as queue:
        worker = bench.worker(queue, FakeParser())
        worker.retry_seconds = 0
        bench.run(worker.work_once())
    assert outcome(person, document_id) == ("done", None)
    assert None not in vectors(in_session).values()


def test_no_document_is_done_without_vectors(
    new_person: NewPerson, bench: Bench, in_session: InSession
) -> None:
    """The service dies of it every time: started over, and given up in the end."""
    person = new_person()
    document_id = upload(person, make_pdf(Page()))
    bench.models.before = failing(ModelsUnavailable("ReadError"))
    with bench.queue() as queue:
        worker = bench.worker(queue, FakeParser())
        worker.patience_seconds = worker.retry_seconds = 0
        for _ in range(3):
            assert outcome(person, document_id) == ("queued", None)
            assert bench.run(worker.work_once()) is True
        assert bench.run(worker.work_once()) is False
    assert outcome(person, document_id) == ("failed", "crashed")
    assert vectors(in_session) == {}


def test_the_model_service_cannot_do_it(
    new_person: NewPerson, bench: Bench, in_session: InSession
) -> None:
    person = new_person()
    document_id = upload(person, make_pdf(Page()))
    bench.models.before = failing(ModelsFailed("/embed: HTTP 500"))
    bench.work()
    assert outcome(person, document_id) == ("failed", "internal")
    assert vectors(in_session) == {}


def test_a_chunk_the_model_cannot_read_to_its_end_is_logged(
    new_person: NewPerson, bench: Bench, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO)
    document_id = upload(new_person(), make_pdf(Page()))
    bench.models.cut_off = 1
    bench.work()
    assert f"{document_id}: 1 chunks too long for the model, cut off" in caplog.messages


def forget_vectors(in_session: InSession) -> None:
    """As if the documents had been read before there were any (P2)."""
    in_session(lambda s: s.execute(delete(ChunkEmbedding)))


def test_older_documents_get_their_vectors(
    new_person: NewPerson, bench: Bench, in_session: InSession
) -> None:
    person = new_person()
    for pages in (20, 3):
        upload(person, make_pdf(*[Page(SLIDE)] * pages))
        bench.work(max_pages=20)
    before = vectors(in_session)
    forget_vectors(in_session)
    newest = upload(person, make_image())
    bench.models.embedded.clear()
    with bench.queue() as queue:
        worker = bench.worker(queue, FakeParser())
        assert bench.run(worker.work_once()) is True
        assert outcome(person, newest) == ("done", None), "a new document does not wait for them"
        bench.models.embedded.clear()
        while bench.run(worker.work_once()):
            pass
    # A few at a time, and never two documents together.
    assert sorted(len(texts) for texts in bench.models.embedded) == [3, 4, 16]
    after = vectors(in_session)
    assert after.keys() == before.keys()
    for text, vector in before.items():
        assert list(after[text].dense) == list(vector.dense)
        assert after[text].sparse == vector.sparse


def test_two_workers_make_the_same_vectors(
    new_person: NewPerson, bench: Bench, in_session: InSession
) -> None:
    upload(new_person(), make_pdf(Page()))
    bench.work()
    forget_vectors(in_session)

    async def both() -> None:
        with bench.queue() as queue:
            unindexed = await queue.unindexed(16, set())
            assert unindexed is not None
            made = {chunk: fake_embedding(text) for chunk, text in unindexed.passages.items()}
            for _ in range(2):
                assert await queue.index(unindexed.document_id, made) is True

    bench.run(both())
    assert None not in vectors(in_session).values()


def test_an_older_document_is_deleted_in_the_meantime(
    new_person: NewPerson, bench: Bench, in_session: InSession
) -> None:
    person = new_person()
    document_id = upload(person, make_pdf(Page()))
    bench.work()
    forget_vectors(in_session)
    path = f"/spaces/{person.personal_space}/documents/{document_id}"

    def delete_it() -> None:
        assert person.client.delete(path).status_code == 204

    bench.models.before = delete_it
    assert bench.work() is True
    bench.models.before = lambda: None
    assert bench.work() is False
    assert vectors(in_session) == {}


def test_an_older_document_that_fails_does_not_block_the_others(
    new_person: NewPerson, bench: Bench, in_session: InSession
) -> None:
    person = new_person()
    for pages in (1, 2):
        upload(person, make_pdf(*[Page(SLIDE)] * pages))
        bench.work()
    forget_vectors(in_session)
    bench.models.before = failing(ModelsFailed("/embed: HTTP 500"), times=1)
    with bench.queue() as queue:
        worker = bench.worker(queue, FakeParser())
        done = 0
        while bench.run(worker.work_once()):
            done += 1
    assert done == 2
    assert len(worker.not_indexed) == 1
    missing: Any = in_session(
        lambda s: s.scalars(
            select(Chunk.document_id)
            .outerjoin(ChunkEmbedding)
            .where(ChunkEmbedding.chunk_id.is_(None))
        )
    )
    assert set(missing) == worker.not_indexed


def test_nothing_is_started_before_the_models_are_there(
    new_person: NewPerson, bench: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("ingest.worker.POLL_SECONDS", 0.01)
    person = new_person()
    document_id = upload(person, make_pdf(Page()))
    bench.models.is_ready = False

    async def wait_for(status: str) -> None:
        async with asyncio.timeout(20):
            while (await asyncio.to_thread(outcome, person, document_id))[0] != status:
                await asyncio.sleep(0.01)

    async def work() -> None:
        with bench.queue() as queue:
            running = asyncio.create_task(bench.worker(queue, FakeParser()).run())
            await asyncio.sleep(0.2)
            assert await asyncio.to_thread(outcome, person, document_id) == ("queued", None)
            bench.models.is_ready = True
            await wait_for("done")
            running.cancel()

    bench.run(work())


def test_it_shows_that_it_is_alive(new_person: NewPerson, bench: Bench, tmp_path: Path) -> None:
    """docker-compose.yml looks at this file, and `docker compose ps` says what it found."""
    upload(new_person(), make_pdf(Page()))
    alive = tmp_path / "alive"
    again = threading.Event()

    def reading() -> None:
        # The loop does not come around while a document is read, and that can take an hour.
        alive.unlink()
        for _ in range(500):
            if alive.exists():
                return again.set()
            time.sleep(0.02)

    async def work() -> None:
        with bench.queue() as queue:
            worker = bench.worker(queue, FakeParser(during=reading))
            worker.alive, worker.renew_seconds = alive, 0.05
            running = asyncio.create_task(worker.run())
            assert await asyncio.to_thread(again.wait, 15)
            running.cancel()

    bench.run(work())


def test_the_memory_is_given_back_after_a_while(
    new_person: NewPerson, bench: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The parser keeps what it has loaded for as long as the process lives."""
    monkeypatch.setattr("ingest.worker.POLL_SECONDS", 0.01)
    me = new_person()

    async def wait(worker: Worker, seconds: float) -> None:
        async with asyncio.timeout(seconds):
            await worker.run()

    with bench.queue() as queue:
        worker = bench.worker(queue, FakeParser())
        worker.rest_seconds = 0.2
        # Nothing loaded yet, so there is nothing to give back.
        with pytest.raises(TimeoutError):
            bench.run(wait(worker, 1))
        assert bench.aborted == []
        wide = make_pdf(Page(size=(900, 600)))
        first, second = upload(me, make_pdf(Page())), upload(me, wide)
        bench.run(wait(worker, 20))
    assert bench.aborted == [0]
    assert [details(me, one)["status"] for one in (first, second)] == ["done", "done"]
