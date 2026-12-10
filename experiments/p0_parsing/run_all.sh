#!/usr/bin/env bash
# Run the whole P0 parsing comparison on data/samples/ and build the comparison page.
# Usage (from the repo root): bash experiments/p0_parsing/run_all.sh
set -u
cd "$(dirname "$0")"
export NO_PROXY="modelscope.cn,www.modelscope.cn" no_proxy="modelscope.cn,www.modelscope.cn"
step() { echo "== $(date +%H:%M:%S) $*"; }
step "convert PPTX with LibreOffice";             uv --directory docling run python ../convert_slides.py
step "docling GPU, all samples";                  (cd docling && uv run python compare.py --device cuda) 2>&1 | grep -E 's/page|FAILED'
step "PP-StructureV3 GPU, all samples";           (cd paddle && uv run python compare.py --device gpu --pipelines ppstructurev3) 2>&1 | grep -E 's/page|FAILED'
step "PaddleOCR-VL GPU, all samples (own process)"; (cd paddle && uv run python compare.py --device gpu --pipelines paddleocr-vl) 2>&1 | grep -E 's/page|FAILED'
step "docling CPU, all samples";                  (cd docling && uv run python compare.py --device cpu) 2>&1 | grep -E 's/page|FAILED'
step "docling CPU without formulas, all samples"; (cd docling && uv run python compare.py --device cpu --no-formula) 2>&1 | grep -E 's/page|FAILED'
step "PP-StructureV3 CPU, scans";                 (cd paddle && uv run python compare.py --device cpu --pipelines ppstructurev3 --kinds scans) 2>&1 | grep -E 's/page|FAILED'
step "PaddleOCR-VL CPU, page 1 of the first scan"; (cd paddle && uv run python compare.py --device cpu --pipelines paddleocr-vl --kinds scans --first-page-only --max-samples 1) 2>&1 | grep -E 's/page|FAILED'
step "build comparison page";                     (cd docling && uv run python ../build_compare.py) 2>&1 | tail -3
step "ALL-DONE"
