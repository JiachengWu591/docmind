"""Is everything there that docmind needs to start? Says so in words: python -m app.preflight

docker-compose.yml runs it as the service `check`, and starts nothing else until it is satisfied.
Without it, a missing model or a typing error in .env shows as a pile of Python in the log of some
service that starts again and again.

scripts/setup.py uses the upper half of this file on a bare Python, so nothing but the standard
library may be imported at the top.
"""

import asyncio
import json
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

# What scripts/models.json calls the models that are needed, and where they have to be.
SEARCH = "BAAI/bge-m3"
READING = (
    "RapidOcr",
    "docling-project/docling-layout-heron",
    "docling-project/docling-models",
)
# Memory that Docker may use, all in all. Below the first number the search model and the reading
# of a scanned document do not fit at the same time (docs/reports/P5.md section 3.2).
LEAST_GB = 5.5
GOOD_GB = 7.5

SETUP = "docker compose -f setup.yml run --rm setup"


@dataclass(frozen=True)
class Missing:
    files: int
    of: int
    size_bytes: int


def search_folder(bge_dir: Path) -> Path:
    return bge_dir / SEARCH.split("/")[-1]


def missing_files(manifest: dict[str, Any], folders: dict[str, Path]) -> Missing | None:
    """What is not there, or not all of it. By the size only: the download checks the content."""
    files = [
        (folder / name, meta["size"])
        for repo, folder in folders.items()
        for name, meta in manifest[repo]["files"].items()
    ]
    gone = [size for path, size in files if not path.is_file() or path.stat().st_size != size]
    return Missing(len(gone), len(files), sum(gone)) if gone else None


def model_problems(manifest: dict[str, Any], bge_dir: Path, models_dir: Path) -> list[str]:
    reading = {repo: models_dir / repo.replace("/", "--") for repo in READING}
    problems = []
    for what, folders, setting in (
        ("搜索用的模型", {SEARCH: search_folder(bge_dir)}, "BGE_DIR"),
        ("读文件用的模型", reading, "MODELS_DIR"),
    ):
        missing = missing_files(manifest, folders)
        if missing is None:
            continue
        how = "还没有下载" if missing.files == missing.of else "没有下载完"
        problems.append(
            f"{what}{how}：缺 {missing.files} 个文件，约 {missing.size_bytes / 1e9:.1f} GB。\n"
            f"运行这一条，会接着下载：{SETUP}\n"
            f"模型放在别处的话，看看 .env 里的 {setting} 对不对。"
        )
    return problems


def memory_gb(meminfo: Path = Path("/proc/meminfo")) -> float | None:
    """What Docker has, which on Windows and macOS is less than the computer has."""
    try:
        found = re.search(r"^MemTotal:\s+(\d+) kB", meminfo.read_text(encoding="ascii"), re.M)
    except OSError:
        return None
    return int(found[1]) / 1024**2 if found else None


def memory_problem(gigabytes: float | None) -> str | None:
    if gigabytes is None or gigabytes >= LEAST_GB:
        return None
    return (
        f"内存不够：Docker 只能用 {gigabytes:.1f} GB，至少要 {LEAST_GB:g} GB，"
        f"最好有 {GOOD_GB:g} GB。\n"
        "Windows 和 macOS 上可以给 Docker 多分一点，README 的"
        "“内存不够”一节写了在哪里改。\n"
        "想先试试看，在 .env 里写 LOW_MEMORY=yes：能启动，但读扫描件时很可能会中断。"
    )


# --- Below here inside the backend's image only ---------------------------------------------------

REFUSED = "28P01"  # what Postgres calls a wrong password

_SETTINGS = {
    "auth_secret": "AUTH_SECRET 至少要 32 个字符。运行 " + SETUP + "，空着的会自动填好。",
    "api_docs": "API_DOCS 只能写 true 或者 false。",
    "questions_per_day": "QUESTIONS_PER_DAY 要写一个数字，至少是 1。",
    "": (
        "PUBLIC_URL 或者 EXTRA_ORIGINS 写得不对。要写完整的地址，例如 https://docmind.example.com。\n"
        "只有 localhost 能用 http，别的都要 https：不然浏览器不保存登录，谁也登不进去。"
    ),
}


