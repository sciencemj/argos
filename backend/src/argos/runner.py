"""Agent turns. A chat message is routed, recorded as an agent_run and executed as a
JobSupervisor job: the run streams agent.token / agent.step / agent.status / agent.done /
agent.error over /ws, records tool steps and usage, and saves the reply as a message
through services (so it is logged and undoable like any other write)."""

import asyncio
import logging
from collections.abc import AsyncGenerator, Set
from contextlib import asynccontextmanager
from datetime import datetime
from typing import Any, Literal, cast
from zoneinfo import ZoneInfo

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from argos import (
    budgets,
    call_markup,
    compaction,
    context_window,
    full_auto,
    images,
    outgoing,
    perception,
    privacy,
    services,
    thoughts,
    turn_record,
)
from argos.agent_browser import AgentBrowser
from argos.config import Settings
from argos.efforts import Efforts, apply_effort
from argos.harness import ApprovalWaits, PermissionMode, run_loop
from argos.i18n import t
from argos.knowledge import QueryEmbed
from argos.models import (
    AgentRun,
    AgentRunStep,
    Approval,
    Bot,
    Message,
    ModelProvider,
    Space,
    Task,
    new_id,
    utcnow,
)
from argos.prompt import system_prompt
from argos.providers import LLMFactory, LocalityProbe, price
from argos.router import RouteDecision
from argos.runtime import (
    MLX_CHAT_SETTING,
    Completion,
    MlxChatLLM,
    MlxLocalRuntime,
    Msg,
    RepeatChoice,
    RepeatedError,
    RunState,
    ToolCall,
    complete,
    on_ssd,
)
from argos.schemas import MlxChatConfig
from argos.supervisor import JobSupervisor
from argos.tools import ToolContext, ToolDef, ToolRegistry, core_tools, memory_note, unasked
from argos.ws import Hub

log = logging.getLogger(__name__)

ACTIVE = ("queued", "running", "waiting_approval", "repeating")


class Slot:
    """One run's place in the Gate. `held` says whether it holds it right now."""

    held = False


class Gate:
    """At most `limit` runs execute at once (budget max_concurrent_jobs). A run waiting
    for an approval gives its slot back meanwhile."""

    def __init__(self, limit: int | None = None) -> None:
        self.limit = limit
        self.active = 0
        self._cond = asyncio.Condition()

    async def _enter(self, slot: Slot) -> None:
        async with self._cond:
            await self._cond.wait_for(
                lambda: self.limit is None or self.active < max(1, self.limit)
            )
            self.active += 1
            slot.held = True  # no await between: a cancellation cannot split the two

    async def _leave(self, slot: Slot) -> None:
        if not slot.held:
            return
        slot.held = False
        self.active -= 1  # before any await: counted even if cancelled while notifying
        async with self._cond:
            self._cond.notify_all()

    async def set_limit(self, limit: int | None) -> None:
        async with self._cond:
            self.limit = limit
            self._cond.notify_all()

    @asynccontextmanager
    async def slot(self) -> AsyncGenerator[Slot]:
        slot = Slot()
        try:
            await self._enter(slot)
            yield slot
        finally:
            await self._leave(slot)

    @asynccontextmanager
    async def released(self, slot: Slot) -> AsyncGenerator[None]:
        """Gives the slot back for the block, then waits for one again. Cancelled or
        failed: the run is ending, so it does not take one back."""
        await self._leave(slot)
        yield
        await self._enter(slot)


STRICTNESS = {"ask": 0, "auto_edit": 1, "full_auto": 2}


def status_note(status: str) -> str:
    return {
        "queued": t("대기 중", "Queued"),
        "running": t("실행 중", "Running"),
        "waiting_approval": t("승인 기다리는 중", "Waiting for approval"),
        "repeating": t("같은 말을 반복해 멈춰 있음", "Paused: it repeats itself"),
        "done": t("완료", "Done"),
        "error": t("오류", "Error"),
        "cancelled": t("취소됨", "Canceled"),
    }.get(status, status)


def stricter(*modes: str | None) -> str | None:
    """The strictest of the modes that are set (a bot never loosens its space's mode)."""
    set_modes = [m for m in modes if m]
    return min(set_modes, key=lambda m: STRICTNESS.get(m, 0)) if set_modes else None


def now_note(timezone: str) -> str:
    """Put after the newest message, not in the system prompt: a clock there would change
    the start of every prompt, and nothing a model already read could be reused."""
    now = datetime.now(ZoneInfo(timezone)).strftime("%Y-%m-%d %H:%M (%a)")
    return f"(Now: {now}, timezone {timezone})"


