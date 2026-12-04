"""Dreaming (v0.3): a background reflection that proposes ideas for the Today page.

Every few hours (`dream_interval_hours`, 0 = off; "지금 생각해보기" runs one now) the
Dreamer reads a compact, read-only snapshot of the user's week (events, deadlines, LMS
notices, recent messages, routines, main memories and the ideas it already offered) and
asks the classifier's chat model for up to three specific suggestions as JSON. Valid,
new ones are saved as `dream_suggestion` rows through `services` (so the page refreshes
over the hub) and show in "같이 정할 일"; accepting one sends its `prompt` into the
#today main chat. No model, a model that is down or a reply that is not JSON: nothing is
saved and the next pass tries again.
"""

import asyncio
import hashlib
import json
import logging
import re
from collections.abc import Awaitable, Callable
from datetime import datetime, time, timedelta
from typing import Any, Literal, cast
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from argos import providers, services
from argos.config import Settings
from argos.models import (
    AuthorType,
    Channel,
    ChannelKind,
    DreamSuggestion,
    LmsNotice,
    Message,
    Task,
    TaskStatus,
)
from argos.summarizer import TextModel

log = logging.getLogger(__name__)

DreamKind = Literal["prep", "follow_up", "focus", "routine", "check_in"]
MAX_IDEAS = 3
TTL = timedelta(hours=48)  # an idea nobody acted on fades after this
REMEMBER = timedelta(days=14)  # ideas this recent (any status) are not offered again
EVENTS_DAYS = 7
MAX_LINES = 12  # per snapshot section
MESSAGE_CHARS = 160
MAX_TOKENS = 900
LAST_RUN = "dream_last_run"

PROMPT = {
    "ko": """너는 사용자의 개인 비서 Argos야. 아래 사용자의 최근 상황을 보고, 지금 먼저 제안하면
실제로 도움이 될 일을 최대 {count}개 골라. 막연한 조언 말고 구체적인 일정·마감·메모에 근거해.
"이미 제안한 것"과 같거나 비슷한 것은 다시 내지 마. 도움이 될 게 없으면 빈 목록을 내.
JSON만 출력해: {{"suggestions": [{{"kind": "prep|follow_up|focus|routine|check_in",
"title": "한 줄 제안(60자 이내)", "reason": "왜 지금인지 한두 문장",
"channel": "관련 채널 이름 또는 null", "action_label": "버튼 글(12자 이내)",
"prompt": "수락하면 Argos에게 보낼 요청 한두 문장"}}]}}""",
    "en": """You are Argos, the user's personal assistant. From the user's recent context
below, pick at most {count} things worth proactively suggesting right now. Be specific and
grounded in actual events, deadlines and notes, not generic advice. Do not repeat anything
under "Already suggested" or close to it. If nothing helps, return an empty list.
Output only JSON: {{"suggestions": [{{"kind": "prep|follow_up|focus|routine|check_in",
"title": "one-line suggestion (under 60 chars)", "reason": "one or two sentences on why now",
"channel": "related channel name or null", "action_label": "button text (under 3 words)",
"prompt": "one or two sentences Argos should act on if accepted"}}]}}""",
}


