"""A course channel's "recent LMS" digest: the last week's notices, materials and new
assignments (topped up with older ones to at least MIN_ITEMS), summarized in a few
bullets by the classifier's chat model (Ollama, Hermes or in-app MLX), and kept
in `lms_digest` so opening the channel never waits for a model.

The items themselves are read on every request (one query); the model runs only in the
background, one channel at a time, when those items changed since the stored digest
(`source_key`): after an LMS import adds or corrects a notice or an assignment, or when
a channel is opened whose digest is missing or out of date. Nothing is sent to a model
while AI notice summaries are turned off (`lms_summary_min_chars` 0)."""

import asyncio
import hashlib
import json
import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from argos import services
from argos.config import Settings
from argos.models import (
    Channel,
    ChannelKind,
    LmsDigest,
    LmsNotice,
    Message,
    SourceLink,
    Task,
    UTCDateTime,
)
from argos.summarizer import TextModel, parse_bullets

log = logging.getLogger(__name__)

DAYS = 7
MIN_ITEMS = 10  # a quiet week is topped up with older items, newest first
MAX_ITEMS = 30  # a busy week: the prompt stays a reasonable size
ITEM_CHARS = 600  # of each item's text sent to the model
MAX_TOKENS = 400
RETRY_FAILED = timedelta(minutes=30)
# Activity-stream and inbox items repeat the notices and assignments (course_lms.py).
SKIPPED_KINDS = ("activity", "conversation")

KIND_KO = {
    "assignment": "과제",
    "announcement": "공지",
    "attendance": "출결",
    "material": "자료",
    "notice": "알림",
}

PROMPT = {
    "ko": (
        "아래는 한 과목의 최근 LMS 공지·자료·과제다(최근 {days}일 것, 적으면 그 전 것까지 "
        "최근 {count}개). 학생이 챙겨야 할 것만 2~4개의 "
        "'- ' 불릿으로 한국어로 짧게 써라. 마감·시험·장소·변경 사항은 날짜와 함께 쓰고, 원문에 "
        "없는 내용은 쓰지 마라. 불릿 말고 다른 줄은 쓰지 마라."
    ),
    "en": (
        "Below are one course's latest LMS notices, materials and assignments (those of "
        "the last {days} days, or the latest {count} if there were fewer). "
        "Write only what the student needs to act on as 2-4 short '- ' bullets in English. "
        "Keep deadlines, exams, places and changes with their dates; add nothing that is "
        "not in the items. Write nothing but the bullets."
    ),
}


@dataclass(frozen=True)
class DigestItem:
    id: str  # the notice's message id, or the assignment's task id
    kind: str
    title: str
    url: str
    date: datetime  # when it was posted (notices) or added (assignments)
    due_at: datetime | None
    text: str
    summary: str | None

    def label(self, language: str) -> str:
        return self.kind if language == "en" else KIND_KO.get(self.kind, "LMS")


def is_recent(item: DigestItem, now: datetime, days: int = DAYS) -> bool:
    return item.date >= now - timedelta(days=days)


