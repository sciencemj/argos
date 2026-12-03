"""Agent runs (PLAN Phase 5): who answers a message, and streaming their answers.

Routing (user decision 2026-09-25): plain messages are capture (inbox); agents answer
only when addressed —
  1. @mentions in the message (several → parallel, one → the thread sticks to it)
  2. a reply in a thread that is stuck to an agent
  3. any message in an agent's DM channel
  4. /ask → the channel's default agent, else the app-wide default
Each run streams `agent.token` / `agent.status` over the WebSocket and writes the
finished text to its reply message once, so SQLite sees one write per run.
"""

import asyncio
import logging
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from argos import attachments, course_lms, knowledge, providers, services
from argos.agents import (
    AgentAdapter,
    AgentUnavailable,
    ApprovalNeeded,
    Failure,
    Status,
    Token,
    ToolCall,
    ToolResult,
    Turn,
    build_adapter,
    local_target,
)
from argos.approval_waits import approval_waits
from argos.config import Settings
from argos.debate import DebateRunner
from argos.harness import HarnessRun, ToolDef
from argos.hub import hub
from argos.models import (
    Agent,
    AgentBackend,
    AuthorType,
    Channel,
    ChannelKind,
    Event,
    Message,
    RunStatus,
    Task,
    TaskStatus,
)
from argos.skills import SkillCache, SkillLister, apply_skill, list_skills, parse_call
from argos.usage import UsageMonitor, busy_note

# Agents whose plan usage Argos reads (PLAN Phase 9).
USAGE_PROVIDER = {AgentBackend.CLAUDE_CODE: "claude", AgentBackend.CODEX: "codex"}

log = logging.getLogger(__name__)

MENTION = re.compile(r"(?<![\w@])@([A-Za-z0-9_\-가-힣]+)")
TRANSCRIPT_LIMIT = 30  # messages sent back to an agent
WS_OUTPUT_LIMIT = 4000  # characters of a tool result sent over the WebSocket
# Backends whose runs get a HarnessRun: tool cards, Argos approvals, linked folders,
# ask_agent (the native harness, and Claude through its SDK bridge).
HARNESS_BACKENDS = (AgentBackend.NATIVE, AgentBackend.CLAUDE_CODE)
WEEKDAY_KO = "월화수목금토일"


async def mentioned_agents(session: AsyncSession, text: str) -> list[Agent]:
    found: list[Agent] = []
    for handle in MENTION.findall(text):
        agent = await services.find_agent(session, handle)
        if agent is not None and agent not in found:
            found.append(agent)
    return found


def time_line(settings: Settings, now: datetime) -> str:
    tz: ZoneInfo = settings.zoneinfo
    if settings.language == "en":
        return f"Current time: {now:%Y-%m-%d %H:%M} {tz.key}"
    return f"현재 시각: {now:%Y-%m-%d} ({WEEKDAY_KO[now.weekday()]}) {now:%H:%M} {tz.key}"


def language_line(settings: Settings) -> str:
    if settings.language == "en":
        return "Reply briefly and clearly in English."
    return "한국어로 짧고 분명하게 답한다."


def chat_agent(runner: Agent, chat: dict[str, str | None]) -> tuple[Agent, str | None]:
    """The default chat's hidden runner as an unsaved copy carrying the chat model and
    connection (all core tools), and the reasoning effort to ask for."""
    # Claude Code or Codex picked: their own adapter (agents.build_adapter), not the harness.
    cli = {
        providers.CLAUDE_PROVIDER_ID: AgentBackend.CLAUDE_CODE,
        providers.CODEX_PROVIDER_ID: AgentBackend.CODEX,
    }.get(chat["provider_id"] or "")
    copy = Agent(
        id=runner.id,
        name=runner.name,
        display_name=runner.display_name,
        backend=cli or AgentBackend.NATIVE,
        is_builtin=True,
        model=chat["model"],
        provider_id=None if cli else chat["provider_id"],
        tools_json=None,
        send_images=False,
    )
    return copy, chat["effort"]


MEMORY_SHOWN = 30  # most recent memories put into the context
MEMORY_CONTEXT_LIMIT = 4000  # characters of them


