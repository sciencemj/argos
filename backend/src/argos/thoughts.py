"""The thoughts behind earlier answers, which Qwen4 in dotori's engine gets back with the
conversation (a setting, on by default). They are in a table of their own, so that nothing that
reads messages can show, find or export them; a message takes its thoughts with it. Derived
data, so not in event_log. Only an in-app model is ever given them, through the gate in
outgoing.py, which takes them out of anything for a cloud model."""

from collections.abc import Sequence

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from argos import services
from argos.context_window import tokens
from argos.models import Message, MessageThoughts


def keep(session: AsyncSession, reply: Message, body: str) -> None:
    """With the reply, in the caller's write_lock."""
    session.add(MessageThoughts(id=reply.id, body=body, sources=reply.sources))


async def recall(
    sessionmaker: async_sessionmaker[AsyncSession], messages: Sequence[Message], room: int
) -> dict[str, MessageThoughts]:
    """The thoughts of `messages` (oldest first) by message id, at most `room` tokens of them.
    When they no longer fit, the oldest go for good, down to half of the room: gone one by one,
    the prompt would change near its start at every turn, and all behind that be read anew. The
    latest stays if it fits at all."""
    order = [m.id for m in messages]
    async with sessionmaker() as session:
        query = select(MessageThoughts).where(MessageThoughts.id.in_(order))
        found = {row.id: row for row in await session.scalars(query)}
    left = [i for i in order if i in found]
    sizes = {i: tokens(found[i].body) for i in left}
    gone: list[str] = []
    total = sum(sizes.values())
    if total > room:
        while left and total > (room if len(left) == 1 else room // 2):
            gone.append(left.pop(0))
            total -= sizes[gone[-1]]
        async with sessionmaker() as session, services.write_lock(session):
            await session.execute(delete(MessageThoughts).where(MessageThoughts.id.in_(gone)))
    return {i: found[i] for i in left}
