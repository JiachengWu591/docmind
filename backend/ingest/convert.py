"""Turning an uploaded file into the PDF that everything else works on (PROJECT_SPEC section 3)."""

import logging
import os
import re
import shutil
import signal
import subprocess
import sys
import zipfile
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory

import pypdfium2 as pdfium
import pypdfium2.raw as pdfium_c
from PIL import Image, ImageOps

from app.models import FailureReason, FileKind

log = logging.getLogger(__name__)

# An image becomes a page whose long side is at least as long as A4's, because the layout model
# sees pages at 72 dpi. Large photos get larger pages, so that OCR, which renders at
# OCR_DPI, still sees every pixel of them.
A4_LONG_SIDE = 842
OCR_DPI = 216
SOFFICE_TIMEOUT_SECONDS = 300

# Settings of the throwaway LibreOffice profile. Uploaded files are not trusted: no macros, and
# nothing is loaded from addresses in the file, or a PPTX could make the server call services in
# its own network. LibreOffice 26.2 loads no linked pictures of a PPTX anyway; this makes sure
# that another version or another kind of link does not either. The proxy does not exist.
_SOFFICE_SETTINGS = {
    ("/org.openoffice.Office.Common/Security/Scripting", "DisableMacrosExecution"): "true",
    ("/org.openoffice.Office.Common/Security/Scripting", "MacroSecurityLevel"): "3",
    ("/org.openoffice.Office.Common/Security/Scripting", "BlockUntrustedRefererLinks"): "true",
    ("/org.openoffice.Office.Common/Security/Scripting", "DisableActiveContent"): "true",
    ("/org.openoffice.Inet/Settings", "ooInetProxyType"): "2",
    ("/org.openoffice.Inet/Settings", "ooInetHTTPProxyName"): "127.0.0.1",
    ("/org.openoffice.Inet/Settings", "ooInetHTTPProxyPort"): "9",
    ("/org.openoffice.Inet/Settings", "ooInetHTTPSProxyName"): "127.0.0.1",
    ("/org.openoffice.Inet/Settings", "ooInetHTTPSProxyPort"): "9",
}


class IngestError(Exception):
    """The document as a whole cannot be read, and trying again would not help."""

    def __init__(self, reason: FailureReason) -> None:
        super().__init__(reason.value)
        self.reason = reason


@dataclass(frozen=True)
class PageSize:
    """The displayed size of a page in points: after its crop box and rotation."""

    width: float
    height: float


def to_pdf(source: Path, kind: FileKind, target: Path, soffice: str) -> None:
    """Write the PDF of a PPTX or an image to `target`. A PDF needs no conversion."""
    if kind is FileKind.PPTX:
        pptx_to_pdf(source, target, soffice)
    else:
        image_to_pdf(source, target)


def page_sizes(path: Path, max_pages: int) -> list[PageSize]:
    """The pages of a PDF. Raises IngestError if it cannot be read at all."""
    try:
        pdf = pdfium.PdfDocument(path)
    except pdfium.PdfiumError as exc:
        password = getattr(exc, "err_code", None) == pdfium_c.FPDF_ERR_PASSWORD
        reason = FailureReason.ENCRYPTED if password else FailureReason.DAMAGED
        raise IngestError(reason) from exc
    try:
        if len(pdf) == 0:
            raise IngestError(FailureReason.DAMAGED)
        if len(pdf) > max_pages:
            raise IngestError(FailureReason.TOO_MANY_PAGES)
        return [PageSize(*pdf.get_page_size(index)) for index in range(len(pdf))]
    finally:
        pdf.close()


def image_to_pdf(source: Path, target: Path) -> None:
    """One page that shows the image, upright, without losing any pixel."""
    try:
        with Image.open(source) as image:
            upright = ImageOps.exif_transpose(image)
            if upright.mode in ("RGBA", "LA", "PA") or "transparency" in upright.info:
                upright = upright.convert("RGBA")
                white = Image.new("RGBA", upright.size, "white")
                upright = Image.alpha_composite(white, upright)
            pixels = upright.convert("RGB")
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError) as exc:
        raise IngestError(FailureReason.DAMAGED) from exc

    long_side = max(pixels.size)
    scale = max(72 / OCR_DPI, min(1.0, A4_LONG_SIDE / long_side))
    width, height = (side * scale for side in pixels.size)
    pdf = pdfium.PdfDocument.new()
    try:
        page = pdf.new_page(width, height)
        picture = pdfium.PdfImage.new(pdf)
        picture.set_bitmap(pdfium.PdfBitmap.from_pil(pixels))
        picture.set_matrix(pdfium.PdfMatrix().scale(width, height))
        page.insert_obj(picture)
        page.gen_content()
        pdf.save(target)
    finally:
        pdf.close()


