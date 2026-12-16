"""The check of the citations: plain code, no model (PROJECT_SPEC section 3, step 5).

An answer is only shown if it names its sources, and each of them was found by this search, still
exists, and is in the space the question was about. Anything else throws the answer away.
"""

import enum
import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from answer.llm import Completion
from answer.prompt import CITED, NOT_FOUND
from app.models import Chunk
from retrieval.search import Found


class Rejection(enum.StrEnum):
    """Why an answer was thrown away. Goes into the log, which has no text of it."""

    CUT_OFF = "cut_off"  # it did not come to an end
    NO_CITATION = "no_citation"  # it does not say what it is based on
    MALFORMED = "malformed"  # sources without an answer, or "not found" in the middle of one
    NOT_IN_RESULTS = "not_in_results"  # a number that no passage had
    NOT_IN_SPACE = "not_in_space"  # the chunk was deleted meanwhile, or is in another space


class AnswerRejected(Exception):
    def __init__(self, reason: Rejection) -> None:
        super().__init__(reason.value)
        self.reason = reason


@dataclass(frozen=True)
class Reply:
    text: str
    # As the model wrote them: numbers of passages, from 1.
    cited: list[int]


# Decoration that models put around such a line.
_DECORATION = " \t*_`#>-.。"
_CITED = re.compile(rf"{CITED}\s*[*_]*\s*[:：]\s*[*_]*([\d\s,，、;；\[\]]*)$")


def read_reply(completion: Completion) -> Reply | None:
    """The answer and the passages it names. None: the model says it is not in the passages."""
    if completion.finish_reason != "stop":
        raise AnswerRejected(Rejection.CUT_OFF)
    *body, last = completion.text.strip().splitlines() or [""]
    if (body or [last])[0].strip(_DECORATION) == NOT_FOUND:
        return None
    last = last.rstrip(_DECORATION)
    line = _CITED.search(last)
    if line is None or not (numbers := re.findall(r"\d+", line[1])):
        raise AnswerRejected(Rejection.NO_CITATION)
    # A short answer may stand in the same line.
    text = "\n".join([*body, last[: line.start()].rstrip(" \t*_`#>-")]).strip()
    if not text or NOT_FOUND in text:
        raise AnswerRejected(Rejection.MALFORMED)
    return Reply(text, list(dict.fromkeys(map(int, numbers))))


async def check_citations(
    session: AsyncSession, space_id: uuid.UUID, found: Sequence[Found], cited: Sequence[int]
) -> list[Found]:
    """The cited chunks. `found` is what the model was given, in that order.

    Asks the database again and does not trust the search: should that ever return a chunk of
    another space, the answer stops here.
    """
    if any(not 1 <= number <= len(found) for number in cited):
        raise AnswerRejected(Rejection.NOT_IN_RESULTS)
    chunks = [found[number - 1] for number in cited]
    ids = {item.chunk.id for item in chunks}
    there = await session.scalars(
        select(Chunk.id).where(Chunk.id.in_(ids), Chunk.space_id == space_id)
    )
    if set(there) != ids or not ids:
        raise AnswerRejected(Rejection.NOT_IN_SPACE)
    return chunks
