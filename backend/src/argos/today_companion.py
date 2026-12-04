"""Today companion (v0.3, 시안 A): what the Today page says before the user asks.

Everything here is computed from the database at request time with fixed templates, so
the page never waits on a model: an opening briefing, a 09–21 day ribbon with the free
gaps Argos proposes to use, what Argos (or a sync) already did, proposals the user can
accept or dismiss, and the main memories the proposals lean on. Accepting a proposal
writes through `services` like any other change; which proposals were accepted or
dismissed today is kept in one `app_setting` row so they stay that way on reload.
"""

import asyncio
import copy
import hashlib
import weakref
from collections.abc import Sequence
from datetime import UTC, date, datetime, time, timedelta
from typing import Any, Literal, cast
from zoneinfo import ZoneInfo

from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from argos import services
from argos.models import (
    ActivityLog,
    Approval,
    ApprovalStatus,
    AppSetting,
    Channel,
    ChannelKind,
    DreamSuggestion,
    Event,
    InboxItem,
    InboxStatus,
    LmsNotice,
    Message,
    Task,
    TaskStatus,
    new_id,
)

DAY_FROM = 9 * 60  # the ribbon's span, minutes after local midnight
DAY_TO = 21 * 60
MIN_GAP = 45  # shorter gaps are not worth proposing
FOCUS_MAX = 120  # a proposed block never runs longer than this
MAX_FOCUS = 3
FOCUS_HORIZON = timedelta(days=8)  # deadlines further out wait for another day
STATE_KEY = "today_suggestions_state"
# Autonomous actions already undone, {activity id: when the action happened}; kept across
# days (until the action leaves the window) so midnight cannot make one undoable again.
UNDONE_KEY = "today_undone_actions"
LOOKBACK = timedelta(hours=24)
ACTIONS_SHOWN = 6
MEMORIES_SHOWN = 12
USER = "user"

Kind = Literal["focus", "overdue", "inbox", "approvals", "dream"]
DREAM_PREFIX = "dream-"  # a dream card's id: the prefix + its dream_suggestion id
DREAMS_SHOWN = 3


class Text(BaseModel):
    """The same sentence in both UI languages; the page picks one."""

    ko: str
    en: str


class RibbonBlock(BaseModel):
    kind: Literal["event", "suggestion"]
    start: int  # minutes after local midnight, clipped to the ribbon
    end: int
    title: str
    channel_id: str | None = None
    event_id: str | None = None
    # A focus proposal (dashed) or, once accepted, the event it made (solid).
    suggestion_id: str | None = None


class Ribbon(BaseModel):
    start: int
    end: int
    now: int
    blocks: list[RibbonBlock]


class Option(BaseModel):
    key: str  # sent back as `option` when accepting
    label: Text


class Suggestion(BaseModel):
    id: str
    kind: Kind
    state: Literal["pending", "accepted"]
    title: Text
    reason: Text
    result: Text | None = None  # what happened, once accepted
    due_at: datetime | None = None  # for the D-day chip
    channel_id: str | None = None
    chips: list[Text]
    slot_start: int | None = None
    slot_end: int | None = None
    options: list[Option]  # the first one is the main action
    href: str | None = None  # the options open this page instead of acting here
    undoable: bool = False
    # What the card stands for (task or inbox ids); acting on it changes only these.
    target_ids: list[str] = []
    # Fingerprint of what the card showed (slot, targets, their due dates); an action
    # must send it back, so a card that went stale cannot act on something else.
    token: str = ""
    # "dream": an idea from a background reflection (dreaming.py); accepting it sends
    # `prompt` into the #today main chat.
    source: Literal["rules", "dream"] = "rules"
    prompt: str | None = None


class AutonomousAction(BaseModel):
    id: str  # the newest activity_log row it stands for
    text: Text
    source: Text
    at: datetime
    href: str | None
    undoable: bool
    undone: bool


class MemoryChip(BaseModel):
    id: str
    text: str
    created_at: datetime


class Briefing(BaseModel):
    headline: Text
    body: Text


class TodayCompanion(BaseModel):
    generated_at: datetime
    briefing: Briefing
    ribbon: Ribbon
    autonomous_actions: list[AutonomousAction]
    suggestions: list[Suggestion]
    memories: list[MemoryChip]


# --- Korean particles -------------------------------------------------------------------

_DIGIT_BATCHIM = {"0": True, "1": True, "3": True, "6": True, "7": True, "8": True}
_DIGIT_RIEUL = {"1", "7", "8"}


def _batchim(word: str) -> tuple[bool | None, bool]:
    """(has a final consonant, that consonant is ㄹ); None when it cannot be told."""
    last = word.rstrip(" )]'\"’”")[-1:] or " "
    if "가" <= last <= "힣":
        final = (ord(last) - 0xAC00) % 28
        return final != 0, final == 8
    if last.isdigit():
        return _DIGIT_BATCHIM.get(last, False), last in _DIGIT_RIEUL
    return None, False


def particle(word: str, with_final: str, without: str) -> str:
    """The particle that fits after `word` (은/는, 을/를, 이에요/예요, 으로/로)."""
    has, rieul = _batchim(word)
    if has is None:
        return f"{with_final}({without})"
    if with_final == "으로" and rieul:
        return without
    return with_final if has else without


def josa(word: str, with_final: str, without: str) -> str:
    """`word` followed by the particle that fits it."""
    return word + particle(word, with_final, without)


# --- time helpers --------------------------------------------------------------------


def _minute(moment: datetime, day: date, tz: ZoneInfo) -> int:
    """Wall-clock minutes after `day`'s local midnight (negative before, >1440 after)."""
    local = moment.astimezone(tz)
    return (local.date() - day).days * 1440 + local.hour * 60 + local.minute


def _at(day: date, minute: int, tz: ZoneInfo) -> datetime:
    return datetime.combine(day, time(), tzinfo=tz) + timedelta(minutes=minute)


