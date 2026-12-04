"""Domain services. Every write in the app goes through here (PLAN §4) and leaves an
activity_log row in the same transaction."""

import asyncio
import hashlib
import json
import re
import secrets
import tomllib
import uuid
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import asdict
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from typing import Any, BinaryIO, Literal, cast
from zoneinfo import ZoneInfo

from dateutil.rrule import rrulestr
from sqlalchemy import CursorResult, func, or_, select, update
from sqlalchemy import delete as sa_delete
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from argos import attachments, local_mlx, providers
from argos.approval_waits import approval_waits
from argos.course_names import clean_course_name
from argos.hub import hub
from argos.models import (
    ActivityLog,
    Agent,
    AgentBackend,
    AgentRun,
    AgentRunStep,
    AgentSession,
    Approval,
    ApprovalStatus,
    AppSetting,
    Area,
    Attachment,
    AuthorType,
    Channel,
    ChannelKind,
    ChannelRead,
    Debate,
    DebateMode,
    DebateStatus,
    DmSession,
    DreamSuggestion,
    Event,
    EventChannel,
    InboxItem,
    InboxStatus,
    LmsDigest,
    LmsNotice,
    Memory,
    Message,
    ModelProvider,
    NoteRef,
    Notification,
    PermissionMode,
    Record,
    Routine,
    RoutineCheck,
    RunStatus,
    SourceLink,
    SummaryState,
    Task,
    TaskStatus,
    new_id,
    utcnow,
)

POSITION_STEP = 1024.0
MIN_POSITION_GAP = 1e-6
SYSTEM_CHANNELS = ("today", "inbox")
CHANGELOG_SEEN = "changelog_seen"  # last version whose notes the user dismissed (Phase 19)
CHANGELOG_BEFORE = "0.1.16"  # the last release without an in-app changelog
PERSONAL_CHANNEL = "일상"


class NotFoundError(Exception):
    def __init__(self, object_type: str, object_id: str) -> None:
        super().__init__(f"{object_type} {object_id} not found")
        self.object_type = object_type


class InvalidError(Exception):
    pass


class ConflictError(Exception):
    pass


class TooLargeError(Exception):
    pass


def _jsonable(value: Any) -> Any:
    if isinstance(value, datetime | date):
        return value.isoformat()
    return value


def snapshot(obj: Record) -> dict[str, Any]:
    return {c.key: _jsonable(getattr(obj, c.key)) for c in obj.__table__.columns}


def _log(
    session: AsyncSession,
    obj: Record,
    action: str,
    actor: str,
    before: dict[str, Any] | None = None,
    after: dict[str, Any] | None = None,
) -> None:
    session.add(
        ActivityLog(
            object_type=obj.__tablename__,
            object_id=obj.id,
            action=action,
            before_json=before,
            after_json=after,
            actor=actor,
        )
    )


async def _get[T: Record](session: AsyncSession, model: type[T], object_id: str) -> T:
    obj = await session.get(model, object_id)
    if obj is None:
        raise NotFoundError(model.__tablename__, object_id)
    return obj


async def _create[T: Record](session: AsyncSession, obj: T, actor: str) -> T:
    session.add(obj)
    await session.flush()
    after = snapshot(obj)
    _log(session, obj, "created", actor, after=after)
    await session.commit()
    await _publish("object.created", obj, after)
    return obj


async def _update[T: Record](
    session: AsyncSession,
    obj: T,
    changes: dict[str, Any],
    actor: str,
    action: str = "updated",
) -> T:
    await _update_all(session, [(obj, changes)], actor, action)
    return obj


async def _update_all(
    session: AsyncSession,
    updates: Sequence[tuple[Record, dict[str, Any]]],
    actor: str,
    action: str = "updated",
) -> None:
    """Several rows in one commit, so no reader sees some of the changes without the
    others (an agent's reply text and its run's status). One event per changed row,
    sent after the commit."""
    befores = [snapshot(obj) for obj, _ in updates]
    for obj, changes in updates:
        for key, value in changes.items():
            setattr(obj, key, value)
    await session.flush()
    changed: list[tuple[Record, dict[str, Any]]] = []
    for (obj, _), before in zip(updates, befores, strict=True):
        after = snapshot(obj)
        diff = {k for k in after if after[k] != before[k] and k != "updated_at"}
        if diff:
            _log(
                session,
                obj,
                action,
                actor,
                before={k: before[k] for k in diff},
                after={k: after[k] for k in diff},
            )
            changed.append((obj, after))
    await session.commit()
    for obj, after in changed:
        await _publish("object.updated", obj, after)


async def _delete(session: AsyncSession, obj: Record, actor: str) -> None:
    before = snapshot(obj)
    _log(session, obj, "deleted", actor, before=before)
    await session.delete(obj)
    await session.commit()
    await _publish("object.deleted", obj, before)


async def _publish(type_: str, obj: Record, fields: dict[str, Any]) -> None:
    """Sent after commit so clients never see a write that was rolled back. New chat
    messages use their own event name (PLAN §7.2)."""
    if isinstance(obj, Message) and type_ == "object.created":
        type_ = "message.created"
    await hub.publish(type_, {"object_type": obj.__tablename__, "id": obj.id, "object": fields})


# --- app settings -----------------------------------------------------------------


async def get_settings_overrides(session: AsyncSession) -> dict[str, Any]:
    rows = (await session.scalars(select(AppSetting))).all()
    return {row.key: row.value for row in rows}


async def get_setting(session: AsyncSession, key: str) -> Any:
    return await session.scalar(select(AppSetting.value).where(AppSetting.key == key))


async def set_setting_quietly(session: AsyncSession, key: str, value: Any) -> None:
    """For values that must stay out of activity_log and WebSocket events (secrets,
    account names) or are bookkeeping rather than user changes."""
    row = await session.scalar(select(AppSetting).where(AppSetting.key == key))
    if row is None:
        session.add(AppSetting(key=key, value=value))
    else:
        row.value = value
    await session.commit()


async def set_setting(session: AsyncSession, key: str, value: Any, actor: str) -> AppSetting:
    row = await session.scalar(select(AppSetting).where(AppSetting.key == key))
    if row is None:
        return await _create(session, AppSetting(key=key, value=value), actor)
    return await _update(session, row, {"value": value}, actor)


FEED_TOKEN = "calendar_feed_token"


async def feed_token(session: AsyncSession, *, rotate: bool = False) -> str:
    """Secret in the ICS feed URL (PLAN 7a), kept out of the activity log."""
    current = await get_setting(session, FEED_TOKEN)
    if current and not rotate:
        return str(current)
    token = secrets.token_urlsafe(24)
    await set_setting_quietly(session, FEED_TOKEN, token)
    return token


def lms_key(account_id: str, kind: str, course: str | None, external_id: str) -> str:
    raw = json.dumps([account_id, kind, course, external_id], ensure_ascii=False)
    return hashlib.sha256(raw.encode()).hexdigest()