def setting_problems() -> list[str]:
    from pydantic import ValidationError

    from app.config import Settings, login_origin

    names = set()
    try:
        Settings()
    except ValidationError as exc:
        names = {str(error["loc"][0]) for error in exc.errors() if error["loc"]}
    # Pydantic only looks at the addresses once everything else is right.
    extra = os.environ.get("EXTRA_ORIGINS", "").split(",")
    for url in (os.environ.get("PUBLIC_URL", "http://localhost"), *filter(str.strip, extra)):
        try:
            login_origin(url)
        except ValueError:
            names.add("")
    # Never the value: it may be a secret.
    return [_SETTINGS.get(name, f"{name.upper()} 写得不对。") for name in sorted(names)]


def picture_problem(service: str, keys: dict[str, str]) -> str | None:
    from app.providers import SERVICES

    if not service:
        return None
    if service not in SERVICES:
        return f"FIGURE_SERVICE 只能空着，或者写 {'、'.join(SERVICES)} 中的一个。"
    name = SERVICES[service].key_name
    if not keys.get(name, "").strip():
        return (
            f"FIGURE_SERVICE 写了 {service}，就要填 {name}。"
            "不想让它描述图片，就把 FIGURE_SERVICE 空着。"
        )
    return None


def revisions(folder: Path) -> set[str]:
    """The states of the database that this version of docmind knows."""
    found = (
        re.search(r'^revision(?:: str)? = "(\w+)"', path.read_text(encoding="utf-8"), re.M)
        for path in folder.glob("*.py")
    )
    return {match[1] for match in found if match}


async def database_problem(known: set[str]) -> str | None:
    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import create_async_engine

    from app.config import DatabaseSettings

    engine = create_async_engine(DatabaseSettings().sqlalchemy_url, hide_parameters=True)
    try:
        async with engine.connect() as connection:
            if not await connection.scalar(text("SELECT to_regclass('alembic_version')")):
                return None
            there = await connection.scalar(text("SELECT version_num FROM alembic_version"))
    except Exception as exc:  # whatever it is, it is said in words
        if getattr(getattr(exc, "orig", exc), "sqlstate", None) != REFUSED:
            return f"连不上数据库（{type(exc).__name__}）。看看它的日志：docker compose logs db"
        return (
            "数据库不认 .env 里的 POSTGRES_PASSWORD。它只在第一次启动时记下密码，"
            "后来改 .env 不会跟着变：把原来的密码写回去。\n"
            "这台电脑上另外装过一份 docmind，文件夹的名字也一样的话，两份用的是同一个数据库："
            "在这一份的 .env 里加一行 COMPOSE_PROJECT_NAME=docmind2，就分开了。"
        )
    finally:
        await engine.dispose()
    if there is None or there in known:
        return None
    return (
        "这里的数据来自更新的 docmind，这个版本读不了。换回新的版本，或者恢复一份旧版本时做的备份。"
    )


def main() -> int:
    env = os.environ
    manifest = json.loads(Path(env.get("MODELS_JSON", "/models.json")).read_text(encoding="utf-8"))
    keys = {
        name: env.get(name, "")
        for name in ("DOCMIND_DEEPSEEK_API_KEY", "DOCMIND_DASHSCOPE_API_KEY")
    }
    memory = memory_gb()
    problems = setting_problems()
    problems += filter(None, [picture_problem(env.get("FIGURE_SERVICE", ""), keys)])
    problems += model_problems(
        manifest, Path(env.get("BGE_DIR", "/bge")), Path(env.get("MODELS_DIR", "/models"))
    )
    short = memory_problem(memory)
    if short and env.get("LOW_MEMORY", "").strip().lower() not in ("yes", "true", "1"):
        problems.append(short)
    if not any("PUBLIC_URL" in p or "AUTH_SECRET" in p for p in problems):
        known = revisions(Path("migrations/versions"))
        problems += filter(None, [asyncio.run(database_problem(known))])

    if problems:
        print(f"docmind 没有启动，有 {len(problems)} 件事要先处理：")
        for number, problem in enumerate(problems, 1):
            print(f"\n{number}. " + problem.replace("\n", "\n   "))
        print("\n处理完再运行：docker compose up -d --wait")
        return 1
    print("检查过了，可以启动。")
    if not keys["DOCMIND_DEEPSEEK_API_KEY"].strip():
        print(
            "提醒：.env 里还没有填 DOCMIND_DEEPSEEK_API_KEY。能传文件、看文件，不能提问。"
            "填好以后再运行一次 docker compose up -d --wait 就行。"
        )
    if memory is not None and memory < GOOD_GB:
        print(
            f"提醒：Docker 能用的内存是 {memory:.1f} GB，不到 {GOOD_GB:g} GB，"
            "读很长的扫描件时可能会慢或者中断。"
        )
    return 0


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    raise SystemExit(main())
