"""Write, or compare, the list of everything that decides the result on the test set.

    uv run --project backend python eval/tools/freeze_test.py write
    uv run --project eval python eval/tools/freeze_test.py check

Run from the repository root. `write` makes eval/locks/p3_test.json, see evalset/frozen.py; it
refuses once the test questions were asked. eval/tools/ask_in_docker.py compares by itself before
it asks them. The settings in the file are for people to read: what is compared are the files.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
from datetime import date
from pathlib import Path

EVAL = Path(__file__).resolve().parents[1]
REPO = EVAL.parent
sys.path[:0] = [str(EVAL), str(EVAL / "tools"), str(REPO / "backend")]

from ask_in_docker import DECIDED, unchanged_since_decided  # noqa: E402

from evalset import frozen  # noqa: E402

MANIFEST = EVAL / "locks" / "p3_test.json"
NOTES = REPO / "data/reports/p3/answers/test.run.json"


def write() -> None:
    from answer.pipeline import MIN_SIMILARITY, PASSAGES
    from answer.prompt import SYSTEM
    from app.providers import DEEPSEEK

    if NOTES.exists():
        raise SystemExit("test 已经开跑，冻结清单不能再改")
    unchanged_since_decided()
    command = ["git", "rev-parse", f"{DECIDED}^{{commit}}"]
    commit = subprocess.run(command, cwd=REPO, text=True, capture_output=True, check=True)  # noqa: S603
    manifest = {
        "written": date.today().isoformat(),
        "backend_is_that_of": commit.stdout.strip(),
        "settings": {
            "search": "vector",
            "passages": PASSAGES,
            "min_similarity": MIN_SIMILARITY,
            "picture_descriptions": True,
            "model": DEEPSEEK.model,
            "prompt_sha256": hashlib.sha256(SYSTEM.encode()).hexdigest(),
        },
        **frozen.build(REPO),
    }
    text = json.dumps(manifest, ensure_ascii=False, indent=1) + "\n"
    MANIFEST.write_text(text, encoding="utf-8", newline="\n")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("step", choices=["write", "check"])
    if parser.parse_args().step == "write":
        write()
    try:
        digest = frozen.check(REPO, MANIFEST)
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc
    listed = frozen.read(MANIFEST)
    print(f"{len(listed['files'])} 个文件、{len(listed['rules'])} 条规则都和冻结清单一致")
    print(f"eval/locks/{MANIFEST.name} 的 sha256：{digest}")


if __name__ == "__main__":
    main()
