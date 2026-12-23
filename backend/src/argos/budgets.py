"""Cloud budgets. Usage counts every cloud call (router calls and each step of a tool loop
included, metered as they happen): tokens since local midnight and cost since the first of
the local month. Local calls are free and never limited."""

from dataclasses import dataclass
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from sqlalchemy import ColumnElement, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from argos import services
from argos.models import AgentRun, BudgetPolicy
from argos.ws import Hub


class BudgetExceededError(services.KernelError):
    status = 429
    code = "budget_exceeded"


@dataclass
class Usage:
    today_tokens: int
    month_cost_usd: float


def _starts(timezone: str, now: datetime | None = None) -> tuple[datetime, datetime]:
    local = (now or datetime.now(UTC)).astimezone(ZoneInfo(timezone))
    day = local.replace(hour=0, minute=0, second=0, microsecond=0)
    return day.astimezone(UTC), day.replace(day=1).astimezone(UTC)


async def usage(
    session: AsyncSession,
    timezone: str,
    scope: str = "global",
    scope_id: str | None = None,
    now: datetime | None = None,
) -> Usage:
    day, month = _starts(timezone, now)
    where: list[ColumnElement[bool]] = []
    if scope == "space":
        where.append(AgentRun.space_id == scope_id)
    elif scope == "bot":
        where.append(AgentRun.bot_id == scope_id)
    tokens = await session.scalar(
        select(func.coalesce(func.sum(AgentRun.cloud_tokens), 0)).where(
            *where, AgentRun.created_at >= day
        )
    )
    cost = await session.scalar(
        # Only cloud calls are priced (providers.price), so cost is cloud cost.
        select(func.coalesce(func.sum(AgentRun.cost_usd), 0.0)).where(
            *where, AgentRun.created_at >= month
        )
    )
    return Usage(int(tokens or 0), float(cost or 0.0))


async def global_policy(session: AsyncSession, hub: Hub) -> BudgetPolicy:
    found = await session.scalar(select(BudgetPolicy).where(BudgetPolicy.scope == "global"))
    if found is not None:
        return found
    return await services.create(session, hub, BudgetPolicy, {"scope": "global"}, "system")


async def policies(session: AsyncSession, space_id: str | None, bot_id: str | None):
    query = select(BudgetPolicy).where(
        (BudgetPolicy.scope == "global")
        | ((BudgetPolicy.scope == "space") & (BudgetPolicy.scope_id == space_id))
        | ((BudgetPolicy.scope == "bot") & (BudgetPolicy.scope_id == bot_id))
    )
    return list(await session.scalars(query))


async def exceeded(
    session: AsyncSession, timezone: str, space_id: str | None, bot_id: str | None
) -> str | None:
    """Which limit a new cloud call would break: "daily_tokens", "monthly_cost" or None."""
    for policy in await policies(session, space_id, bot_id):
        used = await usage(session, timezone, policy.scope, policy.scope_id)
        if policy.daily_token_limit is not None and used.today_tokens >= policy.daily_token_limit:
            return "daily_tokens"
        limit = policy.monthly_cost_usd_limit
        if limit is not None and used.month_cost_usd >= limit:
            return "monthly_cost"
    return None


async def limited(session: AsyncSession, space_id: str | None, bot_id: str | None) -> bool:
    """Whether any finite cloud limit applies (a 0 limit included)."""
    return any(
        p.daily_token_limit is not None or p.monthly_cost_usd_limit is not None
        for p in await policies(session, space_id, bot_id)
    )
