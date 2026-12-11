# Public demo set

A small evaluation set built only from openly licensed documents, so that anyone can rerun the
docmind pipeline end to end. The author's own evaluation set uses course material and is not
published (see `PROJECT_SPEC.md` §5). Format: `eval/FORMAT.md`. This set is not split into dev
and test and is never used for tuning.

| File | Records |
|---|---|
| `docs.jsonl` | 4 documents (sha256, pages, source, license, changes) |
| `qa.jsonl` | 16 questions with answer points and the page(s) that answer them |
| `refusal.jsonl` | 5 questions the documents cannot answer |
| `ocr.jsonl` | 1 page of exact text (the screenshot) |
| `tables.jsonl` | 4 tables with their row and column structure |

Frozen in `eval/locks/public_demo.json`; `eval/tests/test_frozen.py` checks it in CI.

## Documents, sources and licenses

The MIT license of this repository does not cover these documents. Each keeps its own license.

| Id | File | Source | License | Changes |
|---|---|---|---|---|
| d01 | `docs/slides-evaluation-measures-classification.pdf` | Slides "Evaluation: Simple Measures for Classification" from *Introduction to Machine Learning (I2ML)* by B. Bischl, L. Bothmann, F. Scheipl, T. Pielok, L. Wimmer, Y. Li, C. Kolb, D. Schalk, H. Seibold, C. Molnar, J. Richter (LMU Munich), https://slds-lmu.github.io/i2ml/, file from https://github.com/slds-lmu/lecture_i2ml at commit `02640885` | [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) | None |
| d02 | `docs/2403.14403v2-p1-14.pdf` | S. Jeong, J. Baek, S. Cho, S. J. Hwang, J. C. Park, "Adaptive-RAG: Learning to Adapt Retrieval-Augmented Large Language Models through Question Complexity", NAACL 2024, https://arxiv.org/abs/2403.14403v2 | [CC0 1.0](https://creativecommons.org/publicdomain/zero/1.0/) | Page 15 (appendix Tables 7 and 8) removed; pages 1–14 unchanged |
| d03 | `docs/2512.18979v1.pdf` | 梁国强、孙健、林歌歌、张硕，《基于知识"非常规重组"的学术论文新颖性测度指标研究》, https://arxiv.org/abs/2512.18979v1 | [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) | None |
| d04 | `docs/2403.14403v2-table7-screenshot.png` | Same paper as d02, page 15 | [CC0 1.0](https://creativecommons.org/publicdomain/zero/1.0/) | Page 15 rendered at 2.5× (180 dpi) with pypdfium2 and cropped to the caption and upper half of Table 7 (PDF points from the top left: x 54–542, y 62–164) |

Licenses were checked on 2026-12-11: the arXiv abstract pages for d02–d04, and the LICENSE file and
README of the I2ML repository for d01. The I2ML authors also ask, without requiring it, to be told
when their course is reused.

Why these: d01 looks like lecture slides (formulas, a confusion matrix, a cost example); d02 is an
English paper with numeric tables whose headers span several columns; d03 is a Chinese paper with
tables that have no ruling lines; d04 puts a table into an image, so it can only be read through OCR.
Its content is not in d02, which is why page 15 was removed there.

## Rebuilding the files

```
curl -L -o slides-evaluation-measures-classification.pdf https://github.com/slds-lmu/lecture_i2ml/raw/02640885dbfdfb5b1a4b46a31651348277d99bd8/slides-pdf/slides-evaluation-measures-classification.pdf
curl -L -o 2403.14403v2.pdf https://arxiv.org/pdf/2403.14403v2
curl -L -o 2512.18979v1.pdf https://arxiv.org/pdf/2512.18979v1
```

sha256 of the downloads (2026-12-11):

| File | sha256 |
|---|---|
| `slides-evaluation-measures-classification.pdf` | `a3bcf4379c9b75b2a3053efe9fa91c0b0c2fabb8b9edd903b8e47482625f5dcb` |
| `2403.14403v2.pdf` | `12d262c682626c26a98bdafc7ec5dc6af3fae8247d26d4f2c712b1599dafce62` |
| `2512.18979v1.pdf` | `e47d7783724baea1d77605f0c7ad648685c803e14b5ed77a264e2bd376e43023` |

d02 and d04 were made with pypdfium2 and Pillow:

```python
import pypdfium2 as pdfium

pdf = pdfium.PdfDocument("2403.14403v2.pdf")
new = pdfium.PdfDocument.new()
new.import_pages(pdf, list(range(14)))
new.save("2403.14403v2-p1-14.pdf")
scale = 2.5
img = pdf[14].render(scale=scale).to_pil()
img.crop((int(54 * scale), int(62 * scale), int(542 * scale), int(164 * scale))).save(
    "2403.14403v2-table7-screenshot.png", optimize=True
)
```

The bytes of d02 and d04 depend on the library versions; the committed files are the reference,
and their sha256 is in `docs.jsonl`.
