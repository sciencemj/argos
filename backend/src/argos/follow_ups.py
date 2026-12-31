"""Follow-up questions Argos promised to ask later ("발표는 어땠어? 다음 할 일 정리할까?").

One shot: a timer posts a due question into its space as an Argos message (the first of a
conversation of its own) and marks it asked in the same transaction, so it is never posted
twice. The user answers (the answer
starts a turn in that space), snoozes it (asked again later) or dismisses it. A promise
is deduped by space, due time and target (or the question when there is no target), apart
from Dreaming's suggestions."""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from argos import privacy, services
from argos.config import Settings
from argos.i18n import t
from argos.models import FollowUp, Message, Space, new_id, utcnow
from argos.ws import Hub

log = logging.getLogger(__name__)

ACTOR = "system"
MAX_AHEAD = timedelta(days=366)
BATCH = 20
OPEN = ("scheduled", "snoozed")  # waiting for their time
Notify = Callable[[str, str, str], Awaitable[Any]]


def check_due(due_at: datetime, now: datetime | None = None) -> None:
    now = now or utcnow()
    if due_at <= now:
        raise services.InvalidError("due_at is in the past", "follow_up_due")
    if due_at > now + MAX_AHEAD:
        raise services.InvalidError("due_at is more than a year away", "follow_up_due")


async def schedule(
    session: AsyncSession, hub: Hub, data: dict[str, Any], actor: str
) -> tuple[FollowUp, bool]:
    """The follow-up, and whether it is new: the same promise already made (a retried
    tool call) is returned instead of asking twice."""
    check_due(data["due_at"])
    async with services.write_lock(session):
        if await session.get(Space, data["space_id"]) is None:
            raise services.NotFoundError(f"space {data['space_id']} not found")
        same = select(FollowUp).where(
            FollowUp.space_id == data["space_id"],
            FollowUp.due_at == data["due_at"],
            FollowUp.status != "dismissed",
        )
        if data.get("target_ref"):
            same = same.where(FollowUp.target_ref == data["target_ref"])
        else:
            same = same.where(FollowUp.target_ref.is_(None), FollowUp.prompt == data["prompt"])
        if (existing := await session.scalar(same.limit(1))) is not None:
            return existing, False
        return await services.create(session, hub, FollowUp, data, actor), True


def answer_text(prompt: str, answer: str) -> str:
    return t(f"[후속 질문] {prompt}\n답: {answer}", f"[Follow-up] {prompt}\nAnswer: {answer}")


class FollowUps:
    def __init__(
        self,
        sessionmaker: async_sessionmaker[AsyncSession],
        hub: Hub,
        settings: Settings,
        notify: Notify | None = None,
    ) -> None:
        self.sessionmaker = sessionmaker
        self.hub = hub
        self.settings = settings
        self.notify = notify
        self._lock = asyncio.Lock()

    async def loop(self) -> None:
        while True:
            try:
                await self.tick(utcnow())
            except Exception:
                log.exception("follow-up pass failed")
            await asyncio.sleep(self.settings.follow_up_tick)

    async def tick(self, now: datetime) -> int:
        """Posts the due questions; returns how many were asked."""
        asked = 0
        async with self._lock, self.sessionmaker() as session, services.write_lock(session):
            due = list(
                await session.scalars(
                    select(FollowUp)
                    .where(FollowUp.status.in_(OPEN), FollowUp.due_at <= now)
                    .order_by(FollowUp.due_at)
                    .limit(BATCH)
                )
            )
            for follow_up in due:
                if await session.get(Space, follow_up.space_id) is None:
                    changes: dict[str, Any] = {"status": "dismissed"}
                else:
                    # Snoozed after it was asked: again in the same conversation.
                    before = await session.get(Message, follow_up.asked_message_id or "")
                    message_id = new_id()
                    data = {
                        "id": message_id,
                        "thread_id": before.thread_id if before else message_id,
                        "space_id": follow_up.space_id,
                        "role": "assistant",
                        "body": t(
                            f"후속 질문: {follow_up.prompt}", f"Follow-up: {follow_up.prompt}"
                        ),
                        "sources": privacy.of(follow_up),
                    }
                    message = await services.create(session, self.hub, Message, data, ACTOR)
                    changes = {"status": "asked", "asked_message_id": message.id}
                    asked += 1
                await services.update(session, self.hub, FollowUp, follow_up.id, changes, ACTOR)
        if asked and self.notify is not None:
            # Counts only: no question text leaves the Mac through a push service.
            try:
                waiting = "1 follow-up is" if asked == 1 else f"{asked} follow-ups are"
                await self.notify(
                    t("후속 질문", "Follow-up"),
                    t(
                        f"답할 후속 질문이 {asked}개 있어요.",
                        f"{waiting} waiting for your answer.",
                    ),
                    "/today",
                )
            except Exception:
                log.exception("follow-up notice failed")
        return asked
