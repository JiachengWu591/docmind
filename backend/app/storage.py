"""The files of a document, on the server's own disk. Nothing here is ever committed to git.

    <root>/documents/<document id>/original.pptx    what was uploaded
    <root>/documents/<document id>/converted.pdf    made from it, for PPTX and images
    <root>/incoming/                                uploads and conversions not finished yet

Everything made from a document's file belongs into its folder: deleting the folder deletes it
all. Names come from ids, never from the uploaded file name.
"""

import logging
import shutil
import time
import uuid
from collections.abc import Collection
from pathlib import Path

from app.models import FileKind

log = logging.getLogger(__name__)


class Storage:
    def __init__(self, root: Path) -> None:
        self.documents = root / "documents"
        self.incoming = root / "incoming"

    def prepare(self) -> None:
        for folder in (self.documents, self.incoming):
            folder.mkdir(parents=True, exist_ok=True)

    def original(self, document_id: uuid.UUID, kind: FileKind) -> Path:
        return self.documents / str(document_id) / f"original.{kind.value}"

    def pdf(self, document_id: uuid.UUID, kind: FileKind) -> Path:
        """The PDF that all page numbers and coordinates refer to."""
        if kind is FileKind.PDF:
            return self.original(document_id, kind)
        return self.documents / str(document_id) / "converted.pdf"

    def new_incoming(self) -> Path:
        """A path for a file or folder that is being written. Same disk, so moving is instant."""
        return self.incoming / uuid.uuid4().hex

    def keep(self, incoming: Path, destination: Path) -> None:
        destination.parent.mkdir(exist_ok=True)
        incoming.replace(destination)

    def delete(self, document_ids: Collection[uuid.UUID]) -> None:
        """Delete everything that belongs to these documents. Call it after the database commit."""
        for document_id in document_ids:
            try:
                _delete(self.documents / str(document_id))
            except OSError as exc:
                # The document is gone for everyone already; the sweep deletes the files later.
                log.error("files of %s not deleted yet: %s", document_id, type(exc).__name__)

    def sweep(self, existing: Collection[uuid.UUID], older_than_seconds: float) -> int:
        """Delete what a crash left behind: folders without a document, unfinished files.

        Recent ones are left alone, an upload may be about to use them.
        """
        names = {str(document_id) for document_id in existing}
        limit = time.time() - older_than_seconds
        leftovers = [p for p in self.documents.iterdir() if p.name not in names]
        leftovers += self.incoming.iterdir()
        old = [path for path in leftovers if path.stat().st_mtime < limit]
        for path in old:
            _delete(path)
        return len(old)


def _delete(path: Path) -> None:
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path)
    else:
        path.unlink(missing_ok=True)
