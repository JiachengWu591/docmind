"""Start the whole application in Docker, limited like the server, and ask it the questions.

    uv run --project eval python eval/tools/ask_in_docker.py --name rehearsal --fake
    uv run --project eval python eval/tools/ask_in_docker.py --name test --split test \
        --release "who released it, and when"
    uv run --project eval python eval/tools/ask_in_docker.py --down

Run from the repository root; needs Docker and the .env of the project. One command for dev and
for test, and for going on after a break: run the same one again. The services keep running
afterwards, and keep their database, until --down; a run that was interrupted needs them.

Before anything is asked: the files of eval/locks/p3_test.json are compared (for test), and the
code inside the running containers with the code here. What happens then is the step `http` of
eval/tools/measure_answers.py, which runs in the worker's image because the parsed documents and
the code that puts them into a space need it.
"""

from __future__ import annotations

import argparse
import os
import secrets
import subprocess
import sys
from pathlib import Path

EVAL = Path(__file__).resolve().parents[1]
REPO = EVAL.parent
sys.path.insert(0, str(EVAL))

from evalset import frozen  # noqa: E402

PROJECT = "docmind-eval"
EMAIL = "eval@example.com"
PRIVATE = REPO / "data/reports/p3"
SERVICES = ["db", "models", "backend", "worker"]
# The state of the application that D-024 to D-027 were decided on.
DECIDED = "2e43b05"


def compose(*arguments: str, fake: bool, **options: object) -> subprocess.CompletedProcess[str]:
    files = ["docker-compose.yml", "eval/compose.limits.yml"]
    files += ["eval/compose.fake.yml"] if fake else []
    command = ["docker", "compose", "-p", PROJECT]
    command += [part for file in files for part in ("-f", file)]
    settings = {"cwd": REPO, "text": True, "encoding": "utf-8", "check": True} | options
    return subprocess.run([*command, *arguments], **settings)  # type: ignore[call-overload,no-any-return]  # noqa: S603


def unchanged_since_decided() -> None:
    """The application itself, as git sees it: committed, uncommitted and new files."""
    for command in (
        ["git", "diff", "--name-only", DECIDED, "--", "backend", "docker-compose.yml"],
        ["git", "status", "--porcelain", "--", "backend", "docker-compose.yml"],
    ):
        changed = subprocess.run(command, cwd=REPO, text=True, capture_output=True, check=True)  # noqa: S603
        if changed.stdout.strip():
            raise SystemExit(f"backend/ 和 {DECIDED} 不一样：\n{changed.stdout}")


def compare_containers(fake: bool) -> None:
    """The images could be older than the code."""
    script = (
        "import hashlib, pathlib\n"
        "for p in sorted(pathlib.Path('/app').glob('*/*.py')):\n"
        "    print(hashlib.sha256(p.read_bytes().replace(b'\\r\\n', b'\\n')).hexdigest(), p)"
    )
    for service in ("backend", "models", "worker"):
        listed = compose(
            "exec", "-T", service, "python", "-c", script, fake=fake, capture_output=True
        )
        found = [line.split(" ", 1) for line in listed.stdout.splitlines()]
        if not found:
            raise SystemExit(f"{service} 里没有代码")
        for digest, path in found:
            here = REPO / "backend" / Path(path).relative_to("/app")
            if not here.exists() or frozen.digest(here.read_bytes()) != digest:
                raise SystemExit(f"{service} 的镜像和这里的代码不一样：{path}")


def account(fake: bool) -> str:
    """A password of its own, kept with the private results, for an account of the same name."""
    path = PRIVATE / "eval_password.txt"
    if not path.exists():
        path.write_text(secrets.token_urlsafe(16), encoding="utf-8")
    password = path.read_text(encoding="utf-8")
    command = ["python", "-m", "app.cli", "create-user", "--email", EMAIL, "--password-stdin"]
    # It fails if the account is there already; then logging in shows whether that is so.
    options = {"input": password, "check": False, "capture_output": True}
    compose("exec", "-T", "backend", *command, fake=fake, **options)
    return password


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--name", help="of the files with the answers")
    parser.add_argument("--split", choices=["dev", "test"], default="dev")
    parser.add_argument("--fake", action="store_true", help="dev only: a pretended large model")
    parser.add_argument("--first", type=int, help="dev only: so many questions")
    parser.add_argument("--release", default="", help="test only: who released it, and when")
    parser.add_argument("--pause", type=float, help="seconds before a question is asked again")
    parser.add_argument("--no-build", action="store_true", help="the images are up to date")
    parser.add_argument("--down", action="store_true", help="remove everything, the database too")
    args = parser.parse_args()
    if args.down:
        compose("down", "--volumes", "--rmi", "local", fake=False)
        return
    if not args.name:
        parser.error("--name is missing")
    if args.split == "test":
        if args.fake or args.first or args.pause is not None:
            raise SystemExit("test 只能用真的大模型问全部的题")
        unchanged_since_decided()
        try:
            manifest = frozen.check(REPO, EVAL / "locks" / "p3_test.json")
        except ValueError as exc:
            raise SystemExit(f"不跑：{exc}") from exc
        print("冻结清单核对过了：", manifest[:16], flush=True)

    build = [] if args.no_build else ["--build"]
    compose("up", "--detach", "--wait", *build, *SERVICES, fake=args.fake)
    compare_containers(args.fake)
    print("容器里的代码和这里的一样", flush=True)
    options = ["--name", args.name, "--split", args.split, "--email", EMAIL]
    options += ["--first", str(args.first)] if args.first else []
    options += ["--release", args.release] if args.release else []
    options += ["--pause", str(args.pause)] if args.pause is not None else []
    options += ["--spent", "spent-fake.jsonl"] if args.fake else []
    environment = os.environ | {"SMOKE_PASSWORD": account(args.fake)}
    result = compose(
        "run", "--rm", "--no-deps", "--env", "SMOKE_PASSWORD", "--env", "PYTHONDONTWRITEBYTECODE=1",
        "--volume", f"{REPO.as_posix()}:/repo:ro",
        "--volume", f"{PRIVATE.as_posix()}:/repo/data/reports/p3",
        "--workdir", "/repo", "worker",
        "python", "eval/tools/measure_answers.py", "http", "data/eval_private", *options,
        fake=args.fake, env=environment, check=False,
    )  # fmt: skip
    raise SystemExit(result.returncode)


if __name__ == "__main__":
    main()