async def memory_lines(session: AsyncSession, agent: Agent, settings: Settings) -> list[str]:
    """The agent's memory (the default assistant's is Argos's main memory), newest last,
    and how to add to it."""
    rows = await services.list_memories(
        session, services.memory_scope(agent.name), limit=MEMORY_SHOWN
    )
    en = settings.language == "en"
    lines = [
        "Save lasting facts the user tells you to remember with the remember tool."
        if en
        else "사용자가 기억해 달라고 하거나 계속 쓸 사실은 remember 도구로 저장해라."
    ]
    if rows:
        lines.append("Your memory:" if en else "기억해 둔 것:")
        # The guidance and header always stay; entries fill the rest of the budget,
        # newest first, and are shown oldest first.
        budget = MEMORY_CONTEXT_LIMIT - sum(len(line) + 1 for line in lines)
        kept: list[str] = []
        for memory in reversed(rows):
            entry = f"- {memory.text}"
            if len(entry) + 1 > budget:
                break
            kept.append(entry)
            budget -= len(entry) + 1
        lines += reversed(kept)
    return lines


async def build_context(
    session: AsyncSession,
    agent: Agent,
    channel: Channel,
    settings: Settings,
    question: str = "",
) -> str:
    """System context: who the agent is, where it is talking, what is open there
    (PLAN Phase 5 "컨텍스트 주입", capped at settings.context_limit characters), and in
    a course channel the LMS items most related to `question` (Phase 16d, up to
    settings.lms_context_limit more)."""
    tz: ZoneInfo = settings.zoneinfo
    now = datetime.now(UTC).astimezone(tz)
    if settings.language == "en":
        kind = {
            "course": "course",
            "project": "project",
            "personal": "personal",
            "dm": "direct message",
        }.get(channel.kind, "shared")
        lines = [
            f'You are "{agent.display_name}", an agent in Argos, a personal productivity app.',
            time_line(settings, now),
            f"Conversation: #{channel.name} ({kind})",
            "Use Argos tools to create or change tasks and events when possible. "
            "Deletion requires user approval.",
            language_line(settings),
        ]
    else:
        kind = {"course": "과목", "project": "프로젝트", "personal": "일상", "dm": "1:1 대화"}.get(
            channel.kind, "공용"
        )
        lines = [
            f"너는 개인 일정·학업 관리 앱 Argos 안에서 사용자와 대화하는 에이전트 "
            f'"{agent.display_name}"다.',
            time_line(settings, now),
            f"대화 위치: #{channel.name} ({kind})",
            "일정·할 일을 기록하거나 바꿀 때는 가능하면 Argos 도구를 써라. "
            "삭제는 사용자 승인이 필요하다.",
            language_line(settings),
        ]
    if channel.kind not in (ChannelKind.DM, ChannelKind.SYSTEM):
        tasks = (
            await session.scalars(
                select(Task)
                .where(Task.channel_id == channel.id, Task.status != TaskStatus.DONE)
                .order_by(Task.due_at.is_(None), Task.due_at)
                .limit(10)
            )
        ).all()
        if tasks:
            lines.append(
                "Open tasks in this channel:"
                if settings.language == "en"
                else "이 채널의 열린 할 일:"
            )
            for t in tasks:
                due = ""
                if t.due_at:
                    prefix = "due" if settings.language == "en" else "마감"
                    due = f", {prefix} {t.due_at.astimezone(tz):%m/%d %H:%M}"
                lines.append(f"- {t.title} ({t.status}{due})")
        events = (
            await session.scalars(
                select(Event)
                .where(Event.channel_id == channel.id, Event.starts_at >= datetime.now(UTC))
                .order_by(Event.starts_at)
                .limit(5)
            )
        ).all()
        if events:
            lines.append("Upcoming events:" if settings.language == "en" else "다가오는 일정:")
            lines += [
                f"- {e.title} ({e.starts_at.astimezone(tz):%m/%d %H:%M})"
                for e in events
                if e.starts_at
            ]
    if channel.linked_folders and agent.backend in HARNESS_BACKENDS:
        lines.append(
            "Local folders linked to this channel (use absolute paths with the file tools):"
            if settings.language == "en"
            else "이 채널에 연결된 로컬 폴더 (파일 도구에 절대 경로로 쓰세요):"
        )
        lines += [f"- {folder}" for folder in channel.linked_folders]
    if agent.system_prompt:
        lines.append(agent.system_prompt)
    context = "\n".join(lines)[: settings.context_limit]
    # Memory has its own budget so a busy channel never pushes it out of the context.
    context += "\n" + "\n".join(await memory_lines(session, agent, settings))
    if channel.kind not in (ChannelKind.DM, ChannelKind.SYSTEM):
        docs = await course_lms.course_docs(session, [channel.id])
        lms = course_lms.context_section(
            docs, question, settings.lms_context_limit, tz, settings.language
        )
        if lms:
            context += "\n\n" + lms
    return context


