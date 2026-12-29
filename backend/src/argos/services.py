"""The single write path. Every create/update/delete writes its event_log entry (before and
after snapshots) in the same transaction as the change, then broadcasts it over /ws after
the commit. event_log is the audit log, the undo ledger and the durable event bus at once."""

import re
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import Date, DateTime, func, inspect, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from argos import privacy
from argos.db import Base
from argos.models import (
    MODELS,
    UNKNOWN,
    Approval,
    AppSetting,
    Event,
    EventLog,
    Space,
    UTCDateTime,
    utcnow,
)
from argos.ws import Hub


class KernelError(Exception):
    """An error the API turns into a status; `code` lets the UI pick its own wording."""

    status = 400
    code = "error"

    def __init__(self, message: str, code: str | None = None):
        super().__init__(message)
        if code is not None:
            self.code = code


class NotFoundError(KernelError):
    status = 404
    code = "not_found"


class InvalidError(KernelError):
    status = 422
    code = "invalid"


class ForbiddenError(KernelError):
    status = 403
    code = "forbidden"


class UnauthorizedError(KernelError):
    status = 401
    code = "unauthorized"


class ConflictError(KernelError):
    status = 409
    code = "conflict"


def snapshot(obj: Base) -> dict[str, Any]:
    """The row's columns as JSON values: dates in ISO format, times in UTC ISO format (as
    stored), so a snapshot of an object equals one of the same row read back."""
    values: dict[str, Any] = {}
    for attr in inspect(type(obj)).column_attrs:
        value = getattr(obj, attr.key)
        if isinstance(value, datetime) and value.tzinfo is not None:
            value = value.astimezone(UTC)
        values[attr.key] = value.isoformat() if isinstance(value, date) else value
    return values


def _from_snapshot(model: type[Base], data: dict[str, Any]) -> dict[str, Any]:
    values: dict[str, Any] = {}
    for attr in inspect(model).column_attrs:
        if attr.key not in data:
            continue
        value = data[attr.key]
        column_type = attr.columns[0].type
        if value is not None and isinstance(column_type, UTCDateTime | DateTime):
            value = datetime.fromisoformat(value)
        elif value is not None and isinstance(column_type, Date):
            value = date.fromisoformat(value)
        values[attr.key] = value
    return values


def _object_id(obj: Base) -> str:
    return str(inspect(obj).identity[0])  # type: ignore[index]


def event_message(entry: EventLog) -> dict[str, Any]:
    """What /ws clients receive for a write."""
    return {
        "type": entry.kind,
        "seq": entry.seq,
        "id": entry.id,
        "object_type": entry.object_type,
        "object_id": entry.object_id,
        "actor": entry.actor,
        "data": entry.after_json,
    }


@asynccontextmanager
async def _integrity(session: AsyncSession) -> AsyncGenerator[None]:
    try:
        yield
    except IntegrityError as exc:
        await session.rollback()
        message = str(exc.orig)
        code = (
            "duplicate" if "UNIQUE" in message else "foreign_key" if "FOREIGN" in message else None
        )
        raise ConflictError(message, code) from exc


_DEPTH = "argos_write_depth"
_EVENTS = "argos_pending_events"
# session.info key: an async check(session) the outermost write_lock runs right after
# BEGIN IMMEDIATE, so what it reads cannot change before the write commits.
WRITE_GUARD = "argos_write_guard"


