"""What calls to outside models cost, and the hard monthly limit (PROJECT_SPEC section 1).

Every paid call goes through a `Ledger`: ask `check` before it, `record` after it. The limit is
written here and not read from the environment, so that raising it takes a commit.
"""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal
from typing import Protocol

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models import ApiCall

# For everything together: pictures now, answers from P3 on (DECISIONS D-018).
MONTHLY_LIMIT_CNY = Decimal(50)

BEIJING = timezone(timedelta(hours=8))


class BudgetExhausted(Exception):
    """The limit of this month is used up. Nothing more is sent until the next one."""


@dataclass(frozen=True)
class Price:
    """CNY per million tokens. Where there are peak hours, both prices."""

    input: Decimal
    output: Decimal
    peak_input: Decimal | None = None
    peak_output: Decimal | None = None

    def cost(self, input_tokens: int, output_tokens: int, at: datetime) -> Decimal:
        peak = _is_peak(at)
        per_input = self.peak_input if peak and self.peak_input is not None else self.input
        per_output = self.peak_output if peak and self.peak_output is not None else self.output
        return (per_input * input_tokens + per_output * output_tokens) / 1_000_000


# From the providers' price pages on 2026-12-14. Cache discounts and promotions are ignored, so
# the real bill is never higher.
PRICES = {
    "deepseek-flash": Price(Decimal(1), Decimal(4), Decimal(2), Decimal(8)),
    "qwen3.7-plus": Price(Decimal(2), Decimal(8)),
}


def _is_peak(at: datetime) -> bool:
    """DeepSeek's peak hours. Public holidays count as working days here: the dearer reading."""
    local = at.astimezone(BEIJING)
    return local.weekday() < 5 and (9 <= local.hour < 12 or 14 <= local.hour < 18)


@dataclass(frozen=True)
class Usage:
    """One call. No text of any kind, only numbers (PROJECT_SPEC section 7)."""

    # "figure", "answer", or "route": whether a question is about a whole document (answer/whole.py)
    purpose: str
    model: str
    input_tokens: int
    output_tokens: int
    seconds: float

    @property
    def cost(self) -> Decimal:
        return PRICES[self.model].cost(self.input_tokens, self.output_tokens, datetime.now(UTC))


class Ledger(Protocol):
    def check(self) -> None:
        """Raises BudgetExhausted."""

    def record(self, usage: Usage) -> None: ...


async def spent_this_month(session: AsyncSession) -> Decimal:
    now = datetime.now(BEIJING)
    start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    total = select(func.coalesce(func.sum(ApiCall.cost_cny), 0)).where(ApiCall.created_at >= start)
    return Decimal(await session.scalar(total) or 0)


async def check_budget(sessions: async_sessionmaker[AsyncSession]) -> None:
    async with sessions() as session:
        if await spent_this_month(session) >= MONTHLY_LIMIT_CNY:
            raise BudgetExhausted


async def record_usage(sessions: async_sessionmaker[AsyncSession], usage: Usage) -> None:
    async with sessions.begin() as session:
        session.add(
            ApiCall(
                purpose=usage.purpose,
                model=usage.model,
                input_tokens=usage.input_tokens,
                output_tokens=usage.output_tokens,
                cost_cny=usage.cost,
                seconds=usage.seconds,
            )
        )
