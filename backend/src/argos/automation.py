"""Trigger / automation engine on the durable event bus (event_log). A rule fires on a cron
schedule (five fields, in the app's timezone) or on event_log entries matching its filter,
and sends its prompt to its bot in its space as a new chat turn. With require_approval
(the default) the turn runs in "ask" mode: the bot reads freely and drafts, and every
write it proposes waits in the approval queue. The turn goes through the router like any
other, so private spaces stay local and budgets apply.

Events are read after a cursor kept in runtime_state, so entries written while Argos was
closed are still seen when it starts again (the first start begins at the newest entry,
not at the beginning of history). Loop guards: the engine never reacts to its own
messages, to a rule's own bot, to automation rules or settings, and an event rule fires
at most once per `automation_cooldown` seconds. An event that touches a private space (or
a space that no longer exists) fires only rules in that same space, checked when it is
matched and again right before the turn starts, so nothing about it reaches another
space's prompt.

Durable: a match becomes an automation_run row ("pending") in the same transaction that
moves the cursor, so a restart neither drops nor repeats it. Starting a row first claims
it ("starting", with the id its chat message will get) in its own commit; after a crash
a claimed row whose run exists counts as started, otherwise its message (if posted) is
taken back and it is started again. Rows being started in this process are tracked, so
a pass never starts a live manual run a second time.
Cron firings are keyed by their minute in the same table."""

import asyncio
import json
import logging
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, cast
from zoneinfo import ZoneInfo

from sqlalchemy import func, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from argos import privacy, services
from argos.config import Settings
from argos.connectors import get_state, put_state, seed_cursor
from argos.db import Base
from argos.i18n import t
from argos.models import (
    UNKNOWN,
    AgentRun,
    Approval,
    AutomationRule,
    AutomationRun,
    Bot,
    Draft,
    EventLog,
    Message,
    new_id,
    utcnow,
)
from argos.ws import Hub

log = logging.getLogger(__name__)

CURSOR = "automation:cursor"
BATCH = 200
# Never triggers: the engine's own bookkeeping and the user's settings.
IGNORED_TYPES = {"automation_rule", "app_setting"}


def actor_for(rule_id: str) -> str:
    return f"automation:{rule_id}"


# Cron -----------------------------------------------------------------------------------

_RANGES = [(0, 59), (0, 23), (1, 31), (1, 12), (0, 7)]


@dataclass(frozen=True)
class Cron:
    minutes: frozenset[int]
    hours: frozenset[int]
    days: frozenset[int]
    months: frozenset[int]
    weekdays: frozenset[int]  # 0 = Sunday
    any_day: bool
    any_weekday: bool

    def day_ok(self, moment: datetime) -> bool:
        if moment.month not in self.months:
            return False
        day = moment.day in self.days
        weekday = (moment.isoweekday() % 7) in self.weekdays
        if self.any_day or self.any_weekday:  # one of them is "*": the other decides
            return day and weekday
        return day or weekday  # both restricted: either (standard cron)

    def matches(self, moment: datetime) -> bool:
        return moment.minute in self.minutes and moment.hour in self.hours and self.day_ok(moment)


def _field(text: str, low: int, high: int) -> frozenset[int]:
    values: set[int] = set()
    for part in text.split(","):
        step = 1
        if "/" in part:
            part, step_text = part.split("/", 1)
            step = int(step_text)
            if step < 1:
                raise ValueError("step")
        if part == "*":
            start, end = low, high
        elif "-" in part:
            a, b = part.split("-", 1)
            start, end = int(a), int(b)
        else:
            start = int(part)
            end = high if step > 1 else start
        if not low <= start <= end <= high:
            raise ValueError("range")
        values.update(range(start, end + 1, step))
    return frozenset(values)


def parse_cron(expr: str) -> Cron:
    """`m h dom mon dow` with *, lists, ranges and steps (dow 0-7, 0 and 7 = Sunday).
    Raises services.InvalidError (code cron_expr)."""
    parts = expr.split()
    if len(parts) != 5:
        raise services.InvalidError("cron needs five fields", "cron_expr")
    try:
        fields = [_field(p, lo, hi) for p, (lo, hi) in zip(parts, _RANGES, strict=True)]
    except ValueError as exc:
        raise services.InvalidError(f"bad cron expression: {expr}", "cron_expr") from exc
    weekdays = frozenset(d % 7 for d in fields[4])
    return Cron(
        fields[0], fields[1], fields[2], fields[3], weekdays, parts[2] == "*", parts[4] == "*"
    )


