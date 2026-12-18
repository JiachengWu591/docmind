"""A large model that answers what a test tells it to."""

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field

from answer.llm import MAX_OUTPUT_TOKENS, Completion
from app.budget import Usage


@dataclass
class FakeLlm:
    """`before` runs while the answer is being written: to fail, or to change something."""

    text: str = "NOT_FOUND"
    finish_reason: str = "stop"
    before: Callable[[], None] = lambda: None
    # What it was sent: the passages and the question, without the instructions.
    asked: list[str] = field(default_factory=list)
    # How long each of these answers was allowed to be.
    longest: list[int] = field(default_factory=list)
    # The same for the question before: is this about a whole document, and which one?
    route: str = "OTHER"
    before_route: Callable[[], None] = lambda: None
    routed: list[str] = field(default_factory=list)

    async def complete(
        self,
        messages: Sequence[dict[str, str]],
        purpose: str = "answer",
        max_tokens: int = MAX_OUTPUT_TOKENS,
        seconds: float | None = None,
    ) -> Completion:
        [system, user] = messages
        assert (system["role"], user["role"]) == ("system", "user")
        usage = Usage(purpose, "deepseek-flash", input_tokens=1, output_tokens=1, seconds=0)
        if purpose == "route":
            self.routed.append(user["content"])
            self.before_route()
            return Completion(self.route, "stop", usage)
        self.asked.append(user["content"])
        self.longest.append(max_tokens)
        self.before()
        return Completion(self.text, self.finish_reason, usage)
