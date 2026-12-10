# P0 speed test: bge-m3 and bge rerankers

Measures, on the dev machine, how fast bge-m3 (dense + sparse vectors) and two bge
rerankers run on the GPU, on all CPU threads, and on 4 CPU threads (a rough stand-in for
a 4-vCPU cloud server without a GPU). Results feed `docs/reports/P0.md` §4.2.

This is a separate uv project so PyTorch stays out of the backend.

Models are run directly with transformers and only the forward pass is timed. A first run
went through FlagEmbedding's `BGEM3FlagModel` / `FlagReranker`; its numbers are kept in
`results/flagembedding-wrapper/` but not used, because FlagEmbedding runs one extra full
forward pass on every call to probe the batch size. That doubled the time of a single
query and of a single rerank batch.

## Run

```
python scripts/download_models.py E:/models     # from the repo root; ~5.7 GB, sha256-checked
cd experiments/p0_retrieval
uv sync                                          # CUDA 12.6 PyTorch for Windows
uv run python bench.py embed --device cuda
uv run python bench.py embed --device cpu
uv run python bench.py embed --device cpu --threads 4
# same three for rerank-v2m3 and rerank-base
uv run python summarize.py                       # Markdown table from results/*.json
```

`--models-dir` (or `DOCMIND_MODELS`) points at the model folder; the default is `E:/models`.

## Where things come from

- Models: ModelScope (fast from mainland China). `scripts/download_models.py` checks every
  large file against the sha256 Hugging Face publishes, recorded in `scripts/models.json`
  with the Hugging Face revision.
- PyTorch: the Nanjing University mirror (`uv sync` with `NO_PROXY=mirrors.nju.edu.cn` if
  a proxy is configured) of `download.pytorch.org/whl/cu126`. The wheel
  hash in `uv.lock` was compared with the official index
  (`torch-2.14.1+cu126-cp312-cp312-win_amd64.whl`, sha256
  `97e3bc87ea74367518b740d912a7f5259c25a3c8115bf5916abee1d53ff115a4`).
- Test text: the project's own Chinese documents, split into ~400-character chunks, until
  real samples exist in `data/samples/`.