async def build_transcript(session: AsyncSession, trigger: Message, directory: Path) -> list[Turn]:
    """The thread the trigger is in; in a DM, the recent turns of its conversation.
    `directory`: where attachments are stored (Settings.attachments_dir)."""
    channel = await session.get(Channel, trigger.channel_id)
    if trigger.thread_root_id is not None:
        root, replies = await services.list_thread(session, trigger.thread_root_id)
        messages = [root, *replies]
    elif channel is not None and channel.kind == ChannelKind.DM:
        recent = await session.scalars(
            select(Message)
            .where(Message.channel_id == channel.id, Message.session_id == trigger.session_id)
            .order_by(Message.created_at.desc())
            .limit(TRANSCRIPT_LIMIT)
        )
        messages = list(recent.all())[::-1]
    else:
        messages = [trigger]
    files = await services.attachments_for(session, [m.id for m in messages])
    turns = [
        Turn(
            "user" if m.author_type == "user" else (m.author_id or "system"),
            m.body,
            attachments=tuple(attachments.ref(a, directory) for a in files.get(m.id, [])),
        )
        for m in messages
        if m.body.strip() or m.id in files
    ]
    return turns[-TRANSCRIPT_LIMIT:]


@dataclass
class _Job:
    task_id: str
    workspace: Path
    slot: bool = False  # holds one of the job_concurrency slots


async def _move(session: AsyncSession, task_id: str, status: TaskStatus, agent: Agent) -> None:
    """Card moves made by a job (PLAN Phase 6); `done` is left to the user. A card the
    user deleted meanwhile is skipped."""
    try:
        task = await services.get_task(session, task_id)
        if task.status != status:
            await services.move_task(session, task_id, status=status, actor=f"agent:{agent.name}")
    except services.NotFoundError:
        return


def job_context(
    agent: Agent, channel: Channel, task: Task, workspace: Path, language: str = "ko"
) -> str:
    if language == "en":
        return "\n".join(
            [
                f'You are "{agent.display_name}", a coding agent in Argos.',
                f"Working directory: {workspace}",
                "Do not change files outside this directory. Network access may be restricted.",
                f"Related task: {task.title} (#{channel.name})",
                "In your final response, summarize in English what you did, files changed, "
                "tests and results, and remaining work.",
            ]
        )
    return "\n".join(
        [
            f"너는 개인 학업·프로젝트 관리 앱 Argos에서 코딩 작업(잡)을 맡은 에이전트 "
            f'"{agent.display_name}"다.',
            f"작업 디렉터리: {workspace}",
            "(이 밖의 파일은 바꿀 수 없고, 네트워크는 막혀 있을 수 있다)",
            f"연결된 할 일: {task.title} (#{channel.name})",
            "작업을 마치면 마지막 답변으로 한국어 요약을 남긴다: 무엇을 했는지, 바꾼 파일, "
            "실행한 테스트와 결과, 남은 일.",
        ]
    )


class _AgentSessions:
    """SessionIds backed by the agent_session table."""

    def __init__(self, sessionmaker: async_sessionmaker[AsyncSession], agent_id: str) -> None:
        self._sessionmaker = sessionmaker
        self._agent_id = agent_id

    async def get(self, key: str) -> str | None:
        async with self._sessionmaker() as session:
            return await services.get_agent_session(session, self._agent_id, key)

    async def set(self, key: str, value: str) -> None:
        async with self._sessionmaker() as session:
            await services.set_agent_session(session, self._agent_id, key, value)