@asynccontextmanager
async def write_lock(session: AsyncSession) -> AsyncGenerator[None]:
    """Takes SQLite's write lock (BEGIN IMMEDIATE) before the reads a write depends on, so
    no other writer can commit between reading the row (before snapshot, undo check) and
    writing it. Re-entrant: every write inside the outermost lock on this session lands in
    one COMMIT when it exits (all or nothing), and their WS events go out only after it.
    Rolls back on any error, events unsent."""
    depth: int = session.info.get(_DEPTH, 0)
    if depth == 0:
        session.info[_EVENTS] = []
        connection = await session.connection()
        raw = await connection.get_raw_connection()
        driver: Any = raw.driver_connection
        if not getattr(driver, "in_transaction", False):
            await connection.exec_driver_sql("BEGIN IMMEDIATE")
    session.info[_DEPTH] = depth + 1
    try:
        if depth == 0 and (guard := session.info.get(WRITE_GUARD)) is not None:
            await guard(session)
        yield
    except BaseException:
        session.info[_EVENTS] = []
        await session.rollback()
        raise
    finally:
        session.info[_DEPTH] = depth
    if depth > 0:
        return
    events: list[tuple[Hub, EventLog]] = session.info.pop(_EVENTS, [])
    if session.in_transaction():
        async with _integrity(session):
            await session.commit()
    for hub, entry in events:
        hub.publish(event_message(entry))


def _check(obj: Base) -> None:
    if isinstance(obj, Event):
        _check_event(obj)


def _check_event(event: Event) -> None:
    timed = event.starts_at is not None or event.ends_at is not None
    all_day = event.start_date is not None or event.end_date is not None
    if timed and all_day:
        raise InvalidError(
            "an event is timed (starts_at) or all day (start_date), not both", "event_mixed"
        )
    if event.starts_at is None and event.start_date is None:
        raise InvalidError("an event needs starts_at or start_date", "event_no_start")
    if (
        event.starts_at is not None
        and event.ends_at is not None
        and event.ends_at < event.starts_at
    ):
        raise InvalidError("ends_at is before starts_at", "event_order")
    if event.start_date is not None and event.end_date is not None:
        if event.end_date <= event.start_date:
            raise InvalidError(
                "end_date must be after start_date (end is exclusive)", "event_order"
            )
    # Same form as v0.3 CalDAV sync: dates for all-day series, UTC times for timed ones.
    for value in event.exdates or []:
        if not _exdate_matches(value, all_day):
            raise InvalidError(f"exdate {value} does not match the event kind", "event_exdate")


def _exdate_matches(value: str, all_day: bool) -> bool:
    """An ISO date for an all-day series, an ISO time with an offset for a timed one."""
    try:
        if all_day:
            date.fromisoformat(value)
            return re.fullmatch(r"\d{4}-\d{2}-\d{2}", value) is not None
        return "T" in value and datetime.fromisoformat(value).tzinfo is not None
    except ValueError:
        return False


async def _log(
    session: AsyncSession,
    hub: Hub,
    kind: str,
    obj: Base,
    actor: str,
    before: dict[str, Any] | None,
    after: dict[str, Any] | None,
) -> EventLog:
    entry = EventLog(
        kind=kind,
        object_type=obj.__tablename__,
        object_id=_object_id(obj),
        actor=actor,
        before_json=before,
        after_json=after,
    )
    session.add(entry)
    async with _integrity(session):
        await session.flush()
    # Committed and published by the outermost write_lock (every caller holds one).
    assert session.info.get(_DEPTH), "write helpers run under write_lock"
    session.info.setdefault(_EVENTS, []).append((hub, entry))
    return entry


async def _create(session: AsyncSession, hub: Hub, obj: Base, actor: str) -> EventLog:
    _check(obj)
    session.add(obj)
    async with _integrity(session):
        await session.flush()
    return await _log(session, hub, "object.created", obj, actor, None, snapshot(obj))


async def _update(
    session: AsyncSession, hub: Hub, obj: Base, changes: dict[str, Any], actor: str
) -> EventLog | None:
    """Returns None when nothing changed (no entry is written)."""
    columns = {a.key: a.columns[0] for a in inspect(type(obj)).column_attrs}
    before = snapshot(obj)
    for key, value in changes.items():
        if key not in columns:
            raise InvalidError(f"unknown field: {key}")
        if value is None and not columns[key].nullable:
            raise InvalidError(f"{key} cannot be empty")
        setattr(obj, key, value)
    if snapshot(obj) == before:
        return None
    _check(obj)
    if "updated_at" in columns:
        obj.updated_at = utcnow()  # type: ignore[attr-defined]
    async with _integrity(session):
        await session.flush()
    return await _log(session, hub, "object.updated", obj, actor, before, snapshot(obj))


