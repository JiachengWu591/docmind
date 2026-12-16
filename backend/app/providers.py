"""The outside services with the large models, all of them OpenAI-compatible (D-014, D-019)."""

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class Service:
    """Where a model is, and how to tell it not to think first, which costs time and money."""

    url: str
    model: str
    # With the project's name: the plain one may be set on a computer for something else, and its
    # account would be charged.
    key_name: str
    no_thinking: dict[str, Any]


DEEPSEEK = Service(
    url="https://api.deepseek.com/chat/completions",
    model="deepseek-flash",
    key_name="DOCMIND_DEEPSEEK_API_KEY",
    no_thinking={"thinking": {"type": "disabled"}},
)
QWEN = Service(
    url="https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions",
    model="qwen3.7-plus",
    key_name="DOCMIND_DASHSCOPE_API_KEY",
    no_thinking={"enable_thinking": False},
)
SERVICES = {"deepseek": DEEPSEEK, "qwen": QWEN}
