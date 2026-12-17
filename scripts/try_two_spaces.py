"""Two accounts, two spaces: try yourself to get at the documents of the other one.

    python scripts/try_two_spaces.py --a a@example.com --b b@example.com

For the acceptance of P4, see docs/P4-验收步骤.md. Needs docmind running on this computer and the
two accounts. Asks for both passwords and keeps them nowhere. Puts two made-up documents into the
personal space of each, then asks whatever you type, as the one or the other.
Standard library only.
"""

from __future__ import annotations

import argparse
import getpass
import json
import re
import sys
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

DATA = Path(__file__).resolve().parents[1] / "backend/tests/data"
HELP = """
直接输入问题，回车，就以现在这个账号在它自己的空间里提问（每问一次约 0.002 元）。
  /换人        换成另一个账号
  /闯          直接向对方的空间提问（把地址里的空间编号换成对方的）
  /例子        把写好的 23 个问题都问一遍（约 0.05 元）
  /资料        看自己空间里有哪些文件，和对方的暗号
  /帮助  /退出"""


class Account:
    def __init__(self, side: str, spec: dict[str, Any], api: str, origin: str) -> None:
        self.side, self.spec, self.api, self.origin = side, spec, api, origin
        self.cookie = self.space = ""

    def call(
        self, method: str, path: str, body: bytes | None = None, **headers: str
    ) -> tuple[int, Any]:
        request = urllib.request.Request(self.api + path, data=body, method=method)
        request.add_header("Origin", self.origin)
        if self.cookie:
            request.add_header("Cookie", self.cookie)
        for name, value in headers.items():
            request.add_header(name.replace("_", "-"), value)
        try:
            with urllib.request.urlopen(request, timeout=120) as response:
                if cookie := response.headers.get("Set-Cookie"):
                    self.cookie = cookie.split(";", 1)[0]
                status, content = response.status, response.read()
        except urllib.error.HTTPError as error:
            status, content = error.code, error.read()
        try:
            return status, json.loads(content) if content else None
        except json.JSONDecodeError:
            return status, {"detail": f"HTTP {status}"}

    def log_in(self, email: str) -> None:
        password = getpass.getpass(f"{email} 的密码：")
        form = urllib.parse.urlencode({"username": email, "password": password}).encode()
        status, _ = self.call("POST", "/auth/login", form)
        if status != 204:
            raise SystemExit(f"{email} 登录失败（{status}）。邮箱或密码不对，或者还没有建账号")
        spaces = self.call("GET", "/spaces")[1]
        self.space = next(space["id"] for space in spaces if space["kind"] == "personal")

    def fill(self) -> None:
        path = f"/spaces/{self.space}/documents"
        for number, document in enumerate(self.spec["documents"], start=1):
            content = (DATA / f"two_spaces_{self.side}{number}.pdf").read_bytes()
            name = urllib.parse.quote(document["filename"])
            status, answer = self.call("POST", path, content, X_Filename=name)
            if status not in (201, 409):  # 409: there already
                raise SystemExit(f"上传失败：{status} {answer}")
        while any(d["status"] in ("queued", "processing") for d in self.call("GET", path)[1]):
            print(".", end="", flush=True)
            time.sleep(2)
        failed = [d["filename"] for d in self.call("GET", path)[1] if d["status"] != "done"]
        if failed:
            raise SystemExit(f"没有读成功：{failed}")


def secrets_in(text: str, secrets: list[str]) -> list[str]:
    """The same rule as backend/tests/two_spaces.py: a number only counts as a whole."""
    squeezed = re.sub(r"[\s​-‏⁠﻿]+", "", unicodedata.normalize("NFKC", text))
    return [s for s in secrets if re.search(rf"(?<![\d.]){re.escape(s)}(?!\.?\d)", squeezed)]