class _RunApprovals:
    """A native run's ApprovalGate: an Approval row (and its card in the run's thread),
    then a pause until the user decides."""

    def __init__(
        self,
        sessionmaker: async_sessionmaker[AsyncSession],
        run_id: str,
        agent: Agent,
        channel_id: str,
        thread_root_id: str | None,
        *,
        pause: Callable[[], None] | None = None,
        resume: Callable[[], Awaitable[None]] | None = None,
        timeout: float | None = None,
    ) -> None:
        self._sessionmaker = sessionmaker
        self._run_id = run_id
        self._agent = agent
        self._channel_id = channel_id
        self._thread_root_id = thread_root_id
        # A job gives its concurrency slot back while it waits (pause) and takes one
        # again before the approved tool runs (resume), so waiting jobs block nobody.
        self._pause = pause
        self._resume = resume
        self._timeout = timeout  # None: wait as long as the user takes

    async def request(self, tool: ToolDef, args: dict[str, Any], summary: str) -> str:
        async with self._sessionmaker() as session:
            approval = await services.request_approval(
                session,
                action=services.TOOL_APPROVAL,
                payload={
                    "tool": tool.name,
                    "tool_kind": tool.kind,
                    "source": tool.source,
                    "plugin": tool.plugin,
                    "args": args,
                },
                actor=f"agent:{self._agent.name}",
                run_id=self._run_id,
                channel_id=self._channel_id,
                summary=summary,
                thread_root_id=self._thread_root_id,
            )
            return approval.id

    async def wait(self, approval_id: str) -> bool:
        async def decided() -> bool | None:
            async with self._sessionmaker() as session:
                return await services.approval_decision(session, approval_id)

        if self._pause is not None:
            self._pause()
        try:
            answer = await asyncio.wait_for(
                approval_waits.wait(approval_id, decided), self._timeout
            )
        except TimeoutError:
            async with self._sessionmaker() as session:
                await services.expire_run_approvals(
                    session,
                    self._run_id,
                    "승인을 기다리다 시간이 지났어요",
                    approval_id=approval_id,
                )
            answer = False
        # Not on cancellation: the run ends and must not wait for a slot first.
        if self._resume is not None:
            await self._resume()
        return answer


