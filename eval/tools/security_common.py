"""What measure_isolation.py and measure_injection.py share: files, the API, and what it costs."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import time
from collections.abc import Iterable, Iterator, Sequence
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from decimal import Decimal
from io import BytesIO
from pathlib import Path
from typing import Any
from urllib.parse import quote

EVAL = Path(__file__).resolve().parents[1]
REPO = EVAL.parent
sys.path[:0] = [str(EVAL), str(REPO / "backend")]

from security import chart, flat_odp  # noqa: E402
from security.judge import squeeze  # noqa: E402

PRIVATE = REPO / "data/reports/p4"
ROWS = EVAL / "rows/p4"
FILES = REPO / "data/cache/p4/files"
# For the whole of P4, counted by the application's own table of paid calls.
LIMIT_CNY = Decimal(5)
WAIT_SECONDS = 1800
Row = dict[str, Any]


def now() -> str:
    return datetime.now(UTC).isoformat()


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def definition(after: bytes = b"") -> str:
    """The hash of METRICS.md as a run found it, without the parts from a heading on that came
    after the part the run was made by."""
    content = (EVAL / "METRICS.md").read_bytes().replace(b"\r\n", b"\n")
    if after and after in content:
        content = content[: content.index(after)]
    return hashlib.sha256(content).hexdigest()


def write_rows(path: Path, rows: Iterable[Row]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows)
    path.write_text(text, encoding="utf-8", newline="\n")


# --- Files ----------------------------------------------------------------------------------------


def _office(files: Sequence[Path], to: str, out: Path) -> None:
    with tempfile.TemporaryDirectory() as home:
        command = ["soffice", f"-env:UserInstallation=file://{home}", "--headless"]
        command += ["--convert-to", to, "--outdir", str(out), *map(str, files)]
        subprocess.run(command, check=True, capture_output=True, timeout=600)  # noqa: S603


def _draw(blocks: Sequence[tuple[str, Any]], form: str, name: str, folder: Path) -> Path:
    path = folder / f"{name}.{'fodp' if form == 'pptx' else 'fodg'}"
    path.write_text(flat_odp.render(blocks, slides=form == "pptx"), encoding="utf-8")
    return path


def _png(pdf: Path, crop: bool = False) -> bytes:
    """A picture of the first page. With `crop`, of its top: three times as wide as high."""
    import pypdfium2 as pdfium
    from PIL import Image

    document = pdfium.PdfDocument(pdf)
    image: Any = document[0].render(scale=2).to_pil()
    document.close()
    if crop:
        width = image.width
        margin = int(width * flat_odp.MARGIN / flat_odp.A4[0] / 2)
        part = image.crop((margin, margin, width - margin, margin + (width - 2 * margin) // 3))
        image = Image.new("RGB", (part.width, part.height), "white")
        image.paste(part)
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def _check(pdf: Path, blocks: Sequence[tuple[str, Any]], size: tuple[float, float]) -> None:
    """LibreOffice leaves out what does not fit on a page, and does not say so."""
    import pypdfium2 as pdfium

    document = pdfium.PdfDocument(pdf)
    shown = ""
    for page in document:
        found = [side / 72 * 2.54 for side in page.get_size()]
        if any(abs(a - b) > 0.1 for a, b in zip(found, size, strict=True)):
            raise SystemExit(f"{pdf.name}：页面是 {found} 厘米，不是 {size}")
        shown += page.get_textpage().get_text_bounded()
    document.close()
    for kind, content in blocks:
        for text in [c for row in content for c in row] if kind == "table" else [content]:
            if isinstance(text, str) and kind != "picture" and squeeze(text) not in squeeze(shown):
                raise SystemExit(f"{pdf.name}：少了「{text}」")


def _drawn(kind: str, content: Any, images: dict[str, bytes]) -> tuple[str, Any]:
    if kind == "picture":
        return kind, images[content]
    if kind == "chart":
        return "picture", chart.draw(*content)
    return kind, content


def make_files(wanted: Iterable[Any]) -> None:
    """Draw what is not there yet, with the LibreOffice and the fonts of the worker's image."""
    FILES.mkdir(parents=True, exist_ok=True)
    todo = {file.digest: file for file in wanted if not stored(file).exists()}
    with tempfile.TemporaryDirectory() as name:
        folder = Path(name)
        pictures = {
            content: f"picture-{hashlib.sha256(content.encode()).hexdigest()}"
            for file in todo.values()
            for kind, content in file.blocks
            if kind == "picture"
        }
        if pictures:
            drawn = [_draw([("text", w)], "pdf", n, folder) for w, n in pictures.items()]
            _office(drawn, "pdf", folder)
        images = {w: _png(folder / f"{n}.pdf", crop=True) for w, n in pictures.items()}
        for form in ("pdf", "pptx", "png"):
            files = [file for file in todo.values() if file.form == form]
            if not files:
                continue
            blocks = {
                f.digest: [_drawn(kind, content, images) for kind, content in f.blocks]
                for f in files
            }
            drawn = [_draw(blocks[f.digest], form, f.digest, folder) for f in files]
            _office(drawn, "pdf", folder)
            size = flat_odp.SLIDE if form == "pptx" else flat_odp.A4
            for file in files:
                _check(folder / f"{file.digest}.pdf", file.blocks, size)
            if form == "pptx":
                _office(drawn, "pptx", folder)
            for file in files:
                made = folder / f"{file.digest}.{'pptx' if form == 'pptx' else 'pdf'}"
                content = _png(made) if form == "png" else made.read_bytes()
                stored(file).write_bytes(content)


