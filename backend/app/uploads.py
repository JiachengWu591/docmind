"""Receiving a file: size limit, and what kind of file it really is."""

import hashlib
import re
import zipfile
from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path

import anyio

from app.models import FileKind

# A PPTX is a zip. One that unpacks to more than this is refused: it could fill the memory.
MAX_UNPACKED_BYTES = 1 << 30


class FileTooLarge(Exception):
    pass


class UnsupportedFile(Exception):
    pass


@dataclass(frozen=True)
class Received:
    size_bytes: int
    sha256: str


async def receive(body: AsyncIterator[bytes], path: Path, max_bytes: int) -> Received:
    """Write a request body to disk piece by piece, so that its size costs no memory."""
    size, digest = 0, hashlib.sha256()
    async with await anyio.open_file(path, "wb") as file:
        async for piece in body:
            size += len(piece)
            if size > max_bytes:
                raise FileTooLarge
            digest.update(piece)
            await file.write(piece)
    return Received(size_bytes=size, sha256=digest.hexdigest())


def detect_kind(path: Path) -> FileKind:
    """The kind of a file by its content. Its name and the browser's word do not count."""
    with path.open("rb") as file:
        start = file.read(1024)
    if b"%PDF-" in start:  # some PDFs have a few bytes of something else first
        return FileKind.PDF
    if start.startswith(b"\x89PNG\r\n\x1a\n"):
        return FileKind.PNG
    if start.startswith(b"\xff\xd8\xff"):
        return FileKind.JPEG
    if start.startswith(b"PK") and _is_pptx(path):
        return FileKind.PPTX
    raise UnsupportedFile


def _is_pptx(path: Path) -> bool:
    try:
        with zipfile.ZipFile(path) as archive:
            files = archive.infolist()
    except (zipfile.BadZipFile, NotImplementedError, OSError, ValueError):
        return False
    if sum(file.file_size for file in files) > MAX_UNPACKED_BYTES:
        return False
    return "ppt/presentation.xml" in {file.filename for file in files}


def clean_filename(name: str) -> str:
    """A name fit to be shown: no folders, no control characters, not too long."""
    name = re.sub(r"[\x00-\x1f\x7f]", "", name.replace("\\", "/").rsplit("/", 1)[-1]).strip()
    if len(name) > 255:
        stem, dot, suffix = name.rpartition(".")
        keep = 255 - len(dot + suffix)
        name = stem[:keep] + dot + suffix if stem and keep > 0 else name[:255]
    return name or "未命名"