def lms_hash(value: dict[str, Any]) -> str:
    # posted_at only dates the card; leaving it out keeps items synced before it existed
    # from all counting as changed.
    value = {
        key: item
        for key, item in value.items()
        if key != "posted_at" and (key != "file" or item is not None)
    }
    return hashlib.sha256(
        json.dumps(value, default=_jsonable, sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()


LMS_ESCAPE = r"([\\`*_{}\[\]<>#|!~])"


def _lms_escape(value: str) -> str:
    return re.sub(LMS_ESCAPE, r"\\\1", value)


def lms_body(title: str, text: str, url: str, summary: str | None = None) -> str:
    """The message body behind an LMS card: what search, agents and MCP read.
    Markdown punctuation is escaped so LMS text stays text in Argos' renderer."""
    middle = summary if summary is not None else _lms_escape(text)
    return f"{_lms_escape(title)}\n\n{middle}\n\n{url}"


def split_lms_body(body: str) -> tuple[str, str, str] | None:
    """Undo lms_body (without a summary) for messages imported before lms_notice."""
    parts = body.split("\n\n")
    if len(parts) < 3 or not parts[-1].startswith(("http://", "https://")):
        return None

    def plain(value: str) -> str:
        return re.sub(r"\\" + LMS_ESCAPE, r"\1", value)

    return plain(parts[0]), plain("\n\n".join(parts[1:-1])), parts[-1]


def summary_state(text: str, min_chars: int) -> SummaryState:
    return "pending" if min_chars > 0 and len(text.strip()) >= min_chars else "skipped"


async def lms_summary_min_chars(session: AsyncSession, default: int) -> int:
    value = await get_setting(session, "lms_summary_min_chars")
    return default if value is None else int(value)


async def set_lms_summary_min_chars(session: AsyncSession, value: int, actor: str) -> None:
    if value < 0:
        raise InvalidError("요약 기준 글자 수는 0 이상이어야 해요")
    await set_setting(session, "lms_summary_min_chars", value, actor)


async def pending_summaries(session: AsyncSession) -> list[str]:
    return list(
        (
            await session.scalars(
                select(LmsNotice.id)
                .where(LmsNotice.summary_state == "pending")
                .order_by(LmsNotice.created_at)
            )
        ).all()
    )


# A summary that keeps failing (e.g. a decision-only model) stops being retried each sync.
MAX_SUMMARY_ATTEMPTS = 5


def _text_hash(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


async def _settle_summary(
    session: AsyncSession, notice_id: str, text: str, changes: dict[str, Any]
) -> LmsNotice | None:
    """Writes `changes` only while the notice still waits for a summary of `text`.
    One conditional UPDATE, so an import changing the text in an open transaction
    can't slip between the check and the write (SQLite runs it after that commit)."""
    result = await session.execute(
        update(LmsNotice)
        .where(
            LmsNotice.id == notice_id,
            LmsNotice.summary_state == "pending",
            LmsNotice.text == text,
        )
        .values(**changes, updated_at=utcnow())
        .execution_options(synchronize_session=False)
    )
    if cast(CursorResult[Any], result).rowcount != 1:
        await session.commit()  # nothing was written; ends the transaction without expiring
        return None
    notice = await _get(session, LmsNotice, notice_id)
    await session.refresh(notice)
    fields = snapshot(notice)  # values, not the SQL expressions in `changes`
    _log(session, notice, "updated", "system:lms", after={k: fields[k] for k in changes})
    return notice


async def get_lms_digest(session: AsyncSession, channel_id: str) -> LmsDigest | None:
    return await session.scalar(select(LmsDigest).where(LmsDigest.channel_id == channel_id))


async def save_lms_digest(
    session: AsyncSession,
    channel_id: str,
    *,
    source_key: str,
    digest: str | None,
    state: str,
    item_count: int,
) -> LmsDigest | None:
    """The course digest written in the background (lms_digest.py); None when the
    channel was deleted meanwhile."""
    if await session.get(Channel, channel_id) is None:
        return None
    fields = {"source_key": source_key, "digest": digest, "state": state, "item_count": item_count}
    row = await get_lms_digest(session, channel_id)
    if row is None:
        return await _create(session, LmsDigest(channel_id=channel_id, **fields), "system:lms")
    return await _update(session, row, fields, "system:lms")


async def save_summary(session: AsyncSession, notice_id: str, text: str, summary: str) -> bool:
    """False when the notice changed while it was being summarized: that summary is stale.
    The card row and the message body change in one transaction."""
    done = {"summary": summary, "summary_state": "done", "summary_hash": _text_hash(text)}
    notice = await _settle_summary(session, notice_id, text, done)
    if notice is None:
        return False
    message = await _get(session, Message, notice.message_id)
    await session.refresh(message)
    before = snapshot(message)
    message.body = lms_body(notice.title, text, notice.url, summary)
    await session.flush()
    after = snapshot(message)
    _log(
        session,
        message,
        "updated",
        "system:lms",
        before={"body": before["body"]},
        after={"body": after["body"]},
    )
    notice_fields = snapshot(notice)
    await session.commit()
    await _publish("object.updated", message, after)
    await _publish("object.updated", notice, notice_fields)
    return True


async def mark_summary(
    session: AsyncSession, notice_id: str, text: str, state: SummaryState
) -> None:
    """`failed` (tried again on the next sync, up to MAX_SUMMARY_ATTEMPTS) or `skipped`
    (summaries turned off)."""
    changes: dict[str, Any] = {"summary_state": state}
    if state == "failed":
        changes["summary_attempts"] = LmsNotice.summary_attempts + 1
    notice = await _settle_summary(session, notice_id, text, changes)
    if notice is not None:
        fields = snapshot(notice)
        await session.commit()
        await _publish("object.updated", notice, fields)


async def fail_summary(session: AsyncSession, notice_id: str, text: str) -> None:
    await mark_summary(session, notice_id, text, "failed")


async def backfill_lms_notices(session: AsyncSession) -> int:
    """Cards for LMS messages imported before Phase 15a. Idempotent; never summarizes.
    Display rows for messages already on screen, so no activity log or events."""
    rows = (
        await session.scalars(
            select(Message)
            .join(
                SourceLink,
                (SourceLink.object_id == Message.id)
                & (SourceLink.source == "learningx")
                & (SourceLink.object_type == "message"),
            )
            .outerjoin(LmsNotice, LmsNotice.message_id == Message.id)
            .where(LmsNotice.id.is_(None))
        )
    ).all()
    made = 0
    for message in rows:
        if (parts := split_lms_body(message.body)) is None:
            continue
        title, text, url = parts
        session.add(
            LmsNotice(
                message_id=message.id,
                kind=None,
                title=title[:500],
                text=text,
                url=url[:2000],
                summary_state="skipped",
            )
        )
        made += 1
    await session.commit()
    return made


async def _sync_lms_notice(
    session: AsyncSession,
    message: Message,
    item: dict[str, Any],
    min_chars: int,
    changes: list[tuple[str, Record, dict[str, Any]]],
    record: Callable[[Record], Awaitable[None]],
) -> str | None:
    """Keeps the card row in step with the LMS item; returns its id when it needs a
    summary. A failed summary is tried again whenever the item comes back."""
    fields: dict[str, Any] = {
        "kind": item["kind"],
        "title": item["title"][:500],
        "text": item["text"],
        "url": item["url"],
    }
    if item.get("posted_at") is not None:
        fields["posted_at"] = item["posted_at"]
    state = summary_state(item["text"], min_chars)
    notice = await session.scalar(select(LmsNotice).where(LmsNotice.message_id == message.id))
    if notice is None:
        notice = LmsNotice(message_id=message.id, summary_state=state, **fields)
        await record(notice)
        return notice.id if state == "pending" else None
    before = snapshot(notice)
    stale = notice.summary_state == "done" and notice.summary_hash != _text_hash(item["text"])
    if notice.text != item["text"] or stale:
        fields |= {
            "summary": None,
            "summary_hash": None,
            "summary_state": state,
            "summary_attempts": 0,
        }
    elif (
        notice.summary_state == "failed"
        and state == "pending"
        and notice.summary_attempts < MAX_SUMMARY_ATTEMPTS
    ):
        fields["summary_state"] = "pending"
    for key, value in fields.items():
        setattr(notice, key, value)
    await session.flush()
    after = snapshot(notice)
    diff = {k for k in after if after[k] != before[k] and k != "updated_at"}
    if diff:
        _log(
            session,
            notice,
            "updated",
            "system:lms",
            before={k: before[k] for k in diff},
            after={k: after[k] for k in diff},
        )
        changes.append(("object.updated", notice, after))
    # Back in the queue when it newly waits (failed → pending) or its text changed.
    requeue = notice.summary_state == "pending" and ("summary_state" in diff or "text" in diff)
    return notice.id if requeue else None


async def lms_source(session: AsyncSession, external_id: str) -> SourceLink | None:
    return await session.scalar(
        select(SourceLink).where(
            SourceLink.source == "learningx", SourceLink.external_id == external_id
        )
    )


LMS_CLEAN_NAMES = "lms_clean_course_names"


async def lms_clean_names(session: AsyncSession) -> bool:
    return await get_setting(session, LMS_CLEAN_NAMES) is not False


def _legacy_lms_name(original: str, channel_key: str) -> str:
    # A suffix keeps same-name courses and accounts distinct without taking over an
    # existing user-created channel.
    return f"{original[:70]} · LMS {channel_key[:8]}"


def _lms_name_candidates(original: str, channel_key: str, clean: bool) -> list[str]:
    names: list[str] = []
    if clean:
        title, section = clean_course_name(original)
        names.append(title[:100])
        if section:
            names.append(f"{title[:80]} ({section})")
    return [*names, _legacy_lms_name(original, channel_key)]


def _is_automatic_lms_name(name: str, original: str, channel_key: str) -> bool:
    """True when Argos picked this name, under either setting; user renames stay."""
    legacy = re.escape(_legacy_lms_name(original, channel_key))
    return bool(re.fullmatch(rf"{legacy}( \(\d+\))?", name)) or name in _lms_name_candidates(
        original, channel_key, clean=True
    )


async def _lms_channel_name(
    session: AsyncSession, original: str, channel_key: str, clean: bool, own_id: str | None
) -> str:
    async def taken(name: str) -> bool:
        query = select(Channel.id).where(Channel.name == name)
        if own_id is not None:
            query = query.where(Channel.id != own_id)
        return await session.scalar(query) is not None

    candidates = _lms_name_candidates(original, channel_key, clean)
    for name in candidates:
        if not await taken(name):
            return name
    index = 2
    while await taken(f"{candidates[-1]} ({index})"):
        index += 1
    return f"{candidates[-1]} ({index})"


async def _rename_lms_channel(
    session: AsyncSession, channel: Channel, link: SourceLink, original: str, clean: bool
) -> dict[str, Any] | None:
    """Follow the course name and setting unless the user renamed the channel. Logs in
    the caller's transaction and returns the snapshot to publish after commit."""
    automatic = _is_automatic_lms_name(channel.name, link.container_name or "", link.uid or "")
    link.container_name = original
    if not automatic:
        return None
    name = await _lms_channel_name(session, original, link.uid or "", clean, channel.id)
    if name == channel.name:
        return None
    before = snapshot(channel)
    channel.name = name
    await session.flush()
    after = snapshot(channel)
    _log(
        session,
        channel,
        "updated",
        "system:lms",
        before={"name": before["name"]},
        after={"name": name},
    )
    return after


async def _lms_twin(session: AsyncSession, original: str) -> Channel | None:
    """The user's own course channel for this LMS course: the only course channel named
    like the course (tidied) that no LMS course is linked to yet."""
    title = clean_course_name(original)[0][:100]
    linked = select(SourceLink.object_id).where(
        SourceLink.source == "learningx", SourceLink.object_type == "channel"
    )
    found = (
        await session.scalars(
            select(Channel)
            .where(
                Channel.kind == ChannelKind.COURSE,
                Channel.name == title,
                Channel.id.not_in(linked),
            )
            .limit(2)
        )
    ).all()
    return found[0] if len(found) == 1 else None


async def _merge_lms_channel(
    session: AsyncSession,
    source: Channel,
    target: Channel,
    changes: list[tuple[str, Record, dict[str, Any]]],
) -> None:
    """Moves everything in an LMS-made channel into the user's channel for the same
    course, then deletes the LMS one. The user's channel keeps its name and area."""
    actor = "system:lms"
    for model in (Message, Task, Event):
        rows = (await session.scalars(select(model).where(model.channel_id == source.id))).all()
        for obj in rows:
            obj.channel_id = target.id
            await session.flush()
            fields = snapshot(obj)
            if not isinstance(obj, Message):  # messages move silently; there can be many
                _log(
                    session,
                    obj,
                    "updated",
                    actor,
                    before={"channel_id": source.id},
                    after={"channel_id": target.id},
                )
            changes.append(("object.updated", obj, fields))
    for model in (InboxItem, NoteRef, Approval, AgentRun, Debate, DmSession, Notification):
        await session.execute(
            update(model).where(model.channel_id == source.id).values(channel_id=target.id)
        )
    before = snapshot(source)
    _log(session, source, "deleted", actor, before=before, after={"merged_into": target.id})
    await session.delete(source)
    await session.flush()
    changes.append(("object.deleted", source, before))
    changes.append(("object.updated", target, snapshot(target)))


LMS_INBOX = "알림·메시지"  # the LMS channel for notices that belong to no course


async def lms_merge_targets(session: AsyncSession) -> Sequence[Channel]:
    """Course channels no LMS course is linked to: where an LMS course can merge into."""
    linked = select(SourceLink.object_id).where(
        SourceLink.source == "learningx", SourceLink.object_type == "channel"
    )
    return (
        await session.scalars(
            select(Channel)
            .where(Channel.kind == ChannelKind.COURSE, Channel.id.not_in(linked))
            .order_by(Channel.name)
        )
    ).all()


async def merge_lms_channel(
    session: AsyncSession, source_id: str, target_id: str, actor: str
) -> Channel:
    """The user's choice (settings, or an approved suggestion): the LMS course in
    `source_id` continues in their own course channel `target_id`."""
    link = await session.scalar(
        select(SourceLink).where(
            SourceLink.source == "learningx",
            SourceLink.object_type == "channel",
            SourceLink.object_id == source_id,
        )
    )
    source = await get_channel(session, source_id)
    target = await get_channel(session, target_id)
    if link is None or link.container_name == LMS_INBOX:
        raise InvalidError("LMS 과목 채널만 합칠 수 있어요")
    if target.id not in {c.id for c in await lms_merge_targets(session)}:
        raise ConflictError("이미 LMS 과목과 연결된 채널이거나 과목 채널이 아니에요")
    changes: list[tuple[str, Record, dict[str, Any]]] = []
    await _merge_lms_channel(session, source, target, changes)
    link.object_id = target.id
    _log(
        session,
        target,
        "updated",
        actor,
        after={"merged_from": source_id, "lms_course": link.container_name},
    )
    await session.commit()
    for type_, obj, fields in changes:
        await _publish(type_, obj, fields)
    return target


async def request_lms_merge(
    session: AsyncSession, source: Channel, target: Channel, reason: str | None = None
) -> Approval:
    """A suggested merge as an approval card in the LMS course's feed."""
    actor = "system:lms"
    approval = await _create(
        session,
        Approval(
            requested_by=actor,
            channel_id=source.id,
            action="merge_channels",
            payload_json={
                "source_channel_id": source.id,
                "target_channel_id": target.id,
                "title": f"{source.name} → {target.name}",
            },
            summary=f"같은 과목 채널 합치기: {source.name} → {target.name}",
            reason=reason,
        ),
        actor,
    )
    await create_message(
        session,
        channel_id=source.id,
        body=(
            f"LMS 과목 '{source.name}'이(가) 직접 만든 채널 '{target.name}'과(와) "
            "같은 과목 같아요. 합치면 이 채널의 내용이 그쪽으로 옮겨지고 이 채널은 사라져요."
        ),
        author_type=AuthorType.SYSTEM,
        ref=approval,
        actor=actor,
    )
    return approval


async def set_lms_clean_names(session: AsyncSession, enabled: bool, actor: str) -> None:
    """Save the setting and rename every channel Argos named, in one transaction."""
    row = await session.scalar(select(AppSetting).where(AppSetting.key == LMS_CLEAN_NAMES))
    if row is None:
        session.add(AppSetting(key=LMS_CLEAN_NAMES, value=enabled))
    else:
        row.value = enabled
    changes: list[tuple[Channel, dict[str, Any]]] = []
    for link, channel in await lms_channels(session):
        if renamed := await _rename_lms_channel(
            session, channel, link, link.container_name or "", enabled
        ):
            changes.append((channel, renamed))
    await session.commit()
    for channel, fields in changes:
        await _publish("object.updated", channel, fields)


async def lms_channels(session: AsyncSession) -> list[tuple[SourceLink, Channel]]:
    rows = await session.execute(
        select(SourceLink, Channel)
        .join(Channel, Channel.id == SourceLink.object_id)
        .where(SourceLink.source == "learningx", SourceLink.object_type == "channel")
        .order_by(Channel.name)
    )
    return [(link, channel) for link, channel in rows.tuples()]


async def import_lms(
    session: AsyncSession,
    *,
    account_id: str,
    courses: Sequence[dict[str, Any]],
    items: Sequence[dict[str, Any]],
    summary_min_chars: int = 0,
    origin: str = "https://lms.korea.ac.kr",
) -> dict[str, Any]:
    """Commit an LMS batch once; absent items never mean remote deletion.

    Remote edits refresh titles, descriptions and dates, preserving local task status
    and ordering. LMS bodies are plain text, not executable HTML or Markdown.
    Notices of at least `summary_min_chars` (0: none) come back under "summarize".
    """
    actor = "system:lms"
    now = utcnow()
    counts = {"created": 0, "updated": 0, "unchanged": 0}
    summarize: list[str] = []
    changes: list[tuple[str, Record, dict[str, Any]]] = []

    async def record(obj: Record) -> None:
        session.add(obj)
        await session.flush()
        fields = snapshot(obj)
        _log(session, obj, "created", actor, after=fields)
        changes.append(("object.created", obj, fields))

    def key(kind: str, course: str | None, external_id: str) -> str:
        return lms_key(account_id, kind, course, external_id)

    async def link_for(external_id: str) -> SourceLink | None:
        return await lms_source(session, external_id)

    area = await session.scalar(select(Area).where(Area.name == "LearningX"))
    if area is None:
        area = Area(name="LearningX", sort_order=100)
        await record(area)
    channel_ids: dict[str | None, str] = {}
    channel_courses: list[dict[str, Any]] = [*courses, {"id": None, "name": LMS_INBOX}]
    clean = await lms_clean_names(session)
    for course in channel_courses:
        course_id = course["id"]
        channel_key = key("channel", course_id, "")
        link = await link_for(channel_key)
        channel = await session.get(Channel, link.object_id) if link else None
        # A course channel the user made before connecting the LMS becomes the LMS one.
        twin = await _lms_twin(session, course["name"]) if course_id is not None else None
        if twin is not None:
            if channel is not None:
                await _merge_lms_channel(session, channel, twin, changes)
            channel = twin
            if link is None:
                link = SourceLink(
                    source="learningx",
                    external_id=channel_key,
                    object_type="channel",
                    object_id=channel.id,
                    container=origin,
                    container_name=course["name"],
                    uid=channel_key,
                    last_synced_at=now,
                )
                session.add(link)
            else:
                link.object_id = channel.id
        if channel is None:
            name = await _lms_channel_name(session, course["name"], channel_key, clean, None)
            channel = Channel(name=name, kind=ChannelKind.COURSE, area_id=area.id)
            await record(channel)
            if link is None:
                link = SourceLink(
                    source="learningx",
                    external_id=channel_key,
                    object_type="channel",
                    object_id=channel.id,
                    container=origin,
                    container_name=course["name"],
                    uid=channel_key,
                    last_synced_at=now,
                )
                session.add(link)
            else:
                link.object_id = channel.id
        else:
            assert link is not None
            if renamed := await _rename_lms_channel(session, channel, link, course["name"], clean):
                changes.append(("object.updated", channel, renamed))
        channel_ids[course_id] = channel.id

    for item in items:
        external_id = key(item["kind"], item["course_id"], item["id"])
        content_hash = lms_hash(item)
        link = await link_for(external_id)
        model = Task if item["kind"] == "assignment" else Message
        obj = await session.get(model, link.object_id) if link else None
        body = lms_body(item["title"], item["text"], item["url"])
        fields: dict[str, Any] = (
            {"title": item["title"], "description": body, "due_at": item["due_at"]}
            if model is Task
            else {"body": body}
        )
        if obj is None:
            if model is Task:
                obj = Task(
                    channel_id=channel_ids[item["course_id"]],
                    status=TaskStatus.TODO,
                    position=await _end_position(session, TaskStatus.TODO),
                    **fields,
                )
            else:
                obj = Message(
                    channel_id=channel_ids[item["course_id"]],
                    author_type=AuthorType.SYSTEM,
                    **fields,
                )
            await record(obj)
            counts["created"] += 1
            if link is None:
                link = SourceLink(
                    source="learningx",
                    external_id=external_id,
                    object_type=obj.__tablename__,
                    object_id=obj.id,
                    container=item["url"],
                    container_name=item["title"][:200],
                    uid=external_id,
                )
                session.add(link)
            else:
                link.object_id = obj.id
        elif link is not None and link.content_hash != content_hash:
            before = snapshot(obj)
            for field, value in fields.items():
                setattr(obj, field, value)
            await session.flush()
            after = snapshot(obj)
            _log(session, obj, "updated", actor, before=before, after=after)
            changes.append(("object.updated", obj, after))
            counts["updated"] += 1
        else:
            counts["unchanged"] += 1
        assert link is not None
        link.content_hash = content_hash
        link.last_synced_at = now
        link.local_updated_at = obj.updated_at
        link.container = item["url"]
        # The feed is ordered by creation time: LMS cards sit where the LMS posted them,
        # also those imported before (or all at once by a first sync).
        posted = _lms_posted(item.get("posted_at"), now)
        if isinstance(obj, Message) and posted is not None and obj.created_at != posted:
            obj.created_at = posted
            await session.flush()
            if not any(entry[1] is obj for entry in changes):
                changes.append(("object.updated", obj, snapshot(obj)))
        if isinstance(obj, Message) and (
            notice_id := await _sync_lms_notice(
                session, obj, item, summary_min_chars, changes, record
            )
        ):
            summarize.append(notice_id)
    await _drop_stream_copies(session, changes)
    # Bookkeeping belongs to this same transaction, including the last successful sync.
    setting = await session.scalar(select(AppSetting).where(AppSetting.key == "lms_last_sync"))
    if setting is None:
        session.add(AppSetting(key="lms_last_sync", value=now.isoformat()))
    else:
        setting.value = now.isoformat()
    await session.commit()
    for type_, obj, fields in changes:
        await _publish(type_, obj, fields)
    return {**counts, "summarize": summarize}


async def _drop_stream_copies(
    session: AsyncSession, changes: list[tuple[str, Record, dict[str, Any]]]
) -> None:
    """Removes activity-stream cards that repeat an announcement or message of the same
    channel (imported before the stream's copies were skipped)."""
    original, copy = aliased(LmsNotice), aliased(LmsNotice)
    original_message, copy_message = aliased(Message), aliased(Message)
    repeats = (
        select(original.id)
        .join(original_message, original_message.id == original.message_id)
        .where(
            original.kind.in_(("announcement", "conversation")),
            original.title == copy.title,
            original_message.channel_id == copy_message.channel_id,
        )
        .exists()
    )
    rows = await session.execute(
        select(copy, copy_message)
        .join(copy_message, copy_message.id == copy.message_id)
        .where(copy.kind == "activity", repeats)
    )
    for notice, message in rows.tuples():
        links = await session.scalars(
            select(SourceLink).where(
                SourceLink.source == "learningx", SourceLink.object_id == message.id
            )
        )
        for link in links:
            await session.delete(link)
        before = snapshot(message)
        _log(session, message, "deleted", "system:lms", before=before)
        await session.delete(notice)
        await session.delete(message)
        changes.append(("object.deleted", message, before))
    await session.flush()


def _lms_posted(value: Any, now: datetime) -> datetime | None:
    """When the LMS posted an item, never later than now (a clock skew must not put a
    card above messages still to come)."""
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    if not isinstance(value, datetime) or value.tzinfo is None:
        return None
    return min(value.astimezone(UTC), now)


async def lms_material_needed(
    session: AsyncSession, account_id: str, item: dict[str, Any], directory: Path
) -> bool:
    link = await lms_source(
        session, lms_key(account_id, "material-file", item["course_id"], item["id"])
    )
    if link is None or link.content_hash != lms_hash(item["file"]):
        return True
    attachment = await session.get(Attachment, link.object_id)
    return attachment is None or not await asyncio.to_thread((directory / link.object_id).is_file)


async def import_lms_material(
    session: AsyncSession,
    account_id: str,
    item: dict[str, Any],
    source: BinaryIO,
    directory: Path,
    limit: int,
) -> dict[str, int]:
    """Attach bytes to the already imported material, atomically replacing old bytes.

    URLs with temporary download credentials are never persisted. A stale upload
    cannot overwrite a newer module snapshot. Failed uploads leave no file or row.
    """
    item_link = await lms_source(
        session, lms_key(account_id, "material", item["course_id"], item["id"])
    )
    message = await session.get(Message, item_link.object_id) if item_link else None
    if message is None or item_link is None or item_link.content_hash != lms_hash(item):
        raise ConflictError("학습자료 목록을 먼저 다시 수집해 주세요")
    if not await lms_material_needed(session, account_id, item, directory):
        return {"created": 0, "updated": 0, "unchanged": 1}
    external_id = lms_key(account_id, "material-file", item["course_id"], item["id"])
    link = await lms_source(session, external_id)
    previous = await session.get(Attachment, link.object_id) if link else None
    attachment_id = new_id()
    path = directory / attachment_id
    try:
        stored = await asyncio.to_thread(
            attachments.save_upload, source, item["file"]["name"], path, limit
        )
        if stored.size != item["file"]["size"]:
            raise InvalidError("학습자료 파일 크기가 목록과 달라요. 다시 수집해 주세요")

        # Login/error documents must never be stored as a successful PDF/office file.
        def read_head() -> bytes:
            with path.open("rb") as stream:
                return stream.read(512)

        head = await asyncio.to_thread(read_head)
        if head.lstrip().lower().startswith((b"<!doctype html", b"<html")):
            raise InvalidError("학습자료 대신 로그인 페이지가 반환됐어요")
        attachment = Attachment(id=attachment_id, message_id=message.id, **asdict(stored))
        session.add(attachment)
        await session.flush()
        _log(session, attachment, "created", "system:lms", after=snapshot(attachment))
        if link is None:
            link = SourceLink(
                source="learningx",
                external_id=external_id,
                uid=external_id,
                object_type="attachment",
                object_id=attachment.id,
                container=item["url"],
                container_name=stored.name,
            )
            session.add(link)
        else:
            link.object_id = attachment.id
        link.content_hash = lms_hash(item["file"])
        link.last_synced_at = utcnow()
        if previous is not None:
            _log(session, previous, "deleted", "system:lms", before=snapshot(previous))
            await session.delete(previous)
        await session.commit()
    except attachments.TooLarge as exc:
        await session.rollback()
        await asyncio.to_thread(path.unlink, missing_ok=True)
        raise TooLargeError(f"{exc.limit // (1024 * 1024)}MB까지 저장할 수 있어요") from exc
    except BaseException:
        await session.rollback()
        await asyncio.to_thread(path.unlink, missing_ok=True)
        raise
    if previous is not None:
        await asyncio.to_thread((directory / previous.id).unlink, missing_ok=True)
    await _publish("object.updated", message, snapshot(message))
    return {"created": int(previous is None), "updated": int(previous is not None), "unchanged": 0}


# --- activity -----------------------------------------------------------------


async def list_activity(session: AsyncSession, object_id: str) -> Sequence[ActivityLog]:
    query = (
        select(ActivityLog)
        .where(ActivityLog.object_id == object_id)
        .order_by(ActivityLog.created_at, ActivityLog.id)
    )
    return (await session.scalars(query)).all()


# --- channels -----------------------------------------------------------------


async def list_areas(session: AsyncSession) -> Sequence[Area]:
    return (await session.scalars(select(Area).order_by(Area.sort_order, Area.name))).all()


async def list_channels(session: AsyncSession) -> Sequence[Channel]:
    query = select(Channel).order_by(Channel.sort_order, Channel.name)
    return (await session.scalars(query)).all()


async def get_channel(session: AsyncSession, channel_id: str) -> Channel:
    return await _get(session, Channel, channel_id)


async def _check_unique_name(
    session: AsyncSession, model: type[Area] | type[Channel], name: str, own_id: str | None = None
) -> None:
    existing = await session.scalar(select(model.id).where(model.name == name))
    if existing is not None and existing != own_id:
        raise ConflictError(f"{model.__tablename__} named {name!r} already exists")


async def create_area(
    session: AsyncSession, *, name: str, actor: str, icon: str | None = None
) -> Area:
    await _check_unique_name(session, Area, name)
    order = (await session.scalar(select(func.max(Area.sort_order)))) or 0
    return await _create(session, Area(name=name, icon=icon, sort_order=order + 1), actor)


async def update_area(
    session: AsyncSession, area_id: str, changes: dict[str, Any], actor: str
) -> Area:
    area = await _get(session, Area, area_id)
    if "name" in changes:
        await _check_unique_name(session, Area, changes["name"], area.id)
    return await _update(session, area, changes, actor)


async def delete_area(session: AsyncSession, area_id: str, actor: str) -> None:
    area = await _get(session, Area, area_id)
    # The area is only a grouping. Its channels remain available without an area.
    await _delete(session, area, actor)


async def create_channel(
    session: AsyncSession,
    *,
    name: str,
    area_id: str,
    actor: str,
    kind: ChannelKind = ChannelKind.COURSE,
    vault_path: str | None = None,
) -> Channel:
    if kind in (ChannelKind.SYSTEM, ChannelKind.PERSONAL):
        raise InvalidError(f"{kind} channels are built in and cannot be created")
    await _get(session, Area, area_id)
    await _check_unique_name(session, Channel, name)
    order = await session.scalar(
        select(func.max(Channel.sort_order)).where(Channel.area_id == area_id)
    )
    channel = Channel(
        name=name,
        area_id=area_id,
        kind=kind,
        vault_path=vault_path,
        sort_order=(order or 0) + 1,
    )
    return await _create(session, channel, actor)


async def update_channel(
    session: AsyncSession, channel_id: str, changes: dict[str, Any], actor: str
) -> Channel:
    channel = await get_channel(session, channel_id)
    # #today is the main chat (v0.3): its permission mode is the one thing a user sets.
    if channel.kind == ChannelKind.SYSTEM and set(changes) - {"permission_mode"}:
        raise InvalidError("system channels cannot be changed")
    if changes.get("kind") in (ChannelKind.SYSTEM, ChannelKind.PERSONAL) or (
        channel.kind == ChannelKind.PERSONAL and changes.get("kind", channel.kind) != channel.kind
    ):
        raise InvalidError("built-in channel kinds cannot be changed")
    if "name" in changes:
        await _check_unique_name(session, Channel, changes["name"], channel.id)
    if changes.get("area_id") is not None:
        await _get(session, Area, changes["area_id"])
    return await _update(session, channel, changes, actor)


async def channel_sessions(
    session: AsyncSession, channel_id: str, limit: int = 30
) -> list[dict[str, Any]]:
    """Conversations in a channel for the sidebar's session tree (v0.2): top-level
    messages stuck to an agent or with replies, most recently active first."""
    await get_channel(session, channel_id)
    replies = (
        select(
            Message.thread_root_id.label("root_id"),
            func.count().label("reply_count"),
            func.max(Message.created_at).label("last_at"),
        )
        .where(Message.channel_id == channel_id, Message.thread_root_id.is_not(None))
        .group_by(Message.thread_root_id)
        .subquery()
    )
    rows = (
        await session.execute(
            select(Message, replies.c.reply_count, replies.c.last_at)
            .outerjoin(replies, replies.c.root_id == Message.id)
            .where(
                Message.channel_id == channel_id,
                Message.thread_root_id.is_(None),
                Message.sticky_agent_id.is_not(None) | replies.c.root_id.is_not(None),
            )
            .order_by(func.coalesce(replies.c.last_at, Message.created_at).desc())
            .limit(limit)
        )
    ).all()
    roots = [r[0].id for r in rows]
    active = set(
        (
            await session.scalars(
                select(AgentRun.thread_root_id).where(
                    AgentRun.thread_root_id.in_(roots),
                    AgentRun.status.in_([RunStatus.RUNNING, RunStatus.QUEUED]),
                )
            )
        ).all()
    )
    last_bodies: dict[str, str] = {}
    if roots:
        newest = (
            select(Message.thread_root_id, func.max(Message.created_at).label("at"))
            .where(Message.thread_root_id.in_(roots), Message.body != "")
            .group_by(Message.thread_root_id)
            .subquery()
        )
        for root_id, body in (
            await session.execute(
                select(Message.thread_root_id, Message.body).join(
                    newest,
                    (newest.c.thread_root_id == Message.thread_root_id)
                    & (newest.c.at == Message.created_at),
                )
            )
        ).all():
            if root_id is not None:
                last_bodies[root_id] = body
    out: list[dict[str, Any]] = []
    for root, count, last_at in rows:
        first_line = next((line for line in root.body.splitlines() if line.strip()), "")
        last: str = last_bodies.get(root.id) or root.body or ""
        out.append(
            {
                "root_message_id": root.id,
                "title": first_line.strip()[:80] or "(첨부)",
                "preview": " ".join(last.split())[:120],
                "agent_id": root.sticky_agent_id,
                "coding": root.coding,
                "reply_count": count or 0,
                "updated_at": last_at.replace(tzinfo=UTC) if last_at else root.created_at,
                "active": root.id in active,
            }
        )
    return out


async def unread_counts(session: AsyncSession) -> dict[str, int]:
    """Messages the user has not seen per channel (PLAN Phase 16b): anything not
    written by the user after the channel's read mark. An agent answer counts when its
    run finishes (the reply row exists from the start and fills in as it streams)."""
    read = func.coalesce(ChannelRead.read_at, Channel.created_at)
    plain = Message.run_id.is_(None) & (Message.created_at > read)
    answered = (
        Message.run_id.is_not(None)
        & AgentRun.status.not_in([RunStatus.QUEUED, RunStatus.RUNNING])
        & (AgentRun.finished_at > read)
    )
    rows = await session.execute(
        select(Message.channel_id, func.count())
        .join(Channel, Channel.id == Message.channel_id)
        .outerjoin(ChannelRead, ChannelRead.channel_id == Channel.id)
        .outerjoin(AgentRun, AgentRun.id == Message.run_id)
        .where(
            Channel.kind != ChannelKind.SYSTEM,
            Message.author_type != AuthorType.USER,
            plain | answered,
        )
        .group_by(Message.channel_id)
    )
    return {channel_id: count for channel_id, count in rows.tuples()}


async def mark_channel_read(session: AsyncSession, channel_id: str) -> None:
    """Bookkeeping like a read receipt: no activity log, one event so other open
    screens (the phone) clear the mark too."""
    await get_channel(session, channel_id)
    row = await session.get(ChannelRead, channel_id)
    now = utcnow()
    if row is None:
        session.add(ChannelRead(channel_id=channel_id, read_at=now))
    else:
        row.read_at = now
    await session.commit()
    await hub.publish(
        "object.updated",
        {
            "object_type": "channel_read",
            "id": channel_id,
            "object": {"channel_id": channel_id, "read_at": now.isoformat()},
        },
    )


async def reorder_channels(session: AsyncSession, ids: Sequence[str], actor: str) -> None:
    """Sidebar drag and drop: `ids` take the slots they already hold, in the given
    order, and every course/project channel is renumbered 1..n so the order survives
    restarts even where older rows shared a sort_order. Kind and area stay as they are."""
    rows = [
        c
        for c in await list_channels(session)
        if c.kind in (ChannelKind.COURSE, ChannelKind.PROJECT)
    ]
    by_id = {c.id: c for c in rows}
    if len(set(ids)) != len(ids) or any(i not in by_id for i in ids):
        raise InvalidError("과목·프로젝트 채널만 순서를 바꿀 수 있어요")
    moved = iter(by_id[i] for i in ids)
    wanted = set(ids)
    ordered = [next(moved) if c.id in wanted else c for c in rows]
    changed: list[tuple[Channel, dict[str, Any]]] = []
    for index, channel in enumerate(ordered, start=1):
        if channel.sort_order == index:
            continue
        before = channel.sort_order
        channel.sort_order = index
        await session.flush()
        after = snapshot(channel)
        _log(
            session,
            channel,
            "updated",
            actor,
            before={"sort_order": before},
            after={"sort_order": index},
        )
        changed.append((channel, after))
    await session.commit()
    for channel, after in changed:
        await _publish("object.updated", channel, after)


async def delete_channel(
    session: AsyncSession,
    channel_id: str,
    actor: str,
    *,
    force: bool = False,
    attachments_dir: Path | None = None,
) -> None:
    """Refuses while the channel still holds tasks or events unless `force`; forced
    deletes log each contained object so nothing disappears without a trace."""
    channel = await get_channel(session, channel_id)
    if channel.kind in (ChannelKind.SYSTEM, ChannelKind.PERSONAL):
        raise InvalidError("built-in channels cannot be deleted")
    tasks = (await session.scalars(select(Task).where(Task.channel_id == channel.id))).all()
    events = (await session.scalars(select(Event).where(Event.channel_id == channel.id))).all()
    if (tasks or events) and not force:
        raise ConflictError(
            f"channel has {len(tasks)} task(s) and {len(events)} event(s); pass force to delete"
        )
    for obj in [*tasks, *events]:
        await _delete(session, obj, actor)
    # Attachment rows go with the messages (FK cascade); their files go here.
    files = (
        await session.scalars(
            select(Attachment.id)
            .join(Message, Attachment.message_id == Message.id)
            .where(Message.channel_id == channel.id)
        )
    ).all()
    await _delete(session, channel, actor)
    if attachments_dir is not None:
        await asyncio.to_thread(_remove_files, attachments_dir, list(files))


# --- tasks --------------------------------------------------------------------


# Card order is one sequence per status across all channels, so the combined board in
# "내 공간" and each channel's board (a subsequence) agree.
async def _column(session: AsyncSession, status: TaskStatus) -> list[Task]:
    query = select(Task).where(Task.status == status).order_by(Task.position, Task.id)
    return list((await session.scalars(query)).all())


async def _end_position(session: AsyncSession, status: TaskStatus) -> float:
    query = select(func.max(Task.position)).where(Task.status == status)
    last = (await session.execute(query)).scalar_one_or_none()
    return (last or 0.0) + POSITION_STEP


async def list_tasks(
    session: AsyncSession, channel_id: str | None = None, status: TaskStatus | None = None
) -> Sequence[Task]:
    query = select(Task).order_by(Task.status, Task.position, Task.id)
    if channel_id is not None:
        query = query.where(Task.channel_id == channel_id)
    if status is not None:
        query = query.where(Task.status == status)
    return (await session.scalars(query)).all()


async def get_task(session: AsyncSession, task_id: str) -> Task:
    return await _get(session, Task, task_id)


async def create_task(
    session: AsyncSession,
    *,
    channel_id: str,
    title: str,
    actor: str,
    description: str | None = None,
    status: TaskStatus = TaskStatus.TODO,
    due_at: datetime | None = None,
    priority: int | None = None,
) -> Task:
    channel_id = await _personal_destination(session, channel_id)
    task = Task(
        channel_id=channel_id,
        title=title,
        description=description,
        status=status,
        position=await _end_position(session, status),
        due_at=due_at,
        priority=priority,
    )
    return await _create(session, task, actor)


async def update_task(
    session: AsyncSession, task_id: str, changes: dict[str, Any], actor: str
) -> Task:
    """Field edits. A status change appends the card to the end of its new column; use
    move_task to place it precisely. A channel change keeps its place."""
    task = await get_task(session, task_id)
    if "channel_id" in changes:
        changes = {
            **changes,
            "channel_id": await _personal_destination(session, changes["channel_id"]),
        }
    new_status = changes.get("status", task.status)
    if new_status != task.status:
        changes = {**changes, "position": await _end_position(session, new_status)}
    return await _update(session, task, changes, actor)


async def update_tasks(
    session: AsyncSession, changes: Sequence[tuple[str, dict[str, Any]]], actor: str
) -> None:
    """Edits of several tasks (status, due date, title) in one commit: all or none. Tasks
    whose status changes go to the end of their new column, in the order given."""
    ends: dict[TaskStatus, float] = {}
    updates: list[tuple[Record, dict[str, Any]]] = []
    for task_id, change in changes:
        if "channel_id" in change:
            raise InvalidError("update_tasks does not move tasks between channels")
        task = await get_task(session, task_id)
        status = change.get("status", task.status)
        if status != task.status:
            end = ends[status] if status in ends else await _end_position(session, status)
            change = {**change, "position": end}
            ends[status] = end + POSITION_STEP
        updates.append((task, change))
    if updates:
        await _update_all(session, updates, actor)


async def move_task(
    session: AsyncSession,
    task_id: str,
    *,
    status: TaskStatus,
    actor: str,
    after_id: str | None = None,
    before_id: str | None = None,
) -> Task:
    """Place a card in `status` right below `after_id` or right above `before_id`
    (neither: end of column). Position is the midpoint of its neighbours; when the gap
    gets too narrow the column is renumbered first."""
    if after_id is not None and before_id is not None:
        raise InvalidError("give after_id or before_id, not both")
    task = await get_task(session, task_id)
    column = [t for t in await _column(session, status) if t.id != task.id]
    ids = [t.id for t in column]
    anchor = after_id or before_id
    if anchor is not None and anchor not in ids:
        raise InvalidError(f"anchor task {anchor} is not in column {status}")
    if after_id is not None:
        index = ids.index(after_id) + 1
    elif before_id is not None:
        index = ids.index(before_id)
    else:
        index = len(column)

    def neighbours() -> tuple[float | None, float | None]:
        prev = column[index - 1].position if index > 0 else None
        nxt = column[index].position if index < len(column) else None
        return prev, nxt

    prev, nxt = neighbours()
    if prev is not None and nxt is not None and nxt - prev <= MIN_POSITION_GAP:
        for i, t in enumerate(column, start=1):
            t.position = i * POSITION_STEP
        prev, nxt = neighbours()

    if nxt is None:
        position = (prev or 0.0) + POSITION_STEP
    elif prev is None:
        position = nxt - POSITION_STEP
    else:
        position = (prev + nxt) / 2

    return await _update(
        session, task, {"status": status, "position": position}, actor, action="moved"
    )


TaskSortBy = Literal["manual", "due_at", "priority"]
SortDirection = Literal["asc", "desc"]


def _sort_column(tasks: list[Task], by: TaskSortBy, direction: SortDirection) -> list[Task]:
    """Order one column's tasks: manual uses oldest-created first; due_at and priority
    always place unset cards last regardless of direction."""
    if by == "manual":
        return sorted(tasks, key=lambda t: (t.created_at, t.id))
    if by == "due_at":
        with_due = [t for t in tasks if t.due_at is not None]
        without_due = [t for t in tasks if t.due_at is None]
        with_due.sort(
            key=lambda t: (
                t.due_at.timestamp() if direction == "asc" else -t.due_at.timestamp(),  # type: ignore[union-attr]
                t.created_at,
                t.id,
            )
        )
        without_due.sort(key=lambda t: (t.created_at, t.id))
        return with_due + without_due
    with_prio = [t for t in tasks if t.priority is not None]
    without_prio = [t for t in tasks if t.priority is None]
    with_prio.sort(
        key=lambda t: (
            t.priority if direction == "asc" else -t.priority,  # type: ignore[operator]
            t.created_at,
            t.id,
        )
    )
    without_prio.sort(key=lambda t: (t.created_at, t.id))
    return with_prio + without_prio


async def reorder_tasks(
    session: AsyncSession,
    *,
    by: TaskSortBy,
    direction: SortDirection = "asc",
    actor: str,
    channel_id: str | None = None,
) -> Sequence[Task]:
    """Persist a board-wide sort by rewriting task positions per status column."""
    changed: list[Task] = []

    def assign(task: Task, pos: float) -> None:
        if task.position == pos:
            return
        old = task.position
        task.position = pos
        _log(session, task, "moved", actor, before={"position": old}, after={"position": pos})
        changed.append(task)

    for status in TaskStatus:
        column = await _column(session, status)
        if not column:
            continue
        if channel_id is not None:
            targets = [t for t in column if t.channel_id == channel_id]
            if len(targets) <= 1:
                continue
            # Ensure strictly increasing slots before swapping positions within the channel.
            if any(targets[i].position >= targets[i + 1].position for i in range(len(targets) - 1)):
                for i, t in enumerate(column, start=1):
                    t.position = i * POSITION_STEP
            slots = [t.position for t in targets]
            for t, slot in zip(_sort_column(targets, by, direction), slots, strict=True):
                assign(t, slot)
        else:
            for i, t in enumerate(_sort_column(column, by, direction), start=1):
                assign(t, i * POSITION_STEP)
    if changed:
        await session.commit()
        for t in changed:
            await _publish("object.updated", t, snapshot(t))
    return await list_tasks(session, channel_id=channel_id)


async def delete_task(session: AsyncSession, task_id: str, actor: str) -> None:
    await _delete(session, await get_task(session, task_id), actor)


# --- events -------------------------------------------------------------------


EVENT_TIME_FIELDS = ("starts_at", "ends_at", "start_date", "end_date")


def _check_event_times(
    starts_at: datetime | None,
    ends_at: datetime | None,
    start_date: date | None,
    end_date: date | None,
) -> dict[str, Any]:
    """Validates one of the two event shapes and returns the normalized time fields
    (an all-day event without end_date lasts one day)."""
    if starts_at is not None:
        if start_date is not None or end_date is not None:
            raise InvalidError("timed event cannot have start_date/end_date")
        if ends_at is not None and ends_at < starts_at:
            raise InvalidError("ends_at is before starts_at")
    elif start_date is not None:
        if ends_at is not None:
            raise InvalidError("all-day event cannot have ends_at")
        end_date = end_date or start_date + timedelta(days=1)
        if end_date <= start_date:
            raise InvalidError("end_date must be after start_date (end is exclusive)")
    else:
        raise InvalidError("event needs either starts_at (timed) or start_date (all-day)")
    return {
        "starts_at": starts_at,
        "ends_at": ends_at,
        "start_date": start_date,
        "end_date": end_date,
    }


async def get_event(session: AsyncSession, event_id: str) -> Event:
    return await _get(session, Event, event_id)


async def create_event(
    session: AsyncSession,
    *,
    channel_id: str,
    title: str,
    actor: str,
    starts_at: datetime | None = None,
    ends_at: datetime | None = None,
    start_date: date | None = None,
    end_date: date | None = None,
    location: str | None = None,
    rrule: str | None = None,
    exdates: list[str] | None = None,
    calendar_id: str | None = None,
    link: SourceLink | None = None,
    event_id: str | None = None,
) -> Event:
    """`link`: the calendar resource an imported event comes from, written in the same
    commit, so an interrupted sync never leaves an unlinked copy to import again.
    `event_id`: a caller that records the id elsewhere in the same commit picks it first."""
    channel_id = await _personal_destination(session, channel_id)
    times = _check_event_times(starts_at, ends_at, start_date, end_date)
    event = Event(
        channel_id=channel_id,
        title=title,
        location=location,
        rrule=rrule,
        exdates=exdates or None,
        calendar_id=calendar_id,
        **times,
    )
    if event_id is not None:
        event.id = event_id
    if link is not None:
        session.add(event)
        await session.flush()
        link.object_type, link.object_id = "event", event.id
        link.local_updated_at = event.updated_at
        session.add(link)
    return await _create(session, event, actor)


SYNC_ACTORS = ("sync:icloud",)


async def _check_event_writable(
    session: AsyncSession, event: Event, actor: str, changes: dict[str, Any] | None = None
) -> None:
    """Events read from other Apple calendars change only through sync (PLAN 7b: Argos
    writes to the Argos calendar alone); a series' times change only in the calendar."""
    if actor in SYNC_ACTORS:
        return
    link = await session.scalar(
        select(SourceLink).where(
            SourceLink.object_type == "event", SourceLink.object_id == event.id
        )
    )
    moving = changes is None or any(key in changes for key in EVENT_TIME_FIELDS + ("rrule",))
    # Moving an event to another channel is Argos-only, so always allowed.
    if link is not None and link.read_only and (changes is None or set(changes) - {"channel_id"}):
        raise ConflictError(f"'{link.container_name}' 캘린더의 일정은 캘린더 앱에서 고쳐 주세요")
    if event.rrule and link is not None and moving:
        raise ConflictError("반복 일정은 캘린더 앱에서 고쳐 주세요")


async def update_event(
    session: AsyncSession, event_id: str, changes: dict[str, Any], actor: str
) -> Event:
    event = await get_event(session, event_id)
    await _check_event_writable(session, event, actor, changes)
    if "channel_id" in changes:
        changes = {
            **changes,
            "channel_id": await _personal_destination(session, changes["channel_id"]),
        }
        if actor not in SYNC_ACTORS and changes["channel_id"] != event.channel_id:
            await _remember_event_channel(session, event.id, changes["channel_id"])
    if any(key in changes for key in EVENT_TIME_FIELDS):
        current = {key: getattr(event, key) for key in EVENT_TIME_FIELDS}
        times = {k: v for k, v in changes.items() if k in EVENT_TIME_FIELDS}
        changes = changes | _check_event_times(**(current | times))
    return await _update(session, event, changes, actor)


async def delete_event(session: AsyncSession, event_id: str, actor: str) -> None:
    event = await get_event(session, event_id)
    await _check_event_writable(session, event, actor)
    await _delete(session, event, actor)


async def _remember_event_channel(session: AsyncSession, event_id: str, channel_id: str) -> None:
    """A calendar event moved to another channel: remember it by the calendar's UID
    (bookkeeping beside the event row; written in the same transaction)."""
    link = await session.scalar(
        select(SourceLink).where(
            SourceLink.object_type == "event", SourceLink.object_id == event_id
        )
    )
    if link is None or not link.uid:
        return
    row = await session.scalar(
        select(EventChannel).where(EventChannel.source == link.source, EventChannel.uid == link.uid)
    )
    if row is None:
        session.add(EventChannel(source=link.source, uid=link.uid, channel_id=channel_id))
    else:
        row.channel_id = channel_id


async def remembered_event_channel(session: AsyncSession, source: str, uid: str) -> str | None:
    """The channel Argos keeps for a calendar event (by its UID), if any still exists."""
    channel_id = await session.scalar(
        select(EventChannel.channel_id).where(
            EventChannel.source == source, EventChannel.uid == uid
        )
    )
    return channel_id if channel_id and await channel_exists(session, channel_id) else None


async def remember_event_channel(
    session: AsyncSession, source: str, uid: str, channel_id: str
) -> None:
    """Sync: a newly imported calendar event starts its overlay in its first channel."""
    if not uid:
        return
    exists = await session.scalar(
        select(EventChannel.id).where(EventChannel.source == source, EventChannel.uid == uid)
    )
    if exists is None:
        session.add(EventChannel(source=source, uid=uid, channel_id=channel_id))


# What an agent is told when it tries to change a calendar event Argos may not write.
EXTERNAL_EVENT_TEXT = (
    "이 일정은 '{calendar}' 캘린더 일정이라 Argos에서 수정·삭제할 수 없어요. "
    "캘린더 앱에서 수정해 주세요. 채널은 update_event의 channel로 바꿀 수 있어요 "
    "(복제해서 옮기지 마세요: 같은 일정이 두 개가 돼요)."
)


async def external_event_block(
    session: AsyncSession, event_id: str, fields: set[str] | None
) -> str | None:
    """Why `fields` of the event (None: deleting it) cannot be changed from Argos, if
    they cannot (the same rules as `_check_event_writable`, checked before any approval
    is asked for): it is read from another calendar, or it is a synced series whose
    times only the calendar may change. Changing only its channel is always fine."""
    event = await get_event(session, event_id)  # unknown ids: the usual not-found error
    link = await session.scalar(
        select(SourceLink).where(
            SourceLink.object_type == "event", SourceLink.object_id == event_id
        )
    )
    if link is None:
        return None
    if link.read_only and (fields is None or fields - {"channel_id"}):
        return EXTERNAL_EVENT_TEXT.format(calendar=link.container_name)
    moving = fields is None or bool(fields & {*EVENT_TIME_FIELDS, "rrule"})
    if event.rrule and moving:
        return "반복 일정은 캘린더 앱에서 고쳐 주세요"
    return None


_WORD = re.compile(r"\w+")


def _title_words(title: str) -> list[str]:
    """Words of a title, case-folded; spaces and punctuation only separate them."""
    return [w for w in _WORD.findall(title.casefold()) if w != "_"]


def _same_title(a: str, b: str) -> bool:
    """The same title up to spacing, case and punctuation ("BA 데이터  전처리 (b)" /
    "ba 데이터 전처리 b"), or one made of whole words of the other ("중간고사" /
    "알고리즘 중간 고사"): a calendar event an agent writes down again is rarely worded
    exactly the same. Never a piece of a word: "AI" is not in "Haircut"."""
    x, y = _title_words(a), _title_words(b)
    if not x or not y:
        return " ".join(a.split()).casefold() == " ".join(b.split()).casefold()
    jx, jy = "".join(x), "".join(y)
    if jx == jy:
        return True
    short, words = (jx, y) if len(jx) < len(jy) else (jy, x)
    if len(short) < 2 or len(jx) == len(jy):
        return False
    # A run of whole words of the longer title spells the shorter one.
    return any(
        "".join(words[i:j]) == short
        for i in range(len(words))
        for j in range(i + 1, len(words) + 1)
    )


async def same_event(
    session: AsyncSession,
    title: str,
    *,
    tz: ZoneInfo,
    starts_at: datetime | None = None,
    ends_at: datetime | None = None,
    start_date: date | None = None,
    end_date: date | None = None,
) -> Event | None:
    """An existing event in any channel and source (Argos's own or read from a
    calendar, a series' occurrence included) that overlaps the given time or dates,
    is of the same kind (timed or all-day) and has the same or a containing title: a
    create_event that would only duplicate it. The end may differ: an agent that
    leaves it out gets an hour, the calendar may say otherwise."""
    times = _check_event_times(starts_at, ends_at, start_date, end_date)
    if times["start_date"] is not None:
        first: date = times["start_date"]
        last: date = times["end_date"]
        start = datetime.combine(first, time(), tz)
        end = datetime.combine(last, time(), tz)
        for event in await list_events(session, start=start, end=end, tz=tz):
            if event.start_date is not None and _same_title(event.title, title):
                return event
        return None
    start = times["starts_at"]
    end = times["ends_at"] or start
    # A little wider than the event, so an instant at either edge is listed too.
    margin = timedelta(minutes=1)
    for event in await list_events(session, start=start - margin, end=end + margin, tz=tz):
        if (
            event.starts_at is not None
            and _overlaps(start, end, event.starts_at, event.ends_at or event.starts_at)
            and _same_title(event.title, title)
        ):
            return event
    return None


def _overlaps(a0: datetime, a1: datetime, b0: datetime, b1: datetime) -> bool:
    """Two timed events share time. An instant (start = end) counts anywhere inside
    the other, its edges included, so two identical instants match; events with
    length must truly overlap, so back-to-back ones do not."""
    if a0 == a1 or b0 == b1:
        return a0 <= b1 and b0 <= a1
    return a0 < b1 and b0 < a1


async def event_sources(session: AsyncSession, event_ids: Sequence[str]) -> dict[str, SourceLink]:
    rows = await session.scalars(
        select(SourceLink).where(
            SourceLink.object_type == "event", SourceLink.object_id.in_(event_ids)
        )
    )
    return {link.object_id: link for link in rows}


async def list_events(
    session: AsyncSession,
    *,
    start: datetime,
    end: datetime,
    tz: ZoneInfo,
    channel_id: str | None = None,
) -> Sequence[Event]:
    """Events overlapping [start, end). All-day events compare by local date. A series
    (rrule) yields one unsaved copy per occurrence in the range, sharing the series id."""
    first_day = start.astimezone(tz).date()
    last_day = (end - timedelta(microseconds=1)).astimezone(tz).date()
    timed = (
        Event.starts_at < end,
        or_(
            Event.ends_at > start,
            # An instant (no end, or end = start) at the window's start is inside it.
            (Event.ends_at.is_(None) | (Event.ends_at == Event.starts_at))
            & (Event.starts_at >= start),
        ),
    )
    all_day = (Event.start_date <= last_day, Event.end_date > first_day)
    single = select(Event).where(
        Event.rrule.is_(None), or_(timed[0] & timed[1], all_day[0] & all_day[1])
    )
    series = select(Event).where(Event.rrule.is_not(None))
    if channel_id is not None:
        single = single.where(Event.channel_id == channel_id)
        series = series.where(Event.channel_id == channel_id)
    found = list((await session.scalars(single)).all())
    for event in (await session.scalars(series)).all():
        found.extend(occurrences(event, start, end, tz))
    return sorted(found, key=lambda e: _event_sort_key(e, tz))


def _event_sort_key(event: Event, tz: ZoneInfo) -> datetime:
    if event.start_date is not None:
        return datetime.combine(event.start_date, time(), tz)
    assert event.starts_at is not None
    return event.starts_at


def _skipped(begin: datetime, all_day: bool, skipped: set[str]) -> bool:
    """An occurrence the calendar cancelled (EXDATE) or moved (RECURRENCE-ID):
    `skipped` holds dates for all-day series, UTC times (or a whole local date)
    for timed ones."""
    if all_day:
        return begin.date().isoformat() in skipped
    return begin.astimezone(UTC).isoformat() in skipped or begin.date().isoformat() in skipped


def occurrences(event: Event, start: datetime, end: datetime, tz: ZoneInfo) -> list[Event]:
    """Occurrences of a series overlapping [start, end), expanded in local time so BYDAY
    rules mean the user's weekdays. Unparseable rules show only the first occurrence."""
    all_day = event.start_date is not None
    # All-day series run on naive local dates (their UNTIL is a date); timed ones on
    # aware local times.
    window_start, window_end = start.astimezone(tz), end.astimezone(tz)
    if all_day:
        assert event.start_date is not None
        first = datetime.combine(event.start_date, time())
        length = timedelta(days=((event.end_date or event.start_date) - event.start_date).days or 1)
        window_start = window_start.replace(tzinfo=None)
        window_end = window_end.replace(tzinfo=None)
    else:
        assert event.starts_at is not None
        first = event.starts_at.astimezone(tz)
        length = (event.ends_at - event.starts_at) if event.ends_at else timedelta(0)
    try:
        rule = rrulestr(event.rrule or "", dtstart=first)
        starts: list[datetime] = rule.between(window_start - length, window_end, inc=True)
    except (ValueError, TypeError):
        starts = [first] if first < window_end and first + length >= window_start else []
    skipped = set(event.exdates or ())
    copies: list[Event] = []
    for begin in starts:
        if begin >= window_end or (length and begin + length <= window_start):
            continue
        if skipped and _skipped(begin, all_day, skipped):
            continue
        copy = Event(
            id=event.id,
            channel_id=event.channel_id,
            title=event.title,
            location=event.location,
            rrule=event.rrule,
            calendar_id=event.calendar_id,
            created_at=event.created_at,
            updated_at=event.updated_at,
        )
        if all_day:
            copy.start_date = begin.date()
            copy.end_date = (begin + length).date()
        else:
            copy.starts_at = begin.astimezone(UTC)
            copy.ends_at = (begin + length).astimezone(UTC) if event.ends_at else None
        copies.append(copy)
    return copies


# --- inbox --------------------------------------------------------------------


async def get_inbox_item(session: AsyncSession, item_id: str) -> InboxItem:
    return await _get(session, InboxItem, item_id)


async def create_inbox_item(
    session: AsyncSession,
    *,
    raw_text: str,
    captured_via: str,
    actor: str,
    channel_id: str | None = None,
    suggestion: dict[str, Any] | None = None,
) -> InboxItem:
    item = InboxItem(raw_text=raw_text, captured_via=captured_via, channel_id=channel_id)
    if suggestion is not None:
        item.suggestion_json = suggestion
        item.confidence = suggestion.get("confidence")
        item.status = InboxStatus.SUGGESTED
    return await _create(session, item, actor)


async def update_inbox_item(
    session: AsyncSession, item_id: str, changes: dict[str, Any], actor: str
) -> InboxItem:
    return await _update(session, await get_inbox_item(session, item_id), changes, actor)


async def delete_inbox_item(session: AsyncSession, item_id: str, actor: str) -> None:
    await _delete(session, await get_inbox_item(session, item_id), actor)


async def list_inbox(
    session: AsyncSession,
    *,
    statuses: Sequence[InboxStatus] | None = None,
    cursor: str | None = None,
    limit: int = 50,
) -> tuple[Sequence[InboxItem], str | None]:
    """Newest first. `cursor` is the opaque value returned as next_cursor."""
    query = select(InboxItem).order_by(InboxItem.created_at.desc(), InboxItem.id.desc())
    if statuses:
        query = query.where(InboxItem.status.in_(statuses))
    if cursor is not None:
        last_ts, last_id = _decode_cursor(cursor)
        query = query.where(
            or_(
                InboxItem.created_at < last_ts,
                (InboxItem.created_at == last_ts) & (InboxItem.id < last_id),
            )
        )
    items = (await session.scalars(query.limit(limit + 1))).all()
    if len(items) <= limit:
        return items, None
    last = items[limit - 1]
    return items[:limit], f"{last.created_at.isoformat()}|{last.id}"


async def accept_inbox_item(
    session: AsyncSession, item_id: str, *, actor: str, overrides: dict[str, Any] | None = None
) -> Task | Event:
    """Turns a (suggested) inbox item into a task or event. `overrides` are the user's
    corrections ("고치기") on top of the suggestion; messages that showed the item now
    point at the new object (PLAN P4)."""
    item = await get_inbox_item(session, item_id)
    if item.status == InboxStatus.ACCEPTED:
        raise ConflictError("inbox item was already accepted")
    fields: dict[str, Any] = {
        k: v for k, v in (item.suggestion_json or {}).items() if k != "error"
    } | (overrides or {})
    kind = fields.get("type") or "task"
    title = (fields.get("title") or item.raw_text).strip()[:500]
    channel_id = await _resolve_channel(session, fields, item.channel_id)

    obj: Task | Event
    if kind in ("task", "idea"):
        obj = await create_task(
            session,
            channel_id=channel_id,
            title=title,
            actor=actor,
            status=TaskStatus.BACKLOG if kind == "idea" else TaskStatus.TODO,
            due_at=_as_datetime(fields.get("due_at")),
            description=fields.get("summary") or None,
        )
    elif kind == "event":
        start_date = _as_date(fields.get("start_date") or fields.get("all_day_date"))
        obj = await create_event(
            session,
            channel_id=channel_id,
            title=title,
            actor=actor,
            starts_at=None if start_date else _as_datetime(fields.get("starts_at")),
            ends_at=None if start_date else _as_datetime(fields.get("ends_at")),
            start_date=start_date,
            end_date=_as_date(fields.get("end_date")),
        )
    else:
        raise InvalidError("공부 노트는 옵시디언 연동 후 파일로 만들 수 있어요")

    result = {"object_type": obj.__tablename__, "id": obj.id}
    await _update(
        session,
        item,
        {
            "status": InboxStatus.ACCEPTED,
            "suggestion_json": (item.suggestion_json or {}) | {"result": result},
        },
        actor,
    )
    await _repoint_messages(session, "inbox_item", item.id, obj, actor)
    return obj


async def inbox_note_request(
    session: AsyncSession, item_id: str, overrides: dict[str, Any] | None = None
) -> tuple[InboxItem, Channel, str, str]:
    """What a study note made from an inbox item needs: the item, its channel, a title
    and a body (PLAN Phase 8 quick notes). The file itself is written by the vault."""
    item = await get_inbox_item(session, item_id)
    if item.status == InboxStatus.ACCEPTED:
        raise ConflictError("inbox item was already accepted")
    fields = {k: v for k, v in (item.suggestion_json or {}).items() if k != "error"} | (
        overrides or {}
    )
    channel = await get_channel(session, await _resolve_channel(session, fields, item.channel_id))
    title = (fields.get("title") or item.raw_text).strip()[:200]
    body = str(fields.get("summary") or item.raw_text)
    return item, channel, title, body


async def mark_inbox_noted(
    session: AsyncSession, item: InboxItem, note_id: str, actor: str
) -> None:
    result = {"object_type": "note_ref", "id": note_id}
    await _update(
        session,
        item,
        {
            "status": InboxStatus.ACCEPTED,
            "suggestion_json": (item.suggestion_json or {}) | {"result": result},
        },
        actor,
    )


async def _resolve_channel(
    session: AsyncSession, fields: dict[str, Any], captured_in: str | None
) -> str:
    """Explicit channel_id, else the classifier's channel_hint by name, else the channel
    the text was typed in; text typed into #today/#inbox with no better guess goes to
    the personal #일상 channel."""
    if fields.get("channel_id"):
        return (await get_channel(session, fields["channel_id"])).id
    if hint := fields.get("channel_hint"):
        by_name = await session.scalar(select(Channel).where(Channel.name == hint))
        if by_name is not None and by_name.kind not in (ChannelKind.SYSTEM, ChannelKind.DM):
            return by_name.id
    if captured_in is not None:
        channel = await session.get(Channel, captured_in)
        if channel is not None and channel.kind != ChannelKind.SYSTEM:
            return channel.id
    personal = await get_personal_channel(session)
    if personal is not None:
        return personal.id
    raise InvalidError("어느 채널에 넣을지 골라 주세요")


async def channel_exists(session: AsyncSession, channel_id: str) -> bool:
    return await session.get(Channel, channel_id) is not None


async def get_personal_channel(session: AsyncSession) -> Channel | None:
    return await session.scalar(select(Channel).where(Channel.kind == ChannelKind.PERSONAL))


async def _personal_destination(session: AsyncSession, channel_id: str) -> str:
    """The inbox collects input; organised tasks and events belong to the personal channel."""
    channel = await get_channel(session, channel_id)
    if channel.kind == ChannelKind.SYSTEM and channel.name == "inbox":
        personal = await get_personal_channel(session)
        if personal is not None:
            return personal.id
    return channel.id


def _as_datetime(value: Any) -> datetime | None:
    if value is None or isinstance(value, datetime):
        return value
    parsed = datetime.fromisoformat(str(value))
    if parsed.tzinfo is None:
        raise InvalidError("time without timezone offset")
    return parsed


def _as_date(value: Any) -> date | None:
    if value is None or isinstance(value, date):
        return value
    return date.fromisoformat(str(value)[:10])


# --- messages -------------------------------------------------------------------


async def get_message(session: AsyncSession, message_id: str) -> Message:
    return await _get(session, Message, message_id)


async def create_message(
    session: AsyncSession,
    *,
    channel_id: str,
    body: str,
    actor: str,
    author_type: AuthorType = AuthorType.USER,
    author_id: str | None = None,
    thread_root_id: str | None = None,
    ref: Record | None = None,
    session_id: str | None = None,
) -> Message:
    """A top-level DM message joins `session_id`, else the current conversation."""
    channel = await get_channel(session, channel_id)
    if thread_root_id is not None:
        root = await get_message(session, thread_root_id)
        if root.channel_id != channel_id:
            raise InvalidError("thread root is in another channel")
        thread_root_id = root.thread_root_id or root.id  # threads are one level deep
    dm_session = None
    if channel.kind == ChannelKind.DM and thread_root_id is None:
        dm_session = (
            await get_dm_session(session, channel_id, session_id)
            if session_id is not None
            else await current_dm_session(session, channel_id)
        ) or await _new_dm_session(session, channel_id)
        # Committed with the message; the message's event refreshes the session list.
        dm_session.last_active_at = utcnow()
        if dm_session.title is None and author_type == AuthorType.USER and body.strip():
            dm_session.title = body.strip().splitlines()[0][:100]
    message = Message(
        channel_id=channel_id,
        session_id=dm_session.id if dm_session is not None else None,
        body=body,
        author_type=author_type,
        author_id=author_id,
        thread_root_id=thread_root_id,
        ref_type=ref.__tablename__ if ref is not None else None,
        ref_id=ref.id if ref is not None else None,
    )
    return await _create(session, message, actor)


# --- attachments (PLAN Phase 13) -----------------------------------------------------


async def create_attachment(
    session: AsyncSession, source: BinaryIO, name: str, directory: Path, limit: int, actor: str
) -> Attachment:
    attachment_id = new_id()
    try:
        stored = await asyncio.to_thread(
            attachments.save_upload, source, name, directory / attachment_id, limit
        )
    except attachments.TooLarge as exc:
        raise TooLargeError(f"{exc.limit // (1024 * 1024)}MB까지 올릴 수 있어요") from exc
    return await _create(session, Attachment(id=attachment_id, **asdict(stored)), actor)


async def get_attachment(session: AsyncSession, attachment_id: str) -> Attachment:
    return await _get(session, Attachment, attachment_id)


async def delete_attachment(
    session: AsyncSession, attachment_id: str, directory: Path, actor: str
) -> None:
    """Only an upload that was not sent yet (the composer's ✕)."""
    attachment = await get_attachment(session, attachment_id)
    if attachment.message_id is not None:
        raise ConflictError("이미 보낸 첨부는 지울 수 없어요")
    await _delete(session, attachment, actor)
    await asyncio.to_thread((directory / attachment_id).unlink, missing_ok=True)


async def check_attachments(session: AsyncSession, ids: Sequence[str]) -> list[Attachment]:
    """Uploads that may go with a new message, in the order given. Runs before the
    message is stored so a bad id stores nothing."""
    if len(ids) > attachments.MAX_FILES:
        raise InvalidError(f"첨부는 {attachments.MAX_FILES}개까지 보낼 수 있어요")
    if len(set(ids)) != len(ids):
        raise InvalidError("같은 첨부가 두 번 들어 있어요")
    if not ids:
        return []
    found = {
        a.id: a
        for a in (await session.scalars(select(Attachment).where(Attachment.id.in_(ids)))).all()
    }
    for attachment_id in ids:
        attachment = found.get(attachment_id)
        if attachment is None:
            raise NotFoundError("attachment", attachment_id)
        if attachment.message_id is not None:
            raise ConflictError("이미 보낸 첨부예요")
    return [found[i] for i in ids]


async def link_attachments(
    session: AsyncSession, message: Message, items: Sequence[Attachment], actor: str
) -> None:
    for attachment in items:
        await _update(session, attachment, {"message_id": message.id}, actor)


async def attachments_for(
    session: AsyncSession, message_ids: Sequence[str]
) -> dict[str, list[Attachment]]:
    if not message_ids:
        return {}
    rows = await session.scalars(
        select(Attachment)
        .where(Attachment.message_id.in_(message_ids))
        .order_by(Attachment.created_at, Attachment.id)
    )
    grouped: dict[str, list[Attachment]] = {}
    for attachment in rows.all():
        grouped.setdefault(attachment.message_id or "", []).append(attachment)
    return grouped


def _remove_files(directory: Path, ids: list[str]) -> None:
    for attachment_id in ids:
        (directory / attachment_id).unlink(missing_ok=True)


async def sweep_attachments(session: AsyncSession, directory: Path, now: datetime) -> None:
    """At start: uploads never sent within a day, with their files. Files this database
    has no row for are left alone: they may belong to another database (a test stack on
    the same data folder, a restored backup)."""
    stale = (
        await session.scalars(
            select(Attachment).where(
                Attachment.message_id.is_(None), Attachment.created_at < now - timedelta(days=1)
            )
        )
    ).all()
    ids = [a.id for a in stale]
    for attachment in stale:
        await _delete(session, attachment, "system")
    await asyncio.to_thread(_remove_files, directory, ids)


# --- DM conversations -------------------------------------------------------------------


async def list_dm_sessions(session: AsyncSession, channel_id: str) -> list[DmSession]:
    """Newest activity first; the first one is the current conversation."""
    query = (
        select(DmSession)
        .where(DmSession.channel_id == channel_id)
        .order_by(DmSession.last_active_at.desc(), DmSession.id.desc())
    )
    return list((await session.scalars(query)).all())


async def current_dm_session(session: AsyncSession, channel_id: str) -> DmSession | None:
    sessions = await list_dm_sessions(session, channel_id)
    return sessions[0] if sessions else None


async def get_dm_session(session: AsyncSession, channel_id: str, session_id: str) -> DmSession:
    dm_session = await _get(session, DmSession, session_id)
    if dm_session.channel_id != channel_id:
        raise InvalidError("conversation is in another channel")
    return dm_session


async def _new_dm_session(session: AsyncSession, channel_id: str) -> DmSession:
    dm_session = DmSession(channel_id=channel_id, last_active_at=utcnow())
    session.add(dm_session)
    await session.flush()
    return dm_session


async def start_dm_session(session: AsyncSession, channel_id: str, actor: str) -> DmSession:
    """ "새 대화": a fresh conversation, unless the current one is still empty."""
    channel = await get_channel(session, channel_id)
    if channel.kind != ChannelKind.DM:
        raise InvalidError("only a DM has conversations")
    current = await current_dm_session(session, channel_id)
    if current is not None and current.title is None:
        has_messages = await session.scalar(
            select(Message.id).where(Message.session_id == current.id).limit(1)
        )
        if has_messages is None:
            return current
    return await _create(session, DmSession(channel_id=channel_id, last_active_at=utcnow()), actor)


async def resolve_dm_session(
    session: AsyncSession,
    channel_id: str,
    *,
    session_id: str | None,
    now: datetime,
    idle: timedelta,
) -> DmSession:
    """The conversation a new DM message goes to: the one the user picked, else the
    current one unless it has been quiet longer than `idle`. Becomes the current one."""
    if session_id is not None:
        dm_session = await get_dm_session(session, channel_id, session_id)
    else:
        current = await current_dm_session(session, channel_id)
        if current is None or now - current.last_active_at > idle:
            dm_session = await _create(
                session, DmSession(channel_id=channel_id, last_active_at=now), "user"
            )
        else:
            dm_session = current
    dm_session.last_active_at = now
    await session.flush()
    return dm_session


async def update_message(
    session: AsyncSession, message_id: str, changes: dict[str, Any], actor: str
) -> Message:
    return await _update(session, await get_message(session, message_id), changes, actor)


async def list_messages(
    session: AsyncSession,
    channel_id: str,
    *,
    also_channel_id: str | None = None,
    cursor: str | None = None,
    limit: int = 50,
    session_id: str | None = None,
) -> tuple[list[Message], str | None]:
    """Top-level messages, oldest first; `next_cursor` fetches the page before this one.
    `session_id` narrows a DM to one conversation."""
    channels = [channel_id, also_channel_id] if also_channel_id else [channel_id]
    query = (
        select(Message)
        .where(Message.channel_id.in_(channels), Message.thread_root_id.is_(None))
        .order_by(Message.created_at.desc(), Message.id.desc())
    )
    if session_id is not None:
        query = query.where(Message.session_id == session_id)
    if cursor is not None:
        last_ts, last_id = _decode_cursor(cursor)
        query = query.where(
            or_(
                Message.created_at < last_ts,
                (Message.created_at == last_ts) & (Message.id < last_id),
            )
        )
    rows = list((await session.scalars(query.limit(limit + 1))).all())
    next_cursor = None
    if len(rows) > limit:
        rows = rows[:limit]
        next_cursor = f"{rows[-1].created_at.isoformat()}|{rows[-1].id}"
    return rows[::-1], next_cursor


async def list_thread(session: AsyncSession, root_id: str) -> tuple[Message, list[Message]]:
    root = await get_message(session, root_id)
    query = (
        select(Message)
        .where(Message.thread_root_id == root.id)
        .order_by(Message.created_at, Message.id)
    )
    return root, list((await session.scalars(query)).all())


async def reply_counts(session: AsyncSession, root_ids: Sequence[str]) -> dict[str, int]:
    if not root_ids:
        return {}
    query = (
        select(Message.thread_root_id, func.count())
        .where(Message.thread_root_id.in_(root_ids))
        .group_by(Message.thread_root_id)
    )
    return {str(root): count for root, count in (await session.execute(query)).all()}


async def convert_message(
    session: AsyncSession,
    message_id: str,
    *,
    kind: str,
    actor: str,
    fields: dict[str, Any] | None = None,
) -> Task | Event:
    """Quick actions 🗂/📅 on a message: make it a task or event. A message that is still
    an inbox suggestion goes through accept_inbox_item so the item is closed too."""
    message = await get_message(session, message_id)
    if message.ref_type == "inbox_item" and message.ref_id:
        return await accept_inbox_item(
            session, message.ref_id, actor=actor, overrides={"type": kind, **(fields or {})}
        )
    if message.ref_type in ("task", "event"):
        raise ConflictError("message already points at a task or event")
    data = {"title": message.body.strip()[:500]} | (fields or {})
    obj: Task | Event
    if kind == "task":
        obj = await create_task(
            session,
            channel_id=message.channel_id,
            title=data["title"],
            actor=actor,
            due_at=_as_datetime(data.get("due_at")),
        )
    elif kind == "event":
        obj = await create_event(
            session,
            channel_id=message.channel_id,
            title=data["title"],
            actor=actor,
            starts_at=_as_datetime(data.get("starts_at")),
            ends_at=_as_datetime(data.get("ends_at")),
            start_date=_as_date(data.get("start_date")),
            end_date=_as_date(data.get("end_date")),
        )
    else:
        raise InvalidError(f"cannot convert a message into {kind!r}")
    await _update(session, message, {"ref_type": obj.__tablename__, "ref_id": obj.id}, actor)
    return obj


async def _repoint_messages(
    session: AsyncSession, ref_type: str, ref_id: str, target: Record, actor: str
) -> None:
    query = select(Message).where(Message.ref_type == ref_type, Message.ref_id == ref_id)
    for message in (await session.scalars(query)).all():
        await _update(
            session, message, {"ref_type": target.__tablename__, "ref_id": target.id}, actor
        )


def _decode_cursor(cursor: str) -> tuple[datetime, str]:
    try:
        raw_ts, last_id = cursor.split("|", 1)
        return datetime.fromisoformat(raw_ts), last_id
    except ValueError as exc:
        raise InvalidError("malformed cursor") from exc


# --- today --------------------------------------------------------------------

OPEN_INBOX = (InboxStatus.NEW, InboxStatus.SUGGESTED)


async def get_today(
    session: AsyncSession, *, now: datetime, tz: ZoneInfo, due_soon_days: int
) -> dict[str, Any]:
    """Today's events, open tasks overdue or due within `due_soon_days`, open inbox count."""
    day_start = datetime.combine(now.astimezone(tz).date(), time(), tzinfo=tz)
    events = await list_events(session, start=day_start, end=day_start + timedelta(days=1), tz=tz)
    due_query = (
        select(Task)
        .where(
            Task.status != TaskStatus.DONE,
            Task.due_at.is_not(None),
            Task.due_at < day_start + timedelta(days=due_soon_days + 1),
        )
        .order_by(Task.due_at)
    )
    due_tasks = (await session.scalars(due_query)).all()
    count_query = select(func.count()).where(InboxItem.status.in_(OPEN_INBOX))
    inbox_count = (await session.execute(count_query)).scalar_one()
    week_start = day_start - timedelta(days=day_start.weekday())
    return {
        "events": events,
        "due_tasks": due_tasks,
        "inbox_count": inbox_count,
        "done_this_week": await _tasks_finished(session, week_start, week_start + timedelta(7)),
        "done_last_week": await _tasks_finished(session, week_start - timedelta(7), week_start),
    }


async def _tasks_finished(session: AsyncSession, start: datetime, end: datetime) -> int:
    """Tasks moved to done in [start, end), read from the activity log; a task finished
    twice in the range counts once."""
    query = select(func.count(func.distinct(ActivityLog.object_id))).where(
        ActivityLog.object_type == "task",
        ActivityLog.action.in_(("updated", "moved")),
        func.json_extract(ActivityLog.after_json, "$.status") == TaskStatus.DONE.value,
        ActivityLog.created_at >= start,
        ActivityLog.created_at < end,
    )
    return (await session.execute(query)).scalar_one()


# --- approvals (PLAN P5) ----------------------------------------------------------

# Destructive actions an agent may request; each runs only after the user approves.
APPROVAL_ACTIONS = ("delete_task", "delete_event")


# A native harness tool call waiting for the user (v0.2): approving only lets the paused
# run go on; the run itself executes the tool.
TOOL_APPROVAL = "tool"


async def request_approval(
    session: AsyncSession,
    *,
    action: str,
    payload: dict[str, Any],
    actor: str,
    reason: str | None = None,
    run_id: str | None = None,
    channel_id: str | None = None,
    summary: str | None = None,
    thread_root_id: str | None = None,
) -> Approval:
    """Records the request and posts it as a card in the object's channel feed (a tool
    approval: in `channel_id`, in the run's thread)."""
    if action == TOOL_APPROVAL:
        if channel_id is None or not summary:
            raise InvalidError("a tool approval needs its channel and summary")
        approval = await _create(
            session,
            Approval(
                requested_by=actor,
                run_id=run_id,
                channel_id=channel_id,
                action=action,
                payload_json=json.loads(json.dumps(payload, default=str)),
                summary=summary[:500],
                reason=reason,
            ),
            actor,
        )
        await create_message(
            session,
            channel_id=channel_id,
            body=reason or approval.summary,
            author_type=AuthorType.AGENT,
            author_id=actor.removeprefix("agent:"),
            thread_root_id=thread_root_id,
            ref=approval,
            actor=actor,
        )
        return approval
    if action == "delete_task":
        target: Task | Event = await get_task(session, payload["task_id"])
        summary = f"할 일 삭제: {target.title}"
        when: datetime | date | None = target.due_at
    elif action == "delete_event":
        target = await get_event(session, payload["event_id"])
        summary = f"일정 삭제: {target.title}"
        when = target.starts_at or target.start_date
    else:
        raise InvalidError(f"unknown approval action {action!r}")
    # What the card shows even after the object is gone.
    payload = payload | {"title": target.title, "when": _jsonable(when)}
    approval = await _create(
        session,
        Approval(
            requested_by=actor,
            run_id=run_id,
            channel_id=target.channel_id,
            action=action,
            payload_json=payload,
            summary=summary,
            reason=reason,
        ),
        actor,
    )
    await create_message(
        session,
        channel_id=target.channel_id,
        body=reason or summary,
        author_type=AuthorType.AGENT,
        author_id=actor.removeprefix("agent:"),
        ref=approval,
        actor=actor,
    )
    return approval


async def list_approvals(
    session: AsyncSession, status: ApprovalStatus | None = None
) -> Sequence[Approval]:
    query = select(Approval).order_by(Approval.created_at.desc())
    if status is not None:
        query = query.where(Approval.status == status)
    return (await session.scalars(query)).all()


async def resolve_approval(
    session: AsyncSession, approval_id: str, *, approve: bool, actor: str
) -> Approval:
    """Runs the action on approval, attributed to the agent that asked for it; the
    approve/reject decision itself is logged with the user as actor."""
    approval = await _get(session, Approval, approval_id)
    if approval.status != ApprovalStatus.PENDING:
        raise ConflictError(f"approval is already {approval.status}")
    now = datetime.now(UTC)
    if not approve:
        approval = await _update(
            session, approval, {"status": ApprovalStatus.REJECTED, "resolved_at": now}, actor
        )
        if approval.action == TOOL_APPROVAL:
            approval_waits.settle(approval.id, False)
        return approval
    if approval.action == TOOL_APPROVAL:
        approval = await _update(
            session, approval, {"status": ApprovalStatus.APPROVED, "resolved_at": now}, actor
        )
        approval_waits.settle(approval.id, True)
        return approval
    try:
        if approval.action == "delete_task":
            await delete_task(session, approval.payload_json["task_id"], approval.requested_by)
        elif approval.action == "delete_event":
            await delete_event(session, approval.payload_json["event_id"], approval.requested_by)
        elif approval.action == "merge_channels":
            await merge_lms_channel(
                session,
                approval.payload_json["source_channel_id"],
                approval.payload_json["target_channel_id"],
                actor,
            )
            # The approval's own channel was the merged one; it now lives in the target.
            approval = await _get(session, Approval, approval_id)
    except (NotFoundError, InvalidError, ConflictError) as exc:
        # Raised by the lookup before anything is written, so there is nothing to undo.
        return await _update(
            session,
            approval,
            {"status": ApprovalStatus.FAILED, "error": str(exc), "resolved_at": now},
            actor,
        )
    return await _update(
        session, approval, {"status": ApprovalStatus.APPROVED, "resolved_at": now}, actor
    )


async def approval_decision(session: AsyncSession, approval_id: str) -> bool | None:
    """A tool approval's saved decision: None while pending (or gone: rejected)."""
    approval = await session.get(Approval, approval_id, populate_existing=True)
    if approval is None:
        return False
    if approval.status == ApprovalStatus.PENDING:
        return None
    return approval.status == ApprovalStatus.APPROVED


async def expire_run_approvals(
    session: AsyncSession,
    run_id: str | None = None,
    reason: str = "실행이 끝나 취소됐어요",
    *,
    approval_id: str | None = None,
) -> None:
    """Tool approvals nobody can act on any more: their run ended (`run_id`), or, with
    no run id, every pending one (at startup no run is waiting)."""
    query = select(Approval).where(
        Approval.status == ApprovalStatus.PENDING, Approval.action == TOOL_APPROVAL
    )
    if run_id is not None:
        query = query.where(Approval.run_id == run_id)
    if approval_id is not None:
        query = query.where(Approval.id == approval_id)
    now = datetime.now(UTC)
    for approval in (await session.scalars(query)).all():
        await _update(
            session,
            approval,
            {"status": ApprovalStatus.FAILED, "error": reason, "resolved_at": now},
            "system",
        )
        approval_waits.settle(approval.id, False)


async def abandon_run_approvals(session: AsyncSession) -> None:
    """At startup: no run survives a restart, so their tool approvals cannot be used."""
    await expire_run_approvals(session, reason="서버가 다시 시작되어 중단됐어요")


# --- agents (PLAN Phase 5) -----------------------------------------------------------

# Default chat (v0.2): a chat message with no @mention runs Argos's own harness on the
# model picked for chat (`chat_*` app settings), with the main memory. Runs and replies
# need an agent row, so it has a hidden one: its name cannot be a user's agent handle
# (they start with a letter), and it is never listed, mentioned or shown as an agent.
DEFAULT_ASSISTANT = "_chat"
LEGACY_ASSISTANT = "argos"  # c34de5a's visible built-in; folded into the hidden one
CHAT_PROVIDER, CHAT_MODEL, CHAT_EFFORT = "chat_provider_id", "chat_model", "chat_effort"
CHAT_EFFORTS = ("low", "medium", "high")

BUILTIN_AGENTS: tuple[tuple[str, str, str, AgentBackend], ...] = (
    # Never shown as an agent; "Argos" is only how the model is told who it is.
    (DEFAULT_ASSISTANT, "Argos", "", AgentBackend.NATIVE),
    ("hermes", "Hermes", "H", AgentBackend.HERMES),
    ("claude", "Claude", "C", AgentBackend.CLAUDE_CODE),
    ("codex", "Codex", "Cx", AgentBackend.CODEX),
    ("local", "로컬 모델", "L", AgentBackend.OLLAMA),
)


async def list_agents(session: AsyncSession) -> Sequence[Agent]:
    """The agents a user sees and can @mention: built-ins, then custom ones (the default
    chat's hidden runner is not one of them)."""
    rows = await session.scalars(
        select(Agent)
        .where(Agent.name != DEFAULT_ASSISTANT)
        .order_by(Agent.is_builtin.desc(), Agent.created_at, Agent.name)
    )
    return rows.all()


async def get_agent(session: AsyncSession, agent_id: str) -> Agent:
    return await _get(session, Agent, agent_id)


async def default_assistant(session: AsyncSession) -> Agent | None:
    """The default chat's hidden runner (seeded at startup)."""
    return await session.scalar(select(Agent).where(Agent.name == DEFAULT_ASSISTANT))


async def set_run_model(session: AsyncSession, run_id: str, model: str) -> None:
    """Bookkeeping like the permission mode: no activity log."""
    run = await get_run(session, run_id)
    run.model = model
    await session.commit()


async def chat_settings(session: AsyncSession) -> dict[str, str | None]:
    """The model default chat uses: its connection (None: the inbox classifier's),
    model (None: the classifier's chat model, on that connection only) and reasoning
    effort (None: the model's own default)."""
    return {
        "provider_id": await get_setting(session, CHAT_PROVIDER),
        "model": await get_setting(session, CHAT_MODEL),
        "effort": await get_setting(session, CHAT_EFFORT),
    }


async def save_chat_settings(
    session: AsyncSession,
    changes: dict[str, str | None],
    actor: str,
    inherited_provider: str | None = None,
) -> dict[str, str | None]:
    """`inherited_provider`: the connection chat uses while none is set (the inbox
    classifier's; "mlx" when that is an in-app model), checked like a chosen one."""
    if (provider := changes.get("provider_id")) is not None:
        if provider not in providers.BUILT_IN:  # MLX, Claude Code, Codex have no row
            await _get(session, ModelProvider, provider)
    if (effort := changes.get("effort")) is not None and effort not in CHAT_EFFORTS:
        raise InvalidError(f"추론 수준은 {', '.join(CHAT_EFFORTS)} 중 하나예요")
    if (model := changes.get("model")) is not None and len(model) > 200:
        raise InvalidError("모델 이름이 너무 길어요")
    # The connection and model chat will use after this change (stored values where the
    # change leaves them), so a model-only change is checked against the connection too.
    provider = (
        changes.get("provider_id")
        if "provider_id" in changes
        else await get_setting(session, CHAT_PROVIDER)
    ) or inherited_provider
    model = changes.get("model") if "model" in changes else await get_setting(session, CHAT_MODEL)
    touched = "provider_id" in changes or "model" in changes  # not an effort-only change
    if touched and provider == providers.MLX_PROVIDER_ID and model is not None:
        if model not in local_mlx.MLX_MODELS:
            raise InvalidError("이 Mac (MLX)에 없는 모델이에요")
        if not local_mlx.chats(model):  # Tev1: a decision model, classification only
            raise InvalidError("분류 전용 모델이라 채팅에 쓸 수 없어요")
    keys = {"provider_id": CHAT_PROVIDER, "model": CHAT_MODEL, "effort": CHAT_EFFORT}
    for field, key in keys.items():
        if field in changes:
            await set_setting(session, key, changes[field] or None, actor)
    return await chat_settings(session)


async def find_agent(session: AsyncSession, handle: str) -> Agent | None:
    """@mention lookup by name or display name, case-insensitive."""
    key = handle.strip().lstrip("@").lower()
    for agent in await list_agents(session):
        if key in (agent.name.lower(), agent.display_name.lower().replace(" ", "")):
            return agent
    return None


AGENT_NAME = re.compile(r"^[a-z][a-z0-9_-]{1,39}$")
CUSTOM_BACKENDS = (
    AgentBackend.CLAUDE_CODE,
    AgentBackend.CODEX,
    AgentBackend.OLLAMA,
    AgentBackend.NATIVE,
)


async def _check_agent_fields(
    session: AsyncSession, fields: dict[str, Any], known_tools: Sequence[str], agent_id: str | None
) -> dict[str, Any]:
    """Custom agents (PLAN Phase 10): a lowercase @handle nobody else uses, a backend
    whose tools Argos can limit (Hermes brings its own), and tools Argos offers."""
    if "name" in fields:
        name = str(fields["name"]).strip().lower().lstrip("@")
        if not AGENT_NAME.match(name):
            raise InvalidError("이름은 영문 소문자로 시작하는 2~40자(소문자·숫자·-·_)예요")
        taken = await session.scalar(select(Agent).where(func.lower(Agent.name) == name))
        if taken is not None and taken.id != agent_id:
            raise ConflictError(f"@{name}은(는) 이미 있는 에이전트예요")
        fields["name"] = name
    if "display_name" in fields:
        fields["display_name"] = str(fields["display_name"]).strip()[:100]
        if not fields["display_name"]:
            raise InvalidError("표시 이름을 적어 주세요")
    if "backend" in fields and fields["backend"] not in CUSTOM_BACKENDS:
        raise InvalidError(
            "커스텀 에이전트는 Claude, Codex, 로컬 모델, Argos 하네스 위에서만 만들 수 있어요"
        )
    if "tools_json" in fields:
        tools = list(dict.fromkeys(fields["tools_json"] or []))
        unknown = [t for t in tools if t not in known_tools]
        if unknown:
            raise InvalidError(f"모르는 도구예요: {', '.join(unknown)}")
        fields["tools_json"] = tools
    if "avatar" in fields and fields["avatar"] is not None:
        fields["avatar"] = str(fields["avatar"]).strip()[:10] or None
    if fields.get("provider_id") is not None:
        if await session.get(ModelProvider, fields["provider_id"]) is None:
            raise InvalidError("없는 모델 연결이에요")
    if "send_images" in fields:
        fields["send_images"] = bool(fields["send_images"])
    return fields


# --- model providers (PLAN Phase 20) ---------------------------------------------------

PROVIDER_KINDS = ("ollama", "openai", "anthropic", "google")
STRICT_LOCALITIES = ("network", "cloud")  # the user may only mark a provider stricter


async def list_providers(session: AsyncSession) -> list[ModelProvider]:
    rows = await session.scalars(
        select(ModelProvider).order_by(ModelProvider.is_default.desc(), ModelProvider.name)
    )
    return list(rows.all())


async def get_provider(session: AsyncSession, provider_id: str) -> ModelProvider:
    return await _get(session, ModelProvider, provider_id)


async def _check_provider_fields(
    session: AsyncSession, fields: dict[str, Any], current: ModelProvider | None
) -> dict[str, Any]:
    if "name" in fields:
        name = str(fields["name"]).strip()[:60]
        if not name:
            raise InvalidError("연결 이름을 적어 주세요")
        taken = await session.scalar(
            select(ModelProvider).where(func.lower(ModelProvider.name) == name.lower())
        )
        if taken is not None and (current is None or taken.id != current.id):
            raise ConflictError(f"'{name}' 연결이 이미 있어요")
        fields["name"] = name
    kind = fields.get("kind", current.kind if current else None)
    if kind not in PROVIDER_KINDS:
        raise InvalidError("연결 종류는 Ollama, OpenAI 호환, Anthropic, Google 중 하나예요")
    if "base_url" in fields or "kind" in fields:
        url = fields.get("base_url", current.base_url if current else "")
        try:
            fields["base_url"] = providers.normalize_base_url(kind, str(url))
        except ValueError as exc:
            raise InvalidError(str(exc)) from exc
    strict = fields.get("strict_locality")
    if strict is not None and strict not in STRICT_LOCALITIES:
        raise InvalidError("위치는 더 엄격하게만 표시할 수 있어요")
    if "has_api_key" in fields:
        fields["has_api_key"] = bool(fields["has_api_key"])
    return fields


async def create_provider(
    session: AsyncSession, fields: dict[str, Any], actor: str
) -> ModelProvider:
    fields = await _check_provider_fields(session, dict(fields), None)
    allowed = ("name", "kind", "base_url", "has_api_key", "strict_locality")
    return await _create(
        session, ModelProvider(**{k: fields[k] for k in allowed if k in fields}), actor
    )


async def update_provider(
    session: AsyncSession, provider_id: str, changes: dict[str, Any], actor: str
) -> ModelProvider:
    provider = await _get(session, ModelProvider, provider_id)
    changes = await _check_provider_fields(session, dict(changes), provider)
    allowed = ("name", "kind", "base_url", "has_api_key", "strict_locality")
    return await _update(
        session, provider, {k: v for k, v in changes.items() if k in allowed}, actor
    )


async def check_provider_update(
    session: AsyncSession, provider_id: str, changes: dict[str, Any]
) -> None:
    """Raises what update_provider would, without saving: lets the caller refuse a bad
    edit before touching the Keychain."""
    provider = await _get(session, ModelProvider, provider_id)
    await _check_provider_fields(session, dict(changes), provider)


async def provider_usage(session: AsyncSession, provider_id: str) -> list[str]:
    """Where a provider is chosen, for the "in use" refusal."""
    agents = await session.scalars(
        select(Agent).where(Agent.provider_id == provider_id).order_by(Agent.name)
    )
    used = [f"@{a.name}" for a in agents.all()]
    if await get_setting(session, "classifier_provider_id") == provider_id:
        used.append("인박스 분류")
    return used


async def delete_provider(session: AsyncSession, provider_id: str, actor: str) -> None:
    provider = await _get(session, ModelProvider, provider_id)
    if provider.is_default:
        raise ConflictError("기본 연결은 지울 수 없어요")
    used = await provider_usage(session, provider_id)
    if used:
        raise ConflictError(f"{', '.join(used)}에서 쓰는 연결이에요")
    await _delete(session, provider, actor)


async def create_agent(
    session: AsyncSession, fields: dict[str, Any], known_tools: Sequence[str], actor: str
) -> Agent:
    fields = await _check_agent_fields(
        session, {"tools_json": [], **fields}, known_tools, agent_id=None
    )
    agent = Agent(**fields, is_builtin=False)
    return await _create(session, agent, actor)


async def update_agent(
    session: AsyncSession,
    agent_id: str,
    changes: dict[str, Any],
    known_tools: Sequence[str],
    actor: str,
) -> Agent:
    agent = await get_agent(session, agent_id)
    if agent.is_builtin:
        raise ConflictError("기본 에이전트는 바꿀 수 없어요")
    changes = await _check_agent_fields(session, changes, known_tools, agent_id=agent.id)
    old_name = agent.name
    agent = await _update(session, agent, changes, actor)
    if agent.name != old_name:
        await follow_digest_agent(session, old_name, agent.name, actor)
        dm = await session.scalar(
            select(Channel).where(
                Channel.kind == ChannelKind.DM, Channel.default_agent_id == agent.id
            )
        )
        if dm is not None:
            await _update(session, dm, {"name": f"dm-{agent.name}"}, actor)
    return agent


async def set_agent_model(
    session: AsyncSession, agent_id: str, model: str | None, actor: str
) -> Agent:
    """The model any agent answers with, built-in ones included (Hermes picks its own in
    its gateway). None: the tool's own default."""
    agent = await get_agent(session, agent_id)
    if agent.backend == AgentBackend.HERMES:
        raise InvalidError("Hermes 모델은 게이트웨이 설정에서 정해요")
    model = (model or "").strip() or None
    if model is not None and len(model) > 120:
        raise InvalidError("모델 이름이 너무 길어요")
    return await _update(session, agent, {"model": model}, actor)


# --- memory (v0.2) ---------------------------------------------------------------------

MAIN_MEMORY = "main"
MEMORY_LIMIT = 2000  # characters of one memory


def memory_scope(agent_name: str) -> str:
    """The default assistant reads and writes the main memory; every other agent has
    its own."""
    return MAIN_MEMORY if agent_name == DEFAULT_ASSISTANT else f"agent:{agent_name}"


async def list_memories(session: AsyncSession, scope: str, limit: int = 50) -> list[Memory]:
    """The scope's most recent memories, oldest first."""
    rows = await session.scalars(
        select(Memory).where(Memory.scope == scope).order_by(Memory.created_at.desc()).limit(limit)
    )
    return list(reversed(rows.all()))


async def remember(session: AsyncSession, scope: str, text: str, actor: str) -> Memory:
    text = text.strip()
    if not text:
        raise InvalidError("기억할 내용이 비었어요")
    if len(text) > MEMORY_LIMIT:
        raise InvalidError(f"기억은 {MEMORY_LIMIT}자까지예요")
    return await _create(session, Memory(scope=scope, text=text), actor)


async def forget(
    session: AsyncSession, memory_id: str, actor: str, *, scope: str = MAIN_MEMORY
) -> None:
    """Deletes one memory ("잊어 줘") of `scope` only: a bot's own memories are not
    reachable by id from the main memory's screen (another scope reads as not found)."""
    memory = await session.get(Memory, memory_id)
    if memory is None or memory.scope != scope:
        raise NotFoundError("memory", memory_id)
    await _delete(session, memory, actor)


async def delete_agent(session: AsyncSession, agent_id: str, actor: str) -> None:
    """Channels that had it as their default fall back to the app default; its 1:1
    conversation goes with it."""
    agent = await get_agent(session, agent_id)
    if agent.is_builtin:
        raise ConflictError("기본 에이전트는 지울 수 없어요")
    for channel in (
        await session.scalars(select(Channel).where(Channel.default_agent_id == agent.id))
    ).all():
        if channel.kind == ChannelKind.DM:
            await delete_channel(session, channel.id, actor, force=True)
        else:
            await _update(session, channel, {"default_agent_id": None}, actor)
    await follow_digest_agent(session, agent.name, None, actor)
    await _delete(session, agent, actor)


async def follow_digest_agent(session: AsyncSession, old: str, new: str | None, actor: str) -> None:
    """The morning digest's agent follows a rename; a deleted one falls back to the
    default agent (an empty setting). Callers reload the app settings."""
    if await get_setting(session, "morning_digest_agent") == old:
        await set_setting(session, "morning_digest_agent", new or "", actor)


async def set_agent_channels(
    session: AsyncSession, agent: Agent, channel_ids: Sequence[str], actor: str
) -> None:
    """Makes the agent the default (/ask) of these channels (YAML `default_channels`)."""
    for channel_id in channel_ids:
        channel = await get_channel(session, channel_id)
        if channel.default_agent_id != agent.id:
            await _update(session, channel, {"default_agent_id": agent.id}, actor)


async def default_agent(session: AsyncSession, channel: Channel, fallback: str) -> Agent | None:
    """Channel's default agent, else the app-wide default (`fallback` agent name)."""
    if channel.default_agent_id:
        agent = await session.get(Agent, channel.default_agent_id)
        if agent is not None:
            return agent
    return await find_agent(session, fallback)


async def ensure_dm_channel(session: AsyncSession, agent: Agent) -> Channel:
    channel = await session.scalar(
        select(Channel).where(Channel.kind == ChannelKind.DM, Channel.default_agent_id == agent.id)
    )
    if channel is not None:
        return channel
    return await _create(
        session,
        Channel(name=f"dm-{agent.name}", kind=ChannelKind.DM, default_agent_id=agent.id),
        "system",
    )


# --- debates (PLAN Phase 10) -----------------------------------------------------------


async def create_debate(
    session: AsyncSession,
    *,
    channel_id: str,
    topic: str,
    mode: str,
    participants: Sequence[str],
    moderator: str,
    max_rounds: int,
    use_tools: bool,
    actor: str,
) -> Debate:
    debate = Debate(
        channel_id=channel_id,
        topic=topic,
        mode=DebateMode(mode),
        participants_json=list(participants),
        moderator=moderator,
        max_rounds=max_rounds,
        use_tools=use_tools,
    )
    return await _create(session, debate, actor)


async def running_debate(session: AsyncSession, thread_root_id: str) -> Debate | None:
    return await session.scalar(
        select(Debate).where(
            Debate.thread_root_id == thread_root_id, Debate.status == DebateStatus.RUNNING
        )
    )


async def get_debate(session: AsyncSession, debate_id: str) -> Debate:
    return await _get(session, Debate, debate_id)


async def update_debate(
    session: AsyncSession, debate_id: str, changes: dict[str, Any], actor: str
) -> Debate:
    return await _update(session, await get_debate(session, debate_id), changes, actor)


async def get_run(session: AsyncSession, run_id: str) -> AgentRun:
    return await _get(session, AgentRun, run_id)


async def start_run(
    session: AsyncSession,
    *,
    agent: Agent,
    channel_id: str,
    trigger: Message,
    reply_thread_root_id: str | None,
    actor: str,
    job: tuple[Task, str, Path] | None = None,
    kind: str = "chat",
    parent: tuple[str, int] | None = None,
) -> tuple[AgentRun, Message]:
    """Creates the run and its (still empty) reply message, filled in when the run ends.
    `job` = (card, instructions, workspace) makes it a queued coding job."""
    run = AgentRun(
        agent_id=agent.id,
        channel_id=channel_id,
        thread_root_id=trigger.thread_root_id or trigger.id,
        trigger_message_id=trigger.id,
        kind=kind,
    )
    if parent is not None:  # ask_agent: (parent run id, depth)
        run.parent_run_id, run.depth = parent
    if job is not None:
        task, instructions, workspace = job
        run.kind, run.status = "job", RunStatus.QUEUED
        run.task_id, run.instructions, run.workspace = task.id, instructions, str(workspace)
    run = await _create(session, run, actor)
    reply = await create_message(
        session,
        channel_id=channel_id,
        body="",
        author_type=AuthorType.AGENT,
        author_id=agent.name,
        thread_root_id=reply_thread_root_id,
        actor=f"agent:{agent.name}",
        session_id=trigger.session_id if reply_thread_root_id is None else None,
    )
    await _update(session, reply, {"run_id": run.id}, "system")
    await _update(session, run, {"reply_message_id": reply.id}, "system")
    return run, reply


async def finish_run(
    session: AsyncSession,
    run_id: str,
    *,
    text: str,
    status: RunStatus,
    error: str | None,
    log: str | None = None,
) -> None:
    """The reply text and the run's end state in one commit: a reader never sees a
    finished run next to its still-empty reply."""
    run = await _get(session, AgentRun, run_id)
    reply = await session.get(Message, run.reply_message_id) if run.reply_message_id else None
    changes: dict[str, Any] = {"status": status, "error": error, "finished_at": datetime.now(UTC)}
    if log is not None:
        changes["log"] = log
    updates: list[tuple[Record, dict[str, Any]]] = []
    if reply is not None and text != reply.body:
        updates.append((reply, {"body": text}))
    updates.append((run, changes))
    await _update_all(session, updates, "system")


async def add_run_step(
    session: AsyncSession,
    run_id: str,
    *,
    kind: str,
    call_id: str | None = None,
    tool_name: str | None = None,
    args: dict[str, Any] | None = None,
    output: str | None = None,
    is_error: bool = False,
    approval_id: str | None = None,
) -> AgentRunStep:
    """One structured step of a native harness run (bookkeeping: no activity log; the
    runner streams it as agent.tool_call / tool_result / approval)."""
    seq = await session.scalar(
        select(func.coalesce(func.max(AgentRunStep.seq), 0)).where(AgentRunStep.run_id == run_id)
    )
    step = AgentRunStep(
        run_id=run_id,
        seq=(seq or 0) + 1,
        kind=kind,
        call_id=call_id,
        tool_name=tool_name,
        args_json=json.loads(json.dumps(args, default=str)) if args is not None else None,
        output=output,
        is_error=is_error,
        approval_id=approval_id,
    )
    session.add(step)
    await session.commit()
    return step


async def list_run_steps(session: AsyncSession, run_id: str) -> Sequence[AgentRunStep]:
    query = select(AgentRunStep).where(AgentRunStep.run_id == run_id).order_by(AgentRunStep.seq)
    return (await session.scalars(query)).all()


def effective_permission_mode(channel: Channel, default: str) -> PermissionMode:
    """The channel's choice, else the app-wide one (unknown values: the safer "ask")."""
    value = channel.permission_mode or default
    try:
        return PermissionMode(value)
    except ValueError:
        return PermissionMode.ASK


async def set_run_permission_mode(
    session: AsyncSession, run_id: str, mode: PermissionMode
) -> AgentRun:
    run = await _get(session, AgentRun, run_id)
    return await _update(session, run, {"permission_mode": mode.value}, "system")


async def mark_run_started(session: AsyncSession, run_id: str) -> AgentRun:
    """A queued job got its slot."""
    run = await _get(session, AgentRun, run_id)
    return await _update(
        session, run, {"status": RunStatus.RUNNING, "started_at": datetime.now(UTC)}, "system"
    )


LINKED_FOLDERS_MAX = 10


def check_linked_folder(raw: str, data_dir: Path, db_path: Path) -> str:
    """A local folder the user links to a channel (v0.2): an existing folder under the
    home folder (or an external volume), never the home folder itself, a hidden folder
    (~/.ssh, ~/.aws…), ~/Library, or anything holding Argos's own data. Returns it
    resolved (symlinks followed, so a link cannot smuggle in a refused place)."""
    text = raw.strip()
    if not text:
        raise InvalidError("폴더 경로를 적어 주세요")
    path = Path(text).expanduser()
    if not path.is_absolute():
        raise InvalidError(f"절대 경로나 ~로 시작하는 경로를 적어 주세요: {text}")
    path = path.resolve()
    if not path.is_dir():
        raise InvalidError(f"없는 폴더예요: {text}")
    home = Path.home().resolve()
    volumes = Path("/Volumes")
    if path.is_relative_to(home):
        inner = path.relative_to(home).parts
    elif path.is_relative_to(volumes) and len(path.relative_to(volumes).parts) >= 1:
        inner = path.relative_to(volumes).parts[1:]
    else:
        raise InvalidError(f"홈 폴더나 외장 볼륨 안의 폴더만 연결할 수 있어요: {text}")
    if path in (home, volumes) or (path.parent == volumes):
        raise InvalidError(f"너무 넓은 범위예요. 하위 폴더를 골라 주세요: {text}")
    if any(part.startswith(".") for part in inner) or (inner and inner[0] == "Library"):
        raise InvalidError(f"시스템·숨김 폴더는 연결할 수 없어요: {text}")
    for own in (data_dir.expanduser().resolve(), db_path.expanduser().resolve().parent):
        if own.is_relative_to(path) or path.is_relative_to(own):
            raise InvalidError(f"Argos 데이터가 들어 있는 폴더는 연결할 수 없어요: {text}")
    return str(path)


async def link_folder(
    session: AsyncSession, channel_id: str, raw: str, data_dir: Path, db_path: Path, actor: str
) -> Channel:
    channel = await get_channel(session, channel_id)
    if channel.kind not in (ChannelKind.COURSE, ChannelKind.PROJECT):
        raise InvalidError("과목·프로젝트 채널에만 폴더를 연결할 수 있어요")
    folder = await asyncio.to_thread(check_linked_folder, raw, data_dir, db_path)
    current = list(channel.linked_folders or [])
    if folder in current:
        return channel
    if len(current) >= LINKED_FOLDERS_MAX:
        raise InvalidError(f"폴더는 {LINKED_FOLDERS_MAX}개까지 연결할 수 있어요")
    return await _update(session, channel, {"linked_folders": [*current, folder]}, actor)


async def unlink_folder(session: AsyncSession, channel_id: str, folder: str, actor: str) -> Channel:
    channel = await get_channel(session, channel_id)
    current = list(channel.linked_folders or [])
    if folder not in current:
        raise NotFoundError("linked folder", folder)
    rest = [f for f in current if f != folder]
    return await _update(session, channel, {"linked_folders": rest or None}, actor)


def check_job_roots(
    requested: Sequence[str], db_path: Path, current: Sequence[Path] = ()
) -> list[str]:
    """Job directories the user allows (settings screen): existing folders, absolute or
    ~-relative, neither the filesystem root, the home folder itself, nor anything that
    holds Argos's own database. Folders already allowed are created if missing (the
    default one appears with the first job). Returns them resolved, without duplicates."""
    home = Path.home().resolve()
    known = {r.expanduser().resolve() for r in current}
    database = db_path.expanduser().resolve()
    roots: list[str] = []
    for raw in requested:
        text = raw.strip()
        if not text:
            continue
        path = Path(text).expanduser()
        if not path.is_absolute():
            raise InvalidError(f"절대 경로나 ~로 시작하는 경로를 적어 주세요: {text}")
        path = path.resolve()
        if path in known:
            path.mkdir(parents=True, exist_ok=True)
        if not path.is_dir():
            raise InvalidError(f"없는 폴더예요: {text}")
        if path in (Path(path.anchor), home):
            raise InvalidError(f"너무 넓은 범위예요. 하위 폴더를 골라 주세요: {text}")
        if database.is_relative_to(path):
            raise InvalidError(f"Argos 데이터가 들어 있는 폴더는 허용할 수 없어요: {text}")
        if str(path) not in roots:
            roots.append(str(path))
    if not roots:
        raise InvalidError("작업 디렉터리를 하나 이상 남겨 주세요")
    return roots


def _allowed_roots(roots: Sequence[Path]) -> list[Path]:
    allowed = [r.expanduser().resolve() for r in roots]
    if not allowed:
        raise InvalidError("허용된 작업 디렉터리가 없어요 (ARGOS_JOB_ROOTS)")
    return allowed


def _inside_roots(allowed: list[Path], requested: str) -> Path:
    """`requested`, relative to the first root or absolute, resolved (symlinks too, so
    they cannot point out); must be inside one of the roots."""
    path = Path(requested).expanduser()
    path = (path if path.is_absolute() else allowed[0] / path).resolve()
    if not any(path == root or path.is_relative_to(root) for root in allowed):
        roots_text = ", ".join(map(str, allowed))
        raise InvalidError(f"허용된 작업 디렉터리 밖이에요: {requested} (허용: {roots_text})")
    return path


def job_workspace(roots: Sequence[Path], requested: str | None, title: str) -> Path:
    """Where a job may write (PLAN §8.1: an allowlist): a requested path inside the
    roots; none requested → a new folder in the first root."""
    allowed = _allowed_roots(roots)
    if requested:
        path = _inside_roots(allowed, requested)
    else:
        slug = re.sub(r"[^0-9A-Za-z가-힣]+", "-", title).strip("-")[:40] or "job"
        path = allowed[0] / f"{slug}-{uuid.uuid4().hex[:6]}"
    path.mkdir(parents=True, exist_ok=True)
    return path


def coding_workspace(roots: Sequence[Path], requested: str) -> Path:
    """A channel's project folder for coding mode: an existing folder inside the same
    allowlist as jobs. Checked again at every run, in case the allowlist changed."""
    path = _inside_roots(_allowed_roots(roots), requested)
    if not path.is_dir():
        raise InvalidError(f"작업 폴더가 없어요: {requested}")
    return path


async def get_agent_session(session: AsyncSession, agent_id: str, key: str) -> str | None:
    return await session.scalar(
        select(AgentSession.external_id).where(
            AgentSession.agent_id == agent_id, AgentSession.session_key == key
        )
    )


async def set_agent_session(session: AsyncSession, agent_id: str, key: str, value: str) -> None:
    row = await session.scalar(
        select(AgentSession).where(
            AgentSession.agent_id == agent_id, AgentSession.session_key == key
        )
    )
    if row is None:
        await _create(
            session, AgentSession(agent_id=agent_id, session_key=key, external_id=value), "system"
        )
    elif row.external_id != value:
        await _update(session, row, {"external_id": value}, "system")


async def abandon_running_runs(session: AsyncSession) -> None:
    """At startup: runs that were streaming when the server stopped cannot resume."""
    query = select(AgentRun.id).where(AgentRun.status.in_([RunStatus.RUNNING, RunStatus.QUEUED]))
    for run_id in (await session.scalars(query)).all():
        await finish_run(
            session,
            run_id,
            text="",
            status=RunStatus.ERROR,
            error="서버가 다시 시작되어 중단됐어요",
        )
    running = select(Debate).where(Debate.status == DebateStatus.RUNNING)
    for debate in (await session.scalars(running)).all():
        await _update(
            session,
            debate,
            {"status": DebateStatus.ERROR, "error": "서버가 다시 시작되어 중단됐어요"},
            "system",
        )


# --- routines -------------------------------------------------------------------

STREAK_LOOKBACK_DAYS = 400


def _weekdays(value: str) -> str:
    digits = sorted(set(value))
    if not digits or any(d not in "0123456" for d in digits):
        raise InvalidError("weekdays must be digits 0 (Mon) … 6 (Sun), e.g. 01234")
    return "".join(digits)


def _scheduled(routine: Routine, day: date) -> bool:
    return str(day.weekday()) in routine.weekdays


def streak(routine: Routine, done_days: set[date], today: date) -> int:
    """Consecutive scheduled days done, counting back from today. Days the routine
    rests (weekdays not listed) are skipped; today not done yet does not break it."""
    count = 0
    day = today
    first = routine.created_at.date() - timedelta(days=STREAK_LOOKBACK_DAYS)
    while day >= first:
        if _scheduled(routine, day):
            if day in done_days:
                count += 1
            elif day != today:
                break
        day -= timedelta(days=1)
    return count


async def list_routines(
    session: AsyncSession, *, day: date, today: date
) -> list[tuple[Routine, bool, bool, int]]:
    """(routine, scheduled on `day`, done on `day`, streak as of `today`) per routine."""
    routines = (
        await session.scalars(select(Routine).order_by(Routine.sort_order, Routine.created_at))
    ).all()
    since = today - timedelta(days=STREAK_LOOKBACK_DAYS)
    checks = (
        await session.execute(
            select(RoutineCheck.routine_id, RoutineCheck.day).where(
                RoutineCheck.day >= min(since, day)
            )
        )
    ).all()
    done: dict[str, set[date]] = {}
    for routine_id, check_day in checks:
        done.setdefault(routine_id, set()).add(check_day)
    return [
        (
            r,
            _scheduled(r, day),
            day in done.get(r.id, set()),
            streak(r, done.get(r.id, set()), today),
        )
        for r in routines
    ]


async def create_routine(
    session: AsyncSession, *, title: str, actor: str, weekdays: str = "0123456"
) -> Routine:
    order = (await session.scalar(select(func.max(Routine.sort_order)))) or 0
    routine = Routine(title=title, weekdays=_weekdays(weekdays), sort_order=order + 1)
    return await _create(session, routine, actor)


async def update_routine(
    session: AsyncSession, routine_id: str, changes: dict[str, Any], actor: str
) -> Routine:
    if "weekdays" in changes:
        changes = changes | {"weekdays": _weekdays(changes["weekdays"])}
    return await _update(session, await _get(session, Routine, routine_id), changes, actor)


async def delete_routine(session: AsyncSession, routine_id: str, actor: str) -> None:
    """Also drops its check history (FK cascade)."""
    await _delete(session, await _get(session, Routine, routine_id), actor)


async def set_routine_check(
    session: AsyncSession, routine_id: str, *, day: date, done: bool, today: date, actor: str
) -> None:
    routine = await _get(session, Routine, routine_id)
    if day > today:
        raise InvalidError("미래 날짜는 체크할 수 없어요")
    if not _scheduled(routine, day):
        raise InvalidError("이 루틴을 쉬는 요일이에요")
    check = await session.scalar(
        select(RoutineCheck).where(RoutineCheck.routine_id == routine.id, RoutineCheck.day == day)
    )
    if done and check is None:
        await _create(session, RoutineCheck(routine_id=routine.id, day=day), actor)
    elif not done and check is not None:
        await _delete(session, check, actor)


# --- seed ---------------------------------------------------------------------


def load_seed(seed_path: Path) -> dict[str, Any]:
    if not seed_path.exists():
        return {}
    return tomllib.loads(seed_path.read_text(encoding="utf-8"))


async def _fold_legacy_assistant(session: AsyncSession) -> None:
    """c34de5a seeded the default assistant as a visible built-in `argos`. It becomes the
    hidden runner (same row, so its runs and memory stay), its model and connection
    become the chat settings, and its replies are attributed to the default chat. A
    user's own agent called `argos` (not built-in) is left alone."""
    legacy = await session.scalar(
        select(Agent).where(Agent.name == LEGACY_ASSISTANT, Agent.is_builtin.is_(True))
    )
    if legacy is None:
        return
    # Bulk bookkeeping first: the row update below commits the whole session.
    await session.execute(
        update(Message)
        .where(Message.author_type == AuthorType.AGENT, Message.author_id == LEGACY_ASSISTANT)
        .values(author_id=DEFAULT_ASSISTANT)
    )
    if await get_setting(session, "default_agent") == LEGACY_ASSISTANT:  # back to .env's
        await session.execute(sa_delete(AppSetting).where(AppSetting.key == "default_agent"))
    hidden = await default_assistant(session)
    if hidden is not None:  # both exist: keep the hidden one, move the runs over
        await session.execute(
            update(AgentRun).where(AgentRun.agent_id == legacy.id).values(agent_id=hidden.id)
        )
        await _delete(session, legacy, "system")
        return
    if legacy.model and await get_setting(session, CHAT_MODEL) is None:
        await set_setting_quietly(session, CHAT_MODEL, legacy.model)
        if legacy.provider_id:
            await set_setting_quietly(session, CHAT_PROVIDER, legacy.provider_id)
    await _update(
        session,
        legacy,
        {"name": DEFAULT_ASSISTANT, "display_name": "Argos", "avatar": "", "model": None},
        "system",
    )


async def seed_defaults(session: AsyncSession, config: dict[str, Any]) -> None:
    """Ensures the system channels, then loads the demo areas/channels from the seed
    config only into an empty database: afterwards the user owns the list and a
    deleted course must not come back on restart."""
    existing = await session.scalar(select(Channel.id).limit(1)) is not None
    if existing and await get_setting(session, CHANGELOG_SEEN) is None:
        # Updated from a version before the changelog (Phase 19): show what came
        # since. A new install records its own version on first open instead.
        await set_setting_quietly(session, CHANGELOG_SEEN, CHANGELOG_BEFORE)
    for order, name in enumerate(SYSTEM_CHANNELS, start=-len(SYSTEM_CHANNELS)):
        exists = await session.scalar(select(Channel.id).where(Channel.name == name))
        if exists is None:
            channel = Channel(name=name, kind=ChannelKind.SYSTEM, sort_order=order)
            await _create(session, channel, "system")
    await _fold_legacy_assistant(session)
    for name, display, avatar, backend in BUILTIN_AGENTS:
        if await session.scalar(select(Agent.id).where(Agent.name == name)) is None:
            agent = Agent(
                name=name, display_name=display, avatar=avatar, backend=backend, is_builtin=True
            )
            await _create(session, agent, "system")
    # Found by kind, not name, so renaming #일상 sticks across restarts.
    if await get_personal_channel(session) is None:
        taken = await session.scalar(select(Channel.id).where(Channel.name == PERSONAL_CHANNEL))
        name = PERSONAL_CHANNEL if taken is None else f"{PERSONAL_CHANNEL} (개인)"
        await _create(
            session, Channel(name=name, kind=ChannelKind.PERSONAL, sort_order=0), "system"
        )

    # Older versions allowed organised items directly in #inbox. Move them once so
    # the unified personal board/calendar includes them without changing message history.
    inbox = await session.scalar(
        select(Channel).where(Channel.name == "inbox", Channel.kind == ChannelKind.SYSTEM)
    )
    personal = await get_personal_channel(session)
    if inbox is not None and personal is not None:
        old_tasks = (
            select(Task)
            .where(Task.channel_id == inbox.id)
            .order_by(Task.status, Task.position, Task.id)
        )
        for task in (await session.scalars(old_tasks)).all():
            await update_task(session, task.id, {"channel_id": personal.id}, "system")
        for event in (
            await session.scalars(select(Event).where(Event.channel_id == inbox.id))
        ).all():
            await update_event(session, event.id, {"channel_id": personal.id}, "system")

    has_areas = await session.scalar(select(Area.id).limit(1)) is not None
    removed_areas = await session.scalar(
        select(ActivityLog.id)
        .where(ActivityLog.object_type == "area", ActivityLog.action == "deleted")
        .limit(1)
    )
    if has_areas or removed_areas is not None:
        return
    for area_order, area_cfg in enumerate(config.get("area", [])):
        area = await _create(
            session,
            Area(name=area_cfg["name"], icon=area_cfg.get("icon"), sort_order=area_order),
            "system",
        )
        for order, ch in enumerate(area_cfg.get("channel", [])):
            channel = Channel(
                name=ch["name"],
                kind=ChannelKind(ch.get("kind", ChannelKind.COURSE)),
                sort_order=order,
                area_id=area.id,
                vault_path=ch.get("vault_path"),
            )
            await _create(session, channel, "system")


# --- dreaming (v0.3) -------------------------------------------------------------------

DREAM_ACTOR = "system:dream"
DREAM_INTERVAL = "dream_interval_hours"


async def dream_interval_hours(session: AsyncSession, default: int) -> int:
    value = await get_setting(session, DREAM_INTERVAL)
    return default if value is None else int(value)


async def set_dream_interval_hours(session: AsyncSession, value: int, actor: str) -> None:
    if not 0 <= value <= 168:
        raise InvalidError("생각 주기는 0~168시간이어야 해요")
    await set_setting(session, DREAM_INTERVAL, value, actor)


async def create_dream_suggestion(
    session: AsyncSession,
    *,
    title: str,
    reason: str,
    kind: str,
    channel_id: str | None,
    action_label: str,
    prompt: str,
    fingerprint: str,
    expires_at: datetime,
) -> DreamSuggestion:
    if channel_id is not None and await session.get(Channel, channel_id) is None:
        channel_id = None  # deleted while the model was thinking
    row = DreamSuggestion(
        title=title,
        reason=reason,
        kind=kind,
        channel_id=channel_id,
        action_label=action_label,
        prompt=prompt,
        fingerprint=fingerprint,
        status="pending",
        expires_at=expires_at,
    )
    return await _create(session, row, DREAM_ACTOR)


async def settle_dream_suggestion(
    session: AsyncSession, dream_id: str, status: Literal["accepted", "dismissed"], actor: str
) -> DreamSuggestion:
    row = await _get(session, DreamSuggestion, dream_id)
    if row.status != "pending":
        raise ConflictError("이미 정한 제안이에요")
    return await _update(session, row, {"status": status}, actor)
