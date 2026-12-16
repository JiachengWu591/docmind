"""A large model that answers what a test tells it to."""

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field

from answer.llm import Completion
from app.budget import Usage


@dataclass
class FakeLlm:
    """`before` runs while the answer is being written: to fail, or to change something."""

    text: str = "NOT_FOUND"
    finish_reason: str = "stop"
    before: Callable[[], None] = lambda: None
    # What it was sent: the passages and the question, without the instructions.
    asked: list[str] = field(default_factory=list)

    async def complete(self, messages: Sequence[dict[str, str]]) -> Completion:
        [system, user] = messages
        assert (system["role"], user["role"]) == ("system", "user")
        self.asked.append(user["content"])
        self.before()
        usage = Usage("answer", "deepseek-flash", input_tokens=1, output_tokens=1, seconds=0)
        return Completion(self.text, self.finish_reason, usage)
