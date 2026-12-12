"""Validation of an evaluation set folder against eval/FORMAT.md.

Messages name the file, line and record id, never the question text: the private set must not
end up in logs or in the repository.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Literal, TypeGuard

from .documents import DOC_KINDS, count_pages, hidden_slides
from .jsonl import Line, Record, file_sha256, read_jsonl
from .tables import resolve

FILES = ("docs.jsonl", "qa.jsonl", "refusal.jsonl", "ocr.jsonl", "tables.jsonl")

LANGS = {"zh": "中文", "en": "英文"}
DOC_LANGS = {"zh": "中文", "en": "英文", "mixed": "中英混合"}

QA_TYPES = {
    "fact": "事实或定义：答案是正文里的一句话或一段话",
    "number": "数字：答案是一个数值、日期或数量（不在表格里）",
    "table": "表格：答案要从表格里读出来",
    "figure": "图片：答案在示意图、图表、截图或照片里",
    "formula": "公式：答案是公式，或要读懂公式",
    "multi": "综合：要把两处以上的内容合起来（跨页或跨文件）",
}

REFUSAL_TYPES = {
    "unrelated": "和资料的主题无关",
    "general_knowledge": "常识能答，但资料里没有写",
    "near_miss": "主题相关，但资料里没有这个细节",
    "false_premise": "问题的前提和资料不符",
}

PUBLIC_LICENSES = {"CC-BY-4.0", "CC-BY-SA-4.0", "CC0-1.0", "public-domain"}

# Who wrote a question (D-011) or a first OCR or table annotation (D-013). A record without
# "origin" was written by the annotator.
ORIGINS = {
    "self": "自己写的",
    "claude": "Claude 起草，原样采纳",
    "claude_edited": "Claude 起草，改过再采纳",
}

DRAFTS_DIR = "drafts"
QUESTION_FILES = ("qa.jsonl", "refusal.jsonl")
DRAFT_FILES = (*QUESTION_FILES, "ocr.jsonl", "tables.jsonl")
DRAFT_ID_PATTERNS = {
    "qa.jsonl": re.compile(r"^dq-\d{3,}$"),
    "refusal.jsonl": re.compile(r"^dr-\d{3,}$"),
    "ocr.jsonl": re.compile(r"^do-\d{3,}$"),
    "tables.jsonl": re.compile(r"^dt-\d{3,}$"),
}
DRAFT_ID_HINTS = {
    "qa.jsonl": "dq-001",
    "refusal.jsonl": "dr-001",
    "ocr.jsonl": "do-001",
    "tables.jsonl": "dt-001",
}

ID_PATTERNS = {
    "docs.jsonl": re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$"),
    "qa.jsonl": re.compile(r"^qa-\d{3,}$"),
    "refusal.jsonl": re.compile(r"^rf-\d{3,}$"),
    "ocr.jsonl": re.compile(r"^ocr-\d{3,}$"),
    "tables.jsonl": re.compile(r"^tb-\d{3,}$"),
}
ID_HINTS = {
    "docs.jsonl": "小写字母、数字、- 或 _，例如 d01",
    "qa.jsonl": "qa-001",
    "refusal.jsonl": "rf-001",
    "ocr.jsonl": "ocr-001",
    "tables.jsonl": "tb-001",
}

OCR_KINDS = {"photo", "screenshot", "scan_pdf"}
IMAGE_KINDS = {"photo", "screenshot"}

_CJK = re.compile(r"[㐀-鿿豈-﫿]")
_HEX64 = re.compile(r"^[0-9a-f]{64}$")
_NOT_WORD = re.compile(r"[\W_]+")


@dataclass(frozen=True)
class Spec:
    kind: type
    required: bool = True
    nonempty: bool = True


_OPT_STR = Spec(str, required=False)
_NOTE = Spec(str, required=False, nonempty=False)
_SOURCE = {"source": _OPT_STR, "source_license": _OPT_STR, "source_ref": _OPT_STR}

FIELDS: dict[str, dict[str, Spec]] = {
    "docs.jsonl": {
        "id": Spec(str),
        "file": Spec(str),
        "sha256": Spec(str),
        "pages": Spec(int),
        "kind": Spec(str),
        "lang": Spec(str),
        "title": _OPT_STR,
        "source_url": _OPT_STR,
        "license": _OPT_STR,
        "attribution": _OPT_STR,
        "changes": _OPT_STR,
        "shows": Spec(dict, required=False),
        "note": _NOTE,
    },
    "qa.jsonl": {
        "id": Spec(str),
        "question": Spec(str),
        "lang": Spec(str),
        "type": Spec(str),
        "answer_points": Spec(list),
        "evidence": Spec(list),
        **_SOURCE,
        "origin": _OPT_STR,
        "note": _NOTE,
    },
    "refusal.jsonl": {
        "id": Spec(str),
        "question": Spec(str),
        "lang": Spec(str),
        "type": Spec(str),
        "why_absent": Spec(str),
        "searched": Spec(list, required=False),
        **_SOURCE,
        "origin": _OPT_STR,
        "note": _NOTE,
    },
    "ocr.jsonl": {
        "id": Spec(str),
        "doc": Spec(str),
        "page": Spec(int),
        "text": Spec(str),
        "prefilled_from": _OPT_STR,
        "origin": _OPT_STR,
        "note": _NOTE,
    },
    "tables.jsonl": {
        "id": Spec(str),
        "doc": Spec(str),
        "pages": Spec(list),
        "caption": _OPT_STR,
        "header_rows": Spec(int),
        "header_cols": Spec(int, required=False),
        "rows": Spec(list),
        "prefilled_from": _OPT_STR,
        "origin": _OPT_STR,
        "note": _NOTE,
    },
}

EVIDENCE_FIELDS = {"doc": Spec(str), "page": Spec(int), "where": _OPT_STR}
SHOWS_FIELDS = {"doc": Spec(str), "page": Spec(int)}


@dataclass(frozen=True)
class Problem:
    severity: Literal["error", "warning"]
    file: str
    line: int | None
    rid: str | None
    message: str

    def __str__(self) -> str:
        where = self.file if self.line is None else f"{self.file}:{self.line}"
        who = f" [{self.rid}]" if self.rid else ""
        label = "错误" if self.severity == "error" else "提醒"
        return f"{where}{who} {label}：{self.message}"


@dataclass
class EvalSet:
    root: Path
    lines: dict[str, list[Line]] = field(default_factory=dict)
    problems: list[Problem] = field(default_factory=list)

    def records(self, name: str) -> list[Record]:
        return [line.record for line in self.lines.get(name, [])]

    @property
    def errors(self) -> list[Problem]:
        return [p for p in self.problems if p.severity == "error"]

    @property
    def warnings(self) -> list[Problem]:
        return [p for p in self.problems if p.severity == "warning"]


def _is(value: object, kind: type) -> bool:
    # bool is a subclass of int in Python; true/false is never a valid page number.
    if kind is int and isinstance(value, bool):
        return False
    return isinstance(value, kind)


def _is_int(value: object) -> TypeGuard[int]:
    return _is(value, int)


def check_fields(record: Record, specs: dict[str, Spec]) -> list[str]:
    """Unknown keys, missing keys, wrong types and empty values."""
    messages = [f"未知字段 {key!r}（拼错了？）" for key in record if key not in specs]
    for name, spec in specs.items():
        if name not in record:
            if spec.required:
                messages.append(f"缺少字段 {name!r}")
            continue
        value = record[name]
        if not _is(value, spec.kind):
            want = {str: "字符串", int: "整数", list: "列表", dict: "对象"}[spec.kind]
            messages.append(f"{name!r} 应该是{want}")
        elif (
            spec.nonempty
            and isinstance(value, str | list)
            and not (value.strip() if isinstance(value, str) else value)
        ):
            messages.append(f"{name!r} 不能为空")
    return messages


def _question_key(text: str) -> str:
    return _NOT_WORD.sub("", text).casefold()


class _Checker:
    def __init__(
        self, root: Path, *, public: bool, check_files: bool, drafts: bool = False
    ) -> None:
        self.set = EvalSet(root)
        self.public = public
        self.check_files = check_files
        self.drafts = drafts
        self.docs: dict[str, Record] = {}
        self.shown_by: dict[tuple[str, int], list[str]] = {}

    def path_of(self, name: str) -> Path:
        if self.drafts and name in DRAFT_FILES:
            return self.set.root / DRAFTS_DIR / name
        return self.set.root / name

    def label(self, name: str) -> str:
        return f"{DRAFTS_DIR}/{name}" if self.drafts and name in DRAFT_FILES else name

    def report(
        self, severity: Literal["error", "warning"], name: str, line: Line | None, msg: str
    ) -> None:
        rid = None
        if line is not None and isinstance(line.record.get("id"), str):
            rid = line.record["id"]
        number = line.number if line is not None else None
        self.set.problems.append(Problem(severity, self.label(name), number, rid, msg))

    def error(self, name: str, line: Line | None, msg: str) -> None:
        self.report("error", name, line, msg)

    def warn(self, name: str, line: Line | None, msg: str) -> None:
        self.report("warning", name, line, msg)

    # -- loading ------------------------------------------------------------------------------

    def load(self) -> None:
        root = self.set.root
        if not root.is_dir():
            self.error(str(root), None, "评测集目录不存在")
            return
        for name in FILES:
            if self.drafts and name not in (*DRAFT_FILES, "docs.jsonl"):
                continue
            path = self.path_of(name)
            if not path.exists():
                continue
            lines, parse_errors, bom = read_jsonl(path)
            if bom:
                self.warn(name, None, "文件开头有 UTF-8 BOM，已忽略；最好存成不带 BOM 的 UTF-8")
            for err in parse_errors:
                problem = Problem("error", self.label(name), err.number, None, err.message)
                self.set.problems.append(problem)
            self.set.lines[name] = lines
        if "docs.jsonl" not in self.set.lines:
            self.error("docs.jsonl", None, "缺少 docs.jsonl：每个评测集都要先登记文档")

    # -- per file -----------------------------------------------------------------------------

    def common(self, name: str) -> list[Line]:
        """Field checks and id checks shared by every file. Returns the lines worth checking
        further (those with a usable id)."""
        good: list[Line] = []
        seen: dict[str, int] = {}
        for line in self.set.lines.get(name, []):
            for msg in check_fields(line.record, FIELDS[name]):
                self.error(name, line, msg)
            rid = line.record.get("id")
            if not isinstance(rid, str):
                continue
            pattern = ID_PATTERNS[name]
            hint = ID_HINTS[name]
            if self.drafts and name in DRAFT_ID_PATTERNS:
                pattern, hint = DRAFT_ID_PATTERNS[name], DRAFT_ID_HINTS[name]
            if not pattern.match(rid):
                self.error(name, line, f"编号 {rid!r} 格式不对，应该像 {hint}")
            if rid in seen:
                self.error(name, line, f"编号重复，第 {seen[rid]} 行已经用过")
                continue
            seen[rid] = line.number
            origin = line.record.get("origin")
            if isinstance(origin, str) and "origin" in FIELDS[name] and origin not in ORIGINS:
                self.error(name, line, f"origin 只能是 {', '.join(ORIGINS)}")
            if self.drafts and name in DRAFT_FILES and "origin" in line.record:
                self.error(name, line, "草稿不写 origin：采纳时由标注工具填")
            good.append(line)
        return good

    def check_docs(self) -> None:
        name = "docs.jsonl"
        files: dict[str, str] = {}
        hashes: dict[str, str] = {}
        for line in self.common(name):
            rec = line.record
            self.docs[rec["id"]] = rec
            kind, lang = rec.get("kind"), rec.get("lang")
            if isinstance(kind, str) and kind not in DOC_KINDS:
                self.error(name, line, f"kind 只能是 {', '.join(DOC_KINDS)}")
            if isinstance(lang, str) and lang not in DOC_LANGS:
                self.error(name, line, f"lang 只能是 {', '.join(DOC_LANGS)}")
            pages = rec.get("pages")
            if _is_int(pages) and pages < 1:
                self.error(name, line, "pages 至少是 1")
            sha = rec.get("sha256")
            if isinstance(sha, str):
                if not _HEX64.match(sha):
                    self.error(name, line, "sha256 应该是 64 位小写十六进制")
                elif sha in hashes:
                    self.warn(name, line, f"和文档 {hashes[sha]} 是同一个文件（sha256 相同）")
                else:
                    hashes[sha] = rec["id"]
            if self.public:
                for key in ("source_url", "license", "attribution"):
                    if key not in rec:
                        self.error(name, line, f"公开演示集的文档必须写 {key!r}")
                lic = rec.get("license")
                if isinstance(lic, str) and lic not in PUBLIC_LICENSES:
                    self.error(name, line, f"license 只能是 {', '.join(sorted(PUBLIC_LICENSES))}")
            file = rec.get("file")
            if not isinstance(file, str):
                continue
            posix = PurePosixPath(file)
            if "\\" in file or posix.is_absolute() or ".." in posix.parts or ":" in file:
                self.error(name, line, "file 要写成评测集目录下的相对路径，用 / 分隔")
                continue
            if file in files:
                self.error(name, line, f"文件已经登记为文档 {files[file]}")
            files[file] = rec["id"]
            if isinstance(kind, str) and kind in DOC_KINDS:
                suffixes = DOC_KINDS[kind][1]
                if posix.suffix.lower() not in suffixes:
                    self.error(name, line, f"kind={kind} 的文件后缀应该是 {sorted(suffixes)}")
            if self.check_files:
                self.check_doc_file(line, self.set.root / file)
        if self.check_files:
            self.unregistered(set(files))
        self.check_shows()

    def check_shows(self) -> None:
        """`shows`: an image that is a screenshot or photo of one page of another document."""
        name = "docs.jsonl"
        for line in self.set.lines.get(name, []):
            rec = line.record
            shows = rec.get("shows")
            if not isinstance(shows, dict) or rec.get("id") not in self.docs:
                continue
            msgs = check_fields(shows, SHOWS_FIELDS)
            for msg in msgs:
                self.error(name, line, "shows：" + msg)
            if msgs:
                continue
            if rec.get("kind") not in IMAGE_KINDS:
                self.error(name, line, "只有截图和照片能写 shows（拍的是哪份文档的第几页）")
                continue
            target = self.docs.get(shows["doc"])
            if target is None or target.get("id") == rec.get("id"):
                self.error(name, line, f"shows 引用的文档 {shows['doc']!r} 没有登记")
                continue
            if target.get("kind") in IMAGE_KINDS or target.get("shows") is not None:
                self.error(name, line, "shows 要指向原文档，不能指向另一张图")
                continue
            pages = target.get("pages")
            page = shows["page"]
            if page < 1 or (isinstance(pages, int) and page > pages):
                self.error(name, line, f"shows：文档 {shows['doc']} 没有第 {page} 页")
                continue
            self.shown_by.setdefault((shows["doc"], page), []).append(str(rec["id"]))

    def check_doc_file(self, line: Line, path: Path) -> None:
        name, rec = "docs.jsonl", line.record
        if not path.is_file():
            self.error(name, line, "file 指向的文件不存在")
            return
        sha = rec.get("sha256")
        if isinstance(sha, str) and _HEX64.match(sha) and file_sha256(path) != sha:
            self.error(name, line, "文件的 sha256 和登记的不一样：文件改过了，页码可能已经变了")
        try:
            actual = count_pages(path)
        except Exception as exc:  # any parser failure is reported, not raised
            self.error(name, line, f"读不出页数：{type(exc).__name__}")
            return
        pages = rec.get("pages")
        if _is_int(pages) and pages != actual:
            self.error(name, line, f"登记的 pages={pages}，文件实际有 {actual} 页")
        if path.suffix.lower() == ".pptx" and (hidden := hidden_slides(path)):
            self.warn(
                name,
                line,
                f"有 {hidden} 张隐藏的幻灯片；转成 PDF 时会被跳过，后面的页码会和幻灯片编号对不上",
            )

    def unregistered(self, registered: set[str]) -> None:
        folder = self.set.root / "docs"
        if not folder.is_dir():
            return
        for path in sorted(folder.rglob("*")):
            if path.is_file():
                rel = path.relative_to(self.set.root).as_posix()
                if rel not in registered:
                    self.warn("docs.jsonl", None, f"{rel} 在 docs/ 里，但没有登记")

    def page_ref(self, name: str, line: Line, doc: object, page: object, label: str) -> None:
        if not isinstance(doc, str) or not _is_int(page):
            return  # type problems are reported by check_fields
        target = self.docs.get(doc)
        if target is None:
            self.error(name, line, f"{label}引用的文档 {doc!r} 没有在 docs.jsonl 里登记")
            return
        pages = target.get("pages")
        if not isinstance(page, int):
            return
        if page < 1 or (isinstance(pages, int) and page > pages):
            self.error(name, line, f"{label}文档 {doc} 没有第 {page} 页（共 {pages} 页）")

    def check_question(self, name: str, line: Line, types: dict[str, str]) -> None:
        rec = line.record
        lang, qtype, question = rec.get("lang"), rec.get("type"), rec.get("question")
        if isinstance(lang, str) and lang not in LANGS:
            self.error(name, line, "lang 只能是 zh 或 en（按提问用的语言）")
        if isinstance(qtype, str) and qtype not in types:
            self.error(name, line, f"type 只能是 {', '.join(types)}")
        if isinstance(question, str) and lang in LANGS:
            has_cjk = bool(_CJK.search(question))
            if lang == "en" and has_cjk:
                self.warn(name, line, "lang=en，但问题里有中文字符")
            if lang == "zh" and not has_cjk:
                self.warn(name, line, "lang=zh，但问题里没有中文字符")
        source = rec.get("source", "self")
        if isinstance(source, str) and source != "self":
            for key in ("source_license", "source_ref"):
                if key not in rec:
                    self.error(name, line, f"题目来自公开数据集（source={source}），要写 {key!r}")

    def check_qa(self) -> None:
        name = "qa.jsonl"
        for line in self.common(name):
            rec = line.record
            self.check_question(name, line, QA_TYPES)
            points = rec.get("answer_points")
            if isinstance(points, list):
                if any(not isinstance(p, str) or not p.strip() for p in points):
                    self.error(name, line, "answer_points 里每一条都要是非空字符串")
                if len(set(points)) != len(points):
                    self.error(name, line, "answer_points 里有重复的条目")
            evidence = rec.get("evidence")
            if not isinstance(evidence, list):
                continue
            seen: set[tuple[object, object]] = set()
            for k, item in enumerate(evidence, start=1):
                label = f"evidence 第 {k} 条："
                if not isinstance(item, dict):
                    self.error(name, line, f'{label}应该是 {{"doc": ..., "page": ...}}')
                    continue
                for msg in check_fields(item, EVIDENCE_FIELDS):
                    self.error(name, line, label + msg)
                key = (item.get("doc"), item.get("page"))
                if key in seen:
                    self.error(name, line, f"{label}和前面的条目重复")
                seen.add(key)
                self.page_ref(name, line, item.get("doc"), item.get("page"), label)
            if rec.get("type") == "multi" and len(seen) < 2:
                self.error(name, line, "type=multi 的题至少要标两处 evidence（每一处都是必需的）")
            elif rec.get("type") != "multi":
                self.check_shown_pages(name, line, seen)

    def check_shown_pages(self, name: str, line: Line, seen: set[tuple[object, object]]) -> None:
        """An image of a page and the page itself hold the same answer: list both (rule 3)."""
        for doc, page in sorted(seen, key=str):
            target = self.docs.get(doc) if isinstance(doc, str) else None
            shows = target.get("shows") if target else None
            if isinstance(shows, dict):
                original = (shows.get("doc"), shows.get("page"))
                if original not in seen:
                    self.warn(
                        name,
                        line,
                        f"{doc} 拍的是 {original[0]} 第 {original[1]} 页，答案位置也要列上那一页",
                    )
            if isinstance(doc, str) and isinstance(page, int):
                for image in self.shown_by.get((doc, page), []):
                    if (image, 1) not in seen:
                        self.warn(
                            name,
                            line,
                            f"{doc} 第 {page} 页也拍在 {image} 里；图上能看到完整答案的话，"
                            "答案位置也要列上它",
                        )

    def check_refusal(self) -> None:
        name = "refusal.jsonl"
        for line in self.common(name):
            self.check_question(name, line, REFUSAL_TYPES)
            searched = line.record.get("searched")
            if isinstance(searched, list):
                if any(not isinstance(k, str) or not k.strip() for k in searched):
                    self.error(name, line, "searched 里每一条都要是非空字符串（搜过的关键词）")
                elif not searched:
                    self.error(name, line, "searched 不能为空：没搜过就不写这个字段")

    def check_ocr(self) -> None:
        name = "ocr.jsonl"
        seen: dict[tuple[object, object], str] = {}
        for line in self.common(name):
            rec = line.record
            doc, page = rec.get("doc"), rec.get("page")
            self.page_ref(name, line, doc, page, "")
            if (doc, page) in seen:
                self.error(name, line, f"这一页已经由 {seen[(doc, page)]} 标过")
            seen[(doc, page)] = rec["id"]
            target = self.docs.get(doc) if isinstance(doc, str) else None
            if target is not None and target.get("kind") not in OCR_KINDS:
                kinds = sorted(OCR_KINDS)
                self.warn(name, line, f"文档 {doc} 的 kind 不是 {kinds}，确定要做 OCR 标注？")

    def check_tables(self) -> None:
        name = "tables.jsonl"
        for line in self.common(name):
            rec = line.record
            pages = rec.get("pages")
            if isinstance(pages, list):
                if any(not _is_int(p) for p in pages):
                    self.error(name, line, "pages 里每一项都要是整数页码")
                else:
                    for p in pages:
                        self.page_ref(name, line, rec.get("doc"), p, "")
                    if pages and pages != list(range(pages[0], pages[0] + len(pages))):
                        self.error(name, line, "pages 要从小到大、连续（跨页的表才写多页）")
            rows = rec.get("rows")
            if not isinstance(rows, list):
                continue
            if any(not isinstance(r, list) or any(not isinstance(c, str) for c in r) for r in rows):
                self.error(name, line, 'rows 要是二维列表，每一格都是字符串（空格子写 ""）')
                continue
            _, problems = resolve(rows)
            for msg in problems:
                self.error(name, line, msg)
            if problems or not rows:
                continue
            if not any(c.strip() for row in rows for c in row):
                self.error(name, line, "整张表都是空的")
                continue
            for key, limit, unit in (
                ("header_rows", len(rows), "行"),
                ("header_cols", len(rows[0]), "列"),
            ):
                value = rec.get(key)
                if _is_int(value) and not 0 <= value < limit:
                    self.error(name, line, f"{key}={value}，表格只有 {limit} {unit}")
            if len(rows) < 2:
                self.warn(name, line, "表格只有一行，确定吗？")

    def cross_file(self) -> None:
        seen: dict[str, tuple[str, str]] = {}
        for name in ("qa.jsonl", "refusal.jsonl"):
            for line in self.set.lines.get(name, []):
                question, rid = line.record.get("question"), line.record.get("id")
                if not isinstance(question, str) or not isinstance(rid, str):
                    continue
                key = _question_key(question)
                if key in seen:
                    other_file, other_id = seen[key]
                    self.error(name, line, f"问题和 {other_file} 里的 {other_id} 重复")
                else:
                    seen[key] = (name, rid)

    def run(self) -> EvalSet:
        self.load()
        if self.set.errors and not self.set.lines:
            return self.set
        self.check_docs()
        self.check_qa()
        self.check_refusal()
        self.check_ocr()
        self.check_tables()
        self.cross_file()
        return self.set


def validate(root: Path, *, public: bool = False, check_files: bool = True) -> EvalSet:
    """Load and check a set. `public` requires source and license fields on every document;
    `check_files=False` skips the document files (hashes and page counts)."""
    return _Checker(root, public=public, check_files=check_files).run()


def validate_drafts(root: Path) -> EvalSet:
    """Check the drafts in <set>/drafts/ (Claude's drafts waiting for review, D-011 and D-013)
    with the same rules as the set, against the set's documents. Draft ids are dq-001, dr-001,
    do-001 and dt-001."""
    return _Checker(root, public=False, check_files=False, drafts=True).run()


def count(values: list[object]) -> dict[str, int]:
    return dict(sorted(Counter(str(v) for v in values).items()))
