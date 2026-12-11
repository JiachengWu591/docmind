"""Facts about the document files a set points to: page counts and kinds."""

from __future__ import annotations

import re
import zipfile
from pathlib import Path

import pypdfium2 as pdfium

IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"}

# kind -> (description, allowed file suffixes)
DOC_KINDS: dict[str, tuple[str, set[str]]] = {
    "text_pdf": ("文字版 PDF：论文、报告、讲义", {".pdf"}),
    "slides": ("课件：PDF 或 PPTX（PPTX 的页码就是第几张幻灯片）", {".pdf", ".pptx"}),
    "scan_pdf": ("扫描版 PDF", {".pdf"}),
    "photo": ("拍屏或拍纸的照片", IMAGE_SUFFIXES),
    "screenshot": ("截图", IMAGE_SUFFIXES),
}

_SLIDE = re.compile(r"^ppt/slides/slide\d+\.xml$")


def count_pages(path: Path) -> int:
    """Pages of a PDF, slides of a PPTX, 1 for an image."""
    suffix = path.suffix.lower()
    if suffix in IMAGE_SUFFIXES:
        return 1
    if suffix == ".pptx":
        with zipfile.ZipFile(path) as archive:
            return sum(1 for name in archive.namelist() if _SLIDE.match(name))
    if suffix == ".pdf":
        pdf = pdfium.PdfDocument(path)
        try:
            return len(pdf)
        finally:
            pdf.close()
    raise ValueError(f"不支持的文件类型：{path.suffix}")


_HIDDEN = re.compile(rb"<p:sld\b[^>]*\bshow=\"(0|false)\"")


def hidden_slides(path: Path) -> int:
    """Hidden slides in a PPTX. LibreOffice leaves them out of the PDF it exports, which would
    shift every later page number away from the slide number."""
    with zipfile.ZipFile(path) as archive:
        return sum(
            1
            for name in archive.namelist()
            if _SLIDE.match(name) and _HIDDEN.search(archive.read(name)[:4096])
        )