async def recent_items(
    session: AsyncSession, channel_id: str, now: datetime, days: int = DAYS
) -> list[DigestItem]:
    """The channel's LMS notices and materials posted and assignments added in the last
    `days` days, newest first; fewer than MIN_ITEMS are topped up with older ones. At
    most MAX_ITEMS."""
    posted = func.coalesce(LmsNotice.posted_at, Message.created_at, type_=UTCDateTime)
    notices = await session.execute(
        select(LmsNotice, Message.id, posted)
        .join(Message, Message.id == LmsNotice.message_id)
        .where(
            Message.channel_id == channel_id,
            LmsNotice.kind.is_(None) | LmsNotice.kind.not_in(SKIPPED_KINDS),
        )
        .order_by(posted.desc())
        .limit(MAX_ITEMS)
    )
    items = [
        DigestItem(
            id=message_id,
            kind=notice.kind or "notice",
            title=notice.title,
            url=notice.url,
            date=when,
            due_at=None,
            text=notice.text,
            summary=notice.summary,
        )
        for notice, message_id, when in notices.tuples()
    ]
    tasks = await session.execute(
        select(Task, SourceLink.container)
        .join(
            SourceLink,
            (SourceLink.object_id == Task.id)
            & (SourceLink.source == "learningx")
            & (SourceLink.object_type == "task"),
        )
        .where(Task.channel_id == channel_id)
        .order_by(Task.created_at.desc())
        .limit(MAX_ITEMS)
    )
    for task, url in tasks.tuples():
        parts = services.split_lms_body(task.description or "")
        _, text, link = parts if parts else (task.title, task.description or "", url or "")
        items.append(
            DigestItem(
                id=task.id,
                kind="assignment",
                title=task.title,
                url=link or url or "",
                date=task.created_at,
                due_at=task.due_at,
                text=text,
                summary=None,
            )
        )
    items.sort(key=lambda i: i.date, reverse=True)
    recent = sum(is_recent(i, now, days) for i in items)
    return items[: min(MAX_ITEMS, max(recent, MIN_ITEMS))]


def source_key(items: list[DigestItem]) -> str:
    """Which items a digest was written from, bodies included (a notice corrected on the
    LMS keeps its title and date). Not their summaries, which arrive later and would
    otherwise ask the model a second time for the same notices."""
    data = [
        (
            i.id,
            i.title,
            i.date.isoformat(),
            i.due_at.isoformat() if i.due_at else None,
            hashlib.sha256(i.text.encode()).hexdigest(),
        )
        for i in items
    ]
    return hashlib.sha256(json.dumps(data).encode()).hexdigest()


def prompt_text(items: list[DigestItem], settings: Settings) -> str:
    tz, language = settings.zoneinfo, settings.language
    blocks: list[str] = []
    for item in items:
        when = f"{item.date.astimezone(tz):%Y-%m-%d}"
        if item.due_at is not None:
            due = f"{item.due_at.astimezone(tz):%Y-%m-%d %H:%M}"
            when += f", due {due}" if language == "en" else f", 마감 {due}"
        body = (item.summary or item.text).strip()[:ITEM_CHARS]
        blocks.append(f"[{item.label(language)}] {item.title} ({when})\n{body}".strip())
    return "\n\n".join(blocks)


def needs_digest(row: LmsDigest | None, key: str, now: datetime, model_ready: bool) -> bool:
    """Whether the stored digest must be (re)written for items with `key`."""
    if row is None or row.source_key != key:
        return True
    if row.state == "unavailable":
        return model_ready  # a model was set up since
    if row.state == "failed":
        return model_ready and now - row.updated_at >= RETRY_FAILED
    return False


