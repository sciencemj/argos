"""Dreaming: now and then a local model reads a snapshot of the user's tasks, events and
memories and suggests up to three things Argos could do (Today's "같이 정할 일").

Local only, always: it goes only to a model on this Mac or the user's network
(LocalityProbe at use time); with none enabled, nothing is sent. The snapshot still leaves
private spaces out, since an accepted suggestion becomes a #today turn the router may send
to a cloud model. The same idea is never offered twice (fingerprint of its title),
and an unanswered suggestion expires after 48 hours."""

import asyncio
import hashlib
import json
import logging
import re
import time
from collections.abc import Callable
from datetime import timedelta
from typing import Any, cast
from zoneinfo import ZoneInfo

from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from argos import outgoing, privacy, services
from argos.config import Settings
from argos.i18n import t
from argos.models import DreamSuggestion, Memory, ModelProvider, Space, Task, utcnow
from argos.providers import LLMFactory, LocalityProbe
from argos.router import JSON_OBJECT, load_config, resolve_tier
from argos.runtime import MlxChatLLM, Msg, complete
from argos.schemas import DreamOut, DreamRunOut
from argos.supervisor import Job, JobSupervisor
from argos.today import events_on
from argos.tools import usable_memory
from argos.ws import Hub

log = logging.getLogger(__name__)

ACTOR = "agent:dreaming"
SETTING = "dream"
MAX_PER_RUN = 3
LIFETIME = timedelta(hours=48)
TIMEOUT = 120.0  # seconds for the model's answer


def system_prompt() -> str:
    return t(
        """You are Argos's background planner. From the user's snapshot, suggest at most 3
small, concrete things Argos could do for the user now (split an overdue task, prepare for
an upcoming event, follow up on something). Skip anything already done. Reply with one JSON
object only, in Korean:
{"suggestions": [{"title": "짧은 제목", "body": "왜 필요한지 한 문장",
"prompt": "사용자가 Argos에게 보낼 요청 문장"}]}
An empty list is fine when nothing is useful.""",
        """You are Argos's background planner. From the user's snapshot, suggest at most 3
small, concrete things Argos could do for the user now (split an overdue task, prepare for
an upcoming event, follow up on something). Skip anything already done. Reply with one JSON
object only, in English:
{"suggestions": [{"title": "a short title", "body": "one sentence on why it is needed",
"prompt": "the request the user would send to Argos"}]}
An empty list is fine when nothing is useful.""",
    )


