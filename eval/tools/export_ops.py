"""Take the daily numbers of the docmind that runs here into eval/rows/ops/, for the README.

    cd eval
    uv run python tools/export_ops.py                  # shows what would be added, and asks
    uv run python tools/export_ops.py --project NAME   # of another docker compose project

Only for whoever publishes numbers about their own use, as the author does (PROJECT_SPEC section
8). Nothing runs this by itself, and docmind never writes these rows: a copy of the repository that
somebody uses for themselves has nothing to commit.

The rows come from `python -m app.cli daily --json`: one line for each day that is over, with
numbers only (eval/METRICS.md section 21). They are checked here once more before anything is
written. A day that is in the file already stays as it was published.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "eval"))

from evalset import ops  # noqa: E402


def running(project: str | None) -> str:
    """What the backend says. Its messages for people go to stderr and are shown as they are."""
    command = ["docker", "compose", *(["-p", project] if project else [])]
    command += ["exec", "-T", "backend", "python", "-m", "app.cli", "daily", "--json"]
    done = subprocess.run(  # noqa: S603
        command,
        cwd=REPO,
        stdin=subprocess.DEVNULL,  # or docker takes the answer to the question below
        stdout=subprocess.PIPE,
        encoding="utf-8",
        check=False,
    )
    if done.returncode != 0:
        raise SystemExit("没有问到。docmind 开着吗？docker compose ps")
    return done.stdout


def new_rows(old: Sequence[ops.Row], said: str) -> list[ops.Row]:
    rows = ops.parse(said)
    problems = ops.problems(rows)
    if problems:
        raise SystemExit("不符合约定，没有写：\n" + "\n".join(problems))
    there = {row["day"] for row in old}
    return [row for row in rows if row["day"] not in there]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--project", help="the docker compose project, if it is not the usual one")
    parser.add_argument("--file", type=Path, default=REPO / "eval/rows" / ops.FILE)
    args = parser.parse_args()
    path: Path = args.file
    old = ops.parse(path.read_text(encoding="utf-8")) if path.exists() else []
    new = new_rows(old, running(args.project))
    if not new:
        print("没有新的：每一天都已经在里面了，或者还没有人提问。今天的明天才算完。")
        return 0
    print(f"要加进 {path} 的 {len(new)} 行，一个字不多，一个字不少：\n")
    for row in new:
        print(ops.line(row))
    print("\n提交并推送以后，谁都能看到，而且收不回来。")
    if input("写进去就输入 yes，按回车：").strip() != "yes":
        print("没有写。")
        return 1
    path.parent.mkdir(parents=True, exist_ok=True)
    rows = sorted([*old, *new], key=lambda row: str(row["day"]))
    path.write_text("".join(f"{ops.line(row)}\n" for row in rows), encoding="utf-8", newline="\n")
    print("写好了。接着运行 uv run python verify.py --write，README 里的数字会跟着变。")
    return 0


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    raise SystemExit(main())