def pptx_to_pdf(source: Path, target: Path, soffice: str) -> None:
    """Convert with LibreOffice. Slide n becomes page n, hidden slides included."""
    slides = count_slides(source)
    with TemporaryDirectory(prefix="docmind-soffice-", ignore_cleanup_errors=True) as folder:
        work = Path(folder)
        shutil.copyfile(source, work / "slides.pptx")
        _write_profile(work / "profile")
        options = '{"ExportHiddenSlides":{"type":"boolean","value":"true"}}'
        command = [
            soffice,
            f"-env:UserInstallation={(work / 'profile').as_uri()}",
            "--headless",
            "--norestore",
            "--convert-to",
            f"pdf:impress_pdf_Export:{options}",
            "--outdir",
            str(work),
            str(work / "slides.pptx"),
        ]
        _run(command, SOFFICE_TIMEOUT_SECONDS)
        made = work / "slides.pdf"
        if not made.exists():
            raise IngestError(FailureReason.CONVERSION_FAILED)
        # A different number of pages would make every page number in a citation wrong.
        if len(page_sizes(made, max_pages=1 << 20)) != slides:
            log.error("PPTX conversion: the number of pages is not the number of slides")
            raise IngestError(FailureReason.CONVERSION_FAILED)
        shutil.copyfile(made, target)


def count_slides(path: Path) -> int:
    with zipfile.ZipFile(path) as archive:
        presentation = archive.read("ppt/presentation.xml")
    # A search instead of an XML parser: the file is not trusted, and only the count matters.
    return len(re.findall(rb"<(?:\w+:)?sldId\s", presentation))


def _write_profile(folder: Path) -> None:
    items = "".join(
        f'<item oor:path="{path}"><prop oor:name="{name}" oor:op="fuse">'
        f"<value>{value}</value></prop></item>\n"
        for (path, name), value in _SOFFICE_SETTINGS.items()
    )
    (folder / "user").mkdir(parents=True)
    (folder / "user" / "registrymodifications.xcu").write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<oor:items xmlns:oor="http://openoffice.org/2001/registry" '
        'xmlns:xs="http://www.w3.org/2001/XMLSchema" '
        f'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">\n{items}</oor:items>\n',
        encoding="utf-8",
    )


def _run(command: list[str], timeout: float) -> None:
    """Run a program, and end it together with its children if it takes too long."""
    # LibreOffice starts a second process that would otherwise live on after the first is killed.
    process = subprocess.Popen(  # noqa: S603 - fixed command, our own file names
        command,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    try:
        code = process.wait(timeout)
    except subprocess.TimeoutExpired as exc:
        _kill_tree(process)
        raise IngestError(FailureReason.TIMEOUT) from exc
    if code != 0:
        raise IngestError(FailureReason.CONVERSION_FAILED)


def _kill_tree(process: "subprocess.Popen[bytes]") -> None:
    if sys.platform == "win32":
        subprocess.run(  # noqa: S603
            ["taskkill", "/T", "/F", "/PID", str(process.pid)],  # noqa: S607
            capture_output=True,
            check=False,
        )
    else:
        os.killpg(process.pid, signal.SIGKILL)
    process.wait()


def image_share(page: pdfium.PdfPage) -> float:
    """How much of a page its images cover together, from 0 to 1."""
    width, height = page.get_size()
    covered = 0.0  # a scan can be stored as many strips, so add them up
    for picture in page.get_objects(filter=[pdfium_c.FPDF_PAGEOBJ_IMAGE], max_depth=3):
        left, bottom, right, top = picture.get_bounds()
        covered += (right - left) * (top - bottom)
    return min(covered / (width * height), 1.0) if width * height else 0.0