class Runner:
    def __init__(
        self,
        sessionmaker: async_sessionmaker[AsyncSession],
        hub: Hub,
        supervisor: JobSupervisor,
        settings: Settings,
        llm_factory: LLMFactory,
        registry: ToolRegistry | None = None,
        where: LocalityProbe | None = None,
        embed_query: QueryEmbed | None = None,
        browser: AgentBrowser | None = None,
        efforts: Efforts | None = None,
    ) -> None:
        self.sessionmaker = sessionmaker
        self.embed_query = embed_query
        self.browser = browser
        self.hub = hub
        self.supervisor = supervisor
        self.settings = settings
        self.llm_factory = llm_factory
        self.registry = registry or core_tools()
        self.states: dict[str, tuple[RunState, str | None]] = {}  # last told, by run
        self.writing: dict[str, _Hooks] = {}  # what the active runs wrote so far, by run
        self.where = where or LocalityProbe()
        self.efforts = efforts or Efforts(MlxLocalRuntime(), self.where)
        self.waits = ApprovalWaits()
        self.gate = Gate()
        self.jobs: dict[str, str] = {}  # run id -> job id
        self.attended: set[str] = set()  # active runs the user asked for and may be watching
        # Runs whose answer went round in circles, waiting for what the user wants. Without an
        # answer for `repeat_wait` seconds, or for `alone_wait` without an open screen (a
        # reload is back sooner), the answer ends before the loop.
        self.choices: dict[str, asyncio.Future[RepeatChoice]] = {}
        self.repeat_wait, self.alone_wait, self.repeat_poll = 180.0, 10.0, 1.0

    def guarded_sessions(self, run_id: str) -> async_sessionmaker[AsyncSession]:
        """Sessions for a run's tool writes and approvals: each write lock re-checks, inside
        its own transaction, that the OS context the run read was not cleared meanwhile."""

        async def guard(session: AsyncSession) -> None:
            run = await session.get(AgentRun, run_id, populate_existing=True)
            if run and await perception.read_then_cleared(session, run.router_decision_json):
                raise services.ForbiddenError(
                    "the OS context this run read was cleared", "context_cleared"
                )

        maker = self.sessionmaker
        kw: dict[str, Any] = {**maker.kw, "info": {services.WRITE_GUARD: guard}}
        return async_sessionmaker(class_=maker.class_, **kw)

    # Lifecycle -------------------------------------------------------------------------

    async def recover(self) -> None:
        """At startup: runs left active by a stopped server cannot resume; their pending
        tool approvals are void."""
        async with self.sessionmaker() as session:
            await session.execute(
                update(AgentRun)
                .where(AgentRun.status.in_(ACTIVE))
                .values(status="error", error_text="server restarted", finished_at=utcnow())
            )
            await session.commit()
            pending = await session.scalars(
                select(Approval.id).where(Approval.status == "pending", Approval.action == "tool")
            )
            for approval_id in list(pending):
                await self.expire(approval_id)
            # No run is working on anything now ("봇 작업 중" would never clear).
            working = await session.scalars(select(Task.id).where(Task.waiting_on == "bot"))
            async with services.write_lock(session):
                for task_id in list(working):
                    changes = {"waiting_on": "none"}
                    await services.update(session, self.hub, Task, task_id, changes, "system")

    async def settle_tasks(self, run_id: str) -> None:
        """A run ended: tasks it worked on stop showing "봇 작업 중" and point at the last
        artifact it drew (their draft). A decision it asked for keeps its task waiting on
        the user."""
        async with self.sessionmaker() as session, services.write_lock(session):
            tasks = list(await session.scalars(select(Task).where(Task.run_id == run_id)))
            if not tasks:
                return
            artifact = await session.scalar(
                select(AgentRunStep.id)
                .where(
                    AgentRunStep.run_id == run_id,
                    AgentRunStep.kind == "tool_call",
                    AgentRunStep.tool_name == "render_artifact",
                )
                .order_by(AgentRunStep.seq.desc())
                .limit(1)
            )
            for task in tasks:
                changes: dict[str, Any] = {}
                if task.waiting_on == "bot":
                    changes["waiting_on"] = "none"
                if artifact is not None:
                    changes["artifact_step_id"] = artifact
                if changes:
                    await services.update(session, self.hub, Task, task.id, changes, "system")

    async def expire(self, approval_id: str) -> str:
        """pending -> expired, unless the user resolved it first (checked and written under
        one write lock, so a concurrent approve or deny always wins or loses whole).
        Returns the approval's final status."""
        async with self.sessionmaker() as session:
            try:
                await services.resolve_approval(session, self.hub, approval_id, "expired", "system")
                return "expired"
            except services.ConflictError:
                row = await session.get(Approval, approval_id, populate_existing=True)
                return row.status if row else "expired"

    # Starting a run --------------------------------------------------------------------

    async def start(
        self,
        session: AsyncSession,
        *,
        space: Space,
        message: Message,
        decision: RouteDecision,
        bot: Bot | None,
        force_mode: str | None = None,
        attended: bool = False,
    ) -> AgentRun:
        """`force_mode` can only make the run stricter (an automation's approval gate).
        `attended`: the user asked for it, so it may ask them something in between, and
        only then may it delete without asking (full_auto.py)."""
        inherited = space.permission_mode or self.settings.permission_mode
        mode = stricter(force_mode, bot.permission_mode if bot else None, inherited) or inherited
        # Chosen for this space itself: ARGOS_PERMISSION_MODE alone opens nothing.
        chosen = attended and space.permission_mode == full_auto.FULL
        if mode == full_auto.FULL and not (chosen and await full_auto.allowed(session)):
            mode = full_auto.NEXT
        run = AgentRun(
            id=new_id(),  # known before the commit, to clean up after a cancelled one
            space_id=space.id,
            message_id=message.id,
            bot_id=bot.id if bot else None,
            provider_id=decision.provider_id,
            model_id=decision.model_id,
            router_decision_json=decision.model_dump(mode="json"),
            sources=sorted(privacy.of(message)),
            status="queued",
            permission_mode=mode,
        )
        work = self.execute(run.id)
        try:
            session.add(run)
            await session.commit()
            self._status(run)
            name = f"{bot.display_name if bot else 'Argos'} · {space.name}"
            job = self.supervisor.start(name, work, kind="agent", ref=run.id)
        except BaseException as exc:  # no job will ever pick it up: not left "queued"
            work.close()
            error = exc if isinstance(exc, Exception) else None
            await asyncio.shield(self._abandon(session, run.id, error))
            raise
        self.jobs[run.id] = job.id
        if attended:
            self.attended.add(run.id)
        self.supervisor.note(job, f"{decision.provider_name} · {decision.model_id}")
        return run

    async def _abandon(self, session: AsyncSession, run_id: str, exc: Exception | None) -> None:
        """A start that failed or was cancelled at any point, even mid-commit: once the
        request's connection settles (rollback waits for an in-flight commit), a run that
        made it into the database is marked error."""
        await session.rollback()
        async with self.sessionmaker() as fresh:
            run = await fresh.get(AgentRun, run_id)
            queued = run is not None and run.status == "queued"
        if queued:
            await self._end(run_id, "error", exc)

    def uses_mlx(self) -> bool:
        return any(hooks.provider.kind == "mlx_local" for hooks in self.writing.values())

    def cancel(self, run_id: str) -> bool:
        """False when the run has ended. One that is ending (stopped before, or saving its
        answer) goes on to its end."""
        job_id = self.jobs.get(run_id)
        if job_id is None:
            return False
        self.supervisor.cancel(job_id)
        return True

    def choose(self, run_id: str, choice: RepeatChoice) -> bool:
        """What the user wants of an answer that went round in circles; False when nothing
        (or no longer) waits for it."""
        waiting = self.choices.get(run_id)
        if waiting is None or waiting.done():
            return False
        waiting.set_result(choice)
        return True

    async def wait_for_choice(self, run_id: str) -> RepeatChoice:
        loop = asyncio.get_running_loop()
        waiting = self.choices[run_id] = loop.create_future()
        begun = seen = loop.time()
        try:
            while not (await asyncio.wait([waiting], timeout=self.repeat_poll))[0]:
                now = loop.time()
                seen = now if self.hub.clients else seen
                if now - begun >= self.repeat_wait or now - seen >= self.alone_wait:
                    return "end"
            return waiting.result()
        finally:
            self.choices.pop(run_id, None)

    # Execution -------------------------------------------------------------------------

    def _status(self, run: AgentRun) -> None:
        job = self.supervisor.get(self.jobs.get(run.id, ""))
        if job is not None:
            self.supervisor.note(job, status_note(run.status))
        self.hub.publish(
            {
                "type": "agent.status",
                "run_id": run.id,
                "space_id": run.space_id,
                "status": run.status,
            }
        )

    def report_state(self, run: AgentRun, name: RunState, tool: str | None = None) -> None:
        """What a run is doing now, for the status line under its answer. Only told to the
        open screens, never saved; the same state again is not sent."""
        if self.states.get(run.id) == (name, tool):
            return
        self.states[run.id] = (name, tool)
        self.hub.publish(
            {
                "type": "agent.state",
                "run_id": run.id,
                "space_id": run.space_id,
                "state": name,
                "tool": tool,
            }
        )

    def _history_msg(self, message: Message, see: bool, plain: dict[str, str]) -> Msg:
        """A saved message for the model. Its pictures go only to a model that reads them
        (an in-app one); any other model is told they were there, never sent them."""
        if message.role != "user":
            return Msg("assistant", plain.get(message.id, message.body))
        files = [images.path(self.settings.data_dir, i) for i in message.images_json or []]
        if not files:
            return Msg("user", message.body)
        if not see:
            note = f"[{len(files)} picture(s) attached here; this model cannot see pictures]"
            return Msg("user", f"{message.body}\n\n{note}")
        kept = [str(f) for f in files if f.is_file()]
        gone = len(files) - len(kept)
        body = message.body + (f"\n\n[{gone} attached picture(s) were deleted]" if gone else "")
        return Msg("user", body, pictures=kept)

    async def set_run(self, run_id: str, **values: Any) -> AgentRun:
        async with self.sessionmaker() as session:
            run = await session.get(AgentRun, run_id, populate_existing=True)
            assert run is not None
            for key, value in values.items():
                setattr(run, key, value)
            await session.commit()
            if "status" in values:
                self._status(run)
            return run

    async def _without_effort(self, run: AgentRun, provider: ModelProvider, wanted: str) -> None:
        """The model does not take the step that was asked for: the answer says so, and the
        composer offers it no longer."""
        decision = {**(run.router_decision_json or {}), "effort": None, "effort_refused": wanted}
        await self.set_run(run.id, router_decision_json=decision)
        self.hub.publish(
            {"type": "object.updated", "object_type": "model_provider", "object_id": provider.id}
        )

    async def execute(self, run_id: str) -> None:
        answer, status, failed, stopped = "", "done", None, False
        try:
            async with self.gate.slot() as slot:
                answer = await self._execute(run_id, slot)
        except asyncio.CancelledError:
            status, stopped = "cancelled", True
        except Exception as exc:
            log.exception("agent run %s failed", run_id)
            status, failed = "error", exc
        # A task of its own: a stop or a shutdown that comes now waits for it, and what the
        # run came to first is what it ends as.
        ending = asyncio.create_task(self._end(run_id, status, failed, answer))
        failed = None  # its traceback would hold on to what the run used
        try:
            while not ending.done():
                try:
                    await asyncio.wait([ending])
                except asyncio.CancelledError:
                    stopped = True
            ending.result()
        finally:
            self.jobs.pop(run_id, None)
            self.attended.discard(run_id)
            self.states.pop(run_id, None)
            self.writing.pop(run_id, None)
        if stopped:
            raise asyncio.CancelledError

    async def _save_reply(
        self, hooks: "_Hooks", body: str, status: str, error_text: str | None
    ) -> str | None:
        """The run's answer as a message, and the run's end, in one commit; the message's id.
        If the run was stopped or failed, `body` is what was written before, and None is
        returned (nothing saved) if it had its answer already."""
        async with self.sessionmaker() as session, services.write_lock(session):
            # Its OS context was cleared while it ran: the reply may quote it.
            ran = await session.get(AgentRun, hooks.run_id, populate_existing=True)
            cleared = ran is not None and await perception.read_then_cleared(
                session, ran.router_decision_json
            )
            replied = select(Message.id).where(Message.run_id == hooks.run_id)
            if status != "done" and await session.scalar(
                replied.where(Message.role == "assistant")
            ):
                return None
            if ran is not None:
                ran.status, ran.error_text, ran.finished_at = status, error_text, utcnow()
            reply = await services.create(
                session,
                self.hub,
                Message,
                {
                    "thread_id": hooks.thread,
                    "space_id": hooks.space_id,
                    "role": "assistant",
                    "body": perception.cleared_reply() if cleared else body,
                    "run_id": hooks.run_id,
                    "sources": hooks.sources,
                },
                hooks.actor,
            )
            if hooks.thoughts and status == "done" and not cleared:
                saved: Any = await services.get_setting(session, MLX_CHAT_SETTING)
                if MlxChatConfig.model_validate(saved or {}).qwen4_thoughts:  # still on
                    thoughts.keep(session, reply, hooks.thoughts)
        if ran is not None:
            self._status(ran)
        return reply.id

    async def _void_approvals(self, run_id: str) -> None:
        """Its approvals can no longer act."""
        async with self.sessionmaker() as session:
            pending = list(
                await session.scalars(
                    select(Approval.id).where(
                        Approval.run_id == run_id,
                        Approval.status == "pending",
                        Approval.action == "tool",  # a decision outlives its run
                    )
                )
            )
        for approval_id in pending:
            await self.expire(approval_id)

    async def _end(
        self, run_id: str, status: str, exc: Exception | None = None, answer: str = ""
    ) -> None:
        """A run's end: its answer (or what there is of it) and its final status. A part that
        fails is logged and does not keep the rest from happening."""
        hooks, done, text = self.writing.get(run_id), status == "done", str(exc) if exc else None
        if not done:
            try:
                await self._void_approvals(run_id)
            except Exception:
                log.exception("the approvals of run %s were not voided", run_id)
            written = "".join(hooks.written) if hooks else ""
            # Not the loop it was stopped in, or was waiting in for the user.
            extra = exc.extra if isinstance(exc, RepeatedError) else hooks.extra if hooks else 0
            written = written[: len(written) - extra]
            answer = call_markup.without_unfinished(written, self.registry.tools)
        reply_id = None
        if hooks and answer:
            try:
                reply_id = await self._save_reply(hooks, answer, status, text)
            except Exception as failed:  # its space may be gone: the run still has to end
                log.exception("the answer of run %s was not saved", run_id)
                if done:
                    return await self._end(run_id, "error", failed)
        if reply_id is None:
            await self.set_run(run_id, status=status, error_text=text, finished_at=utcnow())
        # After the status: a decision's follow-up marks its task "bot" only while the
        # run is still active, so one of the two always clears it.
        try:
            await self.settle_tasks(run_id)
        except Exception:
            log.exception("the tasks of run %s were not settled", run_id)
        async with self.sessionmaker() as session:
            run = await session.get(AgentRun, run_id)
        event: dict[str, Any] = {"run_id": run_id, "space_id": run.space_id if run else None}
        if done:
            self.hub.publish({"type": "agent.done", **event, "message_id": reply_id})
            return
        code = getattr(exc, "code", None) or ("cancelled" if status == "cancelled" else "error")
        self.hub.publish(
            {"type": "agent.error", **event, "status": status, "code": code, "message": text}
        )

    async def _execute(self, run_id: str, slot: Slot) -> str:
        """The whole answer."""
        async with self.sessionmaker() as session:
            run = await session.get(AgentRun, run_id)
            assert run is not None
            space = await session.get(Space, run.space_id)
            provider = await session.get(ModelProvider, run.provider_id or "")
            bot = await session.get(Bot, run.bot_id) if run.bot_id else None
            if space is None or provider is None:
                raise services.NotFoundError("the space or model connection is gone", "no_provider")
            model_id = run.model_id or provider.model_id
            # Where the model runs now: the connection may have changed since routing.
            await self.where.refresh([provider])
            cloud = self.where(provider, model_id) == "cloud"
            asked = await session.get(Message, run.message_id or "")
            thread = asked.thread_id if asked else None
            past = await compaction.load(session, space.id, thread, cloud)
            # With the question that followed, so it never changes afterwards: what an in-app
            # model has already read of the system prompt and tools stays valid.
            recent = past.messages[max(past.covered - 20, 0) :]
            done = await turn_record.records(session, recent, cloud)
            # Raw call markup in an old answer would be copied. What ran is in the record.
            plain = await call_markup.plain_bodies(
                session, recent, self.registry.tools, results=False
            )
        await self.set_run(run_id, status="running")
        actor = f"agent:{bot.name if bot else 'argos'}"
        guarded = self.guarded_sessions(run_id)
        hooks = _Hooks(self, run, provider, model_id, cloud, slot, guarded, thread, actor)
        self.writing[run_id] = hooks

        async def connect() -> outgoing.Outgoing:
            return await outgoing.connect(
                self.llm_factory,
                provider,
                model_id,
                self.where,
                self.sessionmaker,
                # The question may be left out of what a cloud model sees: then it is not
                # asked at all.
                sources=run.sources,
                told=hooks.told,
            )

        gated = await connect()
        llm = gated.inner
        if isinstance(llm, MlxChatLLM):  # the setting as it is now: no restart needed
            async with self.sessionmaker() as session:
                saved: Any = await services.get_setting(session, MLX_CHAT_SETTING)
            chosen = MlxChatConfig.model_validate(saved or {})
            llm.answer_tokens, llm.stop_repeats = chosen.answer_tokens, chosen.stop_repeats
            llm.runtime.pool, llm.runtime.turbo = chosen.qwen4_pool, chosen.qwen4_turbo
            llm.context = chosen.qwen4_context
            llm.keep_thoughts = chosen.qwen4_thoughts and on_ssd(llm.model)
            if run_id in self.attended:
                llm.ask, llm.can_ask = hooks.repeating, lambda: self.hub.clients > 0
        see = bool(getattr(llm, "takes_images", False)) and not cloud

        def told(m: Message) -> Msg:
            message = self._history_msg(m, see, plain)
            message.sources = privacy.of(m)
            if m.id in done:
                record, came = done[m.id]
                message.content = f"{record}\n\n{message.content}"
                message.sources = message.sources | came
            return message

        async def summarise(system: str, text: str, came: Set[str]) -> str:
            """By the turn's own model, which may see all of it: no one else is asked."""
            writer = await connect()
            if isinstance(writer.inner, MlxChatLLM):
                writer.inner.keep_prompt = False
                writer.inner.greedy = True
                writer.inner.answer_tokens = compaction.SUMMARY_TOKENS
                writer.inner.stop_repeats = getattr(llm, "stop_repeats", False)
            self.report_state(run, "summarizing")
            await hooks.before_call()
            asked = [Msg("system", system, sources=came), Msg("user", text, sources=came)]
            try:
                written = await complete(writer, asked)
            except RepeatedError as exc:
                if not exc.text:  # a loop from the start: nothing to keep
                    raise
                return exc.text
            await hooks.usage(written)
            return written.text

        async def keep(covered: int, body: str, came: Set[str]) -> None:
            part = past.messages[:covered]
            await compaction.save(self.sessionmaker, space.id, thread, cloud, part, body, came)

        tools = list(self.registry.tools.values())
        if run.permission_mode == full_auto.FULL:
            tools = [unasked(t) for t in tools]
        specs = ToolRegistry(tools).specs(cloud=cloud, vision=getattr(llm, "vision", True))
        system = system_prompt(space, bot, {s.name for s in specs})
        words = context_window.tokens(system)
        fixed = words + context_window.spec_tokens(specs)
        room = await context_window.room(provider, model_id, llm, self.where, fixed)
        # Now: Ollama may just have said how this model can think.
        steps = self.efforts.of(provider, model_id)
        wanted = (run.router_decision_json or {}).get("effort")
        taken = bool(wanted) and steps.take(wanted)
        apply_effort(llm, wanted if taken else None, steps)
        room, specs = context_window.fitting(room, words, specs)
        hooks.room = room.prompt
        offered = {s.name for s in specs}
        system = system_prompt(space, bot, offered)  # no rules for tools it does not get
        registry = ToolRegistry([t for t in tools if t.name in offered])
        view = await compaction.choose(
            past,
            lambda m: told(m).content,
            lambda m: context_window.size(told(m)),
            room,
            lambda m: told(m).sources or set(),
            summarise,
            keep,
        )
        here = frozenset((space.id,))
        history = list(map(told, view.messages))
        if getattr(llm, "keep_thoughts", False) and not cloud:
            # In what the words leave of their room, so no summary comes sooner for them.
            used = sum(map(context_window.size, history)) + context_window.tokens(view.note)
            behind = await thoughts.recall(self.sessionmaker, view.messages, room.history - used)
            for m, message in zip(view.messages, history, strict=True):
                if row := behind.get(m.id):
                    message.thoughts = row.body
                    message.sources = (message.sources or set()) | set(row.sources)
        messages = [Msg("system", system, sources=here), *history]
        if view.note:  # with the first question kept, not in the system prompt (its cache)
            if len(messages) < 2 or messages[1].role != "user":
                messages.insert(1, Msg("user", sources=here))
            messages[1].sources = view.sources | (messages[1].sources or set())
            messages[1].content = f"{view.note}\n\n{messages[1].content}".strip()
        more = "Others are not shown: `recall` finds them." if "recall" in offered else ""
        async with self.sessionmaker() as session:
            known, came = await memory_note(session, space.id, cloud, room.history // 4, more)
        for message in reversed(messages):
            if message.role == "user":  # like the time, not in the system prompt: they change
                message.content += f"\n\n{known}" if known else ""
                message.content += f"\n\n{now_note(self.settings.timezone)}"
                message.sources = (message.sources or set()) | came
                break
        ctx = ToolContext(
            guarded,
            self.hub,
            actor,
            space.id,
            cloud=cloud,
            embed_query=self.embed_query,
            message_id=run.message_id,
            run_id=run.id,
            bot_id=run.bot_id,
            browser=self.browser,
            sources=hooks.sources,
            timezone=self.settings.timezone,
        )
        mode: PermissionMode = run.permission_mode  # type: ignore[assignment]
        try:
            result = await run_loop(
                gated,
                messages,
                registry,
                ctx,
                mode,
                hooks,
                self.settings.max_tool_steps,
                prompt_tokens=room.prompt - context_window.spec_tokens(specs),
                window=room.window,
            )
        finally:
            refused = bool(getattr(llm, "refused", False))
            if refused:
                self.efforts.refuse(provider, model_id)
            if wanted and (refused or not taken):
                await self._without_effort(run, provider, wanted)
        hooks.thoughts = result.thoughts
        body = result.text or t("(빈 답변)", "(Empty answer)")
        if body != "".join(hooks.written):  # the screen ends with what is saved
            hooks.show(body)
        return body


class _Hooks:
    def __init__(
        self,
        runner: Runner,
        run: AgentRun,
        provider: ModelProvider,
        model_id: str,
        cloud: bool,
        slot: Slot,
        guarded: async_sessionmaker[AsyncSession],
        thread: str | None,
        actor: str,
    ) -> None:
        self.runner = runner
        self.thread = thread
        self.actor = actor
        self.written: list[str] = []  # the text shown so far, over all steps
        self.thoughts = ""  # behind the answer, once it is there (thoughts.py)
        self.extra = 0  # characters at its end that are a loop, while the user is asked
        # Where all that was in its prompts came from; ToolContext.sources is this set.
        self.sources = set(run.sources)
        self._stored = set(run.sources)
        self.run = run
        self.guarded = guarded
        self.run_id = run.id
        self.space_id = run.space_id
        self.bot_id = run.bot_id
        self.provider = provider
        self.model_id = model_id
        self.cloud = cloud
        self.slot = slot
        self.seq = 0
        self.room: int | None = None  # tokens one request of this turn may have

    async def before_call(self) -> None:
        """Before every cloud request, a summary's too: a long tool loop stops at the
        budget. What may be sent is not looked at here but in `outgoing`, after this."""
        if not self.cloud:
            return
        runner = self.runner
        async with runner.sessionmaker() as session:
            limit = await budgets.exceeded(
                session, runner.settings.timezone, self.space_id, self.bot_id
            )
            if limit is not None:
                raise budgets.BudgetExceededError(f"cloud budget exceeded ({limit})")

    async def told(self, sources: Set[str]) -> None:
        """What the next request is made from, stored before it is sent."""
        self.sources |= sources
        if not self.sources <= self._stored:
            async with self.runner.sessionmaker() as session, services.write_lock(session):
                await self._store(session)

    async def _store(self, session: AsyncSession) -> None:
        """On the run and on its question: without the answer it asks nothing, and with it it
        may say what the answer is about. Not in event_log, like the run itself."""
        now = sorted(self.sources)
        run = await session.get(AgentRun, self.run_id, populate_existing=True)
        if run is not None:
            run.sources = now
        asked = await session.get(Message, self.run.message_id or "", populate_existing=True)
        if asked is not None:
            asked.sources = sorted({*asked.sources, *now})
        self._stored = set(now)

    async def usage(self, completion: Completion, asked: int | None = None) -> None:
        """Metered per call, so budgets see a run's spending while it runs. `asked`: our
        estimate of the request, for a call of the turn itself (not a summary's)."""
        spent = completion.input_tokens + completion.output_tokens
        cost = completion.cost_usd
        if cost is None:
            where = "cloud" if self.cloud else "local"
            cost = price(
                self.provider,
                self.model_id,
                completion.input_tokens,
                completion.output_tokens,
                where,
            )
        last: dict[str, Any] = {}
        if asked is not None:
            last = {
                "context_used": context_window.used(completion, asked),
                "context_room": self.room,
            }
        async with self.runner.sessionmaker() as session:
            await session.execute(
                update(AgentRun)
                .where(AgentRun.id == self.run_id)
                .values(
                    **last,
                    input_tokens=AgentRun.input_tokens + completion.input_tokens,
                    output_tokens=AgentRun.output_tokens + completion.output_tokens,
                    cloud_tokens=AgentRun.cloud_tokens + (spent if self.cloud else 0),
                    cost_usd=AgentRun.cost_usd + (cost if self.cloud else 0.0),
                )
            )
            await session.commit()

    async def state(self, name: RunState, tool: str | None = None) -> None:
        self.runner.report_state(self.run, name, tool)

    async def token(self, text: str) -> None:
        self.written.append(text)
        self.runner.hub.publish(
            {"type": "agent.token", "run_id": self.run_id, "space_id": self.space_id, "text": text}
        )

    async def rewind(self, count: int) -> None:
        text = "".join(self.written)
        self.extra = 0
        self.show(text[: len(text) - count])

    def show(self, text: str) -> None:
        self.written = [text]
        # All of it: a screen counts characters in another way.
        self.runner.hub.publish(
            {
                "type": "agent.text",
                "run_id": self.run_id,
                "space_id": self.space_id,
                "text": self.written[0],
            }
        )

    async def repeating(self, extra: int) -> RepeatChoice:
        """The answer goes round in circles: the last `extra` characters shown are that."""
        runner, self.extra = self.runner, extra
        await runner.set_run(self.run_id, status="repeating")
        async with runner.gate.released(self.slot):
            choice = await runner.wait_for_choice(self.run_id)
        await runner.set_run(self.run_id, status="running")
        if choice == "on":
            self.extra = 0
        return choice

    async def step(
        self,
        kind: Literal["tool_call", "tool_result", "status"],
        tool_name: str | None,
        args: Any = None,
        result: Any = None,
        approval_id: str | None = None,
    ) -> None:
        self.seq += 1
        if self.written and self.written[-1] != "\n\n":
            await self.token("\n\n")
        if tool_name == "os_context" and kind == "tool_result":
            # The captured OS context goes to the model only: never into agent_run_step or
            # /ws, so "최근 감지 맥락 지우기" leaves no copy behind.
            output: Any = result
            if isinstance(output, list):
                result = {"items": len(cast(list[Any], output)), "kept_local": True}
            else:
                error = cast(dict[str, Any], output or {})
                result = {k: error[k] for k in ("error", "code") if k in error}
        async with self.runner.sessionmaker() as session, services.write_lock(session):
            run = await session.get(AgentRun, self.run_id, populate_existing=True)
            decision: dict[str, Any] = (run.router_decision_json if run else None) or {}
            if run is not None and tool_name == "os_context" and kind == "tool_call":
                # The first read is what a later "지우기" is measured against.
                run.router_decision_json = {
                    **decision,
                    "os_context": True,
                    "os_context_at": decision.get("os_context_at") or utcnow().isoformat(),
                }
            elif await perception.read_then_cleared(session, decision):
                args, result = perception.scrub_step(kind, args, result)
            if not self.sources <= self._stored:
                await self._store(session)  # with the result they came with
            step = AgentRunStep(
                run_id=self.run_id,
                seq=self.seq,
                kind=kind,
                tool_name=tool_name,
                args_json=args,
                result_json=result,
                approval_id=approval_id,
            )
            session.add(step)
            await session.flush()  # committed as the lock exits
            payload = {
                "id": step.id,
                "seq": step.seq,
                "kind": kind,
                "tool_name": tool_name,
                "args_json": args,
                "result_json": result,
                "approval_id": approval_id,
                "created_at": step.created_at.isoformat(),
            }
        self.runner.hub.publish(
            {
                "type": "agent.step",
                "run_id": self.run_id,
                "space_id": self.space_id,
                "step": payload,
            }
        )

    async def gate(
        self, call: ToolCall, tool: ToolDef, decision: Literal["run", "ask"]
    ) -> Literal["run", "ask", "refuse"]:
        """A run that read OS context: once that context is cleared it may not call any
        tool, and until then every write goes past the user first (it may carry the
        context into a task, note or event). So does typing into a web page after reading
        something private: what Argos stores keeps its sources, a website does not."""
        async with self.runner.sessionmaker() as session:
            run = await session.get(AgentRun, self.run_id, populate_existing=True)
            decision_json = (run.router_decision_json if run else None) or {}
            read = bool(decision_json.get("os_context_at"))
            if read and await perception.read_then_cleared(session, decision_json):
                return "refuse"
            if tool.name == "browser_type" and await privacy.hidden(session, self.sources):
                return "ask"
            if tool.kind == "destructive" and not (
                run and await full_auto.may_delete(session, run)
            ):
                return "ask"
        return "ask" if read and tool.kind != "read" else decision

    async def approve(self, call: ToolCall, tool: ToolDef) -> bool:
        runner = self.runner
        try:
            async with self.guarded() as session:
                approval = await services.create(
                    session,
                    runner.hub,
                    Approval,
                    {
                        "action": "tool",
                        "run_id": self.run_id,
                        "sources": self.sources,
                        "payload_json": {
                            "tool": tool.name,
                            "kind": tool.kind,
                            "args": call.arguments,
                            "space_id": self.space_id,
                        },
                    },
                    "system",
                )
        except services.ForbiddenError:  # cleared since the gate looked: ask nothing
            return False
        await self.step(
            "status", tool.name, result={"status": "waiting_approval"}, approval_id=approval.id
        )
        await runner.set_run(self.run_id, status="waiting_approval")

        async def check() -> str:
            async with runner.sessionmaker() as session:
                row = await session.get(Approval, approval.id, populate_existing=True)
                return row.status if row else "expired"

        async with runner.gate.released(self.slot):
            status = await runner.waits.wait(approval.id, check, runner.settings.approval_timeout)
        if status == "expired":  # timed out, unless the user answered at the last moment
            status = await runner.expire(approval.id)
        await runner.set_run(self.run_id, status="running")
        return status == "approved"
