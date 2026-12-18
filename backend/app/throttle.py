"""Slowing down whoever guesses: passwords, and with them the links for a new one.

Counted in the database, so a restart forgets nothing, and counted before the guess is looked at,
so a thousand at the same moment get no more than one after the other. The first few are free,
after that each wrong one doubles the wait.

Not by address: every request comes from the web page's server, and what it says about where a
request came from can be made up. So logins are counted by account, whether it exists or not.
That alone would let anybody lock somebody out by guessing wrong on purpose. A browser that has
logged in to the account before therefore has a count of its own (app/auth.py, `KnownDevice`).
"""

import hashlib
import math
from datetime import datetime, timedelta

from fastapi import HTTPException, status
from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Attempts

FREE = 5
FIRST_WAIT = timedelta(minutes=1)
LONGEST_WAIT = timedelta(minutes=15)
# Nothing wrong for so long: start again from zero.
FORGOTTEN_AFTER = timedelta(hours=24)


def digest(text: str) -> str:
    """What is stored instead of a secret, or of an address that somebody typed."""
    return hashlib.sha256(text.encode()).hexdigest()


async def count_attempt(session: AsyncSession, kind: str, what: str) -> None:
    """Call before the guess is checked. Raises 429 if it is too early for another one.

    Ends the transaction. An attempt that is refused does not make the wait longer.
    """
    key = digest(f"{kind}:{what}")
    await session.execute(insert(Attempts).values(key=key).on_conflict_do_nothing())
    # One after the other from here on, for the same key.
    row = await session.scalar(
        select(Attempts)
        .where(Attempts.key == key)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    now: datetime | None = await session.scalar(select(func.clock_timestamp()))
    if row is None or now is None:  # deleted by a success a moment ago
        await session.commit()
        return
    if row.updated_at < now - FORGOTTEN_AFTER:
        row.failures, row.blocked_until = 0, None
    if row.blocked_until is not None and row.blocked_until > now:
        seconds = math.ceil((row.blocked_until - now).total_seconds())
        await session.commit()
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            {"code": "TOO_MANY_ATTEMPTS", "seconds": seconds},
            headers={"Retry-After": str(seconds)},
        )
    row.failures += 1
    row.updated_at = now
    if row.failures >= FREE:
        doublings = min(row.failures - FREE, 10)
        row.blocked_until = now + min(LONGEST_WAIT, FIRST_WAIT * 2**doublings)
    # Not the ones that somebody else is counting right now: the two would wait for each other.
    old = select(Attempts.key).where(Attempts.updated_at < now - FORGOTTEN_AFTER)
    await session.execute(
        delete(Attempts).where(Attempts.key.in_(old.with_for_update(skip_locked=True)))
    )
    await session.commit()


async def forget_attempts(session: AsyncSession, kind: str, what: str) -> None:
    """It was right. The caller commits."""
    await session.execute(delete(Attempts).where(Attempts.key == digest(f"{kind}:{what}")))