async def _delete(session: AsyncSession, hub: Hub, obj: Base, actor: str) -> EventLog:
    if isinstance(obj, Space) and obj.kind == "system":
        raise InvalidError("system spaces cannot be deleted", "system_space")
    before = snapshot(obj)
    await session.delete(obj)
    # A space that still holds tasks, events or messages fails here (foreign key).
    async with _integrity(session):
        await session.flush()
    return await _log(session, hub, "object.deleted", obj, actor, before, None)


def _content(state: Base | dict[str, Any] | None) -> dict[str, Any] | None:
    if state is None:
        return None
    values = snapshot(state) if isinstance(state, Base) else dict(state)
    values.pop("updated_at", None)
    return values


async def _get[T: Base](session: AsyncSession, model: type[T], object_id: str) -> T:
    # populate_existing: never trust a copy this session loaded before the write lock.
    obj = await session.get(model, object_id, populate_existing=True)
    if obj is None:
        raise NotFoundError(f"{model.__tablename__} {object_id} not found")
    return obj


# session.info key: the live set of what a run was told (its ToolContext.sources). Every
# text written through such a session came from it.
SOURCES = "argos_sources"
# Changes that carry no text of the prompt: moving a card marks nothing.
STATE = frozenset(
    ("status", "position", "priority", "waiting_on", "run_id", "bot_id", "artifact_step_id")
)


def _by_hand(actor: str) -> bool:
    """Written by the user or brought in from outside: it comes from where it is put."""
    return actor in ("user", "shortcut") or actor.startswith("connector:")


def _sources(session: AsyncSession, obj: Any, changes: dict[str, Any], actor: str) -> list[str]:
    kept, was = set(obj.sources), privacy.place(obj)
    fields = {k: getattr(obj, k, None) for k in ("space_id", "source_space_id", "scope")}
    now = privacy.place({**fields, **changes})
    if actor == "user":  # moving it to another space is the user's decision
        kept -= was - now
    if any(k not in STATE and getattr(obj, k, None) != v for k, v in changes.items()):
        kept |= session.info.get(SOURCES, set())
    return sorted(kept | now | set(changes.get("sources") or ()))


async def create[T: Base](
    session: AsyncSession, hub: Hub, model: type[T], data: dict[str, Any], actor: str
) -> T:
    if hasattr(model, "sources"):
        run: set[str] | None = session.info.get(SOURCES)
        given = data.get("sources")
        if given is None:
            given = () if run is not None or _by_hand(actor) else (UNKNOWN,)
        data = {**data, "sources": sorted({*given, *(run or ()), *privacy.place(data)})}
    obj = model(**data)
    async with write_lock(session):
        await _create(session, hub, obj, actor)
    return obj


async def update[T: Base](
    session: AsyncSession,
    hub: Hub,
    model: type[T],
    object_id: str,
    changes: dict[str, Any],
    actor: str,
) -> T:
    async with write_lock(session):
        obj = await _get(session, model, object_id)
        if hasattr(model, "sources"):
            changes = {**changes, "sources": _sources(session, obj, changes, actor)}
        await _update(session, hub, obj, changes, actor)
    return obj


async def delete(
    session: AsyncSession, hub: Hub, model: type[Base], object_id: str, actor: str
) -> None:
    async with write_lock(session):
        await _delete(session, hub, await _get(session, model, object_id), actor)


FULL_AUTO_SETTING = "full_auto"


def _undone(model: type[Base], before: dict[str, Any], current: Base | None) -> dict[str, Any]:
    """What an undo writes back. Deleting without being asked (full_auto.py) is chosen in its
    menu, never by going back to an old state."""
    values = _from_snapshot(model, before)
    mode = values.get("permission_mode")
    if mode == "full_auto" and getattr(current, "permission_mode", None) != mode:
        values["permission_mode"] = "auto_edit"
    return values


