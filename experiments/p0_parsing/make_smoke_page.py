"""Render a synthetic "scanned" page to check that each parser runs end to end.

This is only a smoke test of the installed pipelines, not the P0 comparison: that runs on
the real samples in data/samples/. The page has a heading, a paragraph, a formula line
and a 4x3 table, rendered with a Windows Chinese font, slightly rotated and blurred, and
saved both as PNG and as an image-only PDF (like a scan).

    uv --directory docling run python ../make_smoke_page.py
"""

from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

OUT = Path(__file__).with_name("smoke")
FONT = "C:/Windows/Fonts/simsun.ttc"
WIDTH, HEIGHT = 1240, 1754  # A4 at 150 dpi

TITLE = "第 3 讲 线性回归"
PARAGRAPH = [
    "最小二乘法的目标是让预测值与真实值之差的平方和最小。设样本数为 n，",
    "特征数为 p，当矩阵 X 的列满秩时，参数的闭式解存在且唯一。下表比较了",
    "三种方法在同一数据集上的训练时间和测试误差。",
]
FORMULA = "β = (XᵀX)⁻¹ Xᵀ y"  # ground truth; drawn below with raised small text
# SimSun has no glyphs for ᵀ and ⁻¹, so superscripts are drawn as smaller raised text.
FORMULA_PARTS = [("β = (X", False), ("T", True), ("X)", False), ("-1", True), (" X", False),
                 ("T", True), (" y", False)]
TABLE = [
    ["方法", "训练时间", "测试误差"],
    ["最小二乘", "0.8 s", "12.4"],
    ["岭回归", "1.1 s", "10.9"],
    ["Lasso", "2.3 s", "11.2"],
]


def main() -> None:
    OUT.mkdir(exist_ok=True)
    page = Image.new("L", (WIDTH, HEIGHT), 255)
    draw = ImageDraw.Draw(page)
    title_font = ImageFont.truetype(FONT, 44)
    body_font = ImageFont.truetype(FONT, 30)

    y = 140
    draw.text((120, y), TITLE, font=title_font, fill=0)
    y += 110
    for line in PARAGRAPH:
        draw.text((120, y), line, font=body_font, fill=0)
        y += 52
    y += 30
    sup_font = ImageFont.truetype(FONT, 20)
    x = 420
    for text, is_sup in FORMULA_PARTS:
        font = sup_font if is_sup else body_font
        draw.text((x, y - 10 if is_sup else y), text, font=font, fill=0)
        x += draw.textlength(text, font=font)
    y += 100

    col_x = [120, 420, 720, 1020]
    row_h = 64
    for r, row in enumerate(TABLE):
        top = y + r * row_h
        for c, cell in enumerate(row):
            draw.text((col_x[c] + 20, top + 15), cell, font=body_font, fill=0)
    for r in range(len(TABLE) + 1):
        draw.line([(col_x[0], y + r * row_h), (col_x[-1], y + r * row_h)], fill=0, width=2)
    for x in col_x:
        draw.line([(x, y), (x, y + len(TABLE) * row_h)], fill=0, width=2)

    scan = page.rotate(0.4, resample=Image.Resampling.BICUBIC, fillcolor=255)
    scan = scan.filter(ImageFilter.GaussianBlur(0.6))
    scan.save(OUT / "smoke_page.png")
    scan.convert("RGB").save(OUT / "smoke_page.pdf", resolution=150)

    truth = [TITLE, *PARAGRAPH, FORMULA, *("\t".join(row) for row in TABLE)]
    (OUT / "smoke_page.truth.txt").write_text("\n".join(truth) + "\n", encoding="utf-8")
    print(f"wrote {OUT}")


if __name__ == "__main__":
    main()