def _hm(minute: int) -> str:
    return f"{minute // 60:02d}:{minute % 60:02d}"


def _due_text(due: datetime, today: date, tz: ZoneInfo) -> Text:
    local = due.astimezone(tz)
    clock = local.strftime("%H:%M")
    days = (local.date() - today).days
    if days == 0:
        return Text(ko=f"오늘 {clock}", en=f"today {clock}")
    if days == 1:
        return Text(ko=f"내일 {clock}", en=f"tomorrow {clock}")
    return Text(
        ko=f"{local.month}월 {local.day}일 {clock}",
        en=f"{local.strftime('%b')} {local.day} {clock}",
    )


def free_slots(
    busy: Sequence[tuple[int, int]], start: int, end: int, min_len: int = MIN_GAP
) -> list[tuple[int, int]]:
    """Gaps of at least `min_len` minutes inside [start, end) between busy intervals."""
    slots: list[tuple[int, int]] = []
    cursor = start
    for s, e in sorted(busy):
        if e <= cursor:
            continue
        if s >= end:
            break
        if s - cursor >= min_len:
            slots.append((cursor, s))
        cursor = max(cursor, e)
    if end - cursor >= min_len:
        slots.append((cursor, end))
    return slots


# --- per-day state ---------------------------------------------------------------------


async def _load_state(session: AsyncSession, day: date) -> dict[str, Any]:
    raw = await services.get_setting(session, STATE_KEY)
    if isinstance(raw, dict):
        state = copy.deepcopy(cast(dict[str, Any], raw))
        if state.get("day") != day.isoformat():
            return {"day": day.isoformat(), "dismissed": [], "accepted": {}}
        state.setdefault("dismissed", [])
        state.setdefault("accepted", {})
        return state
    return {"day": day.isoformat(), "dismissed": [], "accepted": {}}


async def _save_state(session: AsyncSession, state: dict[str, Any]) -> None:
    # Bookkeeping, not a user change: no activity log row for it.
    await services.set_setting_quietly(session, STATE_KEY, state)


async def _stage(session: AsyncSession, key: str, value: Any) -> None:
    """Puts a setting in the open transaction without committing, so the next write
    through `services` commits it together with that write."""
    row = await session.scalar(select(AppSetting).where(AppSetting.key == key))
    if row is None:
        session.add(AppSetting(key=key, value=value))
    else:
        row.value = value


async def _load_undone(session: AsyncSession, now: datetime) -> dict[str, str]:
    """Undone actions still inside the window (older ones can no longer show)."""
    raw = await services.get_setting(session, UNDONE_KEY)
    if not isinstance(raw, dict):
        return {}
    keep = (now - LOOKBACK * 2).isoformat()
    return {
        str(k): str(v)
        for k, v in cast(dict[str, Any], raw).items()
        if isinstance(v, str) and v >= keep
    }


def _token(*parts: object) -> str:
    # Callers put the local date first: a card shown yesterday never matches today.
    return hashlib.sha256("|".join(map(str, parts)).encode()).hexdigest()[:16]


# One writer at a time: two tabs accepting the same card must not both write. The app
# runs in one process; a lock per event loop keeps tests with their own loops apart.
_locks: "weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Lock]" = (
    weakref.WeakKeyDictionary()
)


def _write_lock() -> asyncio.Lock:
    loop = asyncio.get_running_loop()
    lock = _locks.get(loop)
    if lock is None:
        lock = _locks[loop] = asyncio.Lock()
    return lock


async def _edited_since(session: AsyncSession, object_id: str, since: datetime) -> bool:
    """Whether anyone changed the object after `since` (its activity log says so)."""
    later = await session.scalar(
        select(func.count()).where(
            ActivityLog.object_id == object_id,
            ActivityLog.created_at > since,
            ActivityLog.action.in_(("updated", "moved", "deleted")),
        )
    )
    return bool(later)


# --- building -------------------------------------------------------------------------


class _Day:
    """Everything one build reads, gathered once."""

    def __init__(self, now: datetime, tz: ZoneInfo) -> None:
        self.now = now
        self.tz = tz
        self.today = now.astimezone(tz).date()
        self.day_start = datetime.combine(self.today, time(), tzinfo=tz)
        self.now_minute = _minute(now, self.today, tz)
        self.events: list[Event] = []
        self.channels: dict[str, Channel] = {}
        self.upcoming: list[Task] = []
        self.overdue: list[Task] = []
        self.inbox_open = 0
        self.state: dict[str, Any] = {}
        self.undone: dict[str, str] = {}

    def channel_name(self, channel_id: str | None) -> Text | None:
        channel = self.channels.get(channel_id or "")
        if channel is None:
            return None
        if channel.kind == ChannelKind.PERSONAL:
            return Text(ko="내 공간", en="My space")
        return Text(ko=channel.name, en=channel.name)


async def _gather(session: AsyncSession, now: datetime, tz: ZoneInfo) -> _Day:
    day = _Day(now, tz)
    day.events = list(
        await services.list_events(
            session, start=day.day_start, end=day.day_start + timedelta(days=1), tz=tz
        )
    )
    day.channels = {c.id: c for c in (await session.scalars(select(Channel))).all()}
    open_tasks = select(Task).where(Task.status != TaskStatus.DONE, Task.due_at.is_not(None))
    day.upcoming = list(
        (
            await session.scalars(
                open_tasks.where(
                    Task.due_at >= now, Task.due_at < day.day_start + FOCUS_HORIZON
                ).order_by(Task.due_at, Task.priority.desc())
            )
        ).all()
    )
    day.overdue = list(
        (
            await session.scalars(
                open_tasks.where(Task.due_at < day.day_start).order_by(Task.due_at)
            )
        ).all()
    )
    day.inbox_open = (
        await session.execute(select(func.count()).where(InboxItem.status.in_(services.OPEN_INBOX)))
    ).scalar_one()
    day.state = await _load_state(session, day.today)
    day.undone = await _load_undone(session, now)
    return day


