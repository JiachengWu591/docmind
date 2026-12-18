"""Whether an answer was useful.

Questions and answers are not stored (app/questions.py). Feedback is the only exception, and only
for the words of the question, if the person ticks a box for it (PROJECT_SPEC section 7). Ticking
it off again deletes them. The answer and its sources are never stored, they are in the documents.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, status
from pydantic import BaseModel, StringConstraints
from sqlalchemy import func
from sqlalchemy.dialects.postgresql import insert

from app.db import SessionDep
from app.models import Feedback, FeedbackReason
from app.spaces import AnyMember

router = APIRouter(prefix="/spaces/{space_id}/feedback", tags=["feedback"])


class FeedbackIn(BaseModel):
    useful: bool
    # Only kept for an answer that was not useful.
    reason: FeedbackReason | None = None
    # "The developer may read this question." Without it the question is not stored, even if it
    # was sent along.
    share_question: bool = False
    question: (
        Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]
        | None
    ) = None


@router.put("/{answer_id}", status_code=status.HTTP_204_NO_CONTENT)
async def give_feedback(
    answer_id: uuid.UUID, body: FeedbackIn, access: AnyMember, session: SessionDep
) -> None:
    """Say it, or say something else about the same answer. `answer_id` comes with the answer."""
    values = {
        "space_id": access.space.id,
        "useful": body.useful,
        "reason": None if body.useful else body.reason,
        "question": body.question if body.share_question else None,
    }
    # One row for each person and answer, and nobody can touch that of somebody else.
    await session.execute(
        insert(Feedback)
        .values(user_id=access.user.id, answer_id=answer_id, **values)
        .on_conflict_do_update(
            index_elements=[Feedback.user_id, Feedback.answer_id],
            set_=values | {"updated_at": func.now()},
        )
    )
    await session.commit()
