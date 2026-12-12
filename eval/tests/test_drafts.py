"""Claude's drafts and their review (D-011): origin, searched keywords, images of PDF pages."""

from __future__ import annotations

import http.client
import json
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from conftest import Rows, write_jsonl

from evalset import store
from evalset.annotate import App, Server
from evalset.jsonl import file_sha256
from evalset.schema import validate, validate_drafts
from evalset.stats import summarize

Rewrite = Callable[[Path, str, Rows], None]


def make_text_pdf(path: Path, text: str) -> None:
    """A one-page PDF whose text layer is `text` (pypdfium2 cannot write text)."""
    body = f"BT /F1 12 Tf 20 100 Td ({text}) Tj ET".encode("ascii")
    path.write_bytes(
        b"%PDF-1.4\n1 0 obj <</Type/Catalog/Pages 2 0 R>> endobj\n"
        b"2 0 obj <</Type/Pages/Kids[3 0 R]/Count 1>> endobj\n"
        b"3 0 obj <</Type/Page/Parent 2 0 R/MediaBox[0 0 300 200]"
        b"/Resources<</Font<</F1 4 0 R>>>>/Contents 5 0 R>> endobj\n"
        b"4 0 obj <</Type/Font/Subtype/Type1/BaseFont/Helvetica>> endobj\n"
        b"5 0 obj <</Length " + str(len(body)).encode() + b">> stream\n" + body + b"\n"
        b"endstream endobj\ntrailer <</Root 1 0 R>>\n%%EOF\n"
    )


@pytest.fixture
def shown(sample: tuple[Path, dict[str, Rows]], rewrite: Rewrite) -> tuple[Path, dict[str, Rows]]:
    """The sample set plus d03, a text PDF, and d04, a photo of its page 1."""
    root, files = sample
    make_text_pdf(root / "docs" / "notes.pdf", "Decision Surface here")
    (root / "docs" / "photo.jpg").write_bytes(b"\xff\xd8\xff photo of notes p1")
    files["docs.jsonl"] += [
        {
            "id": "d03",
            "file": "docs/notes.pdf",
            "sha256": file_sha256(root / "docs" / "notes.pdf"),
            "pages": 1,
            "kind": "text_pdf",
            "lang": "en",
        },
        {
            "id": "d04",
            "file": "docs/photo.jpg",
            "sha256": file_sha256(root / "docs" / "photo.jpg"),
            "pages": 1,
            "kind": "photo",
            "lang": "en",
            "shows": {"doc": "d03", "page": 1},
        },
    ]
    rewrite(root, "docs.jsonl", files["docs.jsonl"])
    return root, files


def messages(root: Path, severity: str = "error") -> list[str]:
    return [p.message for p in validate(root).problems if p.severity == severity]


# -- format ------------------------------------------------------------------------------------


def test_origin_and_searched(sample: tuple[Path, dict[str, Rows]], rewrite: Rewrite) -> None:
    root, files = sample
    files["qa.jsonl"][0]["origin"] = "claude"
    files["qa.jsonl"][1]["origin"] = "claude_edited"
    files["qa.jsonl"][2]["origin"] = "self"
    files["refusal.jsonl"][0]["searched"] = ["SVM", "数据集年份"]
    rewrite(root, "qa.jsonl", files["qa.jsonl"])
    rewrite(root, "refusal.jsonl", files["refusal.jsonl"])
    assert validate(root).problems == []

    files["qa.jsonl"][0]["origin"] = "gpt"
    files["refusal.jsonl"][0]["searched"] = ["SVM", ""]
    rewrite(root, "qa.jsonl", files["qa.jsonl"])
    rewrite(root, "refusal.jsonl", files["refusal.jsonl"])
    errors = messages(root)
    assert any("origin 只能是" in m for m in errors)
    assert any("searched 里每一条" in m for m in errors)


def test_shows_is_checked(shown: tuple[Path, dict[str, Rows]], rewrite: Rewrite) -> None:
    root, files = shown
    assert validate(root).problems == []
    docs = files["docs.jsonl"]
    for bad, expected in [
        ({"doc": "d09", "page": 1}, "没有登记"),
        ({"doc": "d03", "page": 2}, "没有第 2 页"),
        ({"doc": "d02", "page": 1}, "不能指向另一张图"),
        ({"doc": "d03"}, "缺少字段 'page'"),
    ]:
        docs[3]["shows"] = bad
        rewrite(root, "docs.jsonl", docs)
        assert any(expected in m for m in messages(root)), bad
    docs[3]["shows"] = {"doc": "d03", "page": 1}
    docs[2]["shows"] = {"doc": "d01", "page": 1}  # a PDF cannot show anything
    rewrite(root, "docs.jsonl", docs)
    assert any("只有截图和照片能写 shows" in m for m in messages(root))


