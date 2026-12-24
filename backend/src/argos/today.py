"""The Today briefing, read straight from the database (no model call): today's events,
tasks due by tonight (overdue first), what got done, what waits for the user, memories."""

import re
from collections.abc import Iterable
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from argos.models import (
    AgentRun,
    Approval,
    DreamSuggestion,
    Event,
    FollowUp,
    Memory,
    Space,
    Task,
    utcnow,
)
from argos.schemas import (
    ApprovalOut,
    DreamOut,
    EventOut,
    FollowUpOut,
    TaskOut,
    TodayOut,
)
from argos.tools import memories_out, usable_memory

DAYS = ["MO", "TU", "WE", "TH", "FR", "SA", "SU"]


def day_bounds(day: date, timezone: str) -> tuple[datetime, datetime]:
    """The local day as a UTC [start, end) range."""
    start = datetime.combine(day, time(), ZoneInfo(timezone))
    return start.astimezone(UTC), (start + timedelta(days=1)).astimezone(UTC)


def _rule(rrule: str) -> dict[str, str]:
    parts = (p.split("=", 1) for p in rrule.removeprefix("RRULE:").split(";") if "=" in p)
    return {k.upper(): v for k, v in parts}


def _until(value: str, timezone: str) -> date:
    if re.fullmatch(r"\d{8}", value):
        return datetime.strptime(value, "%Y%m%d").date()
    moment = datetime.strptime(value.rstrip("Z"), "%Y%m%dT%H%M%S").replace(tzinfo=UTC)
    return moment.astimezone(ZoneInfo(timezone)).date()


