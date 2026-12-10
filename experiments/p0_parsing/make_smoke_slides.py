"""Make a small synthetic PPTX (Chinese text, a bullet list, a table) to test PPTX -> PDF.

    uv --directory docling run python ../make_smoke_slides.py

Fonts are left to the default theme on purpose: whether LibreOffice substitutes them with a
font that has Chinese glyphs is exactly what the conversion check looks at.
"""

from pathlib import Path

from pptx import Presentation
from pptx.util import Inches, Pt

OUT = Path(__file__).with_name("smoke") / "smoke_slides.pptx"


def main() -> None:
    deck = Presentation()
    deck.slide_width, deck.slide_height = Inches(13.333), Inches(7.5)

    slide = deck.slides.add_slide(deck.slide_layouts[1])
    slide.shapes.title.text = "第 7 讲 正则化"
    body = slide.placeholders[1].text_frame
    body.text = "岭回归在损失函数中加入参数的 L2 范数"
    for line in ("Lasso 使用 L1 范数，可以得到稀疏解", "正则化系数 λ 越大，模型越简单"):
        body.add_paragraph().text = line

    slide = deck.slides.add_slide(deck.slide_layouts[5])
    slide.shapes.title.text = "三种方法的比较"
    rows = [["方法", "范数", "是否稀疏"], ["岭回归", "L2", "否"], ["Lasso", "L1", "是"], ["弹性网络", "L1 + L2", "部分"]]
    table = slide.shapes.add_table(len(rows), 3, Inches(1.5), Inches(2), Inches(10), Inches(3)).table
    for r, row in enumerate(rows):
        for c, text in enumerate(row):
            table.cell(r, c).text = text
            table.cell(r, c).text_frame.paragraphs[0].runs[0].font.size = Pt(24)

    OUT.parent.mkdir(exist_ok=True)
    deck.save(OUT)
    print(f"wrote {OUT}")


if __name__ == "__main__":
    main()