def _timed(day: _Day) -> list[tuple[int, int, Event]]:
    """Today's timed events as (start, end) minutes; an event without an end takes 30."""
    out: list[tuple[int, int, Event]] = []
    for event in day.events:
        if event.starts_at is None:
            continue
        ends = event.ends_at or event.starts_at + timedelta(minutes=30)
        start = _minute(event.starts_at, day.today, day.tz)
        end = max(_minute(ends, day.today, day.tz), start + 15)
        out.append((start, end, event))
    return out


def _focus(day: _Day) -> tuple[list[Suggestion], dict[str, str]]:
    """Focus proposals: accepted ones first (they keep their card), then the free gaps
    from now on paired with the nearest deadlines. Also returns event id → suggestion id
    for the events accepted proposals made."""
    accepted: dict[str, dict[str, Any]] = day.state["accepted"]
    dismissed: list[str] = day.state["dismissed"]
    tasks = {t.id: t for t in day.upcoming}
    out: list[Suggestion] = []
    made: dict[str, str] = {}
    for sid, info in accepted.items():
        if not sid.startswith("focus-"):
            continue
        task = tasks.get(info.get("task_id", ""))
        title = task.title if task else str(info.get("title", ""))
        start, end = int(info.get("start", 0)), int(info.get("end", 0))
        made[str(info.get("event_id", ""))] = sid
        out.append(_focus_card(day, sid, title, task, start, end, state="accepted"))
    taken = {str(info.get("task_id")) for info in accepted.values()}
    candidates = [t for t in day.upcoming if t.id not in taken and f"focus-{t.id}" not in dismissed]
    from_minute = max(DAY_FROM, -(-day.now_minute // 15) * 15)  # next quarter hour
    busy = [(s, e) for s, e, _ in _timed(day)]
    slots = free_slots(busy, from_minute, DAY_TO)
    for (start, end), task in zip(slots[:MAX_FOCUS], candidates, strict=False):
        end = min(end, start + FOCUS_MAX)
        out.append(_focus_card(day, f"focus-{task.id}", task.title, task, start, end))
    return out, made


def _focus_card(
    day: _Day,
    sid: str,
    title: str,
    task: Task | None,
    start: int,
    end: int,
    state: Literal["pending", "accepted"] = "pending",
) -> Suggestion:
    span = f"{_hm(start)}~{_hm(end)}"
    length = end - start
    due = _due_text(task.due_at, day.today, day.tz) if task and task.due_at else None
    reason = (
        Text(
            ko=f"{due.ko} 마감이에요. "
            f"오늘 비는 시간 중 {length}분을 먼저 써 두면 마감 전날이 편해져요.",
            en=f"It is due {due.en}. Using {length} free minutes today takes the pressure off.",
        )
        if due
        else Text(ko="오늘 비는 시간이에요.", en="A free gap today.")
    )
    chips = [c for c in (day.channel_name(task.channel_id if task else None),) if c]
    chips.append(Text(ko=f"비는 {length}분", en=f"{length} min free"))
    return Suggestion(
        id=sid,
        kind="focus",
        state=state,
        title=Text(
            ko=f"{span}에 {josa(title, '을', '를')} 시작할 시간을 잡아 둘까요?",
            en=f"Block {span} to start {title}?",
        ),
        reason=reason,
        result=Text(
            ko=f"캘린더에 {span} 일정으로 넣었어요.",
            en=f"Added {span} to your calendar.",
        ),
        due_at=task.due_at if task else None,
        channel_id=task.channel_id if task else None,
        chips=chips,
        slot_start=start,
        slot_end=end,
        options=[Option(key="accept", label=Text(ko="캘린더에 넣기", en="Add to calendar"))],
        undoable=True,
        target_ids=[task.id] if task else [],
        token=_token(
            day.today, sid, state, task.id if task else "", start, end, task and task.due_at
        ),
    )


def _overdue(day: _Day) -> Suggestion | None:
    sid = "overdue"
    accepted = day.state["accepted"].get(sid)
    if sid in day.state["dismissed"] or (not day.overdue and not accepted):
        return None
    n = len(day.overdue)
    if accepted:
        done = accepted.get("option") == "done"
        count = len(accepted.get("tasks", {}))
        result = (
            Text(ko=f"{count}개를 완료로 옮겼어요.", en=f"Marked {count} done.")
            if done
            else Text(ko=f"{count}개를 내일로 미뤘어요.", en=f"Moved {count} to tomorrow.")
        )
    else:
        result = None
    oldest = day.overdue[0] if day.overdue else None
    title = (
        Text(
            ko=f"{oldest.title} 마감이 지났어요. 어떻게 할까요?",
            en=f"{oldest.title} is past due. What should happen to it?",
        )
        if n == 1 and oldest
        else Text(
            ko=f"지난 마감 {n}개를 정리할까요?",
            en=f"Clean up {n} past-due tasks?",
        )
    )
    days = (
        (day.today - oldest.due_at.astimezone(day.tz).date()).days
        if oldest and oldest.due_at
        else 0
    )
    return Suggestion(
        id=sid,
        kind="overdue",
        state="accepted" if accepted else "pending",
        title=title
        if not accepted
        else Text(ko="지난 마감을 정리했어요.", en="Past-due tasks cleaned up."),
        reason=Text(
            ko=f"가장 오래된 건 {days}일 전 마감이에요. "
            "이미 냈다면 완료로, 아직이면 내일로 미뤄 둘게요.",
            en=f"The oldest was due {days} days ago. "
            "Mark them done if handed in, or move them to tomorrow.",
        ),
        result=result,
        due_at=oldest.due_at if oldest else None,
        channel_id=oldest.channel_id if oldest and n == 1 else None,
        chips=[Text(ko=f"지난 마감 {n}", en=f"{n} past due")] if n else [],
        options=[
            Option(
                key="done",
                label=Text(ko="모두 완료로", en="Mark all done")
                if n > 1
                else Text(ko="완료로", en="Mark done"),
            ),
            Option(key="postpone", label=Text(ko="내일로 미루기", en="Move to tomorrow")),
        ],
        undoable=True,
        target_ids=[t.id for t in day.overdue],
        token=_token(
            day.today,
            sid,
            "accepted" if accepted else "pending",
            *(f"{t.id}@{t.due_at}" for t in day.overdue),
        ),
    )


async def _inbox(session: AsyncSession, day: _Day) -> Suggestion | None:
    accepted: dict[str, dict[str, Any]] = day.state["accepted"]
    done = next((sid for sid in accepted if sid.startswith("inbox-")), None)
    if done:
        info = accepted[done]
        return Suggestion(
            id=done,
            kind="inbox",
            state="accepted",
            title=Text(ko=f"메모 ‘{info.get('text', '')}’", en=f"Note “{info.get('text', '')}”"),
            reason=Text(ko="", en=""),
            result=Text(ko="할 일·일정으로 옮겨 뒀어요.", en="Moved to your tasks or calendar."),
            chips=[],
            options=[],
            token=_token(day.today, done, "accepted"),
        )
    rows = await session.scalars(
        select(InboxItem)
        .where(InboxItem.status == InboxStatus.SUGGESTED)
        .order_by(InboxItem.created_at)
        .limit(20)
    )
    for item in rows.all():
        suggestion = item.suggestion_json or {}
        kind = suggestion.get("type") or "task"
        if suggestion.get("error") or kind not in ("task", "idea", "event"):
            continue
        sid = f"inbox-{item.id}"
        if sid in day.state["dismissed"]:
            continue
        target = Text(ko="일정", en="event") if kind == "event" else Text(ko="할 일", en="task")
        text = item.raw_text.strip().replace("\n", " ")
        if len(text) > 60:
            text = text[:59] + "…"
        waited = (day.today - item.created_at.astimezone(day.tz).date()).days
        return Suggestion(
            id=sid,
            kind="inbox",
            state="pending",
            title=Text(
                ko=f"메모 ‘{text}’{particle(text, '을', '를')} "
                f"{josa(target.ko, '으로', '로')} 옮길까요?",
                en=f"Turn the note “{text}” into a {target.en}?",
            ),
            reason=Text(
                ko=f"{waited}일째 인박스에서 기다리고 있어요." if waited else "오늘 적은 메모예요.",
                en=f"It has waited in the inbox for {waited} days."
                if waited
                else "You wrote it today.",
            ),
            channel_id=item.channel_id,
            chips=[Text(ko=f"인박스 {day.inbox_open}", en=f"Inbox {day.inbox_open}")],
            options=[
                Option(
                    key="accept",
                    label=Text(
                        ko=f"{josa(target.ko, '으로', '로')} 옮기기", en=f"Make it a {target.en}"
                    ),
                )
            ],
            target_ids=[item.id],
            token=_token(
                day.today, sid, "pending", item.updated_at, item.status, item.suggestion_json
            ),
        )
    return None


async def _approvals(session: AsyncSession, day: _Day) -> Suggestion | None:
    if "approvals" in day.state["dismissed"]:
        return None
    n = (
        await session.execute(select(func.count()).where(Approval.status == ApprovalStatus.PENDING))
    ).scalar_one()
    if not n:
        return None
    return Suggestion(
        id="approvals",
        kind="approvals",
        state="pending",
        title=Text(
            ko=f"승인을 기다리는 요청이 {n}개 있어요.",
            en=f"{n} requests are waiting for your approval.",
        ),
        reason=Text(
            ko="봇이나 LMS 동기화가 실행하기 전에 확인을 받으려는 작업이에요.",
            en="Actions a bot or the LMS sync wants you to confirm first.",
        ),
        chips=[],
        options=[Option(key="open", label=Text(ko="승인 대기 보기", en="Review approvals"))],
        href="/approvals",
        token=_token(day.today, "approvals", n),
    )


_DREAM_CHIP = {
    "prep": Text(ko="준비", en="Prep"),
    "follow_up": Text(ko="후속", en="Follow-up"),
    "focus": Text(ko="집중", en="Focus"),
    "routine": Text(ko="루틴", en="Routine"),
    "check_in": Text(ko="안부", en="Check-in"),
}


async def _dreams(session: AsyncSession, day: _Day) -> list[Suggestion]:
    """Open ideas from dreaming (dreaming.py), newest first. Each is written in one
    language (the user's at the time), so both texts carry the same words."""
    rows = (
        await session.scalars(
            select(DreamSuggestion)
            .where(DreamSuggestion.status == "pending", DreamSuggestion.expires_at > day.now)
            .order_by(DreamSuggestion.created_at.desc())
            .limit(DREAMS_SHOWN)
        )
    ).all()
    cards: list[Suggestion] = []
    for row in rows:
        label = Text(ko=row.action_label, en=row.action_label)
        chip = _DREAM_CHIP.get(row.kind)
        cards.append(
            Suggestion(
                id=DREAM_PREFIX + row.id,
                kind="dream",
                state="pending",
                title=Text(ko=row.title, en=row.title),
                reason=Text(ko=row.reason, en=row.reason),
                channel_id=row.channel_id,
                chips=[chip] if chip else [],
                options=[Option(key="accept", label=label)],
                target_ids=[row.id],
                token=_token("dream", row.id, row.fingerprint),
                source="dream",
                prompt=row.prompt,
            )
        )
    return cards


def _briefing(day: _Day, focus: list[Suggestion]) -> Briefing:
    hour = day.now.astimezone(day.tz).hour
    if hour < 5:
        hello = Text(ko="늦은 밤이에요.", en="It's late.")
    elif hour < 12:
        hello = Text(ko="좋은 아침이에요.", en="Good morning.")
    elif hour < 18:
        hello = Text(ko="좋은 오후예요.", en="Good afternoon.")
    else:
        hello = Text(ko="좋은 저녁이에요.", en="Good evening.")

    timed = _timed(day)
    upcoming_events = [(s, e, ev) for s, e, ev in timed if e > day.now_minute]
    lead = next((s for s in focus if s.state == "pending"), None)
    if lead and lead.slot_start is not None:
        task = next((t for t in day.upcoming if lead.id == f"focus-{t.id}"), None)
        name = task.title if task else ""
        line = Text(
            ko=f"오늘은 {josa(name, '을', '를')} {_hm(lead.slot_start)}에 시작해 두면 좋아요.",
            en=f"Today is a good day to start {name} at {_hm(lead.slot_start)}.",
        )
    elif day.overdue:
        line = Text(
            ko=f"지난 마감 {len(day.overdue)}개부터 정리해 볼까요?",
            en=f"Let's sort out {len(day.overdue)} past-due tasks first.",
        )
    elif upcoming_events:
        line = Text(
            ko=f"오늘 남은 일정은 {len(upcoming_events)}개예요.",
            en=f"{len(upcoming_events)} events left today.",
        )
    else:
        line = Text(ko="오늘은 여유로운 날이에요.", en="Today looks open.")

    ko: list[str] = []
    en: list[str] = []
    if upcoming_events:
        start, _, nxt = upcoming_events[0]
        ko.append(
            f"오늘 일정은 {len(day.events)}개이고, 다음은 {_hm(start)} "
            f"{josa(nxt.title, '이에요', '예요')}."
        )
        en.append(f"{len(day.events)} events today; next is {nxt.title} at {_hm(start)}.")
    elif day.events:
        ko.append(f"오늘 일정 {len(day.events)}개는 모두 지났어요.")
        en.append(f"All {len(day.events)} of today's events are done.")
    else:
        ko.append("오늘은 잡힌 일정이 없어요.")
        en.append("Nothing is scheduled today.")
    gaps = free_slots([(s, e) for s, e, _ in timed], max(DAY_FROM, day.now_minute), DAY_TO)
    if gaps:
        start, end = gaps[0]
        ko.append(f"{_hm(start)}부터 {end - start}분이 비어요.")
        en.append(f"You're free for {end - start} minutes from {_hm(start)}.")
    if day.upcoming:
        task = day.upcoming[0]
        due = _due_text(task.due_at or day.now, day.today, day.tz)
        ko.append(f"{josa(task.title, '은', '는')} {due.ko} 마감이에요.")
        en.append(f"{task.title} is due {due.en}.")
    if day.overdue:
        ko.append(f"지난 마감이 {len(day.overdue)}개 있어요.")
        en.append(f"{len(day.overdue)} tasks are past due.")
    if day.inbox_open:
        ko.append(f"인박스에 정리할 메모가 {day.inbox_open}개 있어요.")
        en.append(f"{day.inbox_open} notes wait in the inbox.")
    return Briefing(
        headline=Text(ko=f"{hello.ko} {line.ko}", en=f"{hello.en} {line.en}"),
        body=Text(ko=" ".join(ko), en=" ".join(en)),
    )


def _ribbon(day: _Day, focus: list[Suggestion], made: dict[str, str]) -> Ribbon:
    names = {f"focus-{t.id}": t.title for t in day.upcoming}
    blocks: list[RibbonBlock] = []
    for start, end, event in _timed(day):
        if end <= DAY_FROM or start >= DAY_TO:
            continue
        blocks.append(
            RibbonBlock(
                kind="event",
                start=max(start, DAY_FROM),
                end=min(end, DAY_TO),
                title=event.title,
                channel_id=event.channel_id,
                event_id=event.id,
                suggestion_id=made.get(event.id),
            )
        )
    for s in focus:
        if s.state == "pending" and s.slot_start is not None and s.slot_end is not None:
            blocks.append(
                RibbonBlock(
                    kind="suggestion",
                    start=s.slot_start,
                    end=s.slot_end,
                    title=names.get(s.id, ""),
                    channel_id=s.channel_id,
                    suggestion_id=s.id,
                )
            )
    blocks.sort(key=lambda b: b.start)
    return Ribbon(start=DAY_FROM, end=DAY_TO, now=day.now_minute, blocks=blocks)


# --- what Argos already did --------------------------------------------------------------

_SOURCE = {
    "system:lms": Text(ko="LMS", en="LMS"),
    "sync:icloud": Text(ko="애플 캘린더", en="Apple Calendar"),
    "sync:vault": Text(ko="옵시디언", en="Obsidian"),
    "classifier": Text(ko="인박스 분류", en="Inbox sorting"),
    "system": Text(ko="Argos", en="Argos"),
}
_OBJECT = {
    "task": Text(ko="할 일", en="task"),
    "event": Text(ko="일정", en="event"),
    "inbox_item": Text(ko="메모", en="note"),
    "lms_notice": Text(ko="공지", en="notice"),
}
_TYPES = tuple(_OBJECT)
# Calendar sync writes back to the calendar: undoing its rows here would fight it.
_NO_UNDO_ACTORS = ("sync:icloud", "sync:vault")


def _source(actor: str) -> Text:
    if actor.startswith("agent:"):
        name = actor.removeprefix("agent:")
        return Text(ko=f"@{name}", en=f"@{name}")
    return _SOURCE.get(actor, Text(ko=actor, en=actor))


def _relevant(row: ActivityLog) -> bool:
    after = row.after_json or {}
    if row.object_type == "inbox_item":
        return row.action == "updated" and after.get("status") == InboxStatus.SUGGESTED
    if row.object_type == "lms_notice":
        return row.action == "created"
    if row.object_type == "task" and row.action == "updated":
        return bool({"due_at", "status", "title"} & set(after))
    return True


def undoable(row: ActivityLog) -> bool:
    if row.actor in _NO_UNDO_ACTORS or row.actor == USER:
        return False
    if row.object_type == "task" and row.action == "updated":
        return True
    return (
        row.object_type in ("task", "event")
        and row.action == "created"
        and (row.actor.startswith("agent:"))
    )


async def _actions(session: AsyncSession, day: _Day) -> list[AutonomousAction]:
    rows = (
        await session.scalars(
            select(ActivityLog)
            .where(
                ActivityLog.created_at >= day.now - LOOKBACK,
                ActivityLog.actor != USER,
                ActivityLog.object_type.in_(_TYPES),
                ActivityLog.action.in_(("created", "updated")),
            )
            .order_by(ActivityLog.created_at.desc())
            .limit(300)
        )
    ).all()
    rows = [r for r in rows if _relevant(r)]
    if not rows:
        return []
    ids = {r.object_id for r in rows}
    tasks = {t.id: t for t in (await session.scalars(select(Task).where(Task.id.in_(ids)))).all()}
    events = {
        e.id: e for e in (await session.scalars(select(Event).where(Event.id.in_(ids)))).all()
    }
    items = {
        i.id: i
        for i in (await session.scalars(select(InboxItem).where(InboxItem.id.in_(ids)))).all()
    }
    notices = {
        n.id: n
        for n in (await session.scalars(select(LmsNotice).where(LmsNotice.id.in_(ids)))).all()
    }
    notice_channels = {
        mid: cid
        for mid, cid in (
            await session.execute(
                select(Message.id, Message.channel_id).where(
                    Message.id.in_([n.message_id for n in notices.values()])
                )
            )
        ).tuples()
    }
    inbox_channel = next(
        (c.id for c in day.channels.values() if c.kind == ChannelKind.SYSTEM and c.name == "inbox"),
        None,
    )
    undone = day.undone

    def title_and_href(row: ActivityLog) -> tuple[str, str | None] | None:
        snap = row.after_json or {}
        if row.object_type == "task":
            task = tasks.get(row.object_id)
            if task is None:
                return (str(snap["title"]), None) if "title" in snap else None
            return task.title, f"/c/{task.channel_id}/kanban?task={task.id}"
        if row.object_type == "event":
            event = events.get(row.object_id)
            if event is None:
                return (str(snap["title"]), None) if "title" in snap else None
            return event.title, f"/c/{event.channel_id}/calendar"
        if row.object_type == "inbox_item":
            item = items.get(row.object_id)
            if item is None:
                return None
            return item.raw_text, f"/c/{inbox_channel}" if inbox_channel else None
        notice = notices.get(row.object_id)
        if notice is None:
            return None
        channel = notice_channels.get(notice.message_id)
        return notice.title, f"/c/{channel}" if channel else None

    groups: dict[tuple[str, str, str], list[tuple[ActivityLog, str, str | None]]] = {}
    for row in rows:
        found = title_and_href(row)
        if found is None:
            continue
        title, href = found
        key = (row.actor, row.object_type, row.action)
        groups.setdefault(key, []).append((row, title, href))

    out: list[AutonomousAction] = []
    for (actor, object_type, action), members in list(groups.items())[:ACTIONS_SHOWN]:
        row, title, href = members[0]
        label = _OBJECT[object_type]
        source = _source(actor)
        title = title.strip().replace("\n", " ")
        if len(title) > 60:
            title = title[:59] + "…"
        if len(members) > 1:
            verb_ko = "가져왔어요" if action == "created" else "고쳤어요"
            verb_en = "Added" if action == "created" else "Updated"
            if object_type == "inbox_item":
                verb_ko, verb_en = "분류해 뒀어요", "Sorted"
            text = Text(
                ko=f"{label.ko} {len(members)}개를 {verb_ko}. 가장 최근은 {title}.",
                en=f"{verb_en} {len(members)} {label.en}s. Latest: {title}.",
            )
            can_undo = False
        else:
            text = _single_text(row, title, label, day)
            can_undo = undoable(row) and not await _edited_since(
                session, row.object_id, row.created_at
            )
        out.append(
            AutonomousAction(
                id=row.id,
                text=text,
                source=Text(
                    ko=f"{source.ko} · {row.created_at.astimezone(day.tz):%H:%M}",
                    en=f"{source.en} · {row.created_at.astimezone(day.tz):%H:%M}",
                ),
                at=row.created_at,
                href=href,
                undoable=can_undo and row.id not in undone,
                undone=row.id in undone,
            )
        )
    return out


def _single_text(row: ActivityLog, title: str, label: Text, day: _Day) -> Text:
    before, after = row.before_json or {}, row.after_json or {}
    if row.object_type == "inbox_item":
        suggested = after.get("suggestion_json")
        kind = cast(dict[str, Any], suggested).get("type") if isinstance(suggested, dict) else None
        target = Text(ko="일정", en="event") if kind == "event" else Text(ko="할 일", en="task")
        return Text(
            ko=f"메모 {josa(title, '을', '를')} {josa(target.ko, '으로', '로')} 분류해 뒀어요.",
            en=f"Sorted the note “{title}” as a {target.en}.",
        )
    if row.object_type == "task" and row.action == "updated" and "due_at" in after:
        old, new = before.get("due_at"), after.get("due_at")
        if isinstance(old, str) and isinstance(new, str):
            o = _due_text(_parse(old), day.today, day.tz)
            n = _due_text(_parse(new), day.today, day.tz)
            return Text(
                ko=f"{title} 마감을 {o.ko}에서 {josa(n.ko, '으로', '로')} 옮겼어요.",
                en=f"Moved {title}'s due date from {o.en} to {n.en}.",
            )
    if row.object_type == "task" and row.action == "updated" and after.get("status") == "done":
        return Text(ko=f"{josa(title, '을', '를')} 완료로 옮겼어요.", en=f"Marked {title} done.")
    if row.action == "created":
        return Text(
            ko=f"{label.ko} {josa(title, '을', '를')} 추가했어요.",
            en=f"Added the {label.en} {title}.",
        )
    return Text(
        ko=f"{label.ko} {josa(title, '을', '를')} 고쳤어요.", en=f"Updated the {label.en} {title}."
    )


def _parse(value: str) -> datetime:
    moment = datetime.fromisoformat(value)
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


async def build(session: AsyncSession, *, now: datetime, tz: ZoneInfo) -> TodayCompanion:
    day = await _gather(session, now, tz)
    focus, made = _focus(day)
    suggestions = list(focus)
    for extra in (_overdue(day), await _inbox(session, day), await _approvals(session, day)):
        if extra is not None:
            suggestions.append(extra)
    suggestions += await _dreams(session, day)
    memories = await services.list_memories(session, services.MAIN_MEMORY, limit=MEMORIES_SHOWN)
    return TodayCompanion(
        generated_at=now,
        briefing=_briefing(day, focus),
        ribbon=_ribbon(day, focus, made),
        autonomous_actions=await _actions(session, day),
        suggestions=suggestions,
        memories=[
            MemoryChip(id=m.id, text=m.text, created_at=m.created_at) for m in reversed(memories)
        ],
    )


# --- acting ---------------------------------------------------------------------------

STALE = "화면이 바뀌었어요. 새로 고친 내용을 보고 다시 골라 주세요"


async def act(
    session: AsyncSession,
    suggestion_id: str,
    *,
    action: Literal["accept", "dismiss", "undo"],
    token: str,
    option: str | None,
    language: Literal["ko", "en"],
    now: datetime,
    tz: ZoneInfo,
) -> str | None:
    """`token` is the card's fingerprint as the user saw it: a card whose slot, targets
    or state changed since is refused (409) instead of acting on something else. Writers
    run one at a time, and each re-reads the cards under the lock. Accepting an idea from
    dreaming returns its prompt, for the page to send into the #today chat."""
    async with _write_lock():
        return await _act(session, suggestion_id, action, token, option, language, now, tz)


async def _act(
    session: AsyncSession,
    suggestion_id: str,
    action: Literal["accept", "dismiss", "undo"],
    token: str,
    option: str | None,
    language: Literal["ko", "en"],
    now: datetime,
    tz: ZoneInfo,
) -> str | None:
    current = await build(session, now=now, tz=tz)
    suggestion = next((s for s in current.suggestions if s.id == suggestion_id), None)
    if suggestion is None:
        raise services.NotFoundError("suggestion", suggestion_id)
    if suggestion.token != token:
        raise services.ConflictError(STALE)
    if suggestion.kind == "dream":  # its own row keeps the decision, not the day state
        if action == "undo":
            raise services.ConflictError("되돌릴 수 없는 제안이에요")
        status: Literal["accepted", "dismissed"] = "accepted" if action == "accept" else "dismissed"
        dream_id = suggestion_id.removeprefix(DREAM_PREFIX)
        await services.settle_dream_suggestion(session, dream_id, status, USER)
        return suggestion.prompt if action == "accept" else None
    day = now.astimezone(tz).date()
    state = await _load_state(session, day)

    if action == "dismiss":
        if suggestion.state == "accepted":
            raise services.ConflictError("이미 정한 제안이에요")
        if suggestion_id not in state["dismissed"]:
            state["dismissed"].append(suggestion_id)
        await _save_state(session, state)
        return

    if action == "undo":
        info = state["accepted"].get(suggestion_id)
        if suggestion.state != "accepted" or info is None or not suggestion.undoable:
            raise services.ConflictError("되돌릴 수 없는 제안이에요")
        del state["accepted"][suggestion_id]
        # Staged: the cleared mark commits together with the reversal.
        await _stage(session, STATE_KEY, copy.deepcopy(state))
        try:
            await _undo(session, suggestion.kind, info)
        except BaseException:
            await session.rollback()  # drop the staged mark: the card stays accepted
            raise
        await _save_state(session, state)
        return

    if suggestion.state == "accepted":
        raise services.ConflictError("이미 정한 제안이에요")
    if suggestion.href is not None:
        raise services.InvalidError("이 제안은 화면을 열어서 정해요")
    info = await _accept(session, suggestion, option, language, day, tz, state)
    state["accepted"][suggestion_id] = info
    await _save_state(session, state)


async def _accept(
    session: AsyncSession,
    suggestion: Suggestion,
    option: str | None,
    language: Literal["ko", "en"],
    day: date,
    tz: ZoneInfo,
    state: dict[str, Any],
) -> dict[str, Any]:
    """Writes the proposal and its complete accepted mark in one commit: an interruption
    leaves either both or neither (never an event without its id in the mark, never half
    an overdue batch)."""

    async def mark(info: dict[str, Any]) -> None:
        staged = copy.deepcopy(state)
        staged["accepted"][suggestion.id] = info
        await _stage(session, STATE_KEY, staged)

    if suggestion.kind == "focus":
        [task_id] = suggestion.target_ids
        task = await services.get_task(session, task_id)
        start, end = suggestion.slot_start or DAY_FROM, suggestion.slot_end or DAY_FROM + 60
        title = (f"{task.title} 시작하기" if language == "ko" else f"Work on {task.title}")[:500]
        starts_at = _at(day, start, tz).astimezone(UTC)
        ends_at = _at(day, end, tz).astimezone(UTC)
        info: dict[str, Any] = {
            "task_id": task.id,
            "title": task.title,
            "start": start,
            "end": end,
            "event_id": new_id(),
            # What the event looks like right after; undo refuses once it differs.
            "event": {
                "title": title,
                "starts_at": starts_at.isoformat(),
                "ends_at": ends_at.isoformat(),
            },
        }
        await mark(info)
        await services.create_event(
            session,
            channel_id=task.channel_id,
            title=title,
            starts_at=starts_at,
            ends_at=ends_at,
            actor=USER,
            event_id=info["event_id"],
        )
        return info
    if suggestion.kind == "overdue":
        if option not in ("done", "postpone"):
            raise services.InvalidError("option은 done 또는 postpone이에요")
        # Exactly the tasks the card listed (its token matched), nothing that came later.
        tasks = [await services.get_task(session, tid) for tid in suggestion.target_ids]
        before: dict[str, dict[str, Any]] = {}
        after: dict[str, dict[str, Any]] = {}
        changes: list[tuple[str, dict[str, Any]]] = []
        for task in tasks:
            assert task.due_at is not None
            before[task.id] = {"status": task.status, "due_at": task.due_at.isoformat()}
            if option == "done":
                change: dict[str, Any] = {"status": TaskStatus.DONE}
                after[task.id] = {"status": TaskStatus.DONE, "due_at": task.due_at.isoformat()}
            else:
                local = task.due_at.astimezone(tz)
                tomorrow = datetime.combine(day + timedelta(days=1), local.time(), tzinfo=tz)
                change = {"due_at": tomorrow.astimezone(UTC)}
                after[task.id] = {
                    "status": task.status,
                    "due_at": tomorrow.astimezone(UTC).isoformat(),
                }
            changes.append((task.id, change))
        info = {"option": option, "tasks": before, "after": after}
        await mark(info)
        await services.update_tasks(session, changes, USER)
        return info
    if suggestion.kind == "inbox":
        [item_id] = suggestion.target_ids
        item = await services.get_inbox_item(session, item_id)
        info = {"item_id": item_id, "text": item.raw_text[:60]}
        await mark(info)
        obj = await services.accept_inbox_item(session, item_id, actor=USER)
        return info | {"object_type": obj.__tablename__, "id": obj.id}
    raise services.InvalidError("정할 수 없는 제안이에요")


def _same_time(value: Any, moment: datetime | None) -> bool:
    if moment is None or not isinstance(value, str):
        return value is None and moment is None
    return _parse(value) == moment


async def _undo(session: AsyncSession, kind: Kind, info: dict[str, Any]) -> None:
    """Puts back what accepting changed, in one commit, unless something changed it
    again since (then 409 and nothing is touched)."""
    if kind == "focus":
        event = await session.get(Event, str(info.get("event_id", "")))
        if event is None:
            return
        shown: dict[str, Any] = dict(info.get("event") or {})
        # Accepting only created it: any update row (location, channel, dates, a calendar
        # edit pulled by sync…) means someone changed it since, and deleting would lose that.
        edited = await session.scalar(
            select(func.count()).where(
                ActivityLog.object_type == "event",
                ActivityLog.object_id == event.id,
                ActivityLog.action != "created",
            )
        )
        if edited or (
            shown
            and (
                event.title != shown.get("title")
                or not _same_time(shown.get("starts_at"), event.starts_at)
                or not _same_time(shown.get("ends_at"), event.ends_at)
            )
        ):
            raise services.ConflictError("일정이 그 뒤로 바뀌어서 되돌리지 않았어요")
        await services.delete_event(session, event.id, USER)
        return
    if kind == "overdue":
        tasks: dict[str, dict[str, Any]] = dict(info.get("tasks", {}))
        after: dict[str, dict[str, Any]] = dict(info.get("after", {}))
        changes: list[tuple[str, dict[str, Any]]] = []
        for task_id, before in tasks.items():
            task = await session.get(Task, task_id)
            if task is None:
                continue
            expected = after.get(task_id)
            if expected and (
                task.status != expected.get("status")
                or not _same_time(expected.get("due_at"), task.due_at)
            ):
                raise services.ConflictError("그 뒤로 바뀐 할 일이 있어서 되돌리지 않았어요")
            due = before.get("due_at")
            changes.append(
                (
                    task_id,
                    {
                        "status": TaskStatus(before["status"]),
                        "due_at": _parse(due) if isinstance(due, str) else None,
                    },
                )
            )
        await services.update_tasks(session, changes, USER)
        return
    raise services.ConflictError("되돌릴 수 없는 제안이에요")


async def undo_action(
    session: AsyncSession, activity_id: str, *, now: datetime, tz: ZoneInfo
) -> None:
    """Reverses one thing Argos did on its own (a moved due date, a task an agent made),
    only while nobody has changed that object since."""
    async with _write_lock():
        row = await session.get(ActivityLog, activity_id)
        if row is None:
            raise services.NotFoundError("activity", activity_id)
        if not undoable(row) or row.created_at < now - LOOKBACK:
            raise services.ConflictError("되돌릴 수 없는 일이에요")
        undone = await _load_undone(session, now)
        if activity_id in undone:
            raise services.ConflictError("이미 되돌렸어요")
        if await _edited_since(session, row.object_id, row.created_at):
            raise services.ConflictError("그 뒤로 바뀌어서 되돌리지 않았어요")
        undone[activity_id] = row.created_at.isoformat()
        # Committed with the reversal below, so a reversal is never left unrecorded.
        await _stage(session, UNDONE_KEY, undone)
        if row.action == "created":
            if row.object_type == "task" and await session.get(Task, row.object_id) is not None:
                await services.delete_task(session, row.object_id, USER)
            elif row.object_type == "event" and await session.get(Event, row.object_id) is not None:
                await services.delete_event(session, row.object_id, USER)
            else:
                await session.commit()
            return
        changes: dict[str, Any] = {}
        for key, value in (row.before_json or {}).items():
            if key == "due_at":
                changes[key] = _parse(value) if isinstance(value, str) else None
            elif key == "status":
                changes[key] = TaskStatus(value)
            elif key in ("title", "priority", "description"):
                changes[key] = value
        if changes:
            await services.update_task(session, row.object_id, changes, USER)
        else:
            await session.commit()
