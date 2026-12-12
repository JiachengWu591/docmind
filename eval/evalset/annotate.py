"""The annotation tool: a local web page for writing the private set (eval/FORMAT.md).

    uv run python -m evalset annotate ../data/eval_private

It shows the document pages and records questions, answer locations, OCR text and tables
straight into the set's JSONL files. It never calls retrieval or a language model and makes no
network requests, so it cannot show a system's answer (FORMAT §3 rule 1); OCR and tables start
from the Docling prefill (eval/tools/docling_prefill.py) as D-003 asks.

Only 127.0.0.1 is served. Requests must name this host and port (no DNS rebinding) and every
change is a JSON POST (no cross-site forms). The request log has method, path and status only:
question text travels in POST bodies and never reaches the log.
"""

from __future__ import annotations

import json
import socket
import sys
import threading
import webbrowser
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import asdict
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import parse_qs, urlsplit

from . import prefill, spotcheck, store
from .documents import DOC_KINDS, IMAGE_SUFFIXES
from .jsonl import Record
from .render import IMAGE_TYPES, pdf_page_texts, render_pdf_page
from .schema import (
    DOC_LANGS,
    DRAFT_FILES,
    FILES,
    LANGS,
    OCR_KINDS,
    ORIGINS,
    QA_TYPES,
    REFUSAL_TYPES,
    validate,
    validate_drafts,
)
from .search import search
from .tables import resolve

STATIC = Path(__file__).parent / "static"
STATIC_FILES = {
    "/": ("annotate.html", "text/html; charset=utf-8"),
    "/static/annotate.js": ("annotate.js", "text/javascript; charset=utf-8"),
    "/static/annotate.css": ("annotate.css", "text/css; charset=utf-8"),
}
SCALES = (1.0, 1.5, 2.0, 3.0)
TARGETS = {"qa.jsonl": 100, "refusal.jsonl": 30, "ocr.jsonl": 20, "tables.jsonl": 30}
MAX_BODY = 4 << 20
FOLDER_KINDS = {"screenshots": ("screenshot", "shot"), "photos": ("photo", "photo")}
SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; "
        "connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
}


