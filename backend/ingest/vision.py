"""Descriptions of pictures from a vision model behind an OpenAI-compatible API (D-014)."""

import base64
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import httpx2

from app.budget import Ledger, Usage

log = logging.getLogger(__name__)

# Written before the first comparison and not changed for any question (eval/METRICS.md section 4).
PROMPT = """\
这是课件、论文、报告或笔记里的一张图。请描述它，让没有看到图的人也能回答关于它的问题。

- 先用一句话说这是什么图（流程图、折线图、示意图、照片、截图等）和它讲的是什么。
- 把图里的文字、数字和公式照原样抄出来，不要翻译。
- 说清各部分的关系：箭头从哪里指向哪里，坐标轴是什么，每条线、每种颜色或符号代表什么，大致的趋势，\
表格的每一行。
- 只写看得见的。看不清就说看不清，不要猜，也不要评价。

用图里文字的语言来写；图里没有文字就用中文。不超过 400 字，直接写描述，不要开场白。"""
MAX_OUTPUT_TOKENS = 1000
TIMEOUT_SECONDS = 90.0
ATTEMPTS = 3


@dataclass(frozen=True)
class Service:
    """Where a model is, and how to tell it not to think first, which costs time and money."""

    url: str
    model: str
    # With the project's name: the plain one may be set on a computer for something else, and its
    # account would be charged.
    key_name: str
    no_thinking: dict[str, Any]


SERVICES = {
    "deepseek": Service(
        url="https://api.deepseek.com/chat/completions",
        model="deepseek-flash",
        key_name="DOCMIND_DEEPSEEK_API_KEY",
        no_thinking={"thinking": {"type": "disabled"}},
    ),
    "qwen": Service(
        url="https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions",
        model="qwen3.7-plus",
        key_name="DOCMIND_DASHSCOPE_API_KEY",
        no_thinking={"enable_thinking": False},
    ),
}


class NoDescription(Exception):
    """The service did not give one. The message never contains the key or the answer."""


@dataclass
class VisionDescriber:
    service: Service
    key: str = field(repr=False)
    ledger: Ledger
    # Both services are in mainland China: never through a proxy from the environment.
    client: httpx2.Client = field(
        default_factory=lambda: httpx2.Client(timeout=TIMEOUT_SECONDS, trust_env=False)
    )
    wait: Callable[[float], None] = time.sleep

    def describe(self, png: bytes, caption: str) -> str:
        self.ledger.check()
        text = f"{PROMPT}\n\n图题：{caption}" if caption else PROMPT
        image = "data:image/png;base64," + base64.b64encode(png).decode("ascii")
        body = {
            "model": self.service.model,
            "max_tokens": MAX_OUTPUT_TOKENS,
            "temperature": 0,
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "image_url", "image_url": {"url": image}},
                        {"type": "text", "text": text},
                    ],
                }
            ],
            **self.service.no_thinking,
        }
        started = time.monotonic()
        answer = self._post(body)
        usage = answer.get("usage") or {}
        self.ledger.record(
            Usage(
                purpose="figure",
                model=self.service.model,
                input_tokens=int(usage.get("prompt_tokens") or 0),
                output_tokens=int(usage.get("completion_tokens") or 0),
                seconds=round(time.monotonic() - started, 3),
            )
        )
        try:
            content = answer["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise NoDescription("unexpected answer") from exc
        if not isinstance(content, str) or not content.strip():
            raise NoDescription("empty answer")
        return content.strip()

    def _post(self, body: dict[str, Any]) -> dict[str, Any]:
        """Try again when the service is busy or the connection breaks, not when it says no."""
        problem = ""
        for attempt in range(ATTEMPTS):
            if attempt:
                self.wait(2.0**attempt)
            try:
                response = self.client.post(
                    self.service.url, json=body, headers={"Authorization": f"Bearer {self.key}"}
                )
            except httpx2.TransportError as exc:
                problem = type(exc).__name__
                continue
            if response.status_code == 200:
                answer = response.json()
                return answer if isinstance(answer, dict) else {}
            problem = f"HTTP {response.status_code}"
            if response.status_code != 429 and response.status_code < 500:
                break
        raise NoDescription(f"{self.service.model}: {problem}")