class DreamIdea(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    kind: DreamKind
    title: str = Field(min_length=2, max_length=200)
    reason: str = Field(min_length=2, max_length=600)
    channel: str | None = Field(default=None, max_length=200)
    action_label: str = Field(min_length=1, max_length=60)
    prompt: str = Field(min_length=2, max_length=2000)

    @field_validator("prompt")
    @classmethod
    def _plain_prompt(cls, value: str) -> str:
        """A model-written prompt is chat text, never a slash command (/job, /task...)."""
        value = value.lstrip("/\\ \t\n")
        if len(value) < 2:
            raise ValueError("prompt is empty")
        return value


def fingerprint(kind: str, title: str) -> str:
    """Same idea, same print: case, spacing and punctuation do not make it new."""
    words = re.sub(r"[^\w]+", " ", title.casefold()).split()
    return hashlib.sha256(f"{kind}:{' '.join(words)}".encode()).hexdigest()[:32]


def _json_payload(content: str) -> object:
    """The model's JSON, also when wrapped in a code fence or a sentence."""
    text = re.sub(r"```(?:json)?", "", content).strip()
    try:
        return json.loads(text)
    except ValueError:
        pass
    start = min((i for i in (text.find("{"), text.find("[")) if i >= 0), default=-1)
    end = max(text.rfind("}"), text.rfind("]"))
    if start < 0 or end <= start:
        raise ValueError("no JSON in the reply")
    return json.loads(text[start : end + 1])


def parse_ideas(content: str) -> list[DreamIdea]:
    """Valid ideas from the reply (invalid items are skipped), at most MAX_IDEAS.
    Raises ValueError when the reply is not JSON at all."""
    payload: Any = _json_payload(content)
    items: Any = (
        cast(dict[str, Any], payload).get("suggestions") if isinstance(payload, dict) else payload
    )
    if not isinstance(items, list):
        raise ValueError("no suggestion list")
    ideas: list[DreamIdea] = []
    for item in cast(list[Any], items):
        try:
            idea = DreamIdea.model_validate(item)
        except ValidationError:
            continue
        ideas.append(idea)
        if len(ideas) == MAX_IDEAS:
            break
    return ideas


def _when(moment: datetime, tz: ZoneInfo) -> str:
    return moment.astimezone(tz).strftime("%m-%d %a %H:%M")


async def snapshot(session: AsyncSession, *, now: datetime, tz: ZoneInfo) -> str:
    """What the model sees: short lines per section, read-only."""
    today = now.astimezone(tz).date()
    day_start = datetime.combine(today, time(), tzinfo=tz)
    channels = {c.id: c for c in (await session.scalars(select(Channel))).all()}

    def where(channel_id: str | None) -> str:
        channel = channels.get(channel_id or "")
        if channel is None or channel.kind == ChannelKind.SYSTEM:
            return ""
        return f" [{channel.name}]"

    out = [f"Now: {_when(now, tz)} ({tz.key})"]

    events = await services.list_events(
        session, start=now, end=day_start + timedelta(days=EVENTS_DAYS), tz=tz
    )
    lines: list[str] = []
    for event in list(events)[:MAX_LINES]:
        if event.starts_at is not None:
            at = _when(event.starts_at, tz)
        else:
            at = f"{event.start_date} (all day)"
        lines.append(f"- {at} {event.title}{where(event.channel_id)}")
    out += ["", f"Events, next {EVENTS_DAYS} days:", *(lines or ["- none"])]

    tasks = (
        await session.scalars(
            select(Task)
            .where(
                Task.status != TaskStatus.DONE,
                Task.due_at.is_not(None),
                Task.due_at < day_start + timedelta(days=EVENTS_DAYS),
            )
            .order_by(Task.due_at)
            .limit(MAX_LINES)
        )
    ).all()
    lines = []
    for task in tasks:
        assert task.due_at is not None
        late = " (overdue)" if task.due_at < now else ""
        lines.append(f"- due {_when(task.due_at, tz)}{late}: {task.title}{where(task.channel_id)}")
    out += ["", "Open deadlines:", *(lines or ["- none"])]

    notices = (
        await session.execute(
            select(LmsNotice.title, Message.channel_id)
            .join(Message, Message.id == LmsNotice.message_id)
            .where(LmsNotice.created_at >= now - timedelta(days=3))
            .order_by(LmsNotice.created_at.desc())
            .limit(MAX_LINES)
        )
    ).all()
    lines = [f"- {title}{where(channel_id)}" for title, channel_id in notices]
    out += ["", "LMS notices, last 3 days:", *(lines or ["- none"])]

    messages = (
        await session.scalars(
            select(Message)
            .where(
                Message.author_type == AuthorType.USER,
                Message.created_at >= now - timedelta(days=2),
            )
            .order_by(Message.created_at.desc())
            .limit(MAX_LINES)
        )
    ).all()
    lines = [
        f"- {_when(m.created_at, tz)}{where(m.channel_id)}: "
        + " ".join(m.body.split())[:MESSAGE_CHARS]
        for m in reversed(messages)
    ]
    out += ["", "What the user wrote recently:", *(lines or ["- none"])]

    routines = await services.list_routines(session, day=today, today=today)
    lines = [
        f"- {r.title}: {'done' if done else 'not yet'} today, streak {streak}"
        for r, scheduled, done, streak in routines
        if scheduled
    ][:MAX_LINES]
    out += ["", "Routines today:", *(lines or ["- none"])]

    memories = await services.list_memories(session, services.MAIN_MEMORY, limit=MAX_LINES)
    out += ["", "What Argos remembers:", *([f"- {m.text}" for m in memories] or ["- none"])]

    earlier = (
        await session.scalars(
            select(DreamSuggestion)
            .where(DreamSuggestion.created_at >= now - REMEMBER)
            .order_by(DreamSuggestion.created_at.desc())
            .limit(MAX_LINES * 2)
        )
    ).all()
    lines = [f"- ({d.status}) {d.title}" for d in earlier]
    out += ["", "Already suggested (do not repeat):", *(lines or ["- none"])]
    return "\n".join(out)


def _channel_id(name: str | None, channels: dict[str, Channel]) -> str | None:
    if not name:
        return None
    wanted = name.strip().lstrip("#").casefold()
    for channel in channels.values():
        if channel.kind != ChannelKind.DM and wanted in (channel.id, channel.name.casefold()):
            return channel.id
    return None


async def automatic_allowed(settings: Settings) -> bool:
    """Periodic passes send recent messages and main memories to the writer, so they run
    only on this Mac (in-app MLX) or an Ollama on this device or the local network whose
    model is not an Ollama cloud model. Anything else (cloud providers, Hermes) thinks
    only when the user asks ("새로 생각해보기")."""
    if settings.classifier_provider == "mlx":
        return True
    if settings.classifier_provider != "ollama":
        return False
    p = providers.classifier_provider(settings)
    model = providers.classifier_writer(settings)
    if p.kind != "ollama" or p.locality == "cloud" or not model:
        return False
    if providers.cloud_model_name(model):
        return False
    try:  # a cloud model copied under a local name still runs remotely
        return await providers.remote_host(p, model) is None
    except providers.ProviderError:
        return False


class Dreamer:
    """The periodic loop plus `dream()`, which runs one pass. Passes run one at a time;
    a trigger that arrives while one runs gets that pass's result instead of a second."""

    tick = 60.0  # seconds between checks of whether a pass is due

    def __init__(
        self,
        sessionmaker: async_sessionmaker[AsyncSession],
        text_model: Callable[[Settings], TextModel | None],
        settings: Callable[[], Settings],
        now: Callable[[], datetime],
        local: Callable[[Settings], Awaitable[bool]] = automatic_allowed,
    ) -> None:
        self._sessionmaker = sessionmaker
        self._local = local
        self._stopped = False
        self._active: set[asyncio.Task[int]] = set()  # running passes, manual or scheduled
        self._text_model = text_model
        self._settings = settings
        self._now = now
        self._lock = asyncio.Lock()
        self._passes = 0
        self._last = 0
        self._task: asyncio.Task[None] | None = None

    def model_ready(self) -> bool:
        return self._text_model(self._settings()) is not None

    async def interval_hours(self) -> int:
        async with self._sessionmaker() as session:
            return await services.dream_interval_hours(
                session, self._settings().dream_interval_hours
            )

    async def dream(self, *, automatic: bool = False) -> int:
        """One pass now; returns how many new ideas were saved. `automatic` (the periodic
        loop) runs only for a writer on this device or network (automatic_allowed)."""
        seen = self._passes
        async with self._lock:
            if self._passes != seen:  # a pass finished while this one waited: share it
                return self._last
            if self._stopped:
                return 0
            # Its own task, so stop() can cancel and await it whoever started it; a
            # cancelled caller cancels it too.
            run = asyncio.create_task(self._dream(automatic))
            self._active.add(run)
            run.add_done_callback(self._active.discard)
            try:
                self._last = await run
            finally:
                self._passes += 1
            return self._last

    async def _dream(self, automatic: bool) -> int:
        # One settings snapshot for the locality check and the model it builds, so a
        # model switch mid-pass cannot send an automatic pass to a remote writer.
        settings = self._settings()
        if automatic and not await self._local(settings):
            return 0
        model = self._text_model(settings)
        if model is None:
            return 0
        now = self._now()
        tz = ZoneInfo(settings.timezone)
        async with self._sessionmaker() as session:
            context = await snapshot(session, now=now, tz=tz)
            await services.set_setting_quietly(session, LAST_RUN, now.isoformat())
        system = PROMPT.get(settings.language, PROMPT["ko"]).format(count=MAX_IDEAS)
        try:  # the model runs without a session open
            async with asyncio.timeout(settings.classifier_timeout * 3):
                reply = await model.complete(system, context, max_tokens=MAX_TOKENS)
            ideas = parse_ideas(reply)
        except Exception as exc:  # down, slow or not JSON: try again next pass
            log.warning("dreaming produced nothing: %s", type(exc).__name__)
            return 0
        saved = 0
        async with self._sessionmaker() as session:
            channels = {c.id: c for c in (await session.scalars(select(Channel))).all()}
            known = set(
                (
                    await session.scalars(
                        select(DreamSuggestion.fingerprint).where(
                            DreamSuggestion.created_at >= now - REMEMBER
                        )
                    )
                ).all()
            )
            for idea in ideas:
                print_ = fingerprint(idea.kind, idea.title)
                if print_ in known:
                    continue
                known.add(print_)
                await services.create_dream_suggestion(
                    session,
                    title=idea.title,
                    reason=idea.reason,
                    kind=idea.kind,
                    channel_id=_channel_id(idea.channel, channels),
                    action_label=idea.action_label,
                    prompt=idea.prompt,
                    fingerprint=print_,
                    expires_at=now + TTL,
                )
                saved += 1
        return saved

    async def _due(self) -> bool:
        hours = await self.interval_hours()
        if hours <= 0 or not self.model_ready():
            return False
        async with self._sessionmaker() as session:
            last = await services.get_setting(session, LAST_RUN)
            if last is None:  # first start: wait one interval rather than load a model now
                await services.set_setting_quietly(session, LAST_RUN, self._now().isoformat())
                return False
        return self._now() - datetime.fromisoformat(str(last)) >= timedelta(hours=hours)

    def start(self) -> None:
        async def loop() -> None:
            while True:
                await asyncio.sleep(self.tick)
                try:
                    if await self._due():
                        await self.dream(automatic=True)
                except Exception:
                    log.exception("dreaming pass failed")

        self._task = asyncio.create_task(loop())

    async def stop(self) -> None:
        """Cancels the loop and every running pass (also one a request started) and waits
        for them, so none touches the database after the engine is disposed."""
        self._stopped = True
        tasks: list[asyncio.Task[Any]] = [*self._active]
        if self._task is not None:
            tasks.append(self._task)
        self._task = None
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
