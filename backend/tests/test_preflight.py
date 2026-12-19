"""The first step on a new computer, and the look at everything before a start.

What somebody sees who has forgotten a step is a sentence that says which, not a traceback. Also
what docker-compose.yml promises: nothing is open to anybody but this computer.
"""

import asyncio
import importlib.util
import json
import re
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from sqlalchemy import make_url, text
from sqlalchemy.ext.asyncio import AsyncSession

from app import preflight
from app.config import Settings
from tests.conftest import InSession

REPO = Path(__file__).resolve().parents[2]
MANIFEST: dict[str, Any] = json.loads((REPO / "scripts/models.json").read_text(encoding="utf-8"))
COMPOSE = (REPO / "docker-compose.yml").read_text(encoding="utf-8")
EXAMPLE = (REPO / ".env.example").read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def setup() -> ModuleType:
    """scripts/setup.py, which is no part of the application."""
    spec = importlib.util.spec_from_file_location("docmind_setup", REPO / "scripts/setup.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    before = list(sys.path)
    spec.loader.exec_module(module)
    sys.path[:] = before
    return module


# --- Models ---------------------------------------------------------------------------------------


def make_models(root: Path) -> tuple[Path, Path]:
    """Files with the right names and sizes and nothing in them."""
    bge, reading = root / "BAAI", root / "docling"
    folders = {preflight.SEARCH: preflight.search_folder(bge)}
    folders |= {repo: reading / repo.replace("/", "--") for repo in preflight.READING}
    for repo, folder in folders.items():
        for name, meta in MANIFEST[repo]["files"].items():
            path = folder / name
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("wb") as file:
                file.truncate(meta["size"])
    return bge, reading


def test_models_that_are_not_there(tmp_path: Path) -> None:
    problems = preflight.model_problems(MANIFEST, tmp_path / "a", tmp_path / "b")
    assert len(problems) == 2
    for problem, what in zip(problems, ("搜索用的模型", "读文件用的模型"), strict=True):
        assert problem.startswith(f"{what}还没有下载") and preflight.SETUP in problem
    assert "2.3 GB" in problems[0] and "0.6 GB" in problems[1]


def test_models_that_are_not_complete(tmp_path: Path) -> None:
    few = {repo: {"files": {"model": {"size": 5, "sha256": None}}} for repo in MANIFEST}
    for path in (
        tmp_path / "BAAI/bge-m3/model",
        *(tmp_path / "docling" / repo.replace("/", "--") / "model" for repo in preflight.READING),
    ):
        path.parent.mkdir(parents=True)
        path.write_bytes(b"12345")
    where = (few, tmp_path / "BAAI", tmp_path / "docling")
    assert preflight.model_problems(*where) == []
    (tmp_path / "docling/RapidOcr/model").write_bytes(b"123")
    [problem] = preflight.model_problems(*where)
    assert problem.startswith("读文件用的模型没有下载完：缺 1 个文件")


def test_the_models_are_the_ones_that_the_services_load() -> None:
    """Their names stand in three places."""
    service = (REPO / "backend/retrieval/service.py").read_text(encoding="utf-8")
    assert f'settings.bge_dir / "{preflight.SEARCH.split("/")[1]}"' in service
    workflow = (REPO / ".github/workflows/ci.yml").read_text(encoding="utf-8")
    for repo in (preflight.SEARCH, *preflight.READING):
        assert repo in MANIFEST and repo in workflow


# --- Memory ---------------------------------------------------------------------------------------


def test_memory(tmp_path: Path) -> None:
    info = tmp_path / "meminfo"
    info.write_text("MemFree:  1 kB\nMemTotal:       4194304 kB\n", encoding="ascii")
    assert preflight.memory_gb(info) == 4
    assert preflight.memory_gb(tmp_path / "none") is None
    said = preflight.memory_problem(4.0)
    assert said is not None and "只能用 4.0 GB" in said and "LOW_MEMORY=yes" in said
    assert preflight.memory_problem(preflight.LEAST_GB) is None
    assert preflight.memory_problem(None) is None


# --- Settings -------------------------------------------------------------------------------------


@pytest.fixture
def env(monkeypatch: pytest.MonkeyPatch, settings: Settings) -> pytest.MonkeyPatch:
    monkeypatch.setenv("DATABASE_URL", settings.database_url.get_secret_value())
    monkeypatch.setenv("AUTH_SECRET", "a" * 32)
    return monkeypatch


@pytest.mark.parametrize(
    ("name", "value", "words"),
    [
        ("AUTH_SECRET", "shorter-secret", "AUTH_SECRET 至少要 32 个字符"),
        ("PUBLIC_URL", "http://192.168.1.5:3000", "都要 https"),
        ("PUBLIC_URL", "docmind.test", "要写完整的地址"),
        ("EXTRA_ORIGINS", "http://example.com", "都要 https"),
        ("QUESTIONS_PER_DAY", "many", "QUESTIONS_PER_DAY 要写一个数字"),
        ("QUESTIONS_PER_DAY", "0", "QUESTIONS_PER_DAY 要写一个数字"),
        ("API_DOCS", "maybe", "API_DOCS 只能写"),
        ("MAX_UPLOAD_MB", "x", "MAX_UPLOAD_MB 写得不对"),
    ],
)
def test_a_setting_that_is_wrong(
    env: pytest.MonkeyPatch, name: str, value: str, words: str
) -> None:
    assert preflight.setting_problems() == []
    env.setenv(name, value)
    [problem] = preflight.setting_problems()
    assert words in problem and value not in problem.replace("0 个", "")


def test_pictures_need_the_key_of_their_service() -> None:
    key = {"DOCMIND_DEEPSEEK_API_KEY": "x"}
    assert preflight.picture_problem("", {}) is None
    assert preflight.picture_problem("deepseek", key) is None
    assert "DOCMIND_DEEPSEEK_API_KEY" in (preflight.picture_problem("deepseek", {}) or "")
    assert "DOCMIND_DASHSCOPE_API_KEY" in (preflight.picture_problem("qwen", key) or "")
    assert "deepseek、qwen" in (preflight.picture_problem("gpt", key) or "")


# --- The database ---------------------------------------------------------------------------------


def test_a_database_of_a_newer_version(env: pytest.MonkeyPatch, in_session: InSession) -> None:
    known = preflight.revisions(REPO / "backend/migrations/versions")
    assert {"0001", "0007"} <= known
    assert asyncio.run(preflight.database_problem(known)) is None
    older = asyncio.run(preflight.database_problem({"0001"}))
    assert older is not None and "更新的 docmind" in older


def test_a_database_with_another_password(
    env: pytest.MonkeyPatch, settings: Settings, in_session: InSession
) -> None:
    async def add(session: AsyncSession) -> None:
        await session.execute(text("DROP ROLE IF EXISTS somebody"))
        await session.execute(text("CREATE ROLE somebody LOGIN PASSWORD 'right'"))

    in_session(add)
    url = make_url(settings.database_url.get_secret_value())
    for change, words in (
        ({"username": "somebody", "password": "wrong"}, "POSTGRES_PASSWORD"),
        ({"port": 1}, "连不上数据库"),
    ):
        wrong = url.set(**change)
        env.setenv("DATABASE_URL", wrong.render_as_string(hide_password=False))
        said = asyncio.run(preflight.database_problem({"0007"}))
        assert said is not None and words in said


# --- All of it ------------------------------------------------------------------------------------


def test_everything_that_is_wrong_is_said_at_once(
    env: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    env.chdir(REPO / "backend")
    env.setattr(preflight, "memory_gb", lambda: 4.0)
    env.setenv("MODELS_JSON", str(REPO / "scripts/models.json"))
    env.setenv("BGE_DIR", str(tmp_path / "BAAI"))
    env.setenv("MODELS_DIR", str(tmp_path / "docling"))
    env.setenv("QUESTIONS_PER_DAY", "many")
    env.setenv("PUBLIC_URL", "http://192.168.1.5:3000")
    assert preflight.main() == 1
    said = capsys.readouterr().out
    assert "有 5 件事要先处理" in said and "Traceback" not in said
    assert re.findall(r"^(\d)\.", said, re.M) == list("12345")
    # With everything there it starts, and says what is missing but not needed.
    env.setattr(preflight, "model_problems", lambda *_: [])
    env.setenv("QUESTIONS_PER_DAY", "5")
    env.delenv("PUBLIC_URL")
    env.setenv("LOW_MEMORY", "yes")
    env.setenv("DOCMIND_DASHSCOPE_API_KEY", "sk-other")
    assert preflight.main() == 0
    said = capsys.readouterr().out
    assert "sk-other" not in said
    assert "可以启动" in said and "DOCMIND_DEEPSEEK_API_KEY" in said and "4.0 GB" in said
    env.setenv("DOCMIND_DEEPSEEK_API_KEY", "sk-secret")
    assert preflight.main() == 0
    said = capsys.readouterr().out
    assert "DOCMIND_DEEPSEEK_API_KEY" not in said and "sk-secret" not in said


# --- .env -----------------------------------------------------------------------------------------


def test_a_new_env_has_secrets_of_its_own(setup: ModuleType) -> None:
    (one, done), (two, _) = (setup.settings(None, EXAMPLE, china=False) for _ in range(2))
    for name in ("AUTH_SECRET", "POSTGRES_PASSWORD"):
        assert len(setup.value_of(one, name)) >= 32 and setup.value_of(one, name) != "change-me"
        assert setup.value_of(one, name) != setup.value_of(two, name)
        assert setup.value_of(one, name) not in " ".join(done)
    # Everything else is as it was, the explanations too.
    changed = {a for a, b in zip(EXAMPLE.splitlines(), one.splitlines(), strict=True) if a != b}
    assert changed == {"AUTH_SECRET=", "POSTGRES_PASSWORD=change-me"}


def test_what_somebody_filled_in_stays(setup: ModuleType) -> None:
    mine = "POSTGRES_PASSWORD=own\nAUTH_SECRET=" + "s" * 40 + "\nDOCMIND_DEEPSEEK_API_KEY=sk-1\n"
    assert setup.settings(mine, EXAMPLE, china=False) == (mine, [])
    # Copied by hand, with only the password changed.
    text, done = setup.settings("POSTGRES_PASSWORD=own\nAUTH_SECRET=\n", EXAMPLE, china=False)
    assert setup.value_of(text, "POSTGRES_PASSWORD") == "own" and done == ["生成了 AUTH_SECRET"]


def test_mirrors_for_the_build(setup: ModuleType) -> None:
    text, _ = setup.settings(None, EXAMPLE, china=True)
    plain, _ = setup.settings(None, EXAMPLE, china=False)
    for name, address in setup.MIRRORS.items():
        assert setup.value_of(text, name) == address and not setup.value_of(plain, name)
        assert f"# {name}={address}\n" in EXAMPLE
        assert f"${{{name}:-" in COMPOSE
    assert text.count("NPM_REGISTRY=") == 1


def test_where_the_models_go(setup: ModuleType) -> None:
    def where(value: str) -> Path | None:
        found: Path | None = setup.folder(f"BGE_DIR={value}\n", "BGE_DIR", "./models/BAAI")
        return found

    assert where("") == where("./models/BAAI") == REPO / "models/BAAI"
    for outside in ("E:/models/BAAI", "/srv/models", "../models", "~/models"):
        assert where(outside) is None


# --- docker-compose.yml ---------------------------------------------------------------------------


def test_only_this_computer_can_open_it() -> None:
    ports = re.findall(r'^ {6}- "([^"]*:\d+)"$', COMPOSE, re.M)
    assert len(ports) == 2 == COMPOSE.count("    ports:")
    assert all(port.startswith("127.0.0.1:") for port in ports)
    services = re.split(r"^  (\w+):$", COMPOSE.split("\nnetworks:\n")[0], flags=re.M)
    by_name = dict(zip(services[1::2], services[2::2], strict=True))
    assert {"db", "models", "worker", "backend", "frontend"} <= set(by_name)
    for closed in ("db", "models", "worker", "check", "backup", "restore"):
        assert "ports:" not in by_name[closed]
    assert "network_mode" not in COMPOSE and "networks: [models]" in by_name["models"]
    assert re.search(r"^networks:\n  models:\n    internal: true$", COMPOSE, re.M)


def test_every_setting_of_the_example_is_used_and_explained() -> None:
    names = set(re.findall(r"^(?:# )?([A-Z_]+)=", EXAMPLE, re.M))
    # Docker compose itself looks at the last one.
    assert names == set(re.findall(r"\$\{([A-Z_]+)", COMPOSE)) | {"COMPOSE_PROJECT_NAME"}


def test_scripts_for_linux_have_no_windows_line_ends() -> None:
    assert re.search(r"^\*\.sh text eol=lf$", (REPO / ".gitattributes").read_text("utf-8"), re.M)
    for script in (REPO / "scripts").glob("*.sh"):
        assert b"\r" not in script.read_bytes(), script.name


def test_ci_runs_every_test_of_the_parser() -> None:
    """In the worker's image, which has no repository around it: the files are named one by one."""
    tests = REPO / "backend/tests"
    parsing = {p.name for p in tests.glob("test_*.py") if "mark.parsing" in p.read_text("utf-8")}
    workflow = (REPO / ".github/workflows/ci.yml").read_text(encoding="utf-8")
    [command] = re.findall(r"pytest -q -m parsing .*", workflow)
    assert set(re.findall(r"tests/(\w+\.py)", command)) == parsing - {Path(__file__).name}
