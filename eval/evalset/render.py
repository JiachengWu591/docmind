"""Page images and page text for the annotation tool, with pypdfium2 and the standard library.

PDFium is not thread-safe: every call into it goes through PDFIUM_LOCK. PNG files are written
by a small encoder here, so the eval environment needs no imaging library.
"""

from __future__ import annotations

import struct
import threading
import zlib
from pathlib import Path

import pypdfium2 as pdfium

PDFIUM_LOCK = threading.RLock()

IMAGE_TYPES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".bmp": "image/bmp",
}

_COLOR_TYPE = {1: 0, 3: 2, 4: 6}  # channels -> PNG colour type: grey, RGB, RGBA


def _chunk(kind: bytes, data: bytes) -> bytes:
    return (
        struct.pack(">I", len(data))
        + kind
        + data
        + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
    )


def encode_png(width: int, height: int, channels: int, pixels: bytes, stride: int) -> bytes:
    """8-bit PNG from raw rows (grey, RGB or RGBA; `stride` bytes per row, padding ignored)."""
    if channels not in _COLOR_TYPE:
        raise ValueError(f"unsupported channel count {channels}")
    row = width * channels
    raw = b"".join(b"\x00" + pixels[y * stride : y * stride + row] for y in range(height))
    header = struct.pack(">IIBBBBB", width, height, 8, _COLOR_TYPE[channels], 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + _chunk(b"IHDR", header)
        + _chunk(b"IDAT", zlib.compress(raw, 6))
        + _chunk(b"IEND", b"")
    )


def render_pdf_page(path: Path, page: int, scale: float) -> bytes:
    """Page `page` (1-based) of a PDF as PNG, `scale` pixels per PDF point."""
    with PDFIUM_LOCK:
        pdf = pdfium.PdfDocument(path)
        try:
            bitmap = pdf[page - 1].render(scale=scale, rev_byteorder=True)
            mode = bitmap.mode
            width, height, stride = bitmap.width, bitmap.height, bitmap.stride
            pixels = bytes(bitmap.buffer)
            bitmap.close()
        finally:
            pdf.close()
    channels = {"RGB": 3, "RGBA": 4, "RGBX": 4, "L": 1}.get(mode)
    if channels is None:
        raise ValueError(f"unexpected bitmap mode {mode}")
    if mode == "RGBX":  # padding byte, not alpha: drop it
        rgb = bytearray()
        for y in range(height):
            line = pixels[y * stride : y * stride + width * 4]
            rgb += b"".join(line[x : x + 3] for x in range(0, len(line), 4))
        pixels, channels, stride = bytes(rgb), 3, width * 3
    return encode_png(width, height, channels, pixels, stride)


def pdf_page_size(path: Path, page: int) -> tuple[float, float]:
    """Width and height in points of page `page` (1-based)."""
    with PDFIUM_LOCK:
        pdf = pdfium.PdfDocument(path)
        try:
            width, height = pdf[page - 1].get_size()
            return float(width), float(height)
        finally:
            pdf.close()


def pdf_page_texts(path: Path) -> list[str]:
    """The text layer of every page, in PDFium's order."""
    with PDFIUM_LOCK:
        pdf = pdfium.PdfDocument(path)
        try:
            texts = []
            for index in range(len(pdf)):
                textpage = pdf[index].get_textpage()
                texts.append(textpage.get_text_bounded())
                textpage.close()
            return texts
        finally:
            pdf.close()