class _Idea(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    body: str = Field(default="", max_length=1000)
    prompt: str = Field(min_length=1, max_length=4000)


class _Ideas(BaseModel):
    suggestions: list[_Idea]


def fingerprint(title: str) -> str:
    """Same words, same idea: case, spacing and punctuation do not count."""
    words = re.sub(r"[^\w]+", " ", title.lower()).split()
    return hashlib.sha256(" ".join(words).encode()).hexdigest()[:32]


def parse(text: str) -> list[_Idea]:
    """The model's ideas; ValueError when the answer is not the asked JSON."""
    found = JSON_OBJECT.search(text)
    if found is None:
        raise ValueError("no JSON object in the answer")
    try:
        return _Ideas.model_validate(json.loads(found.group(0))).suggestions
    except (json.JSONDecodeError, ValidationError) as exc:
        raise ValueError(f"bad suggestions: {type(exc).__name__}") from exc


async def interval_hours(session: AsyncSession, settings: Settings) -> float:
    value = cast(dict[str, Any], await services.get_setting(session, SETTING) or {})
    return float(value.get("interval_hours", settings.dream_interval_hours))


async def pick_local(
    session: AsyncSession, where: LocalityProbe
) -> tuple[ModelProvider, str] | None:
    """The router's fast local model, if it runs on this Mac or the user's network now
    (checked at use time); None: nothing local is enabled."""
    providers = list(
        await session.scalars(
            select(ModelProvider)
            .where(ModelProvider.enabled.is_(True))
            .order_by(ModelProvider.created_at)
        )
    )
    await where.refresh(providers)
    config = await load_config(session)
    found = resolve_tier("fast_local", config, providers, True, where)
    if found is None or where(*found) == "cloud":
        return None
    return found


class Dreamer:
    def __init__(
        self,
        sessionmaker: async_sessionmaker[AsyncSession],
        hub: Hub,
        supervisor: JobSupervisor,
        settings: Settings,
        llm_factory: LLMFactory,
        where: LocalityProbe,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.sessionmaker = sessionmaker
        self.hub = hub
        self.supervisor = supervisor
        self.settings = settings
        self.llm_factory = llm_factory
        self.where = where
        self.clock = clock
        self.job: Job | None = None

    # Starting ------------------------------------------------------------------------

    def start(self) -> Job:
        """One run at a time (manual or timed): the check and the start happen in one
        step of the event loop, so two callers can never both start one."""
        if self.job is not None and not self.job.task.done():
            raise services.ConflictError("a Dreaming run is in progress", "dream_running")
        job = self.supervisor.start(t("제안 만들기", "Suggestions"), self._run(), kind="dreaming")
        self.job = job
        return job

    async def loop(self) -> None:
        """The JobSupervisor timer: a run every `interval_hours` (the first one interval
        after start), checked every `dream_check_interval` seconds; 0 hours = off."""
        last = self.clock()
        while True:
            await asyncio.sleep(self.settings.dream_check_interval)
            last = await self.tick(last)

    async def tick(self, last_run: float) -> float:
        """Starts a run when one is due and waits for it. Returns when the latest run
        started (`last_run` when none did)."""
        async with self.sessionmaker() as session:
            hours = await interval_hours(session, self.settings)
        now = self.clock()
        if hours <= 0 or now - last_run < hours * 3600:
            return last_run
        try:
            job = self.start()
        except services.ConflictError:
            return now  # a manual run is going on; it counts as this one
        await asyncio.wait([job.task])  # a failed or cancelled run never ends the loop
        return now

    # One run ---------------------------------------------------------------------------

    def _note(self, line: str) -> None:
        if self.job is not None:
            self.supervisor.note(self.job, line)

    async def _run(self) -> DreamRunOut:
        async with self.sessionmaker() as session:
            await self.expire(session)
            found = await pick_local(session, self.where)
            if found is None:
                self._note(
                    t(
                        "이 Mac이나 내 네트워크의 모델이 없어 건너뜀",
                        "Skipped: no model on this Mac or your network",
                    )
                )
                return DreamRunOut(created=[], skipped="no_local_provider")
            provider, model_id = found
            snapshot, sources = await self.snapshot(session)
            known = set(await session.scalars(select(DreamSuggestion.fingerprint)))
        self._note(f"{provider.name} · {model_id}")
        try:
            llm = await outgoing.connect(
                self.llm_factory,
                provider,
                model_id,
                self.where,
                self.sessionmaker,
                sources={privacy.LOCAL},
            )
            if isinstance(llm.inner, MlxChatLLM):
                llm.inner.keep_prompt = False
            messages = [
                Msg("system", system_prompt(), sources=set()),
                Msg("user", snapshot, sources=sources),
            ]
            answer = await asyncio.wait_for(complete(llm, messages), TIMEOUT)
            ideas = parse(answer.text)
        except Exception as exc:  # model down, timeout, bad JSON: try again next time
            log.info("dreaming failed: %s", type(exc).__name__)
            why = type(exc).__name__
            self._note(
                t(f"모델 답을 쓰지 못함 ({why})", f"Couldn't use the model's answer ({why})")
            )
            return DreamRunOut(created=[], skipped="model_error")
        created: list[DreamOut] = []
        async with self.sessionmaker() as session:
            for idea in ideas:
                key = fingerprint(idea.title)
                if key in known or len(created) >= MAX_PER_RUN:
                    continue
                known.add(key)
                row = await services.create(
                    session,
                    self.hub,
                    DreamSuggestion,
                    {
                        "fingerprint": key,
                        "title": idea.title,
                        "body": idea.body,
                        "prompt": idea.prompt,
                        "expires_at": utcnow() + LIFETIME,
                        "sources": sources,
                    },
                    ACTOR,
                )
                created.append(DreamOut.model_validate(row))
        n = len(created)
        self._note(t(f"제안 {n}개", f"{n} {'suggestion' if n == 1 else 'suggestions'}"))
        return DreamRunOut(created=created, skipped=None if created else "none_new")

    async def expire(self, session: AsyncSession) -> None:
        stale = await session.scalars(
            select(DreamSuggestion.id).where(
                DreamSuggestion.status == "pending", DreamSuggestion.expires_at <= utcnow()
            )
        )
        for suggestion_id in list(stale):
            changes = {"status": "expired"}
            await services.update(
                session, self.hub, DreamSuggestion, suggestion_id, changes, "system"
            )

    async def snapshot(self, session: AsyncSession) -> tuple[str, set[str]]:
        """The text and where it came from. Only what a cloud model may see now: an accepted
        suggestion becomes a #today turn that may go to one."""
        tz = ZoneInfo(self.settings.timezone)
        now = utcnow()
        today = now.astimezone(tz).date()
        names = {
            i: n
            for i, n in await session.execute(
                select(Space.id, Space.name).where(Space.private.is_(False))
            )
        }

        def when(value: Any) -> str:
            return value.astimezone(tz).strftime("%m-%d %H:%M") if value else "-"

        # Privacy is filtered inside each reading query; `names` only labels.
        public_tasks = select(Task).where(privacy.visible(Task))
        sources: set[str] = set()

        def seen[T](item: T) -> T:
            sources.update(privacy.of(item))
            return item

        lines = [f"Now: {now.astimezone(tz):%Y-%m-%d %H:%M (%a)}", "", "Open tasks:"]
        tasks = await session.scalars(
            public_tasks.where(Task.status != "done").order_by(Task.due_at).limit(30)
        )
        lines += [
            f"- [{t.status}] {t.title} (due {when(t.due_at)}, {names.get(t.space_id)})"
            for t in map(seen, tasks)
        ]
        lines += ["", "Events in the next 7 days:"]
        for offset in range(7):
            day = today + timedelta(days=offset)
            for e in await events_on(session, day, self.settings.timezone, public=sources):
                at = when(e.starts_at) if e.starts_at else f"{day:%m-%d} all day"
                lines.append(f"- {at} {e.title} ({names.get(e.space_id)})")
        done = await session.scalars(
            public_tasks.where(Task.status == "done").order_by(Task.updated_at.desc()).limit(10)
        )
        lines += ["", "Recently done:", *(f"- {t.title}" for t in map(seen, done))]
        memories = await session.scalars(
            select(Memory)
            .where(privacy.visible(Memory), usable_memory())
            .order_by(Memory.created_at.desc())
            .limit(10)
        )
        lines += ["", "Memories:", *(f"- {m.content}" for m in map(seen, memories))]
        return "\n".join(lines), sources
