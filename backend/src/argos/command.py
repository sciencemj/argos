"""The command bar's deterministic part: slash commands (/task /event /note /space) parsed
without a model, and instant search over spaces, bots, tasks, events and memories."""

import re
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from typing import Any, Literal
from zoneinfo import ZoneInfo

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from argos import services
from argos.i18n import t
from argos.models import Bot, Event, Memory, Space, Task
from argos.schemas import SearchHit
from argos.tools import usable_memory

COMMANDS = ("task", "event", "note", "space")
SLASH = re.compile(r"^/(\w+)\s*(.*)$", re.S)
# Whole words only ("오늘의 회고" keeps its name), with the 까지/에 or by/on/at that goes with
# them.
DATE = re.compile(
    r"(?<!\S)(?:(?:by|on) )?(?:(\d{4}-\d{2}-\d{2})|(\d{1,2})/(\d{1,2})"
    r"|(?:the )?(오늘|내일|모레|today|tomorrow|day after tomorrow))(?:까지|에)?(?!\S)",
    re.I,
)
TIME = re.compile(
    r"(?<!\S)(?:(?:by|at) )?(\d{1,2}):(\d{2})(?:\s*[-~]\s*(\d{1,2}):(\d{2}))?(?:까지|에)?(?!\S)",
    re.I,
)
RELATIVE = {"오늘": 0, "내일": 1, "모레": 2, "today": 0, "tomorrow": 1, "day after tomorrow": 2}


@dataclass
class Slash:
    """A parsed slash command: what to create, ready for services.create."""

    command: Literal["task", "event", "note", "space"]
    title: str
    data: dict[str, Any] = field(default_factory=dict[str, Any])


def _when(text: str, today: date) -> tuple[str, date | None, time | None, time | None]:
    """Takes the first date (오늘/내일/모레, today/tomorrow, 2026-12-07, 12/7) and time (14:00,
    14:00-15:30) out of the text; returns the rest as the title."""
    day: date | None = None
    start: time | None = None
    end: time | None = None
    if (m := DATE.search(text)) is not None:
        if m.group(1):
            try:
                day = date.fromisoformat(m.group(1))
            except ValueError as exc:  # 2026-02-30
                raise services.InvalidError("bad date", "command_date") from exc
        elif m.group(4):
            day = today + timedelta(days=RELATIVE[m.group(4).lower()])
        else:
            month, dom = int(m.group(2)), int(m.group(3))
            try:
                day = date(today.year, month, dom)
            except ValueError as exc:
                raise services.InvalidError("bad date", "command_date") from exc
            if day < today:  # 1/5 typed in December: next January
                day = day.replace(year=today.year + 1)
        text = text[: m.start()] + text[m.end() :]
    if (m := TIME.search(text)) is not None:
        try:
            start = time(int(m.group(1)), int(m.group(2)))
            if m.group(3):
                end = time(int(m.group(3)), int(m.group(4)))
        except ValueError as exc:
            raise services.InvalidError("bad time", "command_time") from exc
        text = text[: m.start()] + text[m.end() :]
    return " ".join(text.split()), day, start, end


def slug_for(name: str) -> str:
    return re.sub(r"[^\w-]+", "-", name.strip().lower()).strip("-")[:90] or "space"


def parse_slash(text: str, space_id: str, timezone: str, now: datetime) -> Slash | None:
    """None when the text is not a slash command. InvalidError (code) when it is one but
    cannot be carried out: unknown_command, command_empty, command_date, command_time."""
    m = SLASH.match(text.strip())
    if m is None:
        return None
    name, rest = m.group(1).lower(), m.group(2).strip()
    if name not in COMMANDS:
        raise services.InvalidError(f"unknown command /{name}", "unknown_command")
    tz = ZoneInfo(timezone)
    today = now.astimezone(tz).date()
    if name == "note":
        if not rest:
            raise services.InvalidError("nothing to note", "command_empty")
        return Slash("note", rest, {"content": rest})
    if name == "space":
        if not rest:
            raise services.InvalidError("the space needs a name", "command_empty")
        return Slash("space", rest, {"name": rest, "slug": slug_for(rest), "kind": "workspace"})
    title, day, start, end = _when(rest, today)
    if not title:
        raise services.InvalidError("the title is empty", "command_empty")
    if name == "task":
        data: dict[str, Any] = {"space_id": space_id, "title": title}
        if day is not None or start is not None:
            at = datetime.combine(day or today, start or time(23, 59), tz)
            data["due_at"] = at
        return Slash("task", title, data)
    if day is None:
        raise services.InvalidError("an event needs a day", "command_date")
    data = {"space_id": space_id, "title": title}
    if start is None:
        data |= {"start_date": day, "end_date": day + timedelta(days=1)}
    else:
        starts = datetime.combine(day, start, tz)
        ends = datetime.combine(day, end, tz) if end else starts + timedelta(hours=1)
        if ends <= starts:
            ends += timedelta(days=1)  # 23:00-01:00
        data |= {"starts_at": starts, "ends_at": ends}
    return Slash("event", title, data)


