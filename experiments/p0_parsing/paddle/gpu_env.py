"""Settings every Paddle script here needs. Call setup() before importing paddle/paddleocr.

- Windows Paddle GPU wheels do not ship cuDNN. The pip packages nvidia-cudnn-cu12 and
  nvidia-cublas-cu12 (pinned to the versions paddlepaddle-gpu 3.3.1 declares) put the DLLs
  under site-packages/nvidia/*/bin; Paddle loads them by name, so those folders go on PATH.
- PaddleX reads its settings at import time: the model cache would default to ~/.paddlex
  on the C: drive, and models would come from Hugging Face, which is slow from mainland China.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path


def setup() -> None:
    os.environ.setdefault("PADDLE_PDX_CACHE_HOME", "E:/models/paddlex")
    os.environ.setdefault("PADDLE_PDX_MODEL_SOURCE", "modelscope")
    os.environ.setdefault("PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK", "True")
    nvidia = Path(sys.prefix) / "Lib" / "site-packages" / "nvidia"
    for bin_dir in sorted(nvidia.glob("*/bin")):
        os.add_dll_directory(str(bin_dir))
        os.environ["PATH"] = f"{bin_dir}{os.pathsep}{os.environ['PATH']}"
