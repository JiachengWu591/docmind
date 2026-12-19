"""What people read first: how to install docmind, in two languages, the version, and the links.
The commands have to be the same, and real."""

import json
import re
import tomllib
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
ENGLISH, CHINESE = (
    (REPO / name).read_text(encoding="utf-8") for name in ("README.md", "README.zh.md")
)


def install(text: str) -> str:
    [part] = re.findall(r"<!-- install: start -->(.*)<!-- install: end -->", text, re.S)
    return str(part)


def blocks(text: str) -> list[str]:
    """Everything between ``` and ```, without the indentation inside of a list."""
    found = re.findall(r"^( *)```\n(.*?)^ *```$", install(text), re.S | re.M)
    return [re.sub(rf"^{indent}", "", block, flags=re.M) for indent, block in found]


def inline(text: str) -> list[str]:
    return re.findall(r"`(docker [^`]+|[A-Z_]{6,}(?:=[^`]*)?)`", install(text))


def test_the_commands_are_the_same_in_both_languages() -> None:
    assert len(blocks(ENGLISH)) > 15
    assert blocks(ENGLISH) == blocks(CHINESE)
    assert inline(ENGLISH) == inline(CHINESE)
    for text in (ENGLISH, CHINESE):
        assert "@@" not in text, "a number is still missing"


def test_they_are_about_what_there_is() -> None:
    compose = (REPO / "docker-compose.yml").read_text(encoding="utf-8")
    example = (REPO / ".env.example").read_text(encoding="utf-8")
    cli = (REPO / "backend/app/cli.py").read_text(encoding="utf-8")
    commands = "\n".join([*blocks(CHINESE), *inline(CHINESE)])
    services = re.findall(
        r"docker compose (?:run --rm|exec|logs(?: --tail \d+)?|build) ([a-z]+)", commands
    )
    services += " ".join(re.findall(r"docker compose stop ([a-z ]+)", commands)).split()
    assert {"check", "backend", "worker", "backup", "restore"} <= set(services)
    for service in set(services):
        assert re.search(rf"^  {service}:$", compose, re.M), service
    for command in re.findall(r"app\.cli ([a-z-]+)", commands):
        assert f'"{command}"' in cli
    for setting in re.findall(r"`([A-Z_]{6,})(?:=[^`]*)?`", install(CHINESE)):
        assert re.search(rf"^(?:# )?{setting}=", example, re.M), setting


def test_every_command_works_in_powershell_too() -> None:
    """PowerShell 5.1, which is on every Windows, knows neither && nor a backslash at the end."""
    for block in blocks(CHINESE):
        assert "&&" not in block and not re.search(r"\\$", block, re.M)
        if block.startswith(("docker", "git", "cd")):
            assert block.count("\n") == 1, "one command at a time, so that each can be copied"


def test_the_version_is_the_same_everywhere() -> None:
    def text(name: str) -> str:
        return (REPO / name).read_text(encoding="utf-8")

    found = {}
    for part in ("backend", "eval"):
        found[part] = tomllib.loads(text(f"{part}/pyproject.toml"))["project"]["version"]
        lock = tomllib.loads(text(f"{part}/uv.lock"))["package"]
        found[f"{part} lock"] = next(p["version"] for p in lock if p["name"] == f"docmind-{part}")
    # The web page shows this one.
    found["frontend"] = json.loads(text("frontend/package.json"))["version"]
    lock = json.loads(text("frontend/package-lock.json"))
    found["frontend lock"] = lock["version"]
    found["frontend lock, package"] = lock["packages"][""]["version"]
    for name, pattern in {
        "backend/app/__init__.py": r'__version__ = "(.+)"',
        "CHANGELOG.md": r"^## ([\d.]+)",
        "docs/PRIVACY.md": r"适用于 docmind ([\d.]+)，",
    }.items():
        match = re.search(pattern, text(name), re.M)
        found[name] = match[1] if match else None
    assert len(set(found.values())) == 1, found


def test_they_say_the_same_about_whether_it_is_released() -> None:
    changes = (REPO / "CHANGELOG.md").read_text(encoding="utf-8")
    [newest, *_] = re.findall(r"^## ([\d.]+)（(.+)）$", changes, re.M)
    waiting = newest[1] == "还没有发布"
    assert waiting or re.fullmatch(r"\d{4}-\d\d-\d\d", newest[1])
    assert (f"v{newest[0]} is being prepared for release" in ENGLISH) == waiting
    assert (f"准备发布 v{newest[0]}" in CHINESE) == waiting


def anchors(text: str) -> set[str]:
    """What GitHub makes of the headings."""
    headings = re.findall(
        r"^#+ (.+)$", re.sub(r"^ *```.*?^ *```$", "", text, flags=re.S | re.M), re.M
    )
    return {re.sub(r"[^\w\- ]", "", heading.lower()).replace(" ", "-") for heading in headings}


def test_every_link_inside_the_repository_leads_somewhere() -> None:
    pages = ["README.md", "README.zh.md", "CHANGELOG.md", "docs/PRIVACY.md"]
    pages += [str(path.relative_to(REPO)) for path in (REPO / "docs/releases").glob("*.md")]
    count = 0
    for page in pages:
        text = (REPO / page).read_text(encoding="utf-8")
        for link in re.findall(r"\]\(([^)\s]+)\)|src=\"([^\"]+)\"", text):
            address = "".join(link)
            if re.match(r"https?:", address):
                continue
            name, _, anchor = address.partition("#")
            target = (REPO / page).parent / name if name else REPO / page
            assert target.exists(), f"{page}: {address}"
            if anchor:
                there = target.read_text(encoding="utf-8")
                assert anchor in anchors(there), f"{page}: {address}"
            count += 1
    assert count > 20
