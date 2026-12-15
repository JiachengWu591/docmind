"""Log in to a running docmind, upload a file, and wait until the worker has read it.

    SMOKE_PASSWORD=... python scripts/smoke_upload.py ADDRESS FILE

For CI and for a quick look after `docker compose up`. The document is deleted at the end.
Standard library only.
"""

from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

API = os.environ.get("SMOKE_API", "http://127.0.0.1:8000")
ORIGIN = os.environ.get("PUBLIC_URL", "http://localhost:3000")
MAX_SECONDS = int(os.environ.get("SMOKE_SECONDS", "600"))


def call(method: str, path: str, body: bytes | None = None, **headers: str) -> tuple[int, bytes, str]:
    headers = {name.replace("_", "-"): value for name, value in headers.items()}
    request = urllib.request.Request(API + path, data=body, method=method, headers=headers)
    request.add_header("Origin", ORIGIN)
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            return response.status, response.read(), response.headers.get("Set-Cookie", "")
    except urllib.error.HTTPError as error:
        raise SystemExit(f"{method} {path}: {error.code} {error.read().decode()}") from error


def main() -> None:
    email, file = sys.argv[1], Path(sys.argv[2])
    form = urllib.parse.urlencode({"username": email, "password": os.environ["SMOKE_PASSWORD"]})
    _, _, set_cookie = call("POST", "/auth/login", form.encode())
    cookie = set_cookie.split(";", 1)[0]
    spaces = json.loads(call("GET", "/spaces", Cookie=cookie)[1])
    documents = f"/spaces/{spaces[0]['id']}/documents"
    name = urllib.parse.quote(file.name)
    uploaded = json.loads(
        call("POST", documents, file.read_bytes(), Cookie=cookie, X_Filename=name)[1]
    )
    path = f"{documents}/{uploaded['id']}"
    started = time.monotonic()
    while True:
        document = json.loads(call("GET", path, Cookie=cookie)[1])
        if document["status"] in ("done", "failed"):
            break
        if time.monotonic() - started > MAX_SECONDS:
            raise SystemExit(f"still {document['status']} after {MAX_SECONDS} s")
        time.sleep(1)
    failed = [page["page"] for page in document["page_list"] if page["status"] == "failed"]
    print(
        f"{document['status']} after {time.monotonic() - started:.0f} s:"
        f" {document['pages']} pages, failed pages {failed}, reason {document['failure']}"
    )
    call("DELETE", path, Cookie=cookie)
    if document["status"] != "done" or failed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
