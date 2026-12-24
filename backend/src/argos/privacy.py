"""What must stay off cloud models although its space is not private: turns routed as
private or sensitive, turns whose tools read a private space (their answer may quote it),
and what such a turn left behind (a question asked later, a draft)."""

from collections.abc import Iterable, Sequence

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from argos.models import AgentRun, Message, Space
from argos.router import SENSITIVE, local_only

# In a run's router_decision_json: the spaces whose items its tools returned.
SPACES_READ = "spaces_read"
# Stands in SPACES_READ for something private that belongs to no space (a page a local
# model had open, a memory from a sensitive turn): like a deleted space, never public.
NOWHERE = "-"


async def hidden(session: AsyncSession, space_ids: Iterable[str]) -> set[str]:
    """Those that are private now, or gone (unknown, so treated as private)."""
    asked = set(space_ids)
    if not asked:
        return asked
    public = select(Space.id).where(Space.id.in_(asked), Space.private.is_(False))
    return asked - set(await session.scalars(public))


async def staying(session: AsyncSession, runs: Sequence[AgentRun]) -> set[str]:
    """The ids of the runs that no cloud model may be told of. Looked up each time: a
    space may have been made private after a run read it."""
    read = {r.id: set((r.router_decision_json or {}).get(SPACES_READ) or ()) for r in runs}
    private = await hidden(session, set[str]().union(*read.values()))
    return {r.id for r in runs if local_only(r.router_decision_json) or read[r.id] & private}


async def run_stays(session: AsyncSession, run_id: str | None) -> bool:
    run = await session.get(AgentRun, run_id, populate_existing=True) if run_id else None
    return run is not None and bool(await staying(session, [run]))


async def shareable(session: AsyncSession, history: list[Message]) -> list[Message]:
    """History a cloud model may see: no message of a turn that stays here (the user's
    message or the reply to it), nothing marked local and no user message the rules call
    sensitive."""
    ids = [m.id for m in history]
    run_ids = [m.run_id for m in history if m.run_id]
    runs = list(
        await session.scalars(
            select(AgentRun)
            .where(or_(AgentRun.message_id.in_(ids), AgentRun.id.in_(run_ids)))
            .execution_options(populate_existing=True)
        )
    )
    stay = await staying(session, runs)
    asked = {r.message_id for r in runs if r.id in stay}
    return [
        m
        for m in history
        if not m.local_only
        and m.id not in asked
        and m.run_id not in stay
        and not (m.role == "user" and SENSITIVE.search(m.body))
    ]
