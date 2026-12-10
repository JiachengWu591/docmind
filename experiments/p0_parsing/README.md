# P0 parsing comparison: Docling, PP-StructureV3, PaddleOCR-VL

All three run locally on the GPU; no document leaves the machine (decided 2026-12-10, see
DECISIONS D-003). Two separate uv projects, because Paddle and PyTorch stacks conflict:

| Folder | Pipelines | Models |
|---|---|---|
| `docling/` | Docling (layout Heron, TableFormer, RapidOCR Chinese on torch, CodeFormulaV2 for formulas) | `E:/models/docling` |
| `paddle/` | PaddleOCR 3.8: PP-StructureV3 and PaddleOCR-VL-1.8 | `E:/models/paddlex` |

The real comparison runs on `data/samples/` (not committed). Until then, `smoke/` holds a
synthetic "scanned" page (`make_smoke_page.py`) that only checks each pipeline runs.

## Setup

```
cd experiments/p0_parsing/docling && uv sync
cd ../paddle && uv sync
# Docling models, from ModelScope with sha256 checks against Hugging Face:
python scripts/download_models.py --dash-dirs E:/models/docling docling-project/docling-layout-heron docling-project/docling-models docling-project/CodeFormulaV2 docling-project/DocumentFigureClassifier-v2.5 docling-project/docling-form-field-classifier
uv --directory experiments/p0_parsing/docling run docling-tools models download rapidocr -o E:/models/docling
# Paddle models download on first use into E:/models/paddlex (see paddle/gpu_env.py):
uv --directory experiments/p0_parsing/paddle run python prefetch.py
```

Both projects use the Tsinghua PyPI mirror; set `NO_PROXY` for the mirror hosts if a
proxy is configured.

## Comparison on the real samples

Put samples in `data/samples/{scans,tables,slides,images}/`. Whole PDFs are usually too
long to read side by side (and PaddleOCR-VL takes ~35 s/page), so pick pages in
`data/samples/subset.json` and cut them out first (format in `make_subset.py`):

```
uv --directory experiments/p0_parsing/docling run python ../make_subset.py
export DOCMIND_SAMPLES=E:/docmind/docmind/data/reports/p0_parsing/samples
export DOCMIND_P0_REPORTS=E:/docmind/docmind/data/reports/p0_parsing
bash experiments/p0_parsing/run_all.sh     # ~45 min for 26 pages; log in data/reports/p0_parsing/run.log
```

Without the two variables, `run_all.sh` uses every file in `data/samples/`.

It converts PPTX with LibreOffice when installed (on the dev machine: `E:\LibreOffice`,
26.2.7; otherwise Docling reads PPTX natively and the Paddle pipelines skip it), runs every parser on the GPU over all samples and on the CPU
over the scans, and builds `data/reports/p0_parsing/compare.html` (page images next to
each parser's output) and `summary.md` (seconds per page only). Everything under
`data/reports/` stays out of git: it contains the text of private documents.

## Windows pitfalls met here

- **Paddle GPU on Windows needs cuDNN, which its wheel does not ship.** The paddle project
  pins `nvidia-cudnn-cu12==9.5.1.17` and `nvidia-cublas-cu12==12.6.4.1` (the versions
  paddlepaddle-gpu 3.3.1 declares) and `gpu_env.setup()` puts their `bin` folders on PATH
  before Paddle is imported.
- **PaddleX defaults**: cache in `~/.paddlex` (C: drive) and models from Hugging Face.
  `gpu_env.setup()` sets `PADDLE_PDX_CACHE_HOME=E:/models/paddlex` and
  `PADDLE_PDX_MODEL_SOURCE=modelscope`.
- **Docling's default model download from Hugging Face stalled** (0 KB/s through the
  proxy); the same files come from ModelScope with `scripts/download_models.py --dash-dirs`.
- **Docling formula enrichment** (CodeFormulaV2) tries to load GPU kernels from the Hub,
  which need `triton` (no official Windows build): set `USE_HUB_KERNELS=NO`.
- **RapidOCR's default backend is onnxruntime**, not installed here; use `backend="torch"`,
  which also runs on the GPU.
- **One Paddle pipeline per process on an 8 GB GPU.** With PP-StructureV3 and PaddleOCR-VL in
  the same process, PaddleOCR-VL went past 8 GB, Windows spilled into shared system memory
  (one page took 505 s instead of ~5 s) and every later sample failed with
  `CUDA error(2), out of memory`. Alone, its peak is ~6.1 GB; `run_all.sh` runs them separately.
- **Docling's text layer can hold glyphs with no Unicode mapping.** On one page of 223 the
  ✓/✗ marks of a table came out as U+FFFD; PaddleOCR-VL read them from the image correctly.
- **Paddle 3.3 on CPU**: the oneDNN path fails on some PP-StructureV3 models
  (`ConvertPirAttribute2RuntimeAttribute not support`); `compare.py` passes
  `enable_mkldnn=False` on CPU, which works but is slow (~126 s/page on the smoke page).

## Smoke test (2026-12-10, RTX 4060 Laptop)

Synthetic page: heading, 3-line Chinese paragraph, one formula, 4x3 ruled table, slightly
rotated and blurred. Outputs in `smoke/out/`. Seconds per page, second run:

| Pipeline | s/page | Text | Formula | Table |
|---|---|---|---|---|
| Docling | 2.2 | correct (spaces between CJK and Latin dropped) | `X^{\top}`/`X^{T}` mixed, otherwise right | correct |
| PP-StructureV3 | 1.5 | one error: `X` read as Roman numeral `Ⅹ` | correct (LaTeX) | correct (HTML) |
| PaddleOCR-VL-1.8 | 37.7 | correct | correct (LaTeX) | correct (HTML) |

One easy page says nothing about accuracy on real scans; it shows the installs work and
that PaddleOCR-VL with plain Paddle inference (no vLLM, which does not run natively on
Windows) is about 20x slower than the other two.