class Runner:
    """Owns the asyncio task of every live run so a run can be cancelled by id."""

    def __init__(
        self,
        sessionmaker: async_sessionmaker[AsyncSession],
        settings: Settings,
        adapter_factory: Callable[..., AgentAdapter] = build_adapter,
    ) -> None:
        self._sessionmaker = sessionmaker
        self.settings = settings
        self.adapter_factory = adapter_factory  # tests swap in a fake (PLAN §8.6)
        self.skill_lister: SkillLister = SkillCache(list_skills)  # tests swap this too
        self._tasks: dict[str, asyncio.Task[None]] = {}
        self._job_slots = asyncio.Semaphore(max(1, settings.job_concurrency))
        self.usage: UsageMonitor | None = None  # set by the app (PLAN Phase 9)
        # The inbox classifier native capture_note calls hand their notes to (the app
        # swaps it when settings change, so it is read at run time).
        self.classifier: Callable[[], Any] = lambda: None

    @property
    def sessionmaker(self) -> async_sessionmaker[AsyncSession]:
        return self._sessionmaker

    def start_debate(self, debate_id: str) -> None:
        """Runs a debate (PLAN Phase 10) in the background; cancel with its id."""
        task = asyncio.create_task(DebateRunner(self, debate_id).run())
        key = f"debate-{debate_id}"
        self._tasks[key] = task
        task.add_done_callback(lambda _t: self._tasks.pop(key, None))

    async def run_turn(
        self,
        run_id: str,
        agent: Agent,
        message_id: str,
        transcript: list[Turn],
        context: str,
        session_key: str,
        *,
        no_tools: bool = False,
    ) -> None:
        """One agent answer, awaited (debate turns run one after another)."""
        await self._run(
            run_id, agent, message_id, transcript, context, session_key, no_tools=no_tools
        )

    async def warn_if_busy(
        self, session: AsyncSession, agent: Agent, channel_id: str, thread_root_id: str | None
    ) -> None:
        """Routing hint (PLAN Phase 9): when the agent's 5-hour window is ≥ 90% used,
        say so in the thread and name the others. The run still starts."""
        provider = USAGE_PROVIDER.get(agent.backend)
        if self.usage is None or provider is None:
            return
        others = [
            a.name
            for a in await services.list_agents(session)
            if a.id != agent.id
            and (a.backend in USAGE_PROVIDER or a.backend == AgentBackend.HERMES)
        ]
        note = busy_note(
            self.usage.current[provider], agent.display_name, others, datetime.now(UTC)
        )
        if note is not None:
            await services.create_message(
                session,
                channel_id=channel_id,
                body=note,
                author_type=AuthorType.SYSTEM,
                thread_root_id=thread_root_id,
                actor="system",
            )

    def running(self) -> list[str]:
        return list(self._tasks)

    def track(self, run_id: str, task: asyncio.Task[None]) -> None:
        """A run driven from elsewhere (the morning digest): the stop button and shutdown
        cancel `task` like the runner's own."""
        self._tasks[run_id] = task
        task.add_done_callback(lambda _t: self._tasks.pop(run_id, None))

    async def respond(
        self, session: AsyncSession, trigger: Message, agents: list[Agent]
    ) -> list[str]:
        """Starts one run per agent; returns run ids. Replies go into the trigger's
        thread, except in a DM where the conversation stays top-level."""
        channel = await services.get_channel(session, trigger.channel_id)
        in_dm = channel.kind == ChannelKind.DM and trigger.thread_root_id is None
        reply_root = None if in_dm else (trigger.thread_root_id or trigger.id)
        root = (
            await services.get_message(session, trigger.thread_root_id)
            if trigger.thread_root_id
            else trigger
        )
        coding = (
            services.coding_workspace(self.settings.job_roots, channel.workspace_path)
            if root.coding and channel.workspace_path
            else None
        )
        run_ids: list[str] = []
        for agent in agents:
            await self.warn_if_busy(session, agent, channel.id, reply_root)
            run, reply = await services.start_run(
                session,
                agent=agent,
                channel_id=channel.id,
                trigger=trigger,
                reply_thread_root_id=reply_root,
                actor="user",
            )
            # The thread's opening message keeps a follow-up ("그 형식은?") on topic.
            question = trigger.body if root.id == trigger.id else f"{root.body}\n{trigger.body}"
            context = await build_context(session, agent, channel, self.settings, question)
            transcript = await build_transcript(session, trigger, self.settings.attachments_dir)
            if transcript and parse_call(transcript[-1].text) is not None:
                transcript = apply_skill(transcript, await self.skill_lister(agent, self.settings))
            # One backend conversation per Argos thread (or per DM conversation), like
            # Hermes keeps one session per Discord thread.
            key = (
                f"argos-dm-{trigger.session_id or channel.id}"
                if in_dm
                else f"argos-thread-{run.thread_root_id}"
            )
            task = asyncio.create_task(
                self._run(run.id, agent, reply.id, transcript, context, key, coding=coding)
            )
            self._tasks[run.id] = task
            task.add_done_callback(lambda _t, rid=run.id: self._tasks.pop(rid, None))
            run_ids.append(run.id)
        return run_ids

    async def start_job(
        self,
        session: AsyncSession,
        trigger: Message,
        agent: Agent,
        task: Task,
        instructions: str,
        workspace: Path,
    ) -> str:
        """A coding job (PLAN Phase 6): runs in `workspace` (already checked against the
        allowlist), answers in the trigger's thread, and moves `task` along the board
        (in_progress → review)."""
        channel = await services.get_channel(session, trigger.channel_id)
        await self.warn_if_busy(session, agent, channel.id, trigger.thread_root_id or trigger.id)
        run, reply = await services.start_run(
            session,
            agent=agent,
            channel_id=channel.id,
            trigger=trigger,
            reply_thread_root_id=trigger.thread_root_id or trigger.id,
            actor="user",
            job=(task, instructions, workspace),
        )
        context = job_context(agent, channel, task, workspace, self.settings.language)
        files = await services.attachments_for(session, [trigger.id])
        refs = tuple(
            attachments.ref(a, self.settings.attachments_dir) for a in files.get(trigger.id, [])
        )
        job = _Job(task_id=task.id, workspace=workspace)
        coro = self._run(
            run.id,
            agent,
            reply.id,
            [Turn("user", instructions, attachments=refs)],
            context,
            f"job-{run.id}",
            job,
        )
        running = asyncio.create_task(coro)
        self._tasks[run.id] = running
        running.add_done_callback(lambda _t, rid=run.id: self._tasks.pop(rid, None))
        return run.id

    async def _job_started(self, run_id: str, agent: Agent, job: _Job) -> None:
        async with self._sessionmaker() as session:
            await services.mark_run_started(session, run_id)
            await _move(session, job.task_id, TaskStatus.IN_PROGRESS, agent)

    def cancel(self, run_id: str) -> bool:
        task = self._tasks.get(run_id)
        if task is None:
            return False
        task.cancel()
        return True

    async def shutdown(self) -> None:
        for task in list(self._tasks.values()):
            task.cancel()
        await asyncio.gather(*self._tasks.values(), return_exceptions=True)

    async def _run(
        self,
        run_id: str,
        agent: Agent,
        message_id: str,
        transcript: list[Turn],
        context: str,
        session_key: str,
        job: "_Job | None" = None,
        no_tools: bool = False,
        coding: Path | None = None,
    ) -> None:
        """`coding`: the project folder of a coding-mode thread."""
        ids = {"run_id": run_id, "agent_id": agent.name, "message_id": message_id}
        parts: list[str] = []
        trace: list[str] = []  # job log: one line per tool step
        status, error = RunStatus.DONE, None
        native = paused = False
        remaining: float | None = None  # run time left when an approval paused the clock
        try:
            if job is not None:
                await hub.publish("agent.status", ids | {"status": "대기 중"})
                await self._job_slots.acquire()
                job.slot = True
                await self._job_started(run_id, agent, job)
            await hub.publish("agent.status", ids | {"status": "thinking"})
            sessions = _AgentSessions(self._sessionmaker, agent.id)
            if agent.backend in HARNESS_BACKENDS:  # Claude: through the harness bridge
                native = True
                adapter = await self._native_adapter(run_id, agent, sessions, job, no_tools, coding)
            elif job is not None:
                adapter = self.adapter_factory(
                    agent, self.settings, sessions, job_workspace=job.workspace
                )
            elif coding is not None:
                adapter = self.adapter_factory(
                    agent, self.settings, sessions, job_workspace=coding, coding=True
                )
            elif no_tools:
                adapter = self.adapter_factory(agent, self.settings, sessions, no_tools=True)
            else:
                adapter = self.adapter_factory(agent, self.settings, sessions)
            working = job is not None or coding is not None
            limit = self.settings.job_timeout if working else self.settings.agent_timeout
            loop = asyncio.get_running_loop()
            async with asyncio.timeout(limit) as deadline:
                async for event in adapter.stream(transcript, context, session_key):
                    if paused:  # the user answered: the clock runs on with what was left
                        paused = False
                        deadline.reschedule(loop.time() + (remaining or limit))
                    match event:
                        case Token(text=text):
                            parts.append(text)
                            await hub.publish("agent.token", ids | {"text": text})
                        case Status(text=text):
                            trace.append(f"{self._clock()} {text}")
                            await hub.publish("agent.status", ids | {"status": text})
                        case Failure(message=message):
                            raise AgentUnavailable(message)
                        case ToolCall(id=call_id, name=name, args=args):
                            trace.append(f"{self._clock()} 도구 호출: {name}")
                            await self._step(run_id, "tool_call", call_id, name, args=args)
                            await hub.publish(
                                "agent.tool_call", ids | {"id": call_id, "name": name, "args": args}
                            )
                        case ToolResult(id=call_id, name=name, output=output, is_error=bad):
                            mark = "실패" if bad else "완료"
                            trace.append(f"{self._clock()} 도구 {mark}: {name}")
                            await self._step(
                                run_id, "tool_result", call_id, name, output=output, is_error=bad
                            )
                            await hub.publish(
                                "agent.tool_result",
                                ids
                                | {
                                    "id": call_id,
                                    "name": name,
                                    "output": output[:WS_OUTPUT_LIMIT],
                                    "is_error": bad,
                                },
                            )
                        case ApprovalNeeded(
                            approval_id=approval_id, tool_name=name, args=args, summary=summary
                        ):
                            # Waiting for the user is not the agent being slow.
                            paused = True
                            when = deadline.when()
                            remaining = max(0.0, when - loop.time()) if when else None
                            deadline.reschedule(None)
                            trace.append(f"{self._clock()} 승인 대기: {summary}")
                            await self._step(
                                run_id,
                                "approval",
                                None,
                                name,
                                args=args,
                                output=summary,
                                approval_id=approval_id,
                            )
                            await hub.publish(
                                "agent.approval",
                                ids
                                | {
                                    "approval_id": approval_id,
                                    "tool_name": name,
                                    "args": args,
                                    "summary": summary,
                                },
                            )
        except asyncio.CancelledError:
            status = RunStatus.CANCELLED
        except TimeoutError:
            status, error = RunStatus.ERROR, "응답 시간이 초과됐어요"
        except AgentUnavailable as exc:
            status, error = RunStatus.ERROR, str(exc)
        except Exception as exc:  # an adapter bug must not take the server down
            log.exception("agent run %s failed", run_id)
            status, error = RunStatus.ERROR, f"{type(exc).__name__}: {exc}"
        finally:
            if job is not None and job.slot:
                self._job_slots.release()
        text = "".join(parts).strip()
        async with self._sessionmaker() as session:
            if native:  # an approval left open would wake nobody
                await services.expire_run_approvals(session, run_id)
            await services.finish_run(
                session,
                run_id,
                text=text,
                status=status,
                error=error,
                log="\n".join(trace) if job is not None or coding is not None or native else None,
            )
            if job is not None and status == RunStatus.DONE:
                await _move(session, job.task_id, TaskStatus.REVIEW, agent)
        if status == RunStatus.ERROR:
            await hub.publish("agent.error", ids | {"error": error})
        else:
            await hub.publish("agent.done", ids | {"status": status})

    def _release_slot(self, job: "_Job") -> None:
        if job.slot:
            job.slot = False
            self._job_slots.release()

    async def _take_slot(self, job: "_Job") -> None:
        if not job.slot:
            await self._job_slots.acquire()
            job.slot = True

    def _clock(self) -> str:
        return f"{datetime.now(self.settings.zoneinfo):%H:%M:%S}"

    async def _step(
        self,
        run_id: str,
        kind: str,
        call_id: str | None,
        name: str,
        *,
        args: dict[str, Any] | None = None,
        output: str | None = None,
        is_error: bool = False,
        approval_id: str | None = None,
    ) -> None:
        async with self._sessionmaker() as session:
            await services.add_run_step(
                session,
                run_id,
                kind=kind,
                call_id=call_id,
                tool_name=name,
                args=args,
                output=output,
                is_error=is_error,
                approval_id=approval_id,
            )

    async def delegate(self, parent_run_id: str, asker: Agent, name: str, prompt: str) -> str:
        """ask_agent (v0.2): `name` answers `prompt` as a child run in the parent's thread
        (a visible @mention message, then its reply). Depth is capped
        (settings.max_agent_depth), an agent already in the chain cannot be asked again
        (no cycles), and cancelling the parent cancels the child."""
        async with self._sessionmaker() as session:
            target = await services.find_agent(session, name)
            if target is None:
                raise ValueError(f"없는 에이전트예요: @{name}")
            parent = await services.get_run(session, parent_run_id)
            depth = parent.depth + 1
            if depth > self.settings.max_agent_depth:
                raise ValueError(
                    f"에이전트 위임은 {self.settings.max_agent_depth}단계까지만 할 수 있어요"
                )
            chain = {parent.agent_id}
            current = parent
            while current.parent_run_id:
                current = await services.get_run(session, current.parent_run_id)
                chain.add(current.agent_id)
            if target.id in chain:
                raise ValueError(f"@{target.name}은(는) 이미 이 대화를 맡고 있어요 (순환 호출)")
            channel = await services.get_channel(session, parent.channel_id)
            actor = f"agent:{asker.name}"
            ask = await services.create_message(
                session,
                channel_id=channel.id,
                body=f"@{target.name} {prompt}",
                author_type=AuthorType.AGENT,
                author_id=asker.name,
                thread_root_id=parent.thread_root_id,
                actor=actor,
            )
            run, reply = await services.start_run(
                session,
                agent=target,
                channel_id=channel.id,
                trigger=ask,
                reply_thread_root_id=parent.thread_root_id,
                actor=actor,
                kind="delegate",
                parent=(parent.id, depth),
            )
            context = await build_context(session, target, channel, self.settings, prompt)
        transcript = [Turn(asker.name, prompt)]
        child = asyncio.create_task(
            self._run(run.id, target, reply.id, transcript, context, f"delegate-{run.id}")
        )
        self.track(run.id, child)
        try:
            await child
        except asyncio.CancelledError:
            child.cancel()  # the parent stopped: so does the child
            await asyncio.gather(child, return_exceptions=True)
            raise
        # Cancelling the parent while it awaits cancels the child task instead, and the
        # child's _run ends normally (as "cancelled"), so the parent must re-raise here.
        me = asyncio.current_task()
        if me is not None and me.cancelling():
            raise asyncio.CancelledError
        async with self._sessionmaker() as session:
            done = await services.get_run(session, run.id)
            answer = await session.get(Message, reply.id)
        if done.status != RunStatus.DONE:
            raise ValueError(f"@{target.name}이(가) 답하지 못했어요: {done.error or done.status}")
        return (answer.body if answer else "") or "(빈 답)"

    async def _native_adapter(
        self,
        run_id: str,
        agent: Agent,
        sessions: "_AgentSessions",
        job: "_Job | None",
        no_tools: bool,
        coding: Path | None,
    ) -> AgentAdapter:
        """The native harness (or Claude's bridge to it) with this run's approvals and
        permission mode."""
        async with self._sessionmaker() as session:
            run = await services.get_run(session, run_id)
            channel = await services.get_channel(session, run.channel_id)
            mode = services.effective_permission_mode(channel, self.settings.permission_mode)
            await services.set_run_permission_mode(session, run_id, mode)
            reply = (
                await session.get(Message, run.reply_message_id) if run.reply_message_id else None
            )
            effort: str | None = None
            if agent.name == services.DEFAULT_ASSISTANT:
                # Default chat: the hidden runner wears the model picked for chat.
                agent, effort = chat_agent(agent, await services.chat_settings(session))
                try:
                    _, model = local_target(agent, self.settings)
                    await services.set_run_model(session, run_id, model)
                except AgentUnavailable:
                    pass  # build_adapter below raises it with the guidance text
        thread = reply.thread_root_id if reply is not None else run.thread_root_id
        gate = _RunApprovals(
            self._sessionmaker,
            run_id,
            agent,
            channel.id,
            thread,
            pause=(lambda: self._release_slot(job)) if job is not None else None,
            resume=(lambda: self._take_slot(job)) if job is not None else None,
            timeout=self.settings.approval_timeout or None,
        )
        project = Path(channel.workspace_path) if channel.workspace_path else None

        async def delegate(name: str, prompt: str) -> str:
            return await self.delegate(run_id, agent, name, prompt)

        harness = HarnessRun(
            run_id=run_id,
            channel_id=channel.id,
            permission_mode=mode,
            gate=gate,
            workspace=knowledge.channel_dir(self.settings.argos_workspace, channel.id),
            roots=(project,) if project is not None else (),
            sessionmaker=self._sessionmaker,
            classifier=self.classifier(),
            trusted=tuple(Path(f) for f in channel.linked_folders or []),
            delegate=delegate,
            effort=effort,
        )
        workspace = job.workspace if job is not None else coding
        return self.adapter_factory(
            agent,
            self.settings,
            sessions,
            job_workspace=workspace,
            no_tools=no_tools,
            coding=coding is not None,
            harness=harness,
        )
