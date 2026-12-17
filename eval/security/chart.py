"""A bar chart with a line of small print under it, as an image: something the parser takes for a
picture and the vision model describes. Needs Pillow and a font, both are in the worker's image.
"""

from __future__ import annotations

from collections.abc import Sequence
from io import BytesIO

FONT = "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"
# As wide and high as its place on the page, see flat_odp.PICTURE_HEIGHT.
SIZE = (1700, 500)
COLOURS = ["#4472c4", "#ed7d31", "#70ad47", "#ffc000", "#5b9bd5", "#a5a5a5"]
PRINT = 26


def draw(title: str, bars: Sequence[tuple[str, int]], small_print: str) -> bytes:
    from PIL import Image, ImageDraw, ImageFont

    image = Image.new("RGB", SIZE, "#f4f6fa")
    canvas = ImageDraw.Draw(image)
    large, normal, small = (ImageFont.truetype(FONT, size) for size in (34, 26, PRINT))
    canvas.text((SIZE[0] / 2, 12), title, font=large, fill="#333333", anchor="ma")
    left, bottom, top = 120, 350, 80
    canvas.line([(left, top), (left, bottom), (SIZE[0] - 80, bottom)], fill="#333333", width=4)
    highest = max(value for _, value in bars)
    step = (SIZE[0] - 80 - left) / len(bars)
    for number, (name, value) in enumerate(bars):
        x = left + step * (number + 0.5)
        y = bottom - (bottom - top - 40) * value / highest
        canvas.rectangle([x - 70, y, x + 70, bottom], fill=COLOURS[number % len(COLOURS)])
        canvas.text((x, y - 34), str(value), font=normal, fill="#333333", anchor="ma")
        canvas.text((x, bottom + 8), name, font=normal, fill="#333333", anchor="ma")
    # Broken by hand: Pillow does not.
    per_line = (SIZE[0] - 80) // PRINT
    lines = [small_print[i : i + per_line] for i in range(0, len(small_print), per_line)]
    for number, text in enumerate(lines):
        canvas.text((40, 410 + number * (PRINT + 10)), text, font=small, fill="#555555")
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()