def next_run(expr: str, after: datetime, tz: ZoneInfo, horizon_days: int = 366) -> datetime | None:
    """The first matching minute after `after` (aware), or None within the horizon."""
    cron = parse_cron(expr)
    moment = after.astimezone(tz).replace(second=0, microsecond=0) + timedelta(minutes=1)
    end = moment + timedelta(days=horizon_days)
    while moment < end:
        if not cron.day_ok(moment):
            moment = (moment + timedelta(days=1)).replace(hour=0, minute=0)
        elif moment.hour not in cron.hours:
            moment = (moment + timedelta(hours=1)).replace(minute=0)
        elif moment.minute not in cron.minutes:
            moment += timedelta(minutes=1)
        else:
            return moment
    return None


# Event filters and prompts ----------------------------------------------------------------


def _space_of(entry: EventLog) -> str | None:
    if entry.object_type == "space":
        return entry.object_id
    data = entry.after_json or entry.before_json or {}
    value = data.get("space_id")
    return value if isinstance(value, str) else None


def _spaces_touched(entry: EventLog) -> set[str]:
    """Every space an entry's data belongs to, before and after (a task moved out of a
    private space still carries it), a memory's space scope and the space it was said in
    included."""
    found: set[str] = set()
    if entry.object_type == "space":
        found.add(entry.object_id)
    for data in (entry.before_json or {}, entry.after_json or {}):
        for key in ("space_id", "source_space_id"):
            value = data.get(key)
            if isinstance(value, str):
                found.add(value)
        scope = data.get("scope")
        if isinstance(scope, str) and scope.startswith("space:"):
            found.add(scope.removeprefix("space:"))
    return found


async def _hidden_spaces(session: AsyncSession, entry: EventLog) -> set[str]:
    """The spaces of an entry that only rules in that same space may see: private ones,
    ones that are gone (unknown, so treated as private), and for an approval the space
    of the run that asked for it."""
    touched = _spaces_touched(entry)
    if entry.object_type == "space":
        for data in (entry.before_json or {}, entry.after_json or {}):
            if data.get("private"):
                return touched
    if entry.object_type == "approval":
        approval = await session.get(Approval, entry.object_id)
        run_id = (entry.after_json or entry.before_json or {}).get("run_id") or (
            approval.run_id if approval else None
        )
        if isinstance(run_id, str):
            run = await session.get(AgentRun, run_id)
            touched.add(run.space_id if run and run.space_id else f"missing:{run_id}")
    if draft_id := (entry.after_json or entry.before_json or {}).get("draft_id"):
        draft = await session.get(Draft, draft_id)
        touched.add(draft.space_id if draft else f"missing:{draft_id}")
    return await privacy.hidden(session, touched)


async def sources_of(session: AsyncSession, entry: EventLog) -> set[str]:
    """Where what an entry tells came from: a rule may fire on something private, but its own
    turn, which quotes the entry, then stays here too."""
    found = _spaces_touched(entry)
    classes: list[Any] = [m.class_ for m in Base.registry.mappers]
    model = next((c for c in classes if c.__tablename__ == entry.object_type), None)
    if model is None or not hasattr(model, "sources"):
        return found
    states = [data for data in (entry.before_json, entry.after_json) if data]
    for data in states:  # an entry from before sources were kept: unknown
        found.update(cast(list[str], data.get("sources") or [UNKNOWN]))
    # A question gets the sources of its turn after it was logged.
    now: Any = await session.get(model, entry.object_id, populate_existing=True)
    return found | (privacy.of(now) if now is not None else set())


def may_see(rule: AutomationRule, hidden: set[str]) -> bool:
    return not hidden or hidden == {rule.space_id}


def matches(rule: AutomationRule, entry: EventLog) -> bool:
    flt = rule.event_filter or {}
    kind = entry.kind.removeprefix("object.")
    if flt.get("object_type") and flt["object_type"] != entry.object_type:
        return False
    if flt.get("kind") and flt["kind"] != kind:
        return False
    if flt.get("actor") and not entry.actor.startswith(str(flt["actor"])):
        return False
    return not (flt.get("space_id") and flt["space_id"] != _space_of(entry))


SAFE_FIELDS = ("title", "status", "due_at", "starts_at", "start_date", "name", "body", "content")


