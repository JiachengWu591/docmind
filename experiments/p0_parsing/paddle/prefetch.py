"""Download (on first run) and load the PP-StructureV3 and PaddleOCR-VL pipelines on the GPU."""

import os
import time

from gpu_env import setup

setup()

from paddleocr import PaddleOCRVL, PPStructureV3  # noqa: E402

for name, pipeline in (("PP-StructureV3", PPStructureV3), ("PaddleOCR-VL", PaddleOCRVL)):
    started = time.perf_counter()
    pipeline(device="gpu:0")
    print(f"{name}: loaded in {time.perf_counter() - started:.0f}s", flush=True)
print("cache:", os.environ["PADDLE_PDX_CACHE_HOME"])
