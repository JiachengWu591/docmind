"""Question -> search -> large model -> check of the citations -> answer.

A question about a whole document does not go through the search: the large model gets the
document instead (answer/whole.py). Everything after that is the same.
"""

import asyncio
import uuid
from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from answer.check import AnswerRejected, Rejection, check_citations, read_reply
from answer.llm import MAX_OUTPUT_TOKENS, Completion, Llm
from answer.pick import pick
from answer.prompt import messages
from answer.whole import WHOLE_TOKENS, About, route, shortlist, spread
from retrieval.client import Models
from retrieval.search import Found, list_documents, read_document, search

# How many passages the large model gets. With 5 it answered 53 of the 70 dev questions right, with
# 20 58: a question that needs several places, or whose own page is found late, has a chance
# (eval/METRICS.md section 9, DECISIONS D-024).
PASSAGES = 20
# Below this similarity of the best chunk the large model is not even asked. Only for questions
# that have nothing to do with the documents: whether the answer is there cannot be told from the
# similarity, the large model decides that (eval/METRICS.md section 11, DECISIONS D-025).
MIN_SIMILARITY = 0.44


@dataclass(frozen=True)
class Whole:
    """The document that an answer is about, and how much of it the large model got."""

    document_id: uuid.UUID
    filename: str
    passages: int
    of: int


@dataclass(frozen=True)
class Answer:
    text: str
    # What it is based on, never empty.
    citations: list[Found]
    # Only for a question about a whole document.
    whole: Whole | None = None


@dataclass
class _Listening:
    """The large model for one call, and the words it used."""

    llm: Llm
    said: str = ""

    async def complete(
        self,
        messages: Sequence[dict[str, str]],
        purpose: str = "answer",
        max_tokens: int = MAX_OUTPUT_TOKENS,
        seconds: float | None = None,
    ) -> Completion:
        completion = await self.llm.complete(messages, purpose, max_tokens, seconds)
        self.said = completion.text
        return completion


class WhichDocument:
    """The question is about a whole document, but does not say which. Not an answer."""


async def answer(
    sessions: async_sessionmaker[AsyncSession],
    models: Models,
    llm: Llm,
    space_id: uuid.UUID,
    question: str,
    limit: int = PASSAGES,
    min_similarity: float = MIN_SIMILARITY,
) -> Answer | WhichDocument | None:
    """None: the documents of the space do not say. Raises AnswerRejected if the model's answer
    does not pass the check, and what the models raise when they are not there.

    No database connection is held while the large model writes.
    """
    async with sessions() as session:
        documents = await list_documents(session, space_id)
    listed = shortlist([document for document in documents if document.done], question)
    if not listed:
        return None
    # The queries see to both, here and below. Looked at again, because it now leaves the server.
    if any(document.space_id != space_id for document in documents):
        raise AnswerRejected(Rejection.NOT_IN_SPACE)

    async def look() -> list[Found]:
        async with sessions() as session:
            return await search(session, models, space_id, question, limit=limit)

    names = [document.filename for document in listed]
    first = _Listening(llm)
    # Side by side, so that nobody waits for both. Both come to an end even if one fails: what
    # the large model was asked is paid for and has to be counted.
    looked, routed = await asyncio.gather(
        look(), route(first, question, names, alone=len(documents) == 1), return_exceptions=True
    )
    for result in (looked, routed):
        if isinstance(result, BaseException):
            raise result
    found: list[Found] = looked  # type: ignore[assignment]
    about: About | None = routed  # type: ignore[assignment]

    whole: Whole | None = None
    if about is not None:
        place = pick(question, names, about.place, first.said)
        if place is None:
            return WhichDocument()
        document = listed[place]
        async with sessions() as session:
            chunks = await read_document(session, space_id, document.id)
        found = [chunks[position] for position in spread([chunk.passage for chunk in chunks])]
        whole = Whole(document.id, document.filename, len(found), len(chunks))
    elif found and found[0].similarity < min_similarity:
        return None
    if not found:
        return None
    if any(item.chunk.space_id != space_id for item in found):
        raise AnswerRejected(Rejection.NOT_IN_SPACE)
    longest = WHOLE_TOKENS if whole else MAX_OUTPUT_TOKENS
    reply = read_reply(await llm.complete(messages(question, found), max_tokens=longest))
    if reply is None:
        return None
    async with sessions() as session:
        citations = await check_citations(session, space_id, found, reply.cited)
    return Answer(reply.text, citations, whole)