class LmsDigests:
    """Writes digests in the background, one channel at a time."""

    debounce = 3.0  # seconds: an import's burst of notices becomes one digest

    def __init__(
        self,
        sessionmaker: async_sessionmaker[AsyncSession],
        text_model: Callable[[], TextModel | None],
        settings: Callable[[], Settings],
        now: Callable[[], datetime],
    ) -> None:
        self._sessionmaker = sessionmaker
        self._text_model = text_model
        self._settings = settings
        self._now = now
        self._pending: set[str] = set()
        self._pending_messages: set[str] = set()  # notices: their message's channel
        self._soon: asyncio.TimerHandle | None = None
        self._worker: asyncio.Task[None] | None = None
        self._stopped = False

    def model_ready(self) -> bool:
        return self._text_model() is not None

    async def enabled(self, session: AsyncSession) -> bool:
        """AI notice summaries are on (Settings > LMS): digests use the same switch."""
        default = self._settings().lms_summary_min_chars
        return await services.lms_summary_min_chars(session, default) > 0

    def on_change(self, type_: str, data: dict[str, Any]) -> None:
        """Hub listener: a new or corrected LMS notice or assignment may date the digest.
        Unchanged items cost a query or two and no model call."""
        kind = data.get("object_type")
        obj: dict[str, Any] = data.get("object") or {}
        if type_ not in ("object.created", "object.updated", "message.created"):
            return
        if kind == "lms_notice":  # body-only corrections change only this row
            if message_id := obj.get("message_id"):
                self._pending_messages.add(message_id)
                self._schedule()
        elif kind == "task" or (
            kind == "message" and (type_ != "object.updated" or obj.get("author_type") == "system")
        ):
            if channel_id := obj.get("channel_id"):
                self.nudge(channel_id)

    def nudge(self, channel_id: str) -> None:
        """Something in the channel changed (an LMS import): look again shortly."""
        self._pending.add(channel_id)
        self._schedule()

    def _schedule(self) -> None:
        if self._stopped:
            return
        if self._soon is None:
            self._soon = asyncio.get_running_loop().call_later(self.debounce, self._fire)

    def request(self, channel_id: str) -> None:
        """A channel was opened with an out-of-date digest: write it now."""
        if self._stopped:
            return
        self._pending.add(channel_id)
        self._fire()

    def _fire(self) -> None:
        self._soon = None
        if self._stopped or not (self._pending or self._pending_messages):
            return
        if self._worker is not None and not self._worker.done():
            return  # the running worker picks the new channels up
        self._worker = asyncio.create_task(self._drain())

    async def _drain(self) -> None:
        while (self._pending or self._pending_messages) and not self._stopped:
            try:
                if self._pending_messages:  # notices name their message, not the channel
                    ids, self._pending_messages = self._pending_messages, set()
                    async with self._sessionmaker() as session:
                        rows = await session.scalars(
                            select(Message.channel_id).where(Message.id.in_(ids))
                        )
                        self._pending.update(rows)
                    continue
                await self.refresh(self._pending.pop())
            except Exception:
                log.exception("course LMS digest failed")

    async def refresh(self, channel_id: str) -> LmsDigest | None:
        """Writes the channel's digest if its items changed (or it failed long ago)."""
        settings = self._settings()
        now = self._now()
        model = self._text_model()
        async with self._sessionmaker() as session:
            channel = await session.get(Channel, channel_id)
            if channel is None or channel.kind != ChannelKind.COURSE:
                return None
            items = await recent_items(session, channel_id, now)
            key = source_key(items)
            row = await services.get_lms_digest(session, channel_id)
            ready = model is not None and await self.enabled(session)
            if not items or not needs_digest(row, key, now, ready):
                return row
            if model is None or not ready:  # no model, or AI summaries turned off
                return await services.save_lms_digest(
                    session,
                    channel_id,
                    source_key=key,
                    digest=None,
                    state="unavailable",
                    item_count=len(items),
                )
        text = prompt_text(items, settings)  # the model runs without a session open
        system = PROMPT.get(settings.language, PROMPT["ko"]).format(days=DAYS, count=MIN_ITEMS)
        digest: str | None = None
        try:
            async with asyncio.timeout(settings.classifier_timeout * 2):
                digest = parse_bullets(await model.complete(system, text, max_tokens=MAX_TOKENS))
        except Exception as exc:  # a model that is down or rambles: try again later
            log.warning("course LMS digest not written: %s", type(exc).__name__)
        async with self._sessionmaker() as session:
            return await services.save_lms_digest(
                session,
                channel_id,
                source_key=key,
                digest=digest,
                state="ready" if digest else "failed",
                item_count=len(items),
            )

    async def wait(self) -> None:
        """Tests: until the pending digests are written."""
        while self._soon is not None or (self._worker is not None and not self._worker.done()):
            if self._worker is not None:
                await asyncio.gather(self._worker, return_exceptions=True)
            else:
                await asyncio.sleep(0.01)

    async def stop(self) -> None:
        self._stopped = True
        if self._soon is not None:
            self._soon.cancel()
            self._soon = None
        worker, self._worker = self._worker, None
        if worker is not None:
            worker.cancel()
            await asyncio.gather(worker, return_exceptions=True)
