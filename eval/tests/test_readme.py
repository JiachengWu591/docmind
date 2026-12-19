"""How to install docmind stands in two languages. The commands have to be the same, and real."""

import re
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
