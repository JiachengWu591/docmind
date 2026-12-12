"""Command line: python -m evalset <command> ...  (run from eval/ with `uv run`).

validate DIR [--public] [--no-files]   check a set against eval/FORMAT.md
stats DIR [--lock LOCK]                counts and distributions, as Markdown
add-doc DIR FILE --id ID --kind KIND --lang LANG [--title T]
                                       register a document (sha256 and pages filled in)
freeze DIR --lock LOCK --name NAME [--split] [--public] [--force]
                                       write the lock file (refuses while there are errors)
check DIR --lock LOCK [--public]       does the set still match its lock?
spotcheck DIR                          draw the 30 questions for the spot check before the freeze
annotate DIR [--port P] [--no-browser] the annotation tool, a web page on 127.0.0.1
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from pathlib import Path

from . import spotcheck
from .annotate import serve
from .documents import DOC_KINDS
from .lock import build_lock, compare, read_lock, write_lock
from .schema import DOC_LANGS, DRAFT_FILES, EvalSet, validate
from .stats import summarize
from .store import StoreError, add_doc, draft_log, read_drafts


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
    drafts = {
        "left": {name: len(read_drafts(args.dir, name)) for name in DRAFT_FILES},
        "deleted": draft_log(args.dir)["deleted"],
    }
    text = summarize(evalset, split, drafts, spotcheck.read(args.dir))
    if args.out:
        args.out.write_text(text + "\n", encoding="utf-8", newline="\n")
        print(f"已写入 {args.out}")
    else:
        print(text)
    return 0


def cmd_spotcheck(args: argparse.Namespace) -> int:
    evalset = validate(args.dir, check_files=False)
    if evalset.errors:
        _print_problems(evalset)
        print("有错误，先改好再抽。", file=sys.stderr)
        return 1
    try:
        data = spotcheck.draw(evalset)
    except StoreError as exc:
        print(exc, file=sys.stderr)
        return 1
    print(
        f"从 {sum(data['population'].values())} 道 Claude 起草的题里抽了 {len(data['items'])} 道，"
    )
    print(f"名单写进 {args.dir / spotcheck.PATH}。在标注工具的“抽查”页逐道核对。")
    return 0


def cmd_add_doc(args: argparse.Namespace) -> int:
    root: Path = args.dir.resolve()
    try:
        record = add_doc(
            root, args.file, doc_id=args.id, kind=args.kind, lang=args.lang, title=args.title
        )
    except StoreError as exc:
        print(exc, file=sys.stderr)
        return 1
    print(json.dumps(record, ensure_ascii=False))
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


def cmd_annotate(args: argparse.Namespace) -> int:
    return serve(args.dir, port=args.port, open_browser=not args.no_browser)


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

    p = sub.add_parser("spotcheck", help="冻结前抽查：从 Claude 起草的题里随机抽 30 道")
    p.add_argument("dir", type=Path)
    p.set_defaults(func=cmd_spotcheck)

    p = sub.add_parser("annotate", help="标注工具：本地网页，只监听 127.0.0.1")
    p.add_argument("dir", type=Path)
    p.add_argument("--port", type=int, default=8731)
    p.add_argument("--no-browser", action="store_true", help="不自动打开浏览器")
    p.set_defaults(func=cmd_annotate)

    args = parser.parse_args(argv)
    code: int = args.func(args)
    return code


if __name__ == "__main__":
    sys.exit(main())