def describe(slash: Slash, timezone: str) -> str:
    """What running the command does, for the bar."""
    tz = ZoneInfo(timezone)
    data, title = slash.data, slash.title
    if slash.command == "note":
        return t(f"기억으로 저장 · {title}", f"Save to memory · {title}")
    if slash.command == "space":
        return t(f"새 공간 만들기 · {title}", f"New space · {title}")
    if slash.command == "task":
        if (due := data.get("due_at")) is None:
            return t(f"할 일 만들기 · {title}", f"New task · {title}")
        at = due.astimezone(tz)
        return t(
            f"할 일 만들기 · {title} · {at:%m월 %d일 %H:%M} 마감",
            f"New task · {title} · Due {at:%b %-d, %H:%M}",
        )
    if "starts_at" in data:
        starts, ends = data["starts_at"].astimezone(tz), data["ends_at"].astimezone(tz)
        return t(
            f"일정 만들기 · {title} · {starts:%m월 %d일 %H:%M}–{ends:%H:%M}",
            f"New event · {title} · {starts:%b %-d, %H:%M}–{ends:%H:%M}",
        )
    day = data["start_date"]
    return t(
        f"일정 만들기 · {title} · {day:%m월 %d일} 종일",
        f"New event · {title} · {day:%b %-d}, all day",
    )


async def unique_slug(session: AsyncSession, slug: str) -> str:
    taken = set(await session.scalars(select(Space.slug).where(Space.slug.startswith(slug))))
    candidate, n = slug, 2
    while candidate in taken:
        candidate, n = f"{slug}-{n}", n + 1
    return candidate


async def search(session: AsyncSession, text: str, per_kind: int = 5) -> list[SearchHit]:
    """Case-insensitive substring search; spaces and bots first (jump targets)."""
    q = text.strip()
    if not q:
        return []

    def like(column: Any) -> Any:
        return column.icontains(q, autoescape=True)

    hits: list[SearchHit] = []
    spaces = await session.scalars(
        select(Space).where(or_(like(Space.name), like(Space.slug))).limit(per_kind)
    )
    hits += [SearchHit(kind="space", id=s.id, title=s.name, space_id=s.id) for s in spaces]
    bots = await session.scalars(
        select(Bot).where(or_(like(Bot.name), like(Bot.display_name))).limit(per_kind)
    )
    hits += [
        SearchHit(kind="bot", id=b.id, title=b.display_name, subtitle=f"@{b.name}") for b in bots
    ]
    names = {i: n for i, n in await session.execute(select(Space.id, Space.name))}
    tasks = await session.scalars(
        select(Task).where(like(Task.title)).order_by(Task.updated_at.desc()).limit(per_kind)
    )
    hits += [
        SearchHit(
            kind="task", id=t.id, title=t.title, subtitle=names.get(t.space_id), space_id=t.space_id
        )
        for t in tasks
    ]
    events = await session.scalars(
        select(Event).where(like(Event.title)).order_by(Event.updated_at.desc()).limit(per_kind)
    )
    hits += [
        SearchHit(
            kind="event",
            id=e.id,
            title=e.title,
            subtitle=names.get(e.space_id),
            space_id=e.space_id,
        )
        for e in events
    ]
    memories = await session.scalars(
        select(Memory)
        .where(like(Memory.content), usable_memory())
        .order_by(Memory.created_at.desc())
        .limit(per_kind)
    )
    for m in memories:
        space_id = m.scope.removeprefix("space:") if m.scope.startswith("space:") else None
        hits.append(SearchHit(kind="memory", id=m.id, title=m.content[:120], space_id=space_id))
    return hits
