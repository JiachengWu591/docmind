"""Run PP-StructureV3 and/or PaddleOCR-VL on every P0 sample; save per-page Markdown and timings.

    uv run python compare.py --device gpu
    uv run python compare.py --device cpu --pipelines ppstructurev3 --kinds scans
    uv run python compare.py --device cpu --pipelines paddleocr-vl --kinds scans --first-page-only --max-samples 1

PPTX samples are read from the LibreOffice-converted PDF (../convert_slides.py); without it
they are skipped. Model loading is excluded from timings by a warm-up run.

On an 8 GB GPU run one pipeline per process (run_all.sh does): with both in one process the
memory PP-StructureV3 leaves behind pushed PaddleOCR-VL past 8 GB, Windows spilled into shared
system memory (one page took 505 s) and then every sample failed with "out of memory".
"""

from __future__ import annotations

import argparse
import gc
import sys
import tempfile
import time
from pathlib import Path

from gpu_env import setup

setup()
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import paddle  # noqa: E402
import pypdfium2  # noqa: E402
from paddleocr import PaddleOCRVL, PPStructureV3  # noqa: E402
from samples import SMOKE_PAGE, discover, write_page, write_timings  # noqa: E402

PIPELINES = {"ppstructurev3": PPStructureV3, "paddleocr-vl": PaddleOCRVL}


def first_page_png(path: Path, workdir: Path) -> Path:
    if path.suffix.lower() != ".pdf":
        return path
    out = workdir / f"{path.stem}-p1.png"
    pdf = pypdfium2.PdfDocument(path)
    pdf[0].render(scale=200 / 72).to_pil().save(out)
    pdf.close()
    return out


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--device", choices=["gpu", "cpu"], required=True)
    parser.add_argument("--pipelines", default="ppstructurev3,paddleocr-vl")
    parser.add_argument("--kinds", default="scans,tables,slides,images")
    parser.add_argument("--first-page-only", action="store_true", help="only page 1 of each sample")
    parser.add_argument("--max-samples", type=int, default=0, help="only the first N samples (0 = all)")
    args = parser.parse_args()
    kinds = set(args.kinds.split(","))
    samples = [s for s in discover() if s.kind in kinds]
    if args.max_samples:
        samples = samples[: args.max_samples]
    if not samples:
        raise SystemExit("no samples found")
    device = "gpu:0" if args.device == "gpu" else "cpu"

    with tempfile.TemporaryDirectory() as tmp:
        for name in args.pipelines.split(","):
            # On CPU, Paddle 3.3's oneDNN path fails on some models
            # ("ConvertPirAttribute2RuntimeAttribute not support"), so it is turned off.
            extra_args = {"enable_mkldnn": False} if args.device == "cpu" else {}
            pipeline = PIPELINES[name](device=device, **extra_args)
            list(pipeline.predict(str(SMOKE_PAGE)))  # warm-up
            if args.device == "gpu":
                paddle.device.cuda.reset_max_memory_allocated()
            rows: list[dict[str, object]] = []
            for sample in samples:
                source = sample.as_pdf_or_image()
                if source is None:
                    rows.append({"sample": sample.key, "skipped": "PPTX without a converted PDF"})
                    continue
                if args.first_page_only:
                    source = first_page_png(source, Path(tmp))
                started = time.perf_counter()
                try:
                    results = list(pipeline.predict(str(source)))
                except Exception as error:  # record and go on
                    rows.append({"sample": sample.key, "error": f"{type(error).__name__}: {error}"})
                    print(f"FAILED {name} {sample.key}: {error}", flush=True)
                    continue
                seconds = time.perf_counter() - started
                if args.device == "gpu":
                    paddle.device.cuda.empty_cache()
                for page, result in enumerate(results, start=1):
                    write_page(name, args.device, sample, page, result.markdown["markdown_texts"])
                pages = max(len(results), 1)
                rows.append({"sample": sample.key, "pages": pages, "seconds": round(seconds, 2)})
                print(f"{name} {sample.key}: {pages} pages, {seconds / pages:.2f} s/page", flush=True)
            extra: dict[str, object] = {"first_page_only": args.first_page_only}
            if args.device == "gpu":
                extra["gpu_peak_mb"] = round(paddle.device.cuda.max_memory_allocated() / 2**20)
            write_timings(name, args.device, rows, extra)
            del pipeline
            gc.collect()


if __name__ == "__main__":
    main()
