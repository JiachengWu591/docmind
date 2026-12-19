"""The first step on a new computer: makes .env with secrets of its own, looks at memory and disk,
and downloads the models. Run it as often as you like: what is there stays as it is.

    docker compose -f setup.yml run --rm setup
    docker compose -f setup.yml run --rm setup --china           # mirrors in China for the build
    docker compose -f setup.yml run --rm setup --hugging-face    # models from there, not ModelScope
    docker compose -f setup.yml run --rm setup --no-models       # only .env and the checks

It runs in a container so that nothing has to be installed but Docker. Standard library only.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import secrets
import shutil
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "backend"))
sys.path.insert(0, str(REPO / "scripts"))

import download_models  # noqa: E402

from app import preflight  # noqa: E402

KEY = "DOCMIND_DEEPSEEK_API_KEY"
# Nothing that is sent through these can be changed on the way: npm and uv compare what they get
# with the checksums in their lock files, apt with Debian's signature.
MIRRORS = {
    "NPM_REGISTRY": "https://registry.npmmirror.com",
    "PYPI_FILES": "https://pypi.tuna.tsinghua.edu.cn",
    "APT_MIRROR": "mirrors.tuna.tsinghua.edu.cn",
}
# Images, what was needed to build them, and some room for documents.
DISK_GB = 15


def value_of(text: str, name: str) -> str:
    found = re.findall(rf"^{name}=(.*)$", text, re.M)
    return found[-1].strip() if found else ""


def with_value(text: str, name: str, value: str) -> str:
    """The setting with this value, where it stood, even if it was commented out."""
    line = f"{name}={value}"
    new, count = re.subn(rf"^(?:# ?)?{name}=.*$", lambda _: line, text, count=1, flags=re.M)
    return new if count else f"{text.rstrip()}\n{line}\n"


def settings(old: str | None, example: str, china: bool) -> tuple[str, list[str]]:
    """The text of .env, and what was done to it. Nothing that somebody filled in is changed."""
    text, done = (example, ["建好了 .env"]) if old is None else (old, [])
    if not value_of(text, "AUTH_SECRET"):
        # Never started with this file, so there is no database yet that knows the old password.
        text = with_value(text, "AUTH_SECRET", secrets.token_urlsafe(48))
        done.append("生成了 AUTH_SECRET")
        if value_of(text, "POSTGRES_PASSWORD") in ("", "change-me"):
            text = with_value(text, "POSTGRES_PASSWORD", secrets.token_urlsafe(24))
            done.append("生成了数据库的密码")
    if china:
        for name, address in MIRRORS.items():
            text = with_value(text, name, address)
        done.append("写好了国内的下载地址，构建镜像时用")
    return text, done


def write_private(path: Path, text: str) -> None:
    """For its owner's eyes only, who is not `root` even if the container is."""
    path.write_text(text, encoding="utf-8", newline="\n")
    if os.name != "nt":
        path.chmod(0o600)
    give_to_owner(path)


def give_to_owner(path: Path) -> None:
    if not hasattr(os, "geteuid") or os.geteuid() != 0:
        return
    owner = REPO.stat()
    for one in (path, *path.rglob("*")) if path.is_dir() else (path,):
        try:
            os.chown(one, owner.st_uid, owner.st_gid)
        except OSError:  # Docker Desktop: everything belongs to the person at the computer anyway
            return


def folder(text: str, name: str, usual: str) -> Path | None:
    """Where the models go. None if that is outside of this folder, which is all that is seen."""
    value = value_of(text, name) or usual
    path = Path(value)
    if ".." in path.parts or re.match(r"[A-Za-z]:|[~/\\]", value):
        return None
    return REPO / path


def get_models(text: str, hugging_face: bool) -> bool:
    manifest = json.loads(download_models.MANIFEST.read_text(encoding="utf-8"))
    models_dir = folder(text, "MODELS_DIR", "./models/docling")
    bge_dir = folder(text, "BGE_DIR", "./models/BAAI")
    if models_dir is None or bge_dir is None:
        print(
            "模型：.env 里写的是别处的文件夹，我看不到，所以不下载。"
            "要下载的话看 scripts/download_models.py 开头。"
        )
        return True
    missing = preflight.model_problems(manifest, bge_dir, models_dir)
    if missing:
        print("\n下载模型，一共约 2.9 GB。中途断了没关系，再运行一次会接着下载。", flush=True)
    else:
        print("\n模型都在，核对一遍内容，要一两分钟。", flush=True)
    where = ["--hugging-face"] if hugging_face else []
    if bge_dir.name != "BAAI":
        print("BGE_DIR 的最后一层要叫 BAAI，请改 .env。")
        return False
    download_models.main([*where, str(bge_dir.parent), preflight.SEARCH])
    download_models.main([*where, "--dash-dirs", str(models_dir), *preflight.READING])
    give_to_owner(REPO / "models")
    return True


def main() -> int:
    parser = argparse.ArgumentParser(prog="setup", description=__doc__)
    parser.add_argument("--china", action="store_true", help="构建镜像时从国内的地址下载")
    parser.add_argument("--hugging-face", action="store_true", help="模型从 Hugging Face 下载")
    parser.add_argument("--no-models", action="store_true", help="先不下载模型")
    args = parser.parse_args()

    env = REPO / ".env"
    old = env.read_text(encoding="utf-8-sig") if env.exists() else None
    text, done = settings(old, (REPO / ".env.example").read_text(encoding="utf-8"), args.china)
    if text != old:
        write_private(env, text)
    print("设置：" + "，".join(done or [".env 已经有了，没有改动"]) + "。")

    memory = preflight.memory_gb()
    if memory is not None:
        print(f"内存：Docker 能用 {memory:.1f} GB。")
    short = preflight.memory_problem(memory)
    if short:
        print("   " + short.replace("\n", "\n   "))
    free = shutil.disk_usage(REPO).free / 1e9
    print(f"硬盘：这个文件夹所在的盘还有 {free:.0f} GB。")
    if free < DISK_GB:
        print(
            f"   有点少：模型和镜像一共要约 {DISK_GB} GB"
            "（镜像放在 Docker 自己的盘上，可能是另一个盘）。"
        )

    if args.no_models:
        print("模型：这次不下载。")
    elif not get_models(text, args.hugging_face):
        return 1

    lines = text.splitlines()
    number = next((n for n, line in enumerate(lines, 1) if line.startswith(f"{KEY}=")), None)
    print("\n准备好了。" if not short else "\n除了内存，别的准备好了。")
    if not value_of(text, KEY):
        print(
            f"还差 DeepSeek 的密钥：用记事本之类的程序打开 .env，填在第 {number} 行 {KEY}= 的后面。"
            "\n没有密钥也能启动、传文件，只是不能提问。"
        )
    return 0


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    raise SystemExit(main())
