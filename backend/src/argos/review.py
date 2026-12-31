"""주간 회고: the last 7 days read from the database (no model): tasks finished,
decisions and approvals resolved, memories confirmed or saved, and what is still open
(pending approvals, overdue tasks, follow-ups waiting for an answer).

The optional short summary goes only to a model on this Mac or the user's network (as
Dreaming), so private spaces may be in it; with none enabled nothing is sent and the
timeline stands on its own."""

import asyncio
import logging
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from argos import outgoing, privacy
from argos.dreaming import pick_local
from argos.i18n import t
from argos.models import Approval, FollowUp, Memory, Task
from argos.providers import LLMFactory, LocalityProbe
from argos.runtime import MlxChatLLM, Msg, complete
from argos.schemas import FollowUpOut, TaskOut, WeeklyReviewOut, WeeklySummaryOut
from argos.today import approvals_out
from argos.tools import memories_out, memory_scope, usable_memory

log = logging.getLogger(__name__)

WINDOW = timedelta(days=7)
TIMEOUT = 120.0
LIMIT = 100
SYSTEM = (
    "You write the user's weekly review in {language}: 3-5 short sentences on what they "
    "finished, what they decided and what is still open. Use only the facts listed; "
    "invent nothing. No headings or lists."
)


def _in_space(space_id: str | None, approval: Approval) -> bool:
    return space_id is None or approval.payload_json.get("space_id") == space_id


async def weekly(session: AsyncSession, now: datetime, space_id: str | None) -> WeeklyReviewOut:
    since = now - WINDOW
    tasks = select(Task)
    memories = select(Memory).where(usable_memory(now), Memory.updated_at >= since)
    follow_ups = select(FollowUp).where(FollowUp.status == "asked")
    if space_id is not None:
        tasks = tasks.where(Task.space_id == space_id)
        memories = memories.where(
            or_(Memory.scope == memory_scope(space_id), Memory.source_space_id == space_id)
        )
        follow_ups = follow_ups.where(FollowUp.space_id == space_id)
    done = await session.scalars(
        tasks.where(Task.status == "done", Task.updated_at >= since)
        .order_by(Task.updated_at.desc())
        .limit(LIMIT)
    )
    overdue = await session.scalars(
        tasks.where(Task.status != "done", Task.due_at < now).order_by(Task.due_at).limit(LIMIT)
    )
    resolved = await session.scalars(
        select(Approval)
        .where(Approval.status.in_(("approved", "denied")), Approval.resolved_at >= since)
        .order_by(Approval.resolved_at.desc())
        .limit(LIMIT)
    )
    pending = await session.scalars(
        select(Approval)
        .where(Approval.status == "pending")
        .order_by(Approval.created_at.desc())
        .limit(LIMIT)
    )
    return WeeklyReviewOut(
        since=since,
        until=now,
        done_tasks=[TaskOut.model_validate(t) for t in done],
        decisions=await approvals_out(session, (a for a in resolved if _in_space(space_id, a))),
        memories=await memories_out(
            session, await session.scalars(memories.order_by(Memory.updated_at.desc()))
        ),
        open_approvals=await approvals_out(session, (a for a in pending if _in_space(space_id, a))),
        overdue_tasks=[TaskOut.model_validate(t) for t in overdue],
        open_follow_ups=[
            FollowUpOut.model_validate(f)
            for f in await session.scalars(follow_ups.order_by(FollowUp.due_at.desc()))
        ],
    )


def _decision(payload: dict[str, Any], status: str) -> str:
    what = payload.get("question") or payload.get("title") or payload.get("tool")
    pick = payload.get("choice") or payload.get("note")
    answer = t("승인", "Approved") if status == "approved" else t("거절", "Declined")
    return f"- {what or t('요청', 'Request')}: {pick or answer}"


def review_text(review: WeeklyReviewOut) -> str:
    lines = [t("완료한 일:", "Finished:"), *(f"- {task.title}" for task in review.done_tasks)]
    lines += ["", t("내린 결정:", "Decided:")]
    lines += [_decision(a.payload_json, a.status) for a in review.decisions]
    lines += ["", t("새로 기억한 것:", "Newly remembered:")]
    lines += [f"- {m.content}" for m in review.memories]
    lines += ["", t("남은 질문 · 미결:", "Still open:")]
    waiting = t("결정 대기", "waiting for a decision")
    lines += [
        f"- ({waiting}) {_decision(a.payload_json, 'pending')[2:]}" for a in review.open_approvals
    ]
    lines += [f"- ({t('마감 지남', 'overdue')}) {task.title}" for task in review.overdue_tasks]
    lines += [f"- ({t('후속 질문', 'follow-up')}) {f.prompt}" for f in review.open_follow_ups]
    return "\n".join(lines)


def is_empty(review: WeeklyReviewOut) -> bool:
    return not (
        review.done_tasks
        or review.decisions
        or review.memories
        or review.open_approvals
        or review.overdue_tasks
        or review.open_follow_ups
    )


async def summarize(
    session: AsyncSession,
    review: WeeklyReviewOut,
    where: LocalityProbe,
    llm_factory: LLMFactory,
    sessionmaker: async_sessionmaker[AsyncSession],
) -> WeeklySummaryOut:
    if is_empty(review):
        return WeeklySummaryOut(summary=None, skipped="empty")
    found = await pick_local(session, where)
    if found is None:
        return WeeklySummaryOut(summary=None, skipped="no_local_provider")
    provider, model_id = found
    label = f"{provider.name} · {model_id}"
    try:
        # The whole week, private spaces too: for this Mac or the user's network only.
        local = {privacy.LOCAL}
        llm = await outgoing.connect(llm_factory, provider, model_id, where, sessionmaker, local)
        if isinstance(llm.inner, MlxChatLLM):
            llm.inner.keep_prompt = False
        messages = [
            Msg("system", SYSTEM.format(language=t("Korean", "English")), sources=set()),
            Msg("user", review_text(review), sources=local),
        ]
        answer = await asyncio.wait_for(complete(llm, messages), TIMEOUT)
    except Exception as exc:  # model down or slow: the timeline is still there
        log.info("weekly summary failed: %s", type(exc).__name__)
        return WeeklySummaryOut(summary=None, skipped="model_error", model=label)
    text = answer.text.strip()
    if not text:
        return WeeklySummaryOut(summary=None, skipped="model_error", model=label)
    return WeeklySummaryOut(summary=text, model=label)
