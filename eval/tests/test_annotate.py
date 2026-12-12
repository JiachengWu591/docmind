"""The annotation tool's local server: what it serves, what it refuses, what it logs."""

from __future__ import annotations

import http.client
import json
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from conftest import Rows

from evalset.annotate import App, Server

PRIVATE_TEXT = "这道题的原文不能出现在日志里 XYZ"


class LoggingServer(Server):
    log_lines: list[str]


class Client:
    def __init__(self, server: LoggingServer) -> None:
        self.port = server.server_port
        self.log: list[str] = server.log_lines

    def request(
        self,
        method: str,
        path: str,
        body: Any = None,
        headers: dict[str, str] | None = None,
    ) -> tuple[int, dict[str, str], bytes]:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        payload = None if body is None else json.dumps(body).encode("utf-8")
        sent = {"Content-Type": "application/json"} if body is not None else {}
        sent |= headers or {}
        conn.request(method, path, body=payload, headers=sent)
        response = conn.getresponse()
        data = response.read()
        conn.close()
        return response.status, dict(response.getheaders()), data

    def get(self, path: str) -> Any:
        status, _, data = self.request("GET", path)
        assert status == 200, data.decode("utf-8")
        return json.loads(data)

    def post(self, path: str, body: Any) -> Any:
        status, _, data = self.request("POST", path, body)
        assert status == 200, data.decode("utf-8")
        return json.loads(data)


@pytest.fixture
def client(sample: tuple[Path, dict[str, Rows]]) -> Iterator[Client]:
    root, _ = sample
    lines: list[str] = []
    server = LoggingServer(App(root), 0, lines.append)
    server.log_lines = lines
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield Client(server)
    finally:
        server.shutdown()
        server.server_close()


def test_state_and_page_and_security_headers(client: Client) -> None:
    state = client.get("/api/state")
    assert [d["id"] for d in state["docs"]] == ["d01", "d02"]
    assert state["counts"]["qa.jsonl"] == 6 and state["errors"] == 0

    status, headers, body = client.request("GET", "/api/page?doc=d01&page=3&scale=1")
    assert status == 200 and headers["Content-Type"] == "image/png" and body[:4] == b"\x89PNG"
    assert "default-src 'none'" in headers["Content-Security-Policy"]
    assert headers["X-Content-Type-Options"] == "nosniff"
    status, headers, body = client.request("GET", "/api/page?doc=d02&page=1")
    assert status == 200 and headers["Content-Type"] == "image/png"
    assert client.request("GET", "/api/page?doc=d01&page=4")[0] == 404
    assert client.request("GET", "/api/page?doc=nope&page=1")[0] == 404

    status, headers, body = client.request("GET", "/")
    assert status == 200 and b"/static/annotate.js" in body


def test_refuses_other_hosts_forms_and_foreign_pages(client: Client) -> None:
    # DNS rebinding: a page on another name that resolves to 127.0.0.1
    status, _, _ = client.request("GET", "/api/state", headers={"Host": f"evil.test:{client.port}"})
    assert status == 403
    # a cross-site form can only send form encodings, not JSON
    status, _, _ = client.request(
        "POST", "/api/check", headers={"Content-Type": "application/x-www-form-urlencoded"}
    )
    assert status == 415
    status, _, _ = client.request("POST", "/api/check", {}, headers={"Origin": "http://evil.test"})
    assert status == 403
    origin = f"http://localhost:{client.port}"
    assert client.request("POST", "/api/check", {}, headers={"Origin": origin})[0] == 200


