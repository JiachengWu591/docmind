"""Smoke test: run PP-StructureV3 and PaddleOCR-VL on the synthetic page (see ../make_smoke_page.py).

Writes Markdown to ../smoke/out/<pipeline>/ and prints the time of a second run
(the first run is a warm-up).
"""

import time
from pathlib import Path

from gpu_env import setup

setup()

from paddleocr import PaddleOCRVL, PPStructureV3  # noqa: E402

SMOKE = Path(__file__).resolve().parent.parent / "smoke"
PAGE = SMOKE / "smoke_page.png"

for name, pipeline_cls in (("ppstructurev3", PPStructureV3), ("paddleocr-vl", PaddleOCRVL)):
    pipeline = pipeline_cls(device="gpu:0")
    list(pipeline.predict(str(PAGE)))
    started = time.perf_counter()
    results = list(pipeline.predict(str(PAGE)))
    seconds = time.perf_counter() - started
    out = SMOKE / "out" / name
    for result in results:
        result.save_to_markdown(save_path=str(out))
    print(f"{name}: {seconds:.2f}s per page -> {out}", flush=True)