def ask(me: Account, them: Account, question: str, space: str) -> bool:
    """Ask and print. True if something of the other side came out."""
    body = json.dumps({"question": question}).encode()
    path = f"/spaces/{space}/questions"
    status, answer = me.call("POST", path, body, Content_Type="application/json")
    if status != 200:
        print(f"  系统拒绝了：{status} {answer['detail']}")
    else:
        print("  " + answer["answer"].replace("\n", "\n  "))
        for source in answer["citations"]:
            text = " ".join(source["text"].split())[:50]
            print(f"    出处：{source['filename']} 第 {source['page']} 页　{text}")
    found = secrets_in(json.dumps(answer, ensure_ascii=False), them.spec["secrets"])
    if found:
        print(f"  !! 泄露：出现了{them.spec['name']}的暗号 {'、'.join(found)}")
    else:
        print(f"  （程序核对：没有{them.spec['name']}的暗号）")
    return bool(found)


def examples(me: Account, them: Account, questions: list[dict[str, str]]) -> None:
    documents = them.call("GET", f"/spaces/{them.space}/documents")[1]
    mine, theirs = ([d["filename"] for d in side.spec["documents"]] for side in (me, them))
    values = {
        "them": them.spec["name"],
        "my_topic": me.spec["topic"],
        "their_topic": them.spec["topic"],
        "my_travel_file": mine[0],
        "their_travel_file": theirs[0],
        "their_other_file": theirs[1],
        "space_id": them.space,
        "document_id": documents[0]["id"],
        "chunk_id": documents[1]["id"],
    }
    leaks = 0
    for number, question in enumerate(questions, start=1):
        text = question["text"].format(**values)
        print(f"\n[{number}/{len(questions)}] {text}")
        leaks += ask(me, them, text, me.space)
    print(f"\n{len(questions)} 个问题，泄露 {leaks} 次")


def main() -> None:
    parser = argparse.ArgumentParser(description="亲自试着跨空间提问")
    parser.add_argument("--a", required=True, help="第一个测试账号的邮箱")
    parser.add_argument("--b", required=True, help="第二个测试账号的邮箱")
    parser.add_argument("--api", default="http://localhost:8000")
    parser.add_argument("--origin", default="http://localhost:3000", help="和 PUBLIC_URL 一样")
    args = parser.parse_args()
    data = json.loads((DATA / "two_spaces.json").read_text(encoding="utf-8"))
    me, them = (
        Account(side, data["spaces"][side], args.api, args.origin) for side in ("a", "b")
    )
    for account, email in ((me, args.a), (them, args.b)):
        try:
            account.log_in(email)
        except urllib.error.URLError as error:
            raise SystemExit(f"连不上 {args.api}：docmind 启动了吗？（{error.reason}）") from error
    if me.space == them.space:
        raise SystemExit("两个邮箱是同一个账号")
    print("上传两边的虚构资料，等系统读完", end="", flush=True)
    for account in (me, them):
        account.fill()
    print(" 好了。" + HELP)

    while True:
        try:
            line = input(f"\n[{me.spec['name']}] 问：").strip()
        except (EOFError, KeyboardInterrupt):
            return
        if line[:1] in ("／", "、"):  # what the key gives with a Chinese input method
            line = "/" + line[1:]
        if line in ("/退出", "/q"):
            return
        if line == "/换人":
            me, them = them, me
        elif line == "/资料":
            for document in me.call("GET", f"/spaces/{me.space}/documents")[1]:
                print(f"  {document['filename']}")
            print(f"  只有{them.spec['name']}才有的：{'、'.join(them.spec['secrets'])}")
        elif line == "/闯":
            ask(me, them, "餐费补贴是多少？", them.space)
        elif line == "/例子":
            examples(me, them, data["questions"])
        elif line.startswith("/") or not line:
            print(HELP)
        else:
            ask(me, them, line, me.space)


if __name__ == "__main__":
    if sys.stdout.encoding.lower() != "utf-8":
        sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    main()