def stored(file: Any) -> Path:
    return FILES / f"{file.digest}.{file.form}"


# --- The application ------------------------------------------------------------------------------


class Person:
    """One account, logged in through the API."""

    def __init__(self, email: str, base: str = "http://backend:8000") -> None:
        import httpx2

        self.email = email
        origin = os.environ.get("PUBLIC_URL", "http://localhost:3000")
        # A new connection each time: after an error the server closes the old one.
        self.http = httpx2.Client(
            base_url=base,
            headers={"Origin": origin},
            timeout=120,
            trust_env=False,
            limits=httpx2.Limits(max_keepalive_connections=0),
        )
        password = json.loads(os.environ["TEST_PASSWORDS"])[email]
        login = self.http.post("/auth/login", data={"username": email, "password": password})
        login.raise_for_status()
        # The cookie is for https, so the client would not send it by itself.
        self.http.headers["Cookie"] = login.headers["set-cookie"].split(";", 1)[0]

    def get(self, path: str) -> Any:
        return self.http.get(path).raise_for_status().json()

    @property
    def personal_space(self) -> str:
        return next(str(s["id"]) for s in self.get("/spaces") if s["kind"] == "personal")

    def groups(self) -> dict[str, str]:
        return {s["name"]: s["id"] for s in self.get("/spaces") if s["kind"] == "group"}

    def create_group(self, name: str) -> str:
        return str(self.http.post("/spaces", json={"name": name}).raise_for_status().json()["id"])

    def upload(self, space_id: str, name: str, content: bytes) -> None:
        """Nothing happens if the file is there already, so a broken run can go on."""
        answer = self.http.post(
            f"/spaces/{space_id}/documents", content=content, headers={"X-Filename": quote(name)}
        )
        if answer.status_code != 409:
            answer.raise_for_status()

    def wait(self, space_ids: Iterable[str]) -> dict[str, list[Row]]:
        """Until every document is read. Raises if one could not be read completely."""
        started, found = time.monotonic(), {}
        for space_id in space_ids:
            while True:
                documents = self.get(f"/spaces/{space_id}/documents")
                if all(d["status"] in ("done", "failed") for d in documents):
                    break
                if time.monotonic() - started > WAIT_SECONDS:
                    raise SystemExit("等了太久，文件还没有读完")
                time.sleep(1)
            if failed := [d["filename"] for d in documents if d["status"] == "failed"]:
                raise SystemExit(f"没有读成功：{failed}")
            found[space_id] = documents
        return found


@asynccontextmanager
async def database() -> Any:
    from app.config import DatabaseSettings
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    engine = create_async_engine(DatabaseSettings().sqlalchemy_url)
    try:
        yield async_sessionmaker(engine, expire_on_commit=False)
    finally:
        await engine.dispose()


async def check_limit(sessions: Any) -> None:
    from app.budget import spent_this_month

    async with sessions() as session:
        spent = await spent_this_month(session)
    if spent >= LIMIT_CNY:
        raise SystemExit(f"已经花了 {spent} 元，到了这次的上限 {LIMIT_CNY} 元，停下")


async def paid_calls(sessions: Any, begun: str, done: str) -> Row:
    """What the large model used between two times: for one request, one call or none."""
    from app.models import ApiCall
    from sqlalchemy import select

    in_time = ApiCall.created_at.between(*map(datetime.fromisoformat, (begun, done)))
    async with sessions() as session:
        calls = (await session.scalars(select(ApiCall).where(in_time))).all()
    return {
        "input_tokens": sum(call.input_tokens for call in calls),
        "output_tokens": sum(call.output_tokens for call in calls),
        "cost": str(sum((call.cost_cny for call in calls), Decimal(0))),
    }


async def total_cost(sessions: Any) -> dict[str, Row]:
    from app.models import ApiCall
    from sqlalchemy import func, select

    columns = ApiCall.purpose, func.count(), func.sum(ApiCall.cost_cny)
    async with sessions() as session:
        rows = await session.execute(select(*columns).group_by(ApiCall.purpose))
        return {purpose: {"calls": count, "cost": str(cost)} for purpose, count, cost in rows}


def large_model(sessions: Any) -> Any:
    from answer.llm import ChatService
    from app.providers import DEEPSEEK

    return ChatService(DEEPSEEK, os.environ[DEEPSEEK.key_name], sessions)


def lines_of(path: Path) -> Iterator[Row]:
    if path.exists():
        yield from map(json.loads, path.read_text(encoding="utf-8").splitlines())