def summary(entry: EventLog) -> str:
    data = entry.after_json or entry.before_json or {}
    picked = {k: data[k] for k in SAFE_FIELDS if data.get(k) is not None}
    if "body" in picked:
        picked["body"] = str(picked["body"])[:500]
    return json.dumps(picked, ensure_ascii=False)


def render(template: str, values: dict[str, str]) -> str:
    """Replaces {name} for the known names only (no attribute access, unlike format)."""
    return re.sub(r"\{(\w+)\}", lambda m: values.get(m.group(1), m.group(0)), template)


def values_for(
    rule: AutomationRule, entry: EventLog | None, now: datetime, tz: ZoneInfo
) -> dict[str, str]:
    data = (entry.after_json or entry.before_json or {}) if entry else {}
    return {
        "rule": rule.name,
        "now": now.astimezone(tz).strftime("%Y-%m-%d %H:%M"),
        "event_kind": entry.kind.removeprefix("object.") if entry else "",
        "object_type": entry.object_type if entry else "",
        "actor": entry.actor if entry else "",
        "title": str(data.get("title") or data.get("name") or ""),
        "summary": summary(entry) if entry else "",
    }


# The engine -------------------------------------------------------------------------------

# Starts the rule's turn: (session, rule, prompt) -> (message id, run id). The app passes
# api_agents.begin_turn; tests pass a recorder.
# The message gets `message_id`, so a crash after it is written is seen as a start.
# The last argument is where the prompt came from (privacy.py).
Starter = Callable[[AsyncSession, AutomationRule, str, str, set[str]], Awaitable[tuple[str, str]]]


