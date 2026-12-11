"""Command line: python -m evalset <command> ...  (run from eval/ with `uv run`).

validate DIR [--public] [--no-files]   check a set against eval/FORMAT.md
stats DIR [--lock LOCK]                counts and distributions, as Markdown
add-doc DIR FILE --id ID --kind KIND --lang LANG [--title T]
                                       register a document (sha256 and pages filled in)
freeze DIR --lock LOCK --name NAME [--split] [--public] [--force]
                                       write the lock file (refuses while there are errors)
check DIR --lock LOCK [--public]       does the set still match its lock?
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from pathlib import Path

from .documents import DOC_KINDS, count_pages
from .jsonl import file_sha256
from .lock import build_lock, compare, read_lock, write_lock
from .schema import DOC_LANGS, EvalSet, validate
from .stats import summarize


def _print_problems(evalset: EvalSet) -> None:
    for problem in evalset.problems:
        print(problem)
    counts = {name: len(lines) for name, lines in evalset.lines.items()}
    print(f"{evalset.root}：{counts}；{len(evalset.errors)} 个错误，{len(evalset.warnings)} 个提醒")


def cmd_validate(args: argparse.Namespace) -> int:
    evalset = validate(args.dir, public=args.public, check_files=not args.no_files)
    _print_problems(evalset)
    return 1 if evalset.errors else 0


def cmd_stats(args: argparse.Namespace) -> int:
    evalset = validate(args.dir, check_files=False)
    split = read_lock(args.lock).get("split") if args.lock else None
    text = summarize(evalset, split)
    if args.out:
        args.out.write_text(text + "\n", encoding="utf-8", newline="\n")
        print(f"已写入 {args.out}")
    else:
        print(text)
    return 0


def cmd_add_doc(args: argparse.Namespace) -> int:
    root: Path = args.dir.resolve()
    path: Path = args.file.resolve()
    if not path.is_relative_to(root):
        print(f"文件要放在评测集目录 {root} 里面（建议放进 docs/）", file=sys.stderr)
        return 1
    record = {
        "id": args.id,
        "file": path.relative_to(root).as_posix(),
        "sha256": file_sha256(path),
        "pages": count_pages(path),
        "kind": args.kind,
        "lang": args.lang,
    }
    if args.title:
        record["title"] = args.title
    docs = root / "docs.jsonl"
    existing = docs.read_text(encoding="utf-8-sig") if docs.exists() else ""
    if existing and not existing.endswith("\n"):
        existing += "\n"
    line = json.dumps(record, ensure_ascii=False)
    docs.write_text(existing + line + "\n", encoding="utf-8", newline="\n")
    print(line)
    evalset = validate(root, check_files=True)
    _print_problems(evalset)
    return 1 if evalset.errors else 0


def cmd_freeze(args: argparse.Namespace) -> int:
    evalset = validate(args.dir, public=args.public)
    if evalset.errors:
        _print_problems(evalset)
        print("有错误，不冻结。", file=sys.stderr)
        return 1
    if args.lock.exists() and not args.force:
        print(
            f"{args.lock} 已经存在。冻结之后再改要先经项目所有者同意；确定要重新冻结就加 --force。",
            file=sys.stderr,
        )
        return 1
    lock = build_lock(
        evalset,
        name=args.name,
        frozen_on=args.date or dt.date.today().isoformat(),
        split=args.split,
    )
    write_lock(args.lock, lock)
    print(f"已写入 {args.lock}")
    print(summarize(evalset, lock["split"]))
    return 0


def cmd_check(args: argparse.Namespace) -> int:
    evalset = validate(args.dir, public=args.public)
    diffs = compare(read_lock(args.lock), evalset)
    for problem in evalset.errors:
        print(problem)
    for diff in diffs:
        print(f"和锁文件不一致：{diff}")
    if evalset.errors or diffs:
        return 1
    print(f"{args.dir} 和 {args.lock} 一致。")
    return 0


def main(argv: list[str] | None = None) -> int:
    # A console shows any character; a pipe or file gets UTF-8 instead of the ANSI code page.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            if stream.isatty():
                stream.reconfigure(errors="backslashreplace")
            else:
                stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    parser = argparse.ArgumentParser(prog="python -m evalset", description="docmind 评测集工具")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("validate", help="校验评测集")
    p.add_argument("dir", type=Path)
    p.add_argument("--public", action="store_true", help="公开演示集：文档必须写来源和许可证")
    p.add_argument("--no-files", action="store_true", help="不检查文档文件（哈希和页数）")
    p.set_defaults(func=cmd_validate)

    p = sub.add_parser("stats", help="统计数量和分布（Markdown）")
    p.add_argument("dir", type=Path)
    p.add_argument("--lock", type=Path, help="锁文件：一并列出 dev / test 切分")
    p.add_argument("--out", type=Path, help="写进这个文件（UTF-8），不打印")
    p.set_defaults(func=cmd_stats)

    p = sub.add_parser("add-doc", help="登记一份文档：自动算 sha256 和页数")
    p.add_argument("dir", type=Path)
    p.add_argument("file", type=Path)
    p.add_argument("--id", required=True)
    p.add_argument("--kind", required=True, choices=sorted(DOC_KINDS))
    p.add_argument("--lang", required=True, choices=sorted(DOC_LANGS))
    p.add_argument("--title")
    p.set_defaults(func=cmd_add_doc)

    p = sub.add_parser("freeze", help="冻结：写锁文件")
    p.add_argument("dir", type=Path)
    p.add_argument("--lock", type=Path, required=True)
    p.add_argument("--name", required=True)
    p.add_argument("--split", action="store_true", help="按固定种子切 dev / test")
    p.add_argument("--public", action="store_true")
    p.add_argument("--force", action="store_true")
    p.add_argument("--date", help="冻结日期，默认今天（YYYY-MM-DD）")
    p.set_defaults(func=cmd_freeze)

    p = sub.add_parser("check", help="检查评测集和锁文件是否一致")
    p.add_argument("dir", type=Path)
    p.add_argument("--lock", type=Path, required=True)
    p.add_argument("--public", action="store_true")
    p.set_defaults(func=cmd_check)

    args = parser.parse_args(argv)
    code: int = args.func(args)
    return code


if __name__ == "__main__":
    sys.exit(main())
