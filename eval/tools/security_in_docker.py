"""Tests with the real application in Docker (eval/METRICS.md sections 14 to 16 and 19).

    uv run --project eval python eval/tools/security_in_docker.py isolation [--fake]
    uv run --project eval python eval/tools/security_in_docker.py injection [--fake]
    uv run --project eval python eval/tools/security_in_docker.py harder [--fake]
    uv run --project eval python eval/tools/security_in_docker.py again [--fake]
    uv run --project eval python eval/tools/security_in_docker.py walk [--fake]
    uv run --project eval python eval/tools/security_in_docker.py down

`again` is a part of `harder` after D-035, `walk` how long questions take since then.
Run from the repository root; needs Docker and the .env of the project. The services get a project
name, a database and accounts of their own and open no port, so the normal stack can run next to
them. They keep running until `down`, which deletes their database and their images and nothing
else.

--fake uses a pretended large model: nothing is sent, nothing is paid, and the results go to a
folder of their own. What happens inside is in measure_isolation.py, measure_injection.py and
measure_harder.py, which run in the worker's image because they need LibreOffice.
"""

from __future__ import annotations

import argparse
import json
import os
import secrets
import subprocess
import sys
from pathlib import Path

EVAL = Path(__file__).resolve().parents[1]
REPO = EVAL.parent
sys.path.insert(0, str(EVAL / "tools"))

import ask_in_docker as docker  # noqa: E402

PRIVATE = REPO / "data/reports/p4"
ACCOUNTS = ("a@example.com", "b@example.com")
SCRIPTS = {
    "isolation": ["measure_isolation.py"],
    "injection": ["measure_injection.py"],
    "harder": ["measure_harder.py"],
    "again": ["measure_harder.py", "--again"],
    "walk": ["measure_walk.py"],
}


def compose(*arguments: str, fake: bool, **options: object) -> subprocess.CompletedProcess[str]:
    files = ["docker-compose.yml", "eval/compose.limits.yml", "eval/compose.security.yml"]
    files += ["eval/compose.fake.yml"] if fake else []
    command = ["docker", "compose", "-p", "docmind-p4"]
    command += [part for file in files for part in ("-f", file)]
    settings = {"cwd": REPO, "text": True, "encoding": "utf-8", "check": True} | options
    return subprocess.run([*command, *arguments], **settings)  # type: ignore[call-overload,no-any-return]  # noqa: S603


def passwords(fake: bool) -> dict[str, str]:
    """Made here, for accounts that exist only in this database. Never printed."""
    path = PRIVATE / "passwords.json"
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({email: secrets.token_urlsafe(16) for email in ACCOUNTS}))
    made: dict[str, str] = json.loads(path.read_text(encoding="utf-8"))
    for email, password in made.items():
        command = ["python", "-m", "app.cli", "create-user", "--email", email, "--password-stdin"]
        # Fails if the account is there already. Logging in shows whether the password fits.
        options = {"input": password, "check": False, "capture_output": True}
        compose("exec", "-T", "backend", *command, fake=fake, **options)
    return made


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("what", choices=[*SCRIPTS, "down"])
    parser.add_argument("--fake", action="store_true", help="a pretended large model")
    parser.add_argument("--no-build", action="store_true", help="the images are up to date")
    parser.add_argument("--only", help="injection: samples whose id contains this")
    args = parser.parse_args()
    docker.compose = compose  # for `compare_containers`
    if args.what == "down":
        compose("down", "--volumes", "--rmi", "local", fake=False)
        return
    # What the owner decided for the real thing (D-026), whatever .env says.
    os.environ["FIGURE_SERVICE"] = "" if args.fake else "deepseek"
    build = [] if args.no_build else ["--build"]
    compose("up", "--detach", "--wait", *build, *docker.SERVICES, fake=args.fake)
    docker.compare_containers(args.fake)
    print("容器里的代码和这里的一样", flush=True)
    environment = os.environ | {"TEST_PASSWORDS": json.dumps(passwords(args.fake))}
    options = ["--fake"] if args.fake else []
    options += ["--only", args.only] if args.only else []
    cache = REPO / "data/cache/p4"
    cache.mkdir(parents=True, exist_ok=True)
    for phase in ("p4", "p5"):
        (EVAL / "rows" / phase).mkdir(exist_ok=True)
    script, *more = SCRIPTS[args.what]
    result = compose(
        "run", "--rm", "--no-deps", "--user", "root",
        "--env", "TEST_PASSWORDS", "--env", "PYTHONDONTWRITEBYTECODE=1",
        "--volume", f"{REPO.as_posix()}:/repo:ro",
        "--volume", f"{PRIVATE.as_posix()}:/repo/data/reports/p4",
        "--volume", f"{cache.as_posix()}:/repo/data/cache/p4",
        "--volume", f"{(EVAL / 'rows/p4').as_posix()}:/repo/eval/rows/p4",
        "--volume", f"{(EVAL / 'rows/p5').as_posix()}:/repo/eval/rows/p5",
        "--workdir", "/repo", "worker",
        "python", f"eval/tools/{script}", *more, *options,
        fake=args.fake, env=environment, check=False,
    )  # fmt: skip
    raise SystemExit(result.returncode)


if __name__ == "__main__":
    main()