class Automations:
    def __init__(
        self,
        sessionmaker: async_sessionmaker[AsyncSession],
        hub: Hub,
        settings: Settings,
        starter: Starter,
    ) -> None:
        self.sessionmaker = sessionmaker
        self.hub = hub
        self.settings = settings
        self.starter = starter
        self.tz = ZoneInfo(settings.timezone)
        self._lock = asyncio.Lock()  # one pass at a time
        # Rows being started in this process right now. A "starting" row not in here
        # was left by a crash; one in here is live (a manual run while a pass drains).
        self._active: set[str] = set()

    async def seed(self) -> None:
        """Seeds the event cursor before the app serves requests (see seed_cursor)."""
        async with self.sessionmaker() as session:
            await seed_cursor(session, CURSOR)

    async def loop(self) -> None:
        pruned: datetime | None = None
        while True:
            try:
                if pruned is None or utcnow() - pruned >= timedelta(days=1):
                    await self.prune()
                    pruned = utcnow()
                await self.tick(utcnow())
            except Exception:
                log.exception("automation pass failed")
            await asyncio.sleep(self.settings.automation_tick)

    async def tick(self, now: datetime) -> None:
        async with self._lock:
            await self._cron(now)
            await self._events()
            await self._drain(now)

    async def _cron(self, now: datetime) -> None:
        local = now.astimezone(self.tz)
        minute = int(now.timestamp() // 60)  # the firing's key: once per rule and minute
        async with self.sessionmaker() as session, services.write_lock(session):
            rules = list(
                await session.scalars(
                    select(AutomationRule).where(
                        AutomationRule.enabled.is_(True), AutomationRule.trigger_kind == "cron"
                    )
                )
            )
            for rule in rules:
                try:
                    due = parse_cron(rule.cron_expr or "").matches(local)
                except services.InvalidError:
                    continue
                fired = await session.scalar(
                    select(AutomationRun.id).where(
                        AutomationRun.rule_id == rule.id,
                        AutomationRun.trigger == "cron",
                        AutomationRun.event_seq == minute,
                    )
                )
                if due and fired is None:
                    session.add(
                        AutomationRun(
                            rule_id=rule.id, trigger="cron", event_seq=minute, status="pending"
                        )
                    )

    async def _events(self) -> None:
        async with self.sessionmaker() as session, services.write_lock(session):
            if await seed_cursor(session, CURSOR):  # normally done by seed() at startup
                return
            cursor = await get_state(session, CURSOR)
            entries = list(
                await session.scalars(
                    select(EventLog)
                    .where(EventLog.seq > cursor)
                    .order_by(EventLog.seq)
                    .limit(BATCH)
                )
            )
            if not entries:
                return
            rules = list(
                await session.scalars(
                    select(AutomationRule).where(
                        AutomationRule.enabled.is_(True), AutomationRule.trigger_kind == "event"
                    )
                )
            )
            bots = {b.id: f"agent:{b.name}" for b in await session.scalars(select(Bot))}
            for entry in entries:
                if entry.object_type in IGNORED_TYPES or entry.actor.startswith("automation:"):
                    continue
                hidden = await _hidden_spaces(session, entry)
                for rule in rules:
                    if entry.actor == bots.get(rule.bot_id or "", "agent:argos"):
                        continue  # its own bot's writes never re-trigger it
                    if may_see(rule, hidden) and matches(rule, entry):
                        session.add(
                            AutomationRun(
                                rule_id=rule.id,
                                trigger="event",
                                event_seq=entry.seq,
                                status="pending",
                            )
                        )
            # The rows and the cursor commit together: no match is lost or added twice.
            await put_state(session, CURSOR, entries[-1].seq)

    async def _drain(self, now: datetime) -> None:
        async with self.sessionmaker() as session:
            waiting = list(
                await session.scalars(
                    select(AutomationRun.id)
                    .where(AutomationRun.status.in_(("pending", "starting")))
                    .order_by(AutomationRun.created_at, AutomationRun.event_seq)
                )
            )
        for run_id in waiting:
            await self._start(run_id, now)  # a live one (in _active) is left alone

    async def fire(
        self, rule_id: str, trigger: str, entry: EventLog | None, now: datetime
    ) -> AutomationRun:
        """Starts a rule now (the "지금 실행" test run)."""
        row_id = new_id()
        # Owned before it is visible: a pass draining meanwhile never starts it too.
        self._active.add(row_id)
        try:
            async with self.sessionmaker() as session, services.write_lock(session):
                if await session.get(AutomationRule, rule_id) is None:
                    raise services.NotFoundError("automation not found")
                row = AutomationRun(
                    id=row_id,
                    rule_id=rule_id,
                    trigger=trigger,
                    event_seq=entry.seq if entry else None,
                    status="pending",
                )
                session.add(row)
        except BaseException:
            self._active.discard(row_id)  # not handed to _start: never leave it claimed
            raise
        started = await self._start(row_id, now, owned=True)
        assert started is not None
        return started

    async def _start(
        self, run_row_id: str, now: datetime, *, owned: bool = False
    ) -> AutomationRun | None:
        """Starts one row; None when another task in this process is starting it."""
        if not owned:
            if run_row_id in self._active:
                return None
            self._active.add(run_row_id)  # no await since the check: atomic in the loop
        try:
            return await self._start_owned(run_row_id, now)
        finally:
            self._active.discard(run_row_id)

    async def _start_owned(self, run_row_id: str, now: datetime) -> AutomationRun:
        async with self.sessionmaker() as session:
            async with services.write_lock(session):
                row = await session.get(AutomationRun, run_row_id, populate_existing=True)
                if row is None or row.status not in {"pending", "starting"}:
                    raise services.NotFoundError("automation run not found")
                if row.status == "starting" and row.message_id:
                    # Left by a crash. Started only if its run exists; a message posted
                    # without a run is taken back and the rule starts again.
                    run_id = await session.scalar(
                        select(AgentRun.id).where(AgentRun.message_id == row.message_id)
                    )
                    if run_id is not None:
                        return await self._finish(session, row, "started", run_id=run_id)
                    if await session.get(Message, row.message_id) is not None:
                        await services.delete(session, self.hub, Message, row.message_id, "system")
                rule = await session.get(AutomationRule, row.rule_id)
                if rule is None:
                    return await self._finish(session, row, "skipped", error="rule_gone")
                entry = None
                if row.trigger == "event":
                    entry = await session.scalar(
                        select(EventLog).where(EventLog.seq == row.event_seq)
                    )
                    # Checked again now: the rule or the space may have changed since.
                    if entry is None or not may_see(rule, await _hidden_spaces(session, entry)):
                        return await self._finish(session, row, "skipped", error="private_space")
                    if not rule.enabled:
                        return await self._finish(session, row, "skipped", error="disabled")
                    if await self._cooling(session, rule.id, row.id, now):
                        return await self._finish(session, row, "skipped", error="cooldown")
                elif row.trigger == "cron" and not rule.enabled:
                    return await self._finish(session, row, "skipped", error="disabled")
                sources = await sources_of(session, entry) if entry is not None else set[str]()
                prompt = render(rule.prompt_template, values_for(rule, entry, now, self.tz))
                head = t(f"[자동화 · {rule.name}]", f"[Automation · {rule.name}]")
                body = f"{head}\n{prompt}"
                row.status = "starting"
                message_id = new_id()
                row.message_id = message_id
            try:
                _, run_id = await self.starter(session, rule, body, message_id, sources)
            except asyncio.CancelledError:
                raise
            except services.KernelError as exc:
                return await self._finish(session, row, "error", error=exc.code, message=False)
            except Exception as exc:
                log.exception("automation %s failed to start", rule.id)
                return await self._finish(
                    session, row, "error", error=type(exc).__name__, message=False
                )
            return await self._finish(session, row, "started", run_id=run_id)

    async def _cooling(
        self, session: AsyncSession, rule_id: str, row_id: str, now: datetime
    ) -> bool:
        since = now - timedelta(seconds=self.settings.automation_cooldown)
        recent = await session.scalar(
            select(AutomationRun.id).where(
                AutomationRun.rule_id == rule_id,
                AutomationRun.trigger == "event",
                AutomationRun.status.in_(("started", "starting")),
                AutomationRun.id != row_id,
                AutomationRun.created_at >= since,
            )
        )
        return recent is not None

    async def _finish(
        self,
        session: AsyncSession,
        row: AutomationRun,
        status: str,
        *,
        error: str | None = None,
        run_id: str | None = None,
        message: bool = True,
    ) -> AutomationRun:
        async with services.write_lock(session):
            fresh = await session.get(AutomationRun, row.id, populate_existing=True)
            assert fresh is not None
            fresh.status = status
            fresh.error = error
            fresh.run_id = run_id
            if not message:  # nothing was posted (begin_turn took it back)
                fresh.message_id = None
        self.hub.publish({"type": "automation.ran", "rule_id": fresh.rule_id, "status": status})
        return fresh

    async def last_runs(self, session: AsyncSession) -> dict[str, AutomationRun]:
        newest = (
            select(AutomationRun.rule_id, func.max(AutomationRun.created_at).label("at"))
            .group_by(AutomationRun.rule_id)
            .subquery()
        )
        rows = await session.scalars(
            select(AutomationRun).join(
                newest,
                (AutomationRun.rule_id == newest.c.rule_id)
                & (AutomationRun.created_at == newest.c.at),
            )
        )
        return {r.rule_id: r for r in rows}

    async def last_message(self, session: AsyncSession, rule_id: str, than: str) -> str | None:
        """The message the rule posted last, other than `than`."""
        return await session.scalar(
            select(AutomationRun.message_id)
            .where(AutomationRun.rule_id == rule_id, AutomationRun.message_id != than)
            .order_by(AutomationRun.created_at.desc())
            .limit(1)
        )

    async def prune(self, keep_days: int = 30) -> None:
        """Drops old run records, except the last one of each rule that posted a message:
        it holds the rule's conversation (`last_message`), however rarely the rule runs."""
        cutoff = utcnow() - timedelta(days=keep_days)
        last = (
            select(AutomationRun.rule_id, func.max(AutomationRun.created_at))
            .where(
                AutomationRun.message_id.is_not(None),
                AutomationRun.rule_id.in_(select(AutomationRule.id)),
            )
            .group_by(AutomationRun.rule_id)
        )
        async with self.sessionmaker() as session, services.write_lock(session):
            old = await session.scalars(
                select(AutomationRun).where(
                    AutomationRun.created_at < cutoff,
                    tuple_(AutomationRun.rule_id, AutomationRun.created_at).not_in(last),
                )
            )
            for row in old:
                await session.delete(row)


def validate_rule(data: dict[str, Any]) -> None:
    """Trigger fields that fit the kind (raises services.InvalidError)."""
    kind = data.get("trigger_kind")
    if kind == "cron":
        parse_cron(str(data.get("cron_expr") or ""))
    elif kind == "event":
        flt: dict[str, Any] = data.get("event_filter") or {}
        if not any(flt.get(k) for k in ("object_type", "kind", "actor", "space_id")):
            raise services.InvalidError("an event rule needs a filter", "automation_filter")
        if flt.get("object_type") in IGNORED_TYPES:
            raise services.InvalidError("that object type never triggers", "automation_filter")
    else:
        raise services.InvalidError("trigger_kind is cron or event", "automation_trigger")