def occurrence(event: EventOut, day: date, timezone: str) -> EventOut | None:
    """The event as it happens on `day` (a series moved to that day), or None.
    shortcut: series are DAILY or WEEKLY (INTERVAL, BYDAY, UNTIL; COUNT and other
    frequencies only show their first day). Enough for classes; use dateutil.rrule when
    the calendar view needs full RFC 5545."""
    tz = ZoneInfo(timezone)
    first = event.start_date or (event.starts_at.astimezone(tz).date() if event.starts_at else None)
    if first is None or event.rrule is None or day < first:
        return None
    try:
        rule = _rule(event.rrule)
        interval = max(1, int(rule.get("INTERVAL", "1") or 1))
        until = _until(rule["UNTIL"], timezone) if "UNTIL" in rule else None
    except ValueError:  # a rule we cannot read: show the first day only
        rule, interval, until = {}, 1, None
    freq = rule.get("FREQ")
    if until is not None and day > until:
        return None
    if freq == "DAILY" and "COUNT" not in rule:
        hit = (day - first).days % interval == 0
    elif freq == "WEEKLY" and "COUNT" not in rule:
        weekdays = [d[-2:] for d in rule.get("BYDAY", DAYS[first.weekday()]).split(",")]
        weeks = (day - timedelta(days=day.weekday()) - (first - timedelta(first.weekday()))).days
        hit = DAYS[day.weekday()] in weekdays and (weeks // 7) % interval == 0
    else:
        hit = day == first
    if not hit:
        return None
    shift = day - first
    if event.start_date is not None:
        if day.isoformat() in (event.exdates or []):
            return None
        end = event.end_date + shift if event.end_date else None
        return event.model_copy(update={"start_date": day, "end_date": end})
    assert event.starts_at is not None
    local = event.starts_at.astimezone(tz)
    starts = datetime.combine(day, local.timetz()).astimezone(UTC)
    if starts.isoformat() in (event.exdates or []):
        return None
    ends = event.ends_at + (starts - event.starts_at) if event.ends_at else None
    return event.model_copy(update={"starts_at": starts, "ends_at": ends})


def _sort_key(event: EventOut) -> tuple[int, datetime]:
    if event.starts_at is None:
        return (0, datetime.min.replace(tzinfo=UTC))
    return (1, event.starts_at)


async def events_on(
    session: AsyncSession, day: date, timezone: str, *, public_only: bool = False
) -> list[EventOut]:
    """All-day events first, then timed ones by start (series included). `public_only`
    leaves private spaces out in the same query (no window for a flip to private)."""
    start, end = day_bounds(day, timezone)
    query = select(Event)
    if public_only:
        query = query.join(Space, Space.id == Event.space_id).where(Space.private.is_(False))
    rows = await session.scalars(
        query.where(
            or_(
                Event.rrule.is_not(None),
                and_(
                    Event.start_date <= day,
                    or_(
                        Event.end_date > day,
                        and_(Event.end_date.is_(None), Event.start_date == day),
                    ),
                ),
                and_(
                    Event.starts_at < end,
                    or_(
                        Event.ends_at > start,
                        and_(Event.ends_at.is_(None), Event.starts_at >= start),
                    ),
                ),
            )
        )
    )
    found: list[EventOut] = []
    for row in rows:
        event = EventOut.model_validate(row)
        if event.rrule is None:
            found.append(event)
        elif (moved := occurrence(event, day, timezone)) is not None:
            found.append(moved)
    return sorted(found, key=_sort_key)


async def approvals_out(session: AsyncSession, rows: Iterable[Approval]) -> list[ApprovalOut]:
    """Approvals as listed, with the message each was asked from and a decision's linked
    task's current title."""
    approvals = list(rows)
    ids = {a.payload_json.get("task_id") for a in approvals} - {None}
    titles = {t.id: t.title for t in await session.scalars(select(Task).where(Task.id.in_(ids)))}
    asked = select(AgentRun.id, AgentRun.message_id).where(
        AgentRun.id.in_({a.run_id for a in approvals} - {None})
    )
    messages = {run_id: message_id for run_id, message_id in await session.execute(asked)}
    out: list[ApprovalOut] = []
    for approval in approvals:
        item = ApprovalOut.model_validate(approval)
        item.task_title = titles.get(approval.payload_json.get("task_id") or "")
        item.message_id = messages.get(approval.run_id or "")
        out.append(item)
    return out


async def today_space_id(session: AsyncSession) -> str | None:
    return await session.scalar(
        select(Space.id).where(Space.kind == "system", Space.slug == "today")
    )


async def briefing(session: AsyncSession, timezone: str, now: datetime | None = None) -> TodayOut:
    now = now or utcnow()
    day = now.astimezone(ZoneInfo(timezone)).date()
    _, end = day_bounds(day, timezone)
    due = await session.scalars(
        select(Task)
        .where(Task.status != "done", Task.due_at.is_not(None), Task.due_at < end)
        .order_by(Task.due_at)
        .limit(50)
    )
    done = await session.scalars(
        select(Task)
        .where(Task.status == "done", Task.updated_at >= now - timedelta(hours=24))
        .order_by(Task.updated_at.desc())
        .limit(10)
    )
    approvals = await session.scalars(
        select(Approval)
        .where(Approval.status == "pending")
        .order_by(Approval.created_at.desc())
        .limit(20)
    )
    suggestions = await session.scalars(
        select(DreamSuggestion)
        .where(DreamSuggestion.status == "pending", DreamSuggestion.expires_at > now)
        .order_by(DreamSuggestion.created_at.desc())
        .limit(10)
    )
    memories = await session.scalars(
        select(Memory).where(usable_memory(now)).order_by(Memory.created_at.desc()).limit(5)
    )
    pending = await session.scalars(
        select(Memory)
        .where(Memory.status == "pending", Memory.superseded_by_id.is_(None))
        .order_by(Memory.created_at.desc())
        .limit(20)
    )
    return TodayOut(
        day=day,
        timezone=timezone,
        today_space_id=await today_space_id(session),
        events=await events_on(session, day, timezone),
        due_tasks=[TaskOut.model_validate(t) for t in due],
        done_tasks=[TaskOut.model_validate(t) for t in done],
        approvals=await approvals_out(session, approvals),
        suggestions=[DreamOut.model_validate(s) for s in suggestions],
        memories=await memories_out(session, memories),
        pending_memories=await memories_out(session, pending),
        follow_ups=[
            FollowUpOut.model_validate(f)
            for f in await session.scalars(
                select(FollowUp).where(FollowUp.status == "asked").order_by(FollowUp.due_at)
            )
        ],
    )
