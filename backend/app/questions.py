"""Asking a question about the documents of a space.

Questions and answers are not stored, and never logged (PROJECT_SPEC section 7). What is kept of
a question is a line of numbers for each call of the large model: tokens, cost and seconds
(app/budget.py).
"""

import logging
import re
import uuid
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel, Field, StringConstraints

from answer.check import AnswerRejected
from answer.llm import NoCompletion
from answer.pipeline import WhichDocument, answer
from app.allowance import give_back, next_day, take_one, today
from app.auth import CurrentUser
from app.budget import BudgetExhausted
from app.daily import note_question
from app.db import SessionDep
from app.models import ChunkKind, Outcome
from app.spaces import AnyMember, find_access
from retrieval.client import ModelsFailed, ModelsUnavailable
from retrieval.search import Found

log = logging.getLogger("docmind.questions")

router = APIRouter(prefix="/spaces/{space_id}/questions", tags=["questions"])

NOT_FOUND_ZH = "资料里没有找到这个问题的答案。"
NOT_FOUND_EN = "The documents in this space do not contain an answer to this question."
WHICH_ZH = "没有看出你问的是哪一份文件。请写上文件名，再问一次。"
WHICH_EN = "It is not clear which document you mean. Please ask again and name the file."


class QuestionIn(BaseModel):
    question: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)
    ]


class CitationOut(BaseModel):
    chunk_id: uuid.UUID
    document_id: uuid.UUID
    filename: str
    # Where to open the document; all regions are highlighted.
    page: int
    regions: list[dict[str, Any]]
    kind: ChunkKind
    heading: str | None
    # Words of the document.
    text: str
    ai_description: str | None = Field(
        description="What a model wrote about a picture. Not a quotation: show it as AI generated"
    )


class WholeOut(BaseModel):
    document_id: uuid.UUID
    filename: str
    passages_read: int = Field(description="Fewer than `passages` if the document is too long")
    passages: int


class AnswerOut(BaseModel):
    # Made up for this answer, which is not stored: to say something about it (app/feedback.py).
    answer_id: uuid.UUID = Field(default_factory=uuid.uuid4)
    # False: the documents do not say. Then `answer` says so, and there are no citations.
    answered: bool
    answer: str
    citations: list[CitationOut]
    which_document: bool = Field(
        default=False,
        description="The question is about a whole document and does not say which. `answer` "
        "asks for its name; `answered` is false",
    )
    whole_document: WholeOut | None = Field(
        default=None, description="Set if this is an answer about a whole document"
    )
    # One of the citations has a description that a model wrote. Whoever shows the answer says so:
    # the answering model is told to, but often does not (DECISIONS D-026).
    ai_description_cited: bool
    # How many more questions this account may ask today.
    questions_left: int


def _citation(item: Found) -> CitationOut:
    chunk = item.chunk
    return CitationOut(
        chunk_id=chunk.id,
        document_id=chunk.document_id,
        filename=item.filename,
        page=chunk.regions[0]["page"],
        regions=chunk.regions,
        kind=chunk.kind,
        heading=chunk.heading,
        text=chunk.text,
        ai_description=chunk.description,
    )


def _problem(code: int, detail: str, exc: Exception) -> HTTPException:
    # The messages of these exceptions are made for the log: no question, no answer, no key.
    log.warning("%s: %s", detail, str(exc) or type(exc).__name__)
    return HTTPException(code, detail)


def _used_up(limit: int, again: datetime) -> HTTPException:
    detail = {"code": "DAILY_LIMIT", "limit": limit, "again_at": again.isoformat()}
    seconds = max(1, int((again - datetime.now(UTC)).total_seconds()))
    headers = {"Retry-After": str(seconds)}
    return HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, detail, headers=headers)


@router.post("")
async def ask_question(
    access: AnyMember, user: CurrentUser, body: QuestionIn, request: Request, session: SessionDep
) -> AnswerOut:
    """Answer from the documents of this space only, with the places the answer comes from.

    Counts as one question of the day, unless the money of the month is used up or the search is
    not there: then nothing was done for it. An answer that does not pass the check counts, or
    somebody could ask for such answers all day.
    """
    state = request.app.state
    if state.llm is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "ANSWERS_NOT_CONFIGURED")
    space_id = access.space.id
    limit: int = state.settings.questions_per_day
    day = today()
    # This also ends the transaction: no database connection waits for the answer.
    remaining = await take_one(session, user.id, day, limit)
    async with note_question(state.sessions, state.llm, day, user.is_superuser) as note:
        if remaining is None:
            raise _used_up(limit, next_day(day))
        try:
            result = await answer(state.sessions, state.models, note, space_id, body.question)
        except BudgetExhausted as exc:
            await give_back(session, user.id, day)
            raise _problem(status.HTTP_503_SERVICE_UNAVAILABLE, "BUDGET_EXHAUSTED", exc) from exc
        except (ModelsUnavailable, ModelsFailed) as exc:
            await give_back(session, user.id, day)
            raise _problem(status.HTTP_503_SERVICE_UNAVAILABLE, "SEARCH_UNAVAILABLE", exc) from exc
        except NoCompletion as exc:
            raise _problem(status.HTTP_502_BAD_GATEWAY, "NO_ANSWER", exc) from exc
        except AnswerRejected as exc:
            raise _problem(status.HTTP_502_BAD_GATEWAY, "ANSWER_REJECTED", exc) from exc
        if isinstance(result, WhichDocument):
            note.outcome = Outcome.WHICH_DOCUMENT
        else:
            note.outcome = Outcome.ANSWERED if result else Outcome.NOT_IN_DOCUMENTS
    # The caller may have left the space in the meantime.
    await find_access(session, space_id, user)
    chinese = re.search(r"[㐀-鿿]", body.question)
    if isinstance(result, WhichDocument):
        text = WHICH_ZH if chinese else WHICH_EN
        return AnswerOut(
            answered=False,
            answer=text,
            citations=[],
            which_document=True,
            ai_description_cited=False,
            questions_left=remaining,
        )
    if result is None:
        text = NOT_FOUND_ZH if chinese else NOT_FOUND_EN
        return AnswerOut(
            answered=False,
            answer=text,
            citations=[],
            ai_description_cited=False,
            questions_left=remaining,
        )
    whole = result.whole
    return AnswerOut(
        answered=True,
        answer=result.text,
        citations=[_citation(item) for item in result.citations],
        whole_document=whole
        and WholeOut(
            document_id=whole.document_id,
            filename=whole.filename,
            passages_read=whole.passages,
            passages=whole.of,
        ),
        ai_description_cited=any(item.chunk.description for item in result.citations),
        questions_left=remaining,
    )
