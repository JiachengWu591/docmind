"""Download the local models listed in scripts/models.json and verify them.

scripts/setup.py does this for a new installation. By hand only for models that are kept in some
other folder, or for those that docmind itself does not need.

Files come from ModelScope, which is much faster than Hugging Face from mainland China (outside
it, e.g. in CI, use --hugging-face), and every large file is checked against the sha256 Hugging
Face publishes for it (recorded in models.json together with the Hugging Face revision). A file
whose hash does not match is deleted and the script exits with an error.

Usage:
    python scripts/download_models.py E:/models            # all models
    python scripts/download_models.py E:/models BAAI/bge-m3
    # What the ingestion worker needs. Docling expects <dir>/<org>--<name>/ folders:
    python scripts/download_models.py --dash-dirs E:/models/docling RapidOcr \\
        docling-project/docling-layout-heron docling-project/docling-models

Downloads resume after an interruption. Standard library only.
"""

from __future__ import annotations

import hashlib
import json
import sys
import time
import urllib.request
from pathlib import Path

MANIFEST = Path(__file__).with_name("models.json")
MODELSCOPE = "https://www.modelscope.cn/models/{repo}/resolve/master/{path}"
HUGGING_FACE = "https://huggingface.co/{repo}/resolve/{revision}/{path}"
CHUNK = 1 << 20
# ModelScope is in mainland China: go direct, not through any configured proxy.
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        while block := f.read(CHUNK):
            digest.update(block)
    return digest.hexdigest()


def download(url: str, dest: Path, size: int) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    for attempt in range(1, 6):
        have = part.stat().st_size if part.exists() else 0
        if have >= size:
            break
        request = urllib.request.Request(url, headers={"User-Agent": "docmind-model-download"})
        if have:
            request.add_header("Range", f"bytes={have}-")
        try:
            with OPENER.open(request, timeout=60) as response, part.open("ab" if have else "wb") as out:
                if have and response.status != 206:  # server ignored Range: start over
                    out.truncate(0)
                started, done = time.monotonic(), 0
                while block := response.read(CHUNK):
                    out.write(block)
                    done += len(block)
                    if done % (256 * CHUNK) < CHUNK:
                        rate = done / max(time.monotonic() - started, 1e-6) / CHUNK
                        print(f"    {dest.name}: {(have + done) / size:6.1%}  {rate:5.1f} MB/s", flush=True)
        except OSError as error:
            print(f"    {dest.name}: attempt {attempt} failed ({error}), retrying", flush=True)
            time.sleep(5 * attempt)
    if part.stat().st_size != size:
        raise SystemExit(f"{dest}: expected {size} bytes, got {part.stat().st_size}")
    part.replace(dest)


def main(args: list[str] | None = None) -> None:
    args = sys.argv[1:] if args is None else args
    dash_dirs = "--dash-dirs" in args
    source = HUGGING_FACE if "--hugging-face" in args else MODELSCOPE
    args = [a for a in args if a not in ("--dash-dirs", "--hugging-face")]
    if not args:
        raise SystemExit(__doc__)
    root = Path(args[0])
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    repos = args[1:] or list(manifest)
    for repo in repos:
        entry = manifest[repo]
        origin = entry.get("source") or f"Hugging Face revision {entry['hf_revision'][:12]}"
        print(f"== {repo} ({origin})", flush=True)
        repo_dir = root / (repo.replace("/", "--") if dash_dirs else repo)
        for rel, meta in manifest[repo]["files"].items():
            dest = repo_dir / rel
            ok_size = dest.exists() and dest.stat().st_size == meta["size"]
            if ok_size and (meta["sha256"] is None or sha256_of(dest) == meta["sha256"]):
                print(f"  ok (already there) {rel}", flush=True)
                continue
            print(f"  downloading {rel} ({meta['size'] / 1e6:.1f} MB)", flush=True)
            revision = entry.get("hf_revision")
            url = meta.get("url") or source.format(repo=repo, revision=revision, path=rel)
            download(url, dest, meta["size"])
            if meta["sha256"] is not None and sha256_of(dest) != meta["sha256"]:
                dest.unlink()
                raise SystemExit(f"{dest}: sha256 does not match models.json; file deleted")
            print(f"  ok {rel}" + (" (sha256 verified)" if meta["sha256"] else ""), flush=True)
    print("all models downloaded and verified", flush=True)


if __name__ == "__main__":
    main()
