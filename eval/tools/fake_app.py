"""The application with a pretended large model, to rehearse a run without paying for it.

Started by eval/compose.fake.yml inside the backend's image: everything is the real thing but the
model. What it "answers" depends on the question alone, so two runs give the same. It goes wrong
in every way the real one may:

- it cites a passage that was not given (the application throws the answer away);
- it gives no answer the first time, or never (the application says NO_ANSWER);
- something happens that nobody thought of (the application fails with HTTP 500).
"""

import asyncio
import re
import zlib
from collections import Counter
from collections.abc import Sequence

from answer.llm import Completion, NoCompletion
from answer.prompt import NOT_FOUND
from app.budget import Usage, record_usage
from app.main import create_app as create_real_app
from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker


class FakeLlm:
    def __init__(self, sessions: async_sessionmaker[AsyncSession]) -> None:
        self.sessions = sessions
        self.asked: Counter[int] = Counter()

    async def complete(
        self, messages: Sequence[dict[str, str]], purpose: str = "answer", **_: object
    ) -> Completion:
        text = messages[-1]["content"]
        if purpose == "route":  # no question is about a whole document here
            usage = Usage(purpose, "deepseek-flash", len(text) // 3, 1, seconds=0.05)
            await record_usage(self.sessions, usage)
            return Completion("OTHER", "stop", usage)
        [question] = re.findall(r"<question>\n(.*)\n</question>", text, re.DOTALL)
        passages = text.count("<passage ")
        number = zlib.crc32(question.encode())
        self.asked[number] += 1
        await asyncio.sleep(0.05)
        kind = number % 20
        if kind == 0 or (kind in (1, 2) and self.asked[number] == 1):
            raise NoCompletion("pretended: HTTP 500")
        if kind == 7:
            raise RuntimeError("pretended: a bug")
        cited = {1 + number % passages, 1 + number // 20 % passages}
        answer = f"假的回答，第 {number % 1000} 号。\nCITED: {', '.join(map(str, cited))}"
        if kind == 3:
            answer = "引用了没有给的一段。\nCITED: 99"
        elif kind in (4, 5, 6):
            answer = NOT_FOUND
        usage = Usage("answer", "deepseek-flash", len(text) // 3, len(answer), seconds=0.05)
        await record_usage(self.sessions, usage)
        return Completion(answer, "stop", usage)

    class client:  # the application closes it at the end
        @staticmethod
        async def aclose() -> None: ...


def create_app() -> FastAPI:
    app = create_real_app()
    if app.state.llm is not None:
        raise RuntimeError("a rehearsal must not have the key")
    app.state.llm = FakeLlm(app.state.sessions)
    return app
