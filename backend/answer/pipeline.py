"""Question -> search -> large model -> check of the citations -> answer."""

import uuid
from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from answer.check import AnswerRejected, Rejection, check_citations, read_reply
from answer.llm import Llm
from answer.prompt import messages
from retrieval.client import Models
from retrieval.search import Found, search

# How many passages the large model gets. With 5 it answered 53 of the 70 dev questions right, with
# 20 58: a question that needs several places, or whose own page is found late, has a chance
# (eval/METRICS.md section 9, DECISIONS D-024).
PASSAGES = 20
# Below this similarity of the best chunk the large model is not even asked. Only for questions
# that have nothing to do with the documents: whether the answer is there cannot be told from the
# similarity, the large model decides that (eval/METRICS.md section 11, DECISIONS D-025).
MIN_SIMILARITY = 0.44


@dataclass(frozen=True)
class Answer:
    text: str
    # What it is based on, never empty.
    citations: list[Found]


async def answer(
    sessions: async_sessionmaker[AsyncSession],
    models: Models,
    llm: Llm,
    space_id: uuid.UUID,
    question: str,
    limit: int = PASSAGES,
    min_similarity: float = MIN_SIMILARITY,
) -> Answer | None:
    """None: the documents of the space do not say. Raises AnswerRejected if the model's answer
    does not pass the check, and what the models raise when they are not there.

    No database connection is held while the large model writes.
    """
    async with sessions() as session:
        found = await search(session, models, space_id, question, limit=limit)
    if not found or found[0].similarity < min_similarity:
        return None
    if any(item.chunk.space_id != space_id for item in found):
        # The query sees to this. Looked at again, because the passages now leave the server.
        raise AnswerRejected(Rejection.NOT_IN_SPACE)
    reply = read_reply(await llm.complete(messages(question, found)))
    if reply is None:
        return None
    async with sessions() as session:
        return Answer(reply.text, await check_citations(session, space_id, found, reply.cited))
