"""Ask a running docmind the questions of the public demo set (eval/METRICS.md section 22).

Anybody can do this. With docmind installed as the README says, its key filled in, and an account:

    cd eval
    uv run python tools/ask_public_demo.py ask you@example.com     # asks for the password
    uv run --with pillow python tools/ask_public_demo.py sheet     # for whoever judges the answers
    uv run python tools/ask_public_demo.py notes                   # after judging
    uv run python verify.py --write

It starts a group of its own, uploads the four documents, asks 21 questions, which costs less than
0.3 yuan, and deletes the group again. The rows go to eval/rows/p5/, the pages for the judge to
data/reports/p5/public-demo/. The password can also come from DOCMIND_PASSWORD.
"""

import getpass
import http.cookies
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

import pypdfium2 as pdfium

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from evalset import public_demo  # noqa: E402
from evalset.frozen import digest  # noqa: E402

REPO = Path(__file__).resolve().parents[2]
ROWS = REPO / "eval" / "rows"
SITE = os.environ.get("SITE", "http://localhost:3000")
SHEET = REPO / "data" / "reports" / "p5" / "public-demo"
DOCUMENTS = public_demo.lines(REPO / public_demo.SET / "docs.jsonl")


class Docmind:
    """The same way in that the web page uses."""

    cookie = ""

    def call(self, method: str, path: str, body: Any = None, **headers: str) -> Any:
        data = body if isinstance(body, bytes) else json.dumps(body).encode() if body else None
        if body is not None and not isinstance(body, bytes):
            headers["Content-Type"] = "application/json"
        if self.cookie:
            headers["Cookie"] = self.cookie
        request = urllib.request.Request(  # noqa: S310 - the address is SITE
            f"{SITE}/api{path}", data=data, method=method, headers={"Origin": SITE, **headers}
        )
        with urllib.request.urlopen(request, timeout=120) as response:  # noqa: S310
            for line in response.headers.get_all("Set-Cookie") or []:
                for name, morsel in http.cookies.SimpleCookie(line).items():
                    if name == "docmind_session":
                        self.cookie = f"{name}={morsel.value}"
            content = response.read()
        return json.loads(content) if content else None


def ask(email: str) -> None:
    docmind = Docmind()
    password = os.environ.get("DOCMIND_PASSWORD") or getpass.getpass("Password: ")
    form = urllib.parse.urlencode({"username": email, "password": password}).encode()
    docmind.call(
        "POST", "/auth/login", form, **{"Content-Type": "application/x-www-form-urlencoded"}
    )
    group = docmind.call("POST", "/spaces", {"name": "public demo"})["id"]
    try:
        names = upload(docmind, group)
        rows = []
        for question in public_demo.questions(REPO):
            rows.append(one(docmind, group, names, question))
            print(f"  {question['id']}  {rows[-1]['seconds']:.1f} s", flush=True)
    finally:
        docmind.call("DELETE", f"/spaces/{group}")
    text = "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows)
    (ROWS / public_demo.ASKED).write_text(text, encoding="utf-8", newline="\n")
    print(f"{len(rows)} answers in eval/rows/{public_demo.ASKED}")


def upload(docmind: Docmind, group: str) -> dict[str, str]:
    """The file name of each document, and its id in the demo set."""
    path = f"/spaces/{group}/documents"
    names = {}
    for document in DOCUMENTS:
        file = REPO / public_demo.SET / document["file"]
        names[file.name] = document["id"]
        headers = {"X-Filename": file.name, "Content-Type": "application/octet-stream"}
        docmind.call("POST", path, file.read_bytes(), **headers)
    while True:
        status = {one["filename"]: one["status"] for one in docmind.call("GET", path)}
        if "failed" in status.values():
            raise SystemExit(f"not read: {status}")
        if set(status.values()) == {"done"}:
            return names
        time.sleep(3)


def one(
    docmind: Docmind, group: str, names: dict[str, str], question: dict[str, Any]
) -> dict[str, Any]:
    """Once. Without an answer it counts as wrong, and is not asked again."""
    started = time.monotonic()
    row: dict[str, Any] = {"id": question["id"], "question": question["question"]}
    try:
        answer = docmind.call(
            "POST", f"/spaces/{group}/questions", {"question": question["question"]}
        )
    except urllib.error.HTTPError as error:
        answer = {"answered": False, "answer": f"HTTP {error.code}", "citations": []}
    row |= {"answered": answer["answered"], "answer": answer["answer"]}
    row["sources"] = [
        {
            "doc": names[cited["filename"]],
            "pages": sorted({region["page"] for region in cited["regions"]}),
            "text": cited["text"],
        }
        for cited in answer["citations"]
    ]
    return row | {"seconds": round(time.monotonic() - started, 2)}


def sheet() -> None:
    """What eval/judging/second_rater.md describes, with the pages as pictures."""
    files = {document["id"]: REPO / public_demo.SET / document["file"] for document in DOCUMENTS}
    SHEET.mkdir(parents=True, exist_ok=True)

    def page(doc: str, number: int) -> str:
        if files[doc].suffix == ".png":
            return files[doc].relative_to(REPO).as_posix()
        picture = SHEET / f"{doc}-{number}.png"
        if not picture.exists():
            pdf = pdfium.PdfDocument(files[doc])
            pdf[number - 1].render(scale=2).to_pil().save(picture)
            pdf.close()
        return picture.relative_to(REPO).as_posix()

    asked = {row["id"]: row for row in public_demo.lines(ROWS / public_demo.ASKED)}
    made = []
    for question in public_demo.questions(REPO):
        row = asked[question["id"]]
        item = {"question_id": question["id"], "question": question["question"]}
        if "evidence" in question:
            item["answer_points"] = question["answer_points"]
            item["answer_pages"] = [
                {"image": page(one["doc"], one["page"]), "where": one.get("where", "")}
                for one in question["evidence"]
            ]
        else:
            item["not_in_the_documents_because"] = question["why_absent"]
        sources = [
            {
                "file": files[source["doc"]].name,
                "pages": source["pages"],
                "images": [page(source["doc"], number) for number in source["pages"]],
                "text": source["text"],
            }
            for source in row["sources"]
        ]
        item["answers"] = [{"label": "a", "text": row["answer"], "sources": sources}]
        made.append(item)
    text = json.dumps(made, ensure_ascii=False, indent=1)
    (SHEET / "sheet.json").write_text(text, encoding="utf-8")
    print(f"{len(made)} questions in {(SHEET / 'sheet.json').relative_to(REPO).as_posix()}")


def notes() -> None:
    metrics = (REPO / "eval/METRICS.md").read_bytes().replace(b"\r\n", b"\n")
    (ROWS / public_demo.NOTES).write_text(
        json.dumps(
            {
                "made": time.strftime("%Y-%m-%d"),
                "metrics_sha256": digest(metrics),
                "rows_sha256": digest((ROWS / public_demo.ASKED).read_bytes()),
                "judged_sha256": digest((ROWS / public_demo.JUDGED).read_bytes()),
                "judge_sha256": digest((REPO / "eval/judging/second_rater.md").read_bytes()),
            },
            indent=1,
        )
        + "\n",
        encoding="utf-8",
        newline="\n",
    )


if __name__ == "__main__":
    command = sys.argv[1] if len(sys.argv) > 1 else ""
    if command == "ask" and len(sys.argv) == 3:
        ask(sys.argv[2])
    elif command in ("sheet", "notes"):
        {"sheet": sheet, "notes": notes}[command]()
    else:
        raise SystemExit(__doc__)
