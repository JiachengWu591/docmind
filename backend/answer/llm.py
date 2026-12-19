"""The large model that writes the answers (PROJECT_SPEC section 4: DeepSeek).

It gets text and gives text back. It has no tools and can do nothing.
"""

import asyncio
import time
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol

import httpx2
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.budget import Usage, check_budget, record_usage
from app.providers import Service

MAX_OUTPUT_TOKENS = 1500
# All in all, the second attempt included. The service sends empty lines while a request waits, so
# the timeouts of the connection alone would never end it.
TOTAL_SECONDS = 60.0
ATTEMPTS = 2


@dataclass(frozen=True)
class Completion:
    text: str
    # "stop" if the model came to an end by itself.
    finish_reason: str
    usage: Usage
    # Which version of the model it was, as far as the service says.
    version: str = ""


class NoCompletion(Exception):
    """The service gave none. The message never contains the key, the question or an answer."""

    # If it was paid for all the same.
    usage: Usage | None = None


class Llm(Protocol):
    async def complete(
        self,
        messages: Sequence[dict[str, str]],
        purpose: str = "answer",
        max_tokens: int = MAX_OUTPUT_TOKENS,
        seconds: float | None = None,
    ) -> Completion:
        """Raises NoCompletion, and BudgetExhausted before anything is sent.

        `purpose` is what the cost is listed under. `seconds`: not the usual time limit.
        """


def _client() -> httpx2.AsyncClient:
    # The service is in mainland China: never through a proxy from the environment.
    return httpx2.AsyncClient(timeout=httpx2.Timeout(TOTAL_SECONDS, connect=5), trust_env=False)


@dataclass
class ChatService:
    service: Service
    key: str = field(repr=False)
    # Where the monthly limit is kept (app/budget.py).
    sessions: async_sessionmaker[AsyncSession]
    client: httpx2.AsyncClient = field(default_factory=_client)
    wait: Callable[[float], Awaitable[None]] = asyncio.sleep
    total_seconds: float = TOTAL_SECONDS

    async def complete(
        self,
        messages: Sequence[dict[str, str]],
        purpose: str = "answer",
        max_tokens: int = MAX_OUTPUT_TOKENS,
        seconds: float | None = None,
    ) -> Completion:
        await check_budget(self.sessions)
        body = {
            "model": self.service.model,
            "max_tokens": max_tokens,
            "temperature": 0,
            "messages": list(messages),
            **self.service.no_thinking,
        }
        started = time.monotonic()
        try:
            async with asyncio.timeout(self.total_seconds if seconds is None else seconds):
                answer = await self._post(body)
        except TimeoutError as exc:
            raise NoCompletion(f"{self.service.model}: timeout") from exc
        counted = answer.get("usage") or {}
        usage = Usage(
            purpose=purpose,
            model=self.service.model,
            input_tokens=int(counted.get("prompt_tokens") or 0),
            output_tokens=int(counted.get("completion_tokens") or 0),
            seconds=round(time.monotonic() - started, 3),
        )
        await record_usage(self.sessions, usage)
        try:
            choice = answer["choices"][0]
            text, reason = choice["message"]["content"], choice["finish_reason"]
        except (KeyError, IndexError, TypeError) as exc:
            problem = NoCompletion(f"{self.service.model}: unexpected answer")
            problem.usage = usage
            raise problem from exc
        version = str(answer.get("system_fingerprint") or "")
        return Completion(text if isinstance(text, str) else "", str(reason), usage, version)

    async def _post(self, body: dict[str, Any]) -> dict[str, Any]:
        """Try again when the service is busy or the connection breaks, not when it says no."""
        problem = ""
        for attempt in range(ATTEMPTS):
            if attempt:
                await self.wait(1.0)
            try:
                response = await self.client.post(
                    self.service.url, json=body, headers={"Authorization": f"Bearer {self.key}"}
                )
            except httpx2.TransportError as exc:
                problem = type(exc).__name__
                continue
            if response.status_code == 200:
                try:
                    answer = response.json()
                except ValueError:  # its message would quote the answer
                    problem = "not JSON"
                    break
                return answer if isinstance(answer, dict) else {}
            problem = f"HTTP {response.status_code}"
            if response.status_code != 429 and response.status_code < 500:
                break
        raise NoCompletion(f"{self.service.model}: {problem}")