def test_evidence_lists_both_a_page_and_its_picture(
    shown: tuple[Path, dict[str, Rows]], rewrite: Rewrite
) -> None:
    root, files = shown
    qa = files["qa.jsonl"]
    qa[0]["evidence"] = [{"doc": "d04", "page": 1}]
    qa[1]["evidence"] = [{"doc": "d03", "page": 1}]
    qa[2]["evidence"] = [{"doc": "d04", "page": 1}, {"doc": "d03", "page": 1}]
    rewrite(root, "qa.jsonl", qa)
    warnings = {p.rid: p.message for p in validate(root).problems if p.severity == "warning"}
    assert "d04 拍的是 d03 第 1 页" in warnings["qa-001"]
    assert "也拍在 d04 里" in warnings["qa-002"]
    assert "qa-003" not in warnings
    assert "qa-006" not in warnings  # multi: every place is required, no alternatives


def test_drafts_are_validated_like_the_set(sample: tuple[Path, dict[str, Rows]]) -> None:
    root, files = sample
    (root / "drafts").mkdir()
    draft = files["qa.jsonl"][0] | {"id": "dq-001", "question": "草稿里的新问题？"}
    write_jsonl(root / "drafts" / "qa.jsonl", [draft, draft | {"id": "qa-099", "origin": "claude"}])
    write_jsonl(
        root / "drafts" / "refusal.jsonl",
        [files["refusal.jsonl"][0] | {"id": "dr-001", "question": "另一个草稿问题？"}],
    )
    checked = validate_drafts(root)
    by_id = {p.rid: p.message for p in checked.problems}
    assert set(by_id) == {"qa-099"}
    errors = [p for p in checked.problems if p.rid == "qa-099"]
    assert {p.file for p in errors} == {"drafts/qa.jsonl"}
    assert any("dq-001" in p.message for p in errors)  # the id hint
    assert any("草稿不写 origin" in p.message for p in errors)
    assert validate(root).problems == []  # drafts are not part of the set


# -- store ---------------------------------------------------------------------------------------


def _drafts(root: Path, rows: Rows) -> None:
    (root / "drafts").mkdir(exist_ok=True)
    write_jsonl(root / "drafts" / "qa.jsonl", rows)


def test_accept_draft_records_whether_it_was_edited(
    sample: tuple[Path, dict[str, Rows]],
) -> None:
    root, _ = sample
    base = {
        "question": "What is overfitting? ",
        "lang": "en",
        "type": "fact",
        "answer_points": ["fits noise"],
        "evidence": [{"doc": "d01", "page": 2, "where": "top"}],
        "note": "drafted from slide 2",
    }
    _drafts(root, [base | {"id": "dq-001"}, base | {"id": "dq-002", "question": "Another?"}])

    as_is = base | {"question": "What is overfitting?", "note": "a reviewer's note"}
    assert store.accept_draft(root, "qa.jsonl", "dq-001", as_is) == ("qa-007", "claude")
    edited = base | {"question": "Another?", "answer_points": ["fits noise", "high variance"]}
    assert store.accept_draft(root, "qa.jsonl", "dq-002", edited) == ("qa-008", "claude_edited")

    records = {r["id"]: r for r in validate(root).records("qa.jsonl")}
    assert records["qa-007"]["origin"] == "claude"
    assert records["qa-007"]["note"] == "a reviewer's note"
    assert records["qa-008"]["origin"] == "claude_edited"
    assert store.read_drafts(root, "qa.jsonl") == []
    with pytest.raises(store.StoreError):
        store.accept_draft(root, "qa.jsonl", "dq-001", as_is)


def test_deleted_drafts_are_only_counted(sample: tuple[Path, dict[str, Rows]]) -> None:
    root, files = sample
    _drafts(root, [files["qa.jsonl"][0] | {"id": f"dq-00{i}"} for i in (1, 2)])
    assert set(store.draft_log(root)["deleted"].values()) == {0}
    store.delete_draft(root, "qa.jsonl", "dq-002")
    store.delete_draft(root, "qa.jsonl", "dq-001")
    assert store.draft_log(root)["deleted"]["qa.jsonl"] == 2
    assert store.read_drafts(root, "qa.jsonl") == []
    log = (root / "drafts" / "log.json").read_text(encoding="utf-8")
    assert "过拟合" not in log
    with pytest.raises(store.StoreError):
        store.delete_draft(root, "ocr.jsonl", "dq-001")