class ApiError(Exception):
    def __init__(self, status: HTTPStatus, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


class App:
    """Everything the page can ask for. One lock: one annotator, and PDFium is not thread-safe."""

    def __init__(self, root: Path) -> None:
        self.root = root.resolve()
        self.lock = threading.RLock()
        self.images: OrderedDict[tuple[str, str, int, float], bytes] = OrderedDict()
        self.texts: dict[tuple[str, str], list[str]] = {}

    # -- documents ------------------------------------------------------------------------------

    def docs(self) -> dict[str, Record]:
        evalset = validate(self.root, check_files=False)
        return {str(r["id"]): r for r in evalset.records("docs.jsonl") if "id" in r}

    def doc(self, doc_id: str) -> Record:
        doc = self.docs().get(doc_id)
        if doc is None:
            raise ApiError(HTTPStatus.NOT_FOUND, f"没有登记文档 {doc_id!r}")
        return doc

    def doc_path(self, doc: Record) -> Path:
        path = (self.root / str(doc["file"])).resolve()
        if not path.is_relative_to(self.root) or not path.is_file():
            raise ApiError(HTTPStatus.NOT_FOUND, f"文档 {doc['id']} 的文件不在评测集目录里")
        return path

    def unregistered(self, docs: dict[str, Record]) -> list[dict[str, str]]:
        folder = self.root / "docs"
        if not folder.is_dir():
            return []
        known = {str(d.get("file")) for d in docs.values()}
        ids = list(docs)
        out = []
        for path in sorted(folder.rglob("*")):
            rel = path.relative_to(self.root).as_posix()
            if not path.is_file() or rel in known:
                continue
            kind, prefix = FOLDER_KINDS.get(path.parent.name, ("", "d"))
            if not kind and path.suffix.lower() in IMAGE_SUFFIXES:
                kind = "screenshot"
            doc_id = store.next_id(prefix, ids, width=2)
            ids.append(doc_id)
            out.append({"file": rel, "kind": kind, "id": doc_id})
        return out

    # -- read -----------------------------------------------------------------------------------

    def state(self) -> dict[str, Any]:
        evalset = validate(self.root, check_files=False)
        docs = {str(r["id"]): r for r in evalset.records("docs.jsonl") if "id" in r}
        prefilled = {d for d, rec in docs.items() if prefill.load(self.root, rec) is not None}
        return {
            "root": str(self.root),
            "docs": [
                {
                    key: rec.get(key)
                    for key in ("id", "file", "kind", "lang", "pages", "title", "shows")
                }
                | {"prefill": doc_id in prefilled or isinstance(rec.get("shows"), dict)}
                for doc_id, rec in docs.items()
            ],
            "unregistered": self.unregistered(docs),
            "counts": {name: len(evalset.lines.get(name, [])) for name in FILES},
            "drafts": {name: len(store.read_drafts(self.root, name)) for name in DRAFT_FILES},
            "targets": TARGETS,
            "errors": len(evalset.errors),
            "warnings": len(evalset.warnings),
            "labels": {
                "kinds": {k: v[0] for k, v in DOC_KINDS.items()},
                "doc_langs": DOC_LANGS,
                "langs": LANGS,
                "qa_types": QA_TYPES,
                "refusal_types": REFUSAL_TYPES,
                "ocr_kinds": sorted(OCR_KINDS),
                "origins": ORIGINS,
            },
        }

    def records(self, name: str) -> dict[str, Any]:
        if name not in store.EDITABLE:
            raise ApiError(HTTPStatus.BAD_REQUEST, f"不认识的文件 {name!r}")
        evalset = validate(self.root, check_files=False)
        problems: dict[str, list[str]] = {}
        for p in evalset.problems:
            if p.file == name and p.rid:
                problems.setdefault(p.rid, []).append(str(p))
        return {"records": evalset.records(name), "problems": problems}

    def image(self, doc_id: str, page: int, scale: float) -> tuple[bytes, str]:
        doc = self.doc(doc_id)
        path = self.doc_path(doc)
        pages = doc.get("pages")
        if not isinstance(pages, int) or not 1 <= page <= pages:
            raise ApiError(HTTPStatus.NOT_FOUND, f"文档 {doc_id} 没有第 {page} 页")
        suffix = path.suffix.lower()
        if suffix in IMAGE_TYPES:
            return path.read_bytes(), IMAGE_TYPES[suffix]
        if suffix != ".pdf":
            raise ApiError(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, f"{suffix} 文件不能直接显示")
        if scale not in SCALES:
            scale = 2.0
        key = (doc_id, str(doc.get("sha256")), page, scale)
        if key not in self.images:
            self.images[key] = render_pdf_page(path, page, scale)
            while len(self.images) > 48:
                self.images.popitem(last=False)
        self.images.move_to_end(key)
        return self.images[key], "image/png"

    def page_prefill(self, doc_id: str, page: int) -> dict[str, Any]:
        doc = self.doc(doc_id)
        result = prefill.page(self.root, doc, page)
        shown = self.shown_text(doc)
        if shown is not None:  # a picture of a PDF page: its text layer beats OCR (D-011)
            result["tool"], result["text"] = shown
        return result

    def shown_text(self, doc: Record) -> tuple[str, str] | None:
        """For an image whose `shows` names a PDF page: (label, that page's text layer)."""
        shows = doc.get("shows")
        if not isinstance(shows, dict):
            return None
        target = self.docs().get(str(shows.get("doc")))
        page = shows.get("page")
        if target is None or not isinstance(page, int):
            return None
        texts = self.doc_texts(target)
        if not 1 <= page <= len(texts) or not str(target["file"]).lower().endswith(".pdf"):
            return None
        label = f"{target['id']} 第 {page} 页的 PDF 文字层（pypdfium2）"
        return label, texts[page - 1]

    def doc_texts(self, doc: Record) -> list[str]:
        """Text of every page: the PDF text layer, or the OCR prefill of an image."""
        key = (str(doc["id"]), str(doc.get("sha256")))
        if key not in self.texts:
            path = self.doc_path(doc)
            if path.suffix.lower() == ".pdf":
                texts = pdf_page_texts(path)
            else:
                texts = prefill.texts(self.root, doc)
            self.texts[key] = [t.replace("\r\n", "\n").replace("\r", "\n") for t in texts]
        return self.texts[key]

    def page_texts(self) -> dict[str, list[str]]:
        return {doc_id: self.doc_texts(doc) for doc_id, doc in self.docs().items()}

    def page_text(self, doc_id: str, page: int) -> dict[str, Any]:
        """What the viewer shows under the page: text to copy key words from."""
        doc = self.doc(doc_id)
        pages = doc.get("pages")
        if not isinstance(pages, int) or not 1 <= page <= pages:
            raise ApiError(HTTPStatus.NOT_FOUND, f"文档 {doc_id} 没有第 {page} 页")
        shown = self.shown_text(doc)
        if shown is not None:
            return {"source": shown[0], "text": shown[1]}
        if str(doc["file"]).lower().endswith(".pdf"):
            return {"source": "PDF 文字层", "text": self.doc_texts(doc)[page - 1]}
        text = self.doc_texts(doc)[page - 1]
        if not text:
            return {"source": "还没有 OCR 预填", "text": ""}
        return {"source": "Docling OCR 预填（可能有识别错误）", "text": text}

    # -- write ----------------------------------------------------------------------------------

    def save(self, body: dict[str, Any]) -> dict[str, Any]:
        name, record, new = body.get("file"), body.get("record"), body.get("new")
        if not isinstance(name, str) or not isinstance(record, dict):
            raise ApiError(HTTPStatus.BAD_REQUEST, "要有 file 和 record")
        if _is_blank(name, record):
            raise ApiError(HTTPStatus.BAD_REQUEST, "内容是空的，没有保存")
        record = dict(record)
        if new:
            record.pop("origin", None)  # written here, by the annotator
        elif name in DRAFT_FILES:
            # The origin is the stored one, whatever the page sends; an accepted draft whose
            # content changes becomes "claude_edited" (D-011, D-013).
            old = {r.get("id"): r for r in validate(self.root, check_files=False).records(name)}
            before = old.get(record.get("id"))
            if before is not None:
                stored = before.get("origin")
                if stored is None:
                    record.pop("origin", None)
                else:
                    record["origin"] = stored
                if stored == "claude" and not store.same_content(name, before, record):
                    record["origin"] = "claude_edited"
        try:
            rid = store.save(self.root, name, record, new=bool(new))
        except store.StoreError as exc:
            raise ApiError(HTTPStatus.CONFLICT, str(exc)) from exc
        evalset = validate(self.root, check_files=False)
        problems = [str(p) for p in evalset.problems if p.rid == rid and p.file == name]
        return {"id": rid, "problems": problems}

    def delete(self, body: dict[str, Any]) -> dict[str, Any]:
        name, rid = body.get("file"), body.get("id")
        if not isinstance(name, str) or not isinstance(rid, str):
            raise ApiError(HTTPStatus.BAD_REQUEST, "要有 file 和 id")
        try:
            store.delete(self.root, name, rid)
        except store.StoreError as exc:
            raise ApiError(HTTPStatus.CONFLICT, str(exc)) from exc
        return {"deleted": rid}

    def register(self, body: dict[str, Any]) -> dict[str, Any]:
        file, doc_id = body.get("file"), body.get("id")
        kind, lang, title = body.get("kind"), body.get("lang"), body.get("title")
        docs = self.docs()
        if file not in {u["file"] for u in self.unregistered(docs)}:
            raise ApiError(HTTPStatus.BAD_REQUEST, "这个文件不在 docs/ 里，或者已经登记了")
        if not isinstance(doc_id, str) or doc_id in docs:
            raise ApiError(HTTPStatus.CONFLICT, f"文档编号 {doc_id!r} 已经用过了")
        if kind not in DOC_KINDS or lang not in DOC_LANGS:
            raise ApiError(HTTPStatus.BAD_REQUEST, "kind 或 lang 不对")
        path = self.root / PurePosixPath(str(file))
        try:
            record = store.add_doc(
                self.root,
                path,
                doc_id=doc_id,
                kind=str(kind),
                lang=str(lang),
                title=title if isinstance(title, str) and title.strip() else None,
            )
        except (store.StoreError, ValueError) as exc:
            raise ApiError(HTTPStatus.BAD_REQUEST, str(exc)) from exc
        evalset = validate(self.root, check_files=False)
        problems = [str(p) for p in evalset.problems if p.file == "docs.jsonl" and p.rid == doc_id]
        return {"doc": record, "problems": problems}

    def check(self) -> dict[str, Any]:
        evalset = validate(self.root, check_files=True)
        return {
            "errors": [str(p) for p in evalset.errors],
            "warnings": [str(p) for p in evalset.warnings],
            "counts": {name: len(evalset.lines.get(name, [])) for name in FILES},
            "qa_types": _tally(evalset.records("qa.jsonl"), "type"),
            "qa_langs": _tally(evalset.records("qa.jsonl"), "lang"),
            "qa_origins": _tally(evalset.records("qa.jsonl"), "origin", "self"),
            "refusal_types": _tally(evalset.records("refusal.jsonl"), "type"),
            "refusal_origins": _tally(evalset.records("refusal.jsonl"), "origin", "self"),
        }

    # -- drafts (D-011, D-013) ------------------------------------------------------------------

    def drafts(self) -> dict[str, Any]:
        checked = validate_drafts(self.root)
        problems: dict[str, list[str]] = {}
        for p in checked.problems:
            if p.rid and p.file.startswith("drafts/"):
                problems.setdefault(p.rid, []).append(str(p))
        formal = validate(self.root, check_files=False)
        return {
            "qa": checked.records("qa.jsonl"),
            "refusal": checked.records("refusal.jsonl"),
            "ocr": checked.records("ocr.jsonl"),
            "tables": checked.records("tables.jsonl"),
            "problems": problems,
            "deleted": store.draft_log(self.root)["deleted"],
            "origins": {
                name: _tally(formal.records(name), "origin", "self") for name in DRAFT_FILES
            },
        }

    def accept_draft(self, body: dict[str, Any]) -> dict[str, Any]:
        name, draft_id, record = body.get("file"), body.get("draft_id"), body.get("record")
        if name not in DRAFT_FILES or not isinstance(draft_id, str) or not isinstance(record, dict):
            raise ApiError(HTTPStatus.BAD_REQUEST, "要有 file、draft_id 和 record")
        try:
            rid, origin = store.accept_draft(self.root, str(name), draft_id, record)
        except store.StoreError as exc:
            raise ApiError(HTTPStatus.CONFLICT, str(exc)) from exc
        evalset = validate(self.root, check_files=False)
        problems = [str(p) for p in evalset.problems if p.rid == rid and p.file == name]
        return {"id": rid, "origin": origin, "problems": problems}

    def delete_draft(self, body: dict[str, Any]) -> dict[str, Any]:
        name, draft_id = body.get("file"), body.get("draft_id")
        if name not in DRAFT_FILES or not isinstance(draft_id, str):
            raise ApiError(HTTPStatus.BAD_REQUEST, "要有 file 和 draft_id")
        try:
            store.delete_draft(self.root, str(name), draft_id)
        except store.StoreError as exc:
            raise ApiError(HTTPStatus.CONFLICT, str(exc)) from exc
        return {"deleted": draft_id}

    # -- spot check before the freeze (D-012) ---------------------------------------------------

    def spot_check(self) -> dict[str, Any]:
        data = spotcheck.read(self.root)
        if data is None:
            return {"items": [], "summary": None}
        formal = validate(self.root, check_files=False)
        now = {name: {r.get("id"): r for r in formal.records(name)} for name in DRAFT_FILES}
        items = [
            item | {"changed": spotcheck.changed_since(item, now[item["file"]])}
            for item in data["items"]
        ]
        return {"items": items, "summary": spotcheck.summary(data)}

    def judge(self, body: dict[str, Any]) -> dict[str, Any]:
        rid, verdict, comment = body.get("id"), body.get("verdict"), body.get("comment", "")
        if not all(isinstance(v, str) for v in (rid, verdict, comment)):
            raise ApiError(HTTPStatus.BAD_REQUEST, "要有 id、verdict 和 comment")
        try:
            spotcheck.judge(self.root, str(rid), str(verdict), str(comment))
        except store.StoreError as exc:
            raise ApiError(HTTPStatus.CONFLICT, str(exc)) from exc
        return self.spot_check()

    def find(self, body: dict[str, Any]) -> dict[str, Any]:
        query = body.get("query")
        if not isinstance(query, str):
            raise ApiError(HTTPStatus.BAD_REQUEST, "要有 query")
        hits = search(self.page_texts(), query)
        return {"hits": [asdict(h) for h in hits]}

    def table(self, body: dict[str, Any]) -> dict[str, Any]:
        rows = body.get("rows")
        if not isinstance(rows, list) or any(
            not isinstance(r, list) or any(not isinstance(c, str) for c in r) for r in rows
        ):
            raise ApiError(HTTPStatus.BAD_REQUEST, "rows 要是字符串的二维列表")
        cells, problems = resolve(rows)
        return {"cells": [asdict(c) for c in cells], "problems": problems}


def _is_blank(name: str, record: Record) -> bool:
    """An OCR page or a table without any text: saved by accident from an empty form."""
    if name == "ocr.jsonl":
        return not str(record.get("text") or "").strip()
    if name == "tables.jsonl":
        rows = record.get("rows")
        lists = [row for row in rows if isinstance(row, list)] if isinstance(rows, list) else []
        return not any(str(c).strip() for row in lists for c in row)
    return False


def _tally(records: list[Record], key: str, default: str | None = None) -> dict[str, int]:
    out: dict[str, int] = {}
    for record in records:
        value = str(record.get(key, default))
        out[value] = out.get(value, 0) + 1
    return out


class Server(ThreadingHTTPServer):
    daemon_threads = True
    # On Windows SO_REUSEADDR lets a second server bind a port another program is listening on,
    # and requests may then go to that program. Ask for the port exclusively instead.
    allow_reuse_address = sys.platform != "win32"

    def server_bind(self) -> None:
        if sys.platform == "win32":
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

    def __init__(self, app: App, port: int, log: Callable[[str], None]) -> None:
        super().__init__(("127.0.0.1", port), Handler)
        self.app = app
        self.log = log
        self.hosts = {f"127.0.0.1:{self.server_port}", f"localhost:{self.server_port}"}


class Handler(BaseHTTPRequestHandler):
    server: Server

    # The default log line holds the full request line; keep method, path and status only.
    def log_request(self, code: int | str = "-", size: int | str = "-") -> None:
        path = urlsplit(self.path).path
        self.server.log(f"{self.command} {path} {code}")

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        pass  # errors are logged by log_request with their status

    def _send(self, status: HTTPStatus, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        for key, value in SECURITY_HEADERS.items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(body)

    def _json(self, status: HTTPStatus, value: Any) -> None:
        body = json.dumps(value, ensure_ascii=False).encode("utf-8")
        self._send(status, body, "application/json; charset=utf-8")

    def _host_ok(self) -> bool:
        return self.headers.get("Host", "") in self.server.hosts

    def _handle(self, work: Callable[[], None]) -> None:
        if not self._host_ok():
            self._json(HTTPStatus.FORBIDDEN, {"error": "只接受 127.0.0.1 上的请求"})
            return
        try:
            with self.server.app.lock:
                work()
        except ApiError as exc:
            self._json(exc.status, {"error": exc.message})
        except Exception as exc:  # report the type only: messages could quote file content
            self.server.log(f"内部错误：{type(exc).__name__}")
            self._json(
                HTTPStatus.INTERNAL_SERVER_ERROR, {"error": f"内部错误：{type(exc).__name__}"}
            )

    def do_GET(self) -> None:  # noqa: N802
        self._handle(self._get)

    def do_POST(self) -> None:  # noqa: N802
        self._handle(self._post)

    def _get(self) -> None:
        url = urlsplit(self.path)
        query = {k: v[-1] for k, v in parse_qs(url.query).items()}
        app = self.server.app
        if url.path in STATIC_FILES:
            name, content_type = STATIC_FILES[url.path]
            self._send(HTTPStatus.OK, (STATIC / name).read_bytes(), content_type)
        elif url.path == "/api/state":
            self._json(HTTPStatus.OK, app.state())
        elif url.path == "/api/records":
            self._json(HTTPStatus.OK, app.records(query.get("file", "")))
        elif url.path == "/api/page":
            body, content_type = app.image(
                query.get("doc", ""), _int(query.get("page")), _float(query.get("scale"))
            )
            self._send(HTTPStatus.OK, body, content_type)
        elif url.path == "/api/text":
            self._json(HTTPStatus.OK, app.page_text(query.get("doc", ""), _int(query.get("page"))))
        elif url.path == "/api/drafts":
            self._json(HTTPStatus.OK, app.drafts())
        elif url.path == "/api/spotcheck":
            self._json(HTTPStatus.OK, app.spot_check())
        elif url.path == "/api/prefill":
            self._json(
                HTTPStatus.OK, app.page_prefill(query.get("doc", ""), _int(query.get("page")))
            )
        else:
            self._json(HTTPStatus.NOT_FOUND, {"error": "没有这个地址"})

    def _post(self) -> None:
        # Read the body before any refusal: if a connection is closed with data still unread,
        # Windows may drop it before the answer arrives.
        length = _int(self.headers.get("Content-Length"))
        raw = self.rfile.read(length) if 0 <= length <= MAX_BODY else None
        if self.headers.get_content_type() != "application/json":
            raise ApiError(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, "只接受 application/json")
        origin = self.headers.get("Origin")
        if origin is not None and urlsplit(origin).netloc not in self.server.hosts:
            raise ApiError(HTTPStatus.FORBIDDEN, "只接受本页面发出的请求")
        if raw is None:
            raise ApiError(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "请求太大")
        try:
            body = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ApiError(HTTPStatus.BAD_REQUEST, "请求不是合法的 JSON") from exc
        if not isinstance(body, dict):
            raise ApiError(HTTPStatus.BAD_REQUEST, "请求要是一个 JSON 对象")
        app = self.server.app
        routes: dict[str, Callable[[dict[str, Any]], dict[str, Any]]] = {
            "/api/save": app.save,
            "/api/delete": app.delete,
            "/api/register": app.register,
            "/api/check": lambda _body: app.check(),
            "/api/search": app.find,
            "/api/table": app.table,
            "/api/drafts/accept": app.accept_draft,
            "/api/drafts/delete": app.delete_draft,
            "/api/spotcheck": app.judge,
        }
        route = routes.get(urlsplit(self.path).path)
        if route is None:
            raise ApiError(HTTPStatus.NOT_FOUND, "没有这个地址")
        self._json(HTTPStatus.OK, route(body))


def _int(value: str | None) -> int:
    try:
        return int(value or "")
    except ValueError:
        return -1


def _float(value: str | None) -> float:
    try:
        return float(value or "")
    except ValueError:
        return 2.0


def serve(root: Path, *, port: int, open_browser: bool) -> int:
    root = root.resolve()
    if not (root / "docs.jsonl").is_file():
        print(f"{root} 里没有 docs.jsonl：先登记文档（add-doc）", file=sys.stderr)
        return 1
    try:
        server = Server(App(root), port, lambda line: print(line, file=sys.stderr, flush=True))
    except OSError:
        print(f"端口 {port} 已经被别的程序占用了，换一个：--port {port + 1}", file=sys.stderr)
        return 1
    url = f"http://127.0.0.1:{server.server_port}/"
    print(f"标注工具：{url}  （评测集 {root}；Ctrl+C 停止）", flush=True)
    if open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0