async def undo(session: AsyncSession, hub: Hub, entry_id: str, actor: str) -> EventLog:
    """Reverts one event_log entry with a new entry of its own (so an undo can be undone).
    Refused when the object changed after the entry: undo the later entries first. The
    check and the revert run under one write lock, so no edit can land in between."""
    async with write_lock(session):
        query = select(EventLog).where(EventLog.id == entry_id)
        entry = await session.scalar(query.execution_options(populate_existing=True))
        if entry is None:
            raise NotFoundError(f"event {entry_id} not found")
        if entry.undone_at is not None:
            raise ConflictError("already undone", "undo_done")
        model = MODELS.get(entry.object_type)
        if model is None:
            raise InvalidError(f"cannot undo {entry.object_type}", "undo_unsupported")
        if entry.object_type == "app_setting" and entry.object_id == FULL_AUTO_SETTING:
            raise InvalidError("full_auto is allowed in the settings only", "undo_full_auto")
        current = await session.get(model, entry.object_id, populate_existing=True)
        # updated_at is left out: an update that was itself undone leaves only that behind.
        now, then = _content(current), _content(entry.after_json)
        if now and then and "sources" not in then:  # logged before there were any: the row
            now.pop("sources", None)  # keeps those it has now
        if now != then:
            raise ConflictError(
                "the object changed since; undo the later changes first", "undo_stale"
            )
        # Committed together with the reverting write below (one write_lock).
        entry.undone_at = utcnow()
        if entry.kind == "object.created" and current is not None:
            await _delete(session, hub, current, actor)
        elif entry.kind == "object.updated" and current is not None and entry.before_json:
            await _update(session, hub, current, _undone(model, entry.before_json, current), actor)
        elif entry.kind == "object.deleted" and entry.before_json:
            await _create(session, hub, model(**_undone(model, entry.before_json, None)), actor)
        else:
            raise InvalidError(f"cannot undo {entry.kind}")
    return entry


async def seed_defaults(session: AsyncSession, hub: Hub) -> None:
    """An empty database gets the built-in #today and #personal spaces."""
    if await session.scalar(select(func.count()).select_from(Space)):
        return
    for position, (slug, kind) in enumerate([("today", "system"), ("personal", "personal")]):
        data = {"name": slug, "slug": slug, "kind": kind, "position": position}
        await create(session, hub, Space, data, "system")


async def get_setting(session: AsyncSession, key: str, default: Any = None) -> Any:
    row = await session.get(AppSetting, key, populate_existing=True)
    return default if row is None else row.value_json


async def set_setting(session: AsyncSession, hub: Hub, key: str, value: Any, actor: str) -> None:
    """Creates or replaces one app_setting (logged like any other write)."""
    async with write_lock(session):
        row = await session.get(AppSetting, key, populate_existing=True)
        if row is None:
            await _create(session, hub, AppSetting(key=key, value_json=value), actor)
        else:
            await _update(session, hub, row, {"value_json": value}, actor)


async def resolve_approval(
    session: AsyncSession,
    hub: Hub,
    approval_id: str,
    status: str,
    actor: str,
    answer: dict[str, Any] | None = None,
) -> Approval:
    """pending -> approved | denied, once: the check and the write share one lock.
    `answer` (a decision's choice and note) is merged into the payload in the same write."""
    async with write_lock(session):
        approval = await _get(session, Approval, approval_id)
        if approval.status != "pending":
            raise ConflictError(f"approval is {approval.status}", "approval_resolved")
        changes: dict[str, Any] = {"status": status, "resolved_at": utcnow()}
        if answer:
            changes["payload_json"] = {**approval.payload_json, **answer}
        await _update(session, hub, approval, changes, actor)
    return approval