def refuse_replacing(monkeypatch: pytest.MonkeyPatch, refused: Callable[[Path], bool]) -> None:
    """Path.replace raises PermissionError for the targets that `refused` picks. Only these made-up
    refusals skip the wait: Windows may really refuse one of the others, which needs it."""
    replace, sleep = Path.replace, time.sleep
    made_up = False

    def fake_replace(self: Path, target: Path) -> Path:
        nonlocal made_up
        made_up = refused(Path(target))
        if made_up:
            raise PermissionError(13, "refused")
        return replace(self, target)

    def fake_sleep(seconds: float) -> None:
        if not made_up:
            sleep(seconds)

    monkeypatch.setattr(Path, "replace", fake_replace)
    monkeypatch.setattr("evalset.store.time.sleep", fake_sleep)


def test_accept_is_undone_when_the_draft_cannot_be_removed(
    sample: tuple[Path, dict[str, Rows]], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Otherwise the question is in the set and still a draft, and a second try adds it twice."""
    root, files = sample
    draft = files["qa.jsonl"][0] | {"id": "dq-001"}
    _drafts(root, [draft])
    before = store.ids(root, "qa.jsonl")

    with monkeypatch.context() as patch:
        refuse_replacing(patch, lambda target: target.parent.name == "drafts")
        with pytest.raises(store.StoreError, match="已经撤销"):
            store.accept_draft(root, "qa.jsonl", "dq-001", draft)
    assert store.ids(root, "qa.jsonl") == before
    assert [d["id"] for d in store.read_drafts(root, "qa.jsonl")] == ["dq-001"]

    new_id, _ = store.accept_draft(root, "qa.jsonl", "dq-001", draft)
    assert store.ids(root, "qa.jsonl") == [*before, new_id]
    assert store.read_drafts(root, "qa.jsonl") == []


def test_accept_names_the_question_when_it_cannot_be_undone(
    sample: tuple[Path, dict[str, Rows]], monkeypatch: pytest.MonkeyPatch
) -> None:
    root, files = sample
    draft = files["qa.jsonl"][0] | {"id": "dq-001"}
    _drafts(root, [draft])
    adding = True

    def refused(target: Path) -> bool:  # adding the question works, everything after it fails
        nonlocal adding
        adding = adding and target.parent.name != "drafts"
        return not adding

    refuse_replacing(monkeypatch, refused)
    with pytest.raises(store.StoreError, match="已经存为 qa-007.*删掉这个草稿"):
        store.accept_draft(root, "qa.jsonl", "dq-001", draft)
    assert "qa-007" in store.ids(root, "qa.jsonl")


def test_delete_draft_says_when_only_the_count_failed(
    sample: tuple[Path, dict[str, Rows]], monkeypatch: pytest.MonkeyPatch
) -> None:
    root, files = sample
    _drafts(root, [files["qa.jsonl"][0] | {"id": "dq-001"}])
    refuse_replacing(monkeypatch, lambda target: target.name == "log.json")
    with pytest.raises(store.StoreError, match="草稿已经删掉"):
        store.delete_draft(root, "qa.jsonl", "dq-001")
    assert store.read_drafts(root, "qa.jsonl") == []


def test_stats_split_by_origin(sample: tuple[Path, dict[str, Rows]], rewrite: Rewrite) -> None:
    root, files = sample
    files["qa.jsonl"][0]["origin"] = "claude"
    files["qa.jsonl"][1]["origin"] = "claude_edited"
    rewrite(root, "qa.jsonl", files["qa.jsonl"])
    text = summarize(
        validate(root),
        drafts={"left": {"qa.jsonl": 4, "refusal.jsonl": 1}, "deleted": {"qa.jsonl": 2}},
    )
    assert "| claude（Claude 起草，原样采纳） | 1 | 17% |" in text
    assert "| self（自己写的） | 4 | 67% |" in text
    assert "| 问答题 | 4 | 2 |" in text


# -- the tool --------------------------------------------------------------------------------------


class Client:
    def __init__(self, port: int) -> None:
        self.port = port

    def call(self, path: str, body: Any = None) -> tuple[int, Any]:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        if body is None:
            conn.request("GET", path)
        else:
            payload = json.dumps(body).encode("utf-8")
            conn.request("POST", path, payload, {"Content-Type": "application/json"})
        response = conn.getresponse()
        data = json.loads(response.read())
        conn.close()
        return response.status, data


@pytest.fixture
def client(shown: tuple[Path, dict[str, Rows]]) -> Iterator[Client]:
    root, _ = shown
    server = Server(App(root), 0, lambda _line: None)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield Client(server.server_port)
    finally:
        server.shutdown()
        server.server_close()


def test_page_text_and_prefill_of_a_picture(client: Client) -> None:
    status, data = client.call("/api/text?doc=d03&page=1")
    assert status == 200 and data == {"source": "PDF 文字层", "text": "Decision Surface here"}
    status, data = client.call("/api/text?doc=d04&page=1")
    assert data["source"] == "d03 第 1 页的 PDF 文字层（pypdfium2）"
    assert data["text"] == "Decision Surface here"
    assert client.call("/api/text?doc=d02&page=1")[1]["source"] == "还没有 OCR 预填"
    assert client.call("/api/text?doc=d03&page=2")[0] == 404

    status, data = client.call("/api/prefill?doc=d04&page=1")
    assert data["tool"].startswith("d03 第 1 页的 PDF 文字层")
    assert data["text"] == "Decision Surface here"
    state = client.call("/api/state")[1]
    by_id = {d["id"]: d for d in state["docs"]}
    assert by_id["d04"]["shows"] == {"doc": "d03", "page": 1} and by_id["d04"]["prefill"]


def test_review_drafts_through_the_tool(
    client: Client, shown: tuple[Path, dict[str, Rows]]
) -> None:
    root, files = shown
    draft = {
        "question": "Which phrase is on the notes page?",
        "lang": "en",
        "type": "fact",
        "answer_points": ["Decision Surface"],
        "evidence": [{"doc": "d03", "page": 1}, {"doc": "d04", "page": 1}],
    }
    _drafts(root, [draft | {"id": "dq-001"}, draft | {"id": "dq-002", "question": "Second?"}])
    refusal = files["refusal.jsonl"][0] | {"question": "草稿：课件用的是哪个版本的库？"}
    (root / "drafts" / "refusal.jsonl").write_text(
        json.dumps(refusal | {"id": "dr-001", "searched": ["SVM"]}, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    data = client.call("/api/drafts")[1]
    assert [d["id"] for d in data["qa"]] == ["dq-001", "dq-002"]
    assert data["problems"] == {} and data["origins"]["qa.jsonl"] == {"self": 6}
    counts = client.call("/api/state")[1]["drafts"]
    assert (counts["qa.jsonl"], counts["refusal.jsonl"], counts["ocr.jsonl"]) == (2, 1, 0)

    status, result = client.call(
        "/api/drafts/accept", {"file": "qa.jsonl", "draft_id": "dq-001", "record": draft}
    )
    assert (status, result["id"], result["origin"]) == (200, "qa-007", "claude")
    status, _ = client.call("/api/drafts/delete", {"file": "qa.jsonl", "draft_id": "dq-002"})
    assert status == 200
    assert client.call("/api/drafts/delete", {"file": "qa.jsonl", "draft_id": "dq-002"})[0] == 409
    data = client.call("/api/drafts")[1]
    assert data["qa"] == [] and data["deleted"]["qa.jsonl"] == 1
    assert data["origins"]["qa.jsonl"] == {"self": 6, "claude": 1}

    # editing an accepted draft later makes it "edited"; a new question cannot claim Claude
    accepted = {r["id"]: r for r in validate(root).records("qa.jsonl")}["qa-007"]
    changed = accepted | {"answer_points": ["Decision Surface here"]}
    client.call("/api/save", {"file": "qa.jsonl", "record": changed, "new": False})
    noted = accepted | {"answer_points": ["Decision Surface here"], "note": "checked"}
    client.call("/api/save", {"file": "qa.jsonl", "record": noted, "new": False})
    claimed = draft | {"question": "Mine?", "origin": "claude"}
    new_id = client.call("/api/save", {"file": "qa.jsonl", "record": claimed, "new": True})[1]["id"]
    records = {r["id"]: r for r in validate(root).records("qa.jsonl")}
    assert records["qa-007"]["origin"] == "claude_edited"
    assert "origin" not in records[new_id]

    reviewed = refusal | {"why_absent": "课件没有提到库的版本", "searched": ["SVM", "版本"]}
    result = client.call(
        "/api/drafts/accept", {"file": "refusal.jsonl", "draft_id": "dr-001", "record": reviewed}
    )[1]
    assert (result["id"], result["origin"]) == ("rf-002", "claude_edited")
    accepted_rf = {r["id"]: r for r in validate(root).records("refusal.jsonl")}["rf-002"]
    assert accepted_rf["searched"] == ["SVM", "版本"]
    assert (
        client.call("/api/drafts/accept", {"file": "docs.jsonl", "draft_id": "x", "record": {}})[0]
        == 400
    )