def test_save_writes_the_set_and_the_log_has_no_question_text(
    client: Client, sample: tuple[Path, dict[str, Rows]]
) -> None:
    root, _ = sample
    record = {
        "question": PRIVATE_TEXT,
        "lang": "zh",
        "type": "multi",
        "answer_points": ["要点"],
        "evidence": [{"doc": "d01", "page": 2}],
    }
    result = client.post("/api/save", {"file": "qa.jsonl", "record": record, "new": True})
    assert result["id"] == "qa-007"
    assert any("至少要标两处" in p for p in result["problems"])  # saved, with the problem shown
    assert all(PRIVATE_TEXT not in p for p in result["problems"])

    records = client.get("/api/records?file=qa.jsonl")
    assert records["records"][-1]["question"] == PRIVATE_TEXT
    assert "qa-007" in records["problems"]

    record = records["records"][-1] | {"type": "fact"}
    result = client.post("/api/save", {"file": "qa.jsonl", "record": record, "new": False})
    assert result == {"id": "qa-007", "problems": []}
    assert PRIVATE_TEXT in (root / "qa.jsonl").read_text(encoding="utf-8")

    client.post("/api/search", {"query": PRIVATE_TEXT})
    assert client.post("/api/delete", {"file": "qa.jsonl", "id": "qa-007"}) == {"deleted": "qa-007"}
    status, _, _ = client.request("POST", "/api/delete", {"file": "qa.jsonl", "id": "qa-007"})
    assert status == 409
    status, _, _ = client.request(
        "POST", "/api/save", {"file": "docs.jsonl", "record": {}, "new": True}
    )
    assert status == 409

    assert client.log and all(PRIVATE_TEXT not in line and "?" not in line for line in client.log)


def test_an_empty_page_or_table_is_not_saved(
    client: Client, sample: tuple[Path, dict[str, Rows]]
) -> None:
    root, _ = sample
    table = {"doc": "d01", "pages": [1], "header_rows": 1, "rows": [["", " "], ["", ""]]}
    page = {"doc": "d01", "page": 1, "text": " \n"}
    for name, record in (("tables.jsonl", table), ("ocr.jsonl", page)):
        before = (root / name).read_bytes()
        status, _, _ = client.request(
            "POST", "/api/save", {"file": name, "record": record, "new": True}
        )
        assert status == 400 and (root / name).read_bytes() == before


def test_register_a_new_screenshot(client: Client, sample: tuple[Path, dict[str, Rows]]) -> None:
    root, _ = sample
    (root / "docs" / "screenshots").mkdir()
    (root / "docs" / "screenshots" / "new.png").write_bytes(b"\x89PNG\r\n\x1a\nnew")
    state = client.get("/api/state")
    assert state["unregistered"] == [
        {"file": "docs/screenshots/new.png", "kind": "screenshot", "id": "shot01"}
    ]
    body = {"file": "docs/screenshots/new.png", "id": "d01", "kind": "screenshot", "lang": "zh"}
    assert client.request("POST", "/api/register", body)[0] == 409  # id already used
    body |= {"file": "../outside.png", "id": "shot01"}
    assert client.request("POST", "/api/register", body)[0] == 400  # only files in docs/
    body |= {"file": "docs/screenshots/new.png"}
    result = client.post("/api/register", body)
    assert result["doc"]["pages"] == 1 and result["problems"] == []
    assert client.get("/api/state")["unregistered"] == []
    assert client.post("/api/check", {})["errors"] == []


def test_table_preview(client: Client) -> None:
    result = client.post("/api/table", {"rows": [["a", "<"], ["b", "c"]]})
    assert result["problems"] == []
    assert result["cells"][0] == {"row": 0, "col": 0, "rowspan": 1, "colspan": 2, "text": "a"}
    assert client.post("/api/table", {"rows": [["<"]]})["problems"]
    assert client.request("POST", "/api/table", {"rows": "a"})[0] == 400


def test_a_busy_port_is_not_shared(sample: tuple[Path, dict[str, Rows]]) -> None:
    root, _ = sample
    first = Server(App(root), 0, lambda _line: None)
    try:
        with pytest.raises(OSError):
            Server(App(root), first.server_port, lambda _line: None)
    finally:
        first.server_close()
