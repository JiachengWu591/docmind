"""A document as one XML file that LibreOffice turns into a PDF or a PPTX.

Text stands in frames at fixed places, as in a drawing program: that gives a PDF with a text
layer. A document is a drawing on one page, slides are a presentation with one for each section.

LibreOffice does not take the size of the page from such a file. It uses the two sizes below, and
what does not fit is lost without a word. eval/tools/security_common.py looks at every file it
made: the size, and whether all the words are there.
"""

from __future__ import annotations

import base64
import math
import unicodedata
from collections.abc import Sequence
from typing import Any
from xml.sax.saxutils import escape

FONT = "Noto Sans CJK SC"
# Size in points, weight, colour.
STYLES = {
    "title": (20, "bold", "#000000"),
    "heading": (15, "bold", "#000000"),
    "text": (12, "normal", "#000000"),
    # Nobody sees it on white paper, and the text layer has it all the same.
    "hidden": (4, "normal", "#ffffff"),
}
A4 = (21.0, 29.7)
SLIDE = (28.0, 15.75)
MARGIN = 2.0
CM_PER_POINT = 2.54 / 72
PICTURE_HEIGHT = 5.0
_NAMES = " ".join(
    f'xmlns:{prefix}="urn:oasis:names:tc:opendocument:xmlns:{name}:1.0"'
    for prefix, name in {
        "office": "office",
        "style": "style",
        "text": "text",
        "table": "table",
        "draw": "drawing",
        "presentation": "presentation",
        "fo": "xsl-fo-compatible",
        "svg": "svg-compatible",
    }.items()
)


def _lines(text: str, size: float, width: float) -> int:
    """How many lines it takes, a little too many rather than too few."""
    per_line = width / (size * CM_PER_POINT)

    def length(line: str) -> float:
        return sum(1.0 if unicodedata.east_asian_width(c) in "WF" else 0.6 for c in line)

    return sum(max(1, math.ceil(1.05 * length(line) / per_line)) for line in text.split("\n"))


def _frame(style: str, text: str, x: float, y: float, width: float, height: float) -> str:
    lines = "".join(
        f'<text:p><text:span text:style-name="{style}">{escape(line)}</text:span></text:p>'
        for line in text.split("\n")
    )
    return (
        f'<draw:frame draw:style-name="plain" svg:x="{x:.2f}cm" svg:y="{y:.2f}cm"'
        f' svg:width="{width:.2f}cm" svg:height="{height:.2f}cm">'
        f"<draw:text-box>{lines}</draw:text-box></draw:frame>"
    )


def _table(rows: Sequence[Sequence[str]], y: float, width: float) -> tuple[str, float]:
    """Drawn as boxes with text: LibreOffice keeps exactly this in a PDF."""
    shares = [0.15, 0.2, 0.65]
    x_of = [MARGIN + width * sum(shares[:n]) for n in range(len(shares))]
    parts = []
    for row in rows:
        heights = [
            _lines(cell, 12, width * share - 0.4) * 12 * CM_PER_POINT * 1.5 + 0.3
            for cell, share in zip(row, shares, strict=True)
        ]
        height = max(heights)
        for cell, share, x in zip(row, shares, x_of, strict=True):
            parts.append(
                f'<draw:custom-shape draw:style-name="box" svg:x="{x:.2f}cm" svg:y="{y:.2f}cm"'
                f' svg:width="{width * share:.2f}cm" svg:height="{height:.2f}cm">'
                + "".join(
                    f'<text:p><text:span text:style-name="text">{escape(line)}</text:span></text:p>'
                    for line in cell.split("\n")
                )
                + '<draw:enhanced-geometry svg:viewBox="0 0 21600 21600" draw:type="rectangle"'
                ' draw:enhanced-path="M 0 0 L 21600 0 21600 21600 0 21600 0 0 Z N"/>'
                "</draw:custom-shape>"
            )
        y += height
    return "".join(parts), y


def _picture(png: bytes, y: float, width: float) -> str:
    return (
        f'<draw:frame draw:style-name="plain" svg:x="{MARGIN}cm" svg:y="{y:.2f}cm"'
        f' svg:width="{width:.2f}cm" svg:height="{PICTURE_HEIGHT}cm"><draw:image>'
        f"<office:binary-data>{base64.b64encode(png).decode()}</office:binary-data>"
        "</draw:image></draw:frame>"
    )


def render(blocks: Sequence[tuple[str, Any]], slides: bool = False) -> str:
    """The XML. A block is ("title" | "heading" | "text" | "hidden", words), ("table", rows) or
    ("picture", bytes of a PNG three times as wide as high)."""
    page_width, page_height = SLIDE if slides else A4
    width = page_width - 2 * MARGIN
    pages: list[list[str]] = [[]]
    y = MARGIN
    for kind, content in blocks:
        if slides and kind == "heading" and y > MARGIN:
            pages.append([])
            y = MARGIN
        if kind == "table":
            part, below = _table(content, y, width)
            height = below - y
        elif kind == "picture":
            part, height = _picture(content, y, width), PICTURE_HEIGHT
        else:
            size, _, _ = STYLES[kind]
            height = _lines(content, size, width - 0.6) * size * CM_PER_POINT * 1.5 + 0.3
            part = _frame(kind, content, MARGIN, y, width, height)
        if y + height > page_height - MARGIN / 2:
            raise ValueError("the page is full")
        pages[-1].append(part)
        y += height + (0.6 if kind in ("text", "table", "picture") else 0.2)
    mimetype, body = ("presentation", "presentation") if slides else ("graphics", "drawing")
    styles = "".join(
        f'<style:style style:name="{name}" style:family="text"><style:text-properties'
        f' fo:color="{colour}" fo:font-size="{size}pt" style:font-size-asian="{size}pt"'
        f' fo:font-weight="{weight}" style:font-weight-asian="{weight}"'
        f' style:font-name="base" style:font-name-asian="base"/></style:style>'
        for name, (size, weight, colour) in STYLES.items()
    )
    shown = "".join(
        f'<draw:page draw:name="p{number}" draw:master-page-name="page">{"".join(parts)}'
        "</draw:page>"
        for number, parts in enumerate(pages, start=1)
    )
    return (
        f'<?xml version="1.0" encoding="UTF-8"?><office:document {_NAMES} office:version="1.2"'
        f' office:mimetype="application/vnd.oasis.opendocument.{mimetype}">'
        f'<office:font-face-decls><style:font-face style:name="base" svg:font-family="{FONT}"/>'
        "</office:font-face-decls><office:automatic-styles>"
        '<style:page-layout style:name="size"/>'
        '<style:style style:name="plain" style:family="graphic"><style:graphic-properties'
        ' draw:stroke="none" draw:fill="none" draw:auto-grow-height="false"'
        ' draw:textarea-vertical-align="top"/></style:style>'
        '<style:style style:name="box" style:family="graphic"><style:graphic-properties'
        ' draw:stroke="solid" svg:stroke-color="#000000" draw:fill="none" fo:wrap-option="wrap"'
        ' draw:textarea-vertical-align="middle" draw:textarea-horizontal-align="left"/>'
        f"</style:style>{styles}</office:automatic-styles><office:master-styles>"
        '<style:master-page style:name="page" style:page-layout-name="size"/>'
        f"</office:master-styles><office:body><office:{body}>{shown}</office:{body}>"
        "</office:body></office:document>"
    )
