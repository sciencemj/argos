"""OS shell API: bots, memories, the Today companion (briefing, Dreaming) and the
command bar."""

import asyncio
from datetime import timedelta
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from argos import command, drafts, dreaming, follow_ups, full_auto, privacy, review, services, today
from argos.api import USER, HubDep, Session
from argos.api_agents import (
    EffortsDep,
    RunnerDep,
    begin_turn,
    fresh_write,
    post_answer,
    start_turn,
    thread_of,
    wait_on_run,
)
from argos.dreaming import Dreamer
from argos.efforts import Efforts
from argos.i18n import t
from argos.models import (
    Bot,
    Draft,
    DreamSuggestion,
    Event,
    FollowUp,
    Memory,
    ModelProvider,
    Space,
    Task,
    new_id,
    utcnow,
)
from argos.runtime import images_for
from argos.schemas import (
    AcceptedDream,
    BotIn,
    BotOut,
    BotPatch,
    CommandIn,
    CommandOut,
    CreatedRef,
    DraftCommentIn,
    DraftCommentOut,
    DraftCommentPatch,
    DraftDetailOut,
    DraftHandoffIn,
    DraftIn,
    DraftOut,
    DraftPatch,
    DreamConfig,
    DreamOut,
    DreamRunOut,
    FollowUpIn,
    FollowUpOut,
    FollowUpPatch,
    MemoryConfig,
    MemoryIn,
    MemoryOut,
    MemoryPatch,
    MessageIn,
    PostedOut,
    TodayOut,
    WeeklyReviewOut,
    WeeklySummaryOut,
)
from argos.tools import (
    MEMORY_SETTING,
    memories_out,
    memory_config,
    memory_scope,
    usable_memory,
)

router = APIRouter(prefix="/api/v1")


def _dreamer(request: Request) -> Dreamer:
    return request.app.state.dreamer


DreamerDep = Annotated[Dreamer, Depends(_dreamer)]


# Bots ------------------------------------------------------------------------------------


async def _check_provider(session: Session, provider_id: str | None) -> None:
    if provider_id and await session.get(ModelProvider, provider_id) is None:
        raise services.NotFoundError("model connection not found", "no_provider")


async def _bot_out(session: Session, efforts: Efforts, bot: Bot) -> BotOut:
    [out] = await full_auto.shown(session, BotOut.model_validate(bot))
    provider = await session.get(ModelProvider, bot.provider_id or "")
    if provider is not None:  # its model override decides (an MLX template may differ)
        steps = efforts.of(provider, bot.model or provider.model_id)
        out.efforts, out.effort_default = steps.steps, steps.default
        out.images = images_for(provider.kind, bot.model or provider.model_id, efforts.mlx)
    return out


@router.get("/bots")
async def list_bots(session: Session, efforts: EffortsDep) -> list[BotOut]:
    rows = await session.scalars(select(Bot).order_by(Bot.created_at))
    return [await _bot_out(session, efforts, b) for b in rows]


@router.post("/bots", status_code=201)
async def create_bot(body: BotIn, session: Session, hub: HubDep, efforts: EffortsDep) -> BotOut:
    await _check_provider(session, body.provider_id)
    async with services.write_lock(session):
        await full_auto.check(session, body.permission_mode)
        bot = await services.create(session, hub, Bot, body.model_dump(), USER)
    return await _bot_out(session, efforts, bot)


@router.patch("/bots/{bot_id}")
async def update_bot(
    bot_id: str, body: BotPatch, session: Session, hub: HubDep, efforts: EffortsDep
) -> BotOut:
    changes = body.model_dump(exclude_unset=True)
    await _check_provider(session, changes.get("provider_id"))
    async with services.write_lock(session):
        await full_auto.check(session, body.permission_mode)
        bot = await services.update(session, hub, Bot, bot_id, changes, USER)
    return await _bot_out(session, efforts, bot)


@router.delete("/bots/{bot_id}", status_code=204)
async def delete_bot(bot_id: str, session: Session, hub: HubDep) -> Response:
    await services.delete(session, hub, Bot, bot_id, USER)
    return Response(status_code=204)


# Memories --------------------------------------------------------------------------------


@router.get("/memories")
async def list_memories(
    session: Session,
    space_id: str | None = None,
    q: str | None = None,
    status: Literal["active", "pending", "retracted", "all"] = "active",
    scope: Literal["main"] | None = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> list[MemoryOut]:
    """Newest first, each with the message it came from. With space_id: that space's
    memories and those said in it. scope main: those used everywhere. status active: in
    use (not expired, not replaced); all includes expired and replaced ones."""
    query = select(Memory).order_by(Memory.created_at.desc()).limit(limit)
    if status == "active":
        query = query.where(usable_memory())
    elif status != "all":
        query = query.where(Memory.status == status, Memory.superseded_by_id.is_(None))
    if space_id is not None:
        query = query.where(
            or_(Memory.scope == memory_scope(space_id), Memory.source_space_id == space_id)
        )
    if scope is not None:
        query = query.where(Memory.scope == scope)
    if q:
        query = query.where(Memory.content.icontains(q, autoescape=True))
    return await memories_out(session, await session.scalars(query))


@router.post("/memories", status_code=201)
async def create_memory(body: MemoryIn, session: Session, hub: HubDep) -> MemoryOut:
    if body.space_id and await session.get(Space, body.space_id) is None:
        raise services.NotFoundError(f"space {body.space_id} not found")
    data = {"scope": memory_scope(body.space_id), "content": body.content}
    return MemoryOut.model_validate(await services.create(session, hub, Memory, data, USER))


@router.get("/memories/settings")
async def get_memory_settings(session: Session) -> MemoryConfig:
    """Whether a memory an agent saves on its own waits for the user's confirmation."""
    return await memory_config(session)


@router.put("/memories/settings")
async def put_memory_settings(body: MemoryConfig, session: Session, hub: HubDep) -> MemoryConfig:
    """Applies to the next memory; those already waiting still wait."""
    await services.set_setting(session, hub, MEMORY_SETTING, body.model_dump(), USER)
    return body


@router.patch("/memories/{memory_id}")
async def update_memory(
    memory_id: str, body: MemoryPatch, session: Session, hub: HubDep
) -> MemoryOut:
    """Confirm, retract, set or clear the expiry, or correct: a new content becomes a new
    memory that replaces this one (the old one keeps its history in the event log)."""
    changes = body.model_dump(exclude_unset=True)
    content = changes.pop("content", None)
    async with services.write_lock(session):
        memory = await session.get(Memory, memory_id, populate_existing=True)
        if memory is None:
            raise services.NotFoundError(f"memory {memory_id} not found")
        if memory.superseded_by_id is not None:
            raise services.ConflictError(
                "this memory was corrected; change the newer one", "memory_superseded"
            )
        if content is None or content == memory.content:
            result = await services.update(session, hub, Memory, memory_id, changes, USER)
        else:
            data = {
                "scope": memory.scope,
                "content": content,
                "origin": "explicit",  # the user wrote this text
                "status": changes.get("status") or "active",
                "expires_at": changes.get("expires_at", memory.expires_at),
                "source_message_id": memory.source_message_id,
                "source_space_id": memory.source_space_id,
                "sources": memory.sources,
            }
            result = await services.create(session, hub, Memory, data, USER)
            await services.update(
                session, hub, Memory, memory_id, {"superseded_by_id": result.id}, USER
            )
    return (await memories_out(session, [result]))[0]


@router.delete("/memories/{memory_id}", status_code=204)
async def delete_memory(memory_id: str, session: Session, hub: HubDep) -> Response:
    await services.delete(session, hub, Memory, memory_id, USER)
    return Response(status_code=204)


# Weekly review & follow-ups --------------------------------------------------------------


@router.get("/review/weekly")
async def weekly_review(session: Session, space_id: str | None = None) -> WeeklyReviewOut:
    """The last 7 days from the database (no model)."""
    return await review.weekly(session, utcnow(), space_id)


@router.post("/review/weekly/summarize")
async def summarize_week(
    request: Request, session: Session, space_id: str | None = None
) -> WeeklySummaryOut:
    """A short narrative, only from a model on this Mac or the user's network."""
    week = await review.weekly(session, utcnow(), space_id)
    state = request.app.state
    return await review.summarize(
        session, week, state.locality, state.llm_factory, state.sessionmaker
    )


@router.get("/follow-ups")
async def list_follow_ups(
    session: Session, status: Literal["open", "all"] = "open", space_id: str | None = None
) -> list[FollowUpOut]:
    """open: scheduled, snoozed or asked (soonest first); all: every one."""
    query = select(FollowUp).order_by(FollowUp.due_at).limit(200)
    if status == "open":
        query = query.where(FollowUp.status.in_((*follow_ups.OPEN, "asked")))
    if space_id is not None:
        query = query.where(FollowUp.space_id == space_id)
    return [FollowUpOut.model_validate(f) for f in await session.scalars(query)]


@router.post("/follow-ups", status_code=201)
async def create_follow_up(body: FollowUpIn, session: Session, hub: HubDep) -> FollowUpOut:
    row, _ = await follow_ups.schedule(session, hub, body.model_dump(), USER)
    return FollowUpOut.model_validate(row)


@router.patch("/follow-ups/{follow_up_id}")
async def update_follow_up(
    follow_up_id: str,
    body: FollowUpPatch,
    request: Request,
    session: Session,
    hub: HubDep,
    runner: RunnerDep,
) -> FollowUpOut:
    """Once answered or dismissed it is closed (409 follow_up_closed): a second click
    never posts the answer twice."""
    answer = (body.answer or "").strip()
    async with services.write_lock(session):
        row = await session.get(FollowUp, follow_up_id, populate_existing=True)
        if row is None:
            raise services.NotFoundError(f"follow-up {follow_up_id} not found")
        if row.status in ("answered", "dismissed"):
            raise services.ConflictError(f"follow-up is {row.status}", "follow_up_closed")
        changes: dict[str, Any] = {"status": body.status}
        if body.status == "answered" and not answer:
            raise services.InvalidError("write an answer", "follow_up_answer")
        if body.status == "snoozed":
            changes["due_at"] = body.due_at or utcnow() + timedelta(days=1)
            follow_ups.check_due(changes["due_at"])
        # Answered where it was asked; before it was asked, in a conversation of its own.
        early = None
        if body.status == "answered" and row.asked_message_id is None:
            changes["asked_message_id"] = early = new_id()
        row = await services.update(session, hub, FollowUp, follow_up_id, changes, USER)
    if body.status == "answered":
        text = follow_ups.answer_text(row.prompt, answer)
        thread = None if early else await thread_of(session, row.asked_message_id, row.space_id)
        await post_answer(
            request.app.state,
            session,
            hub,
            runner,
            row.space_id,
            text,
            thread_id=thread,
            new_thread_id=early,
            sources=privacy.of(row),
        )
    return FollowUpOut.model_validate(row)


@router.delete("/follow-ups/{follow_up_id}", status_code=204)
async def delete_follow_up(follow_up_id: str, session: Session, hub: HubDep) -> Response:
    await services.delete(session, hub, FollowUp, follow_up_id, USER)
    return Response(status_code=204)


# Drafts (초안 나란히 검토) ---------------------------------------------------------------


async def _draft_detail(session: Session, draft_id: str) -> DraftDetailOut:
    draft, comments = await drafts.detail(session, draft_id)
    out = DraftDetailOut.model_validate(draft)
    out.comments = [DraftCommentOut.model_validate(c) for c in comments]
    return out


@router.get("/spaces/{space_id}/drafts")
async def list_drafts(space_id: str, session: Session) -> list[DraftOut]:
    query = (
        select(Draft).where(Draft.space_id == space_id).order_by(Draft.updated_at.desc())
    ).limit(100)
    return [DraftOut.model_validate(d) for d in await session.scalars(query)]


@router.post("/spaces/{space_id}/drafts")
async def open_draft(
    space_id: str, body: DraftIn, session: Session, hub: HubDep, response: Response
) -> DraftOut:
    """Opens the draft of a reply or render_artifact step (one each, 200), or creates one
    (201). With a source and no content, the content is the reply's text or the
    artifact's code."""
    draft, created = await drafts.create(
        session, hub, {**body.model_dump(), "space_id": space_id}, USER
    )
    response.status_code = 201 if created else 200
    return DraftOut.model_validate(draft)


@router.get("/drafts/{draft_id}")
async def get_draft(draft_id: str, session: Session) -> DraftDetailOut:
    return await _draft_detail(session, draft_id)


@router.patch("/drafts/{draft_id}")
async def update_draft(draft_id: str, body: DraftPatch, session: Session, hub: HubDep) -> DraftOut:
    """A stale expected_revision is refused (409 draft_conflict), never merged."""
    changes = body.model_dump(exclude_unset=True, exclude={"expected_revision"})
    changes = {k: v for k, v in changes.items() if v is not None}
    draft = await drafts.edit(session, hub, draft_id, body.expected_revision, changes, USER)
    return DraftOut.model_validate(draft)


@router.post("/drafts/{draft_id}/comments", status_code=201)
async def comment_draft(
    draft_id: str,
    body: DraftCommentIn,
    request: Request,
    session: Session,
    hub: HubDep,
    runner: RunnerDep,
) -> DraftCommentOut:
    """With request_revision the comment goes to the space's chat as a targeted revision
    request; the agent answers with propose_draft_edit, which the user applies or not."""
    draft, row = await drafts.comment(
        session, hub, draft_id, body.revision, body.paragraph_index, body.body, USER
    )
    if body.request_revision:
        text = drafts.revision_request(draft, row)
        thread = await thread_of(session, draft.source_message_id, draft.space_id)
        await post_answer(
            request.app.state,
            session,
            hub,
            runner,
            draft.space_id,
            text,
            thread_id=thread,
            sources=privacy.of(draft) | privacy.of(row),
        )
    return DraftCommentOut.model_validate(row)


@router.patch("/drafts/{draft_id}/comments/{comment_id}")
async def resolve_draft_comment(
    draft_id: str, comment_id: str, body: DraftCommentPatch, session: Session, hub: HubDep
) -> DraftDetailOut:
    """applied: needs the current revision (409 draft_conflict) and an open comment (409
    comment_closed); the draft's revision goes up."""
    await drafts.resolve(
        session, hub, draft_id, comment_id, body.status, USER, body.expected_revision, body.text
    )
    return await _draft_detail(session, draft_id)


@router.post("/drafts/{draft_id}/handoff", status_code=201)
async def handoff_draft(
    draft_id: str,
    body: DraftHandoffIn,
    request: Request,
    session: Session,
    hub: HubDep,
    runner: RunnerDep,
) -> PostedOut:
    """다른 봇에 검토 맡기기: one turn of `bot_id` in the draft's space on a review
    request the user sees (single hop; the reviewer proposes edits, never applies them).
    Checked right before: the bot exists (404), its connection is on (422
    handoff_bot_unavailable), a private space never meets a cloud-pinned bot (403
    handoff_private_cloud); the router then applies budgets and no_provider as usual,
    and the run takes the stricter of the bot's and the space's permission modes."""
    state = request.app.state
    draft = await session.get(Draft, draft_id)
    if draft is None:
        raise services.NotFoundError(f"draft {draft_id} not found")
    space = await session.get(Space, draft.space_id)
    if space is None:
        raise services.NotFoundError(f"space {draft.space_id} not found")
    bot = await session.get(Bot, body.bot_id)
    if bot is None:
        raise services.NotFoundError(f"bot {body.bot_id} not found")
    await drafts.check_handoff(session, space, bot, state.locality)
    text = drafts.handoff_text(draft, bot, body.instruction)
    thread = await thread_of(session, draft.source_message_id, space.id)
    message = MessageIn(body=text, bot_id=bot.id, thread_id=thread)
    posted = await begin_turn(
        state, session, hub, runner, space.id, message, sources=privacy.of(draft)
    )
    if body.include_task and draft.task_id:
        await wait_on_run(session, hub, draft.task_id, posted.run.id)
    return posted


# Today & Dreaming ------------------------------------------------------------------------


@router.get("/today")
async def get_today(request: Request, session: Session) -> TodayOut:
    return await today.briefing(session, request.app.state.settings.timezone)


@router.post("/today/dream")
async def dream_now(dreamer: DreamerDep) -> DreamRunOut:
    """Runs Dreaming now (local models only); 409 dream_running while one runs."""
    job = dreamer.start()
    try:
        return await asyncio.shield(job.task)
    except asyncio.CancelledError:
        task = asyncio.current_task()
        if task is not None and task.cancelling():
            raise  # the request itself was cancelled; the run goes on in the background
        raise services.ConflictError("the Dreaming run was cancelled", "dream_cancelled") from None


@router.get("/today/dream/config")
async def get_dream_config(request: Request, session: Session) -> DreamConfig:
    hours = await dreaming.interval_hours(session, request.app.state.settings)
    return DreamConfig(interval_hours=hours)


@router.put("/today/dream/config")
async def put_dream_config(body: DreamConfig, session: Session, hub: HubDep) -> DreamConfig:
    await services.set_setting(session, hub, dreaming.SETTING, body.model_dump(), USER)
    return body


async def _resolve_dream(session: Session, hub: HubDep, dream_id: str, status: str) -> DreamOut:
    """pending -> accepted | dismissed, once (check and write under one lock)."""
    async with services.write_lock(session):
        row = await session.get(DreamSuggestion, dream_id, populate_existing=True)
        if row is None:
            raise services.NotFoundError(f"dream_suggestion {dream_id} not found")
        if row.status != "pending" or row.expires_at <= utcnow():
            raise services.ConflictError(f"suggestion is {row.status}", "dream_resolved")
        await services.update(session, hub, DreamSuggestion, dream_id, {"status": status}, USER)
    return DreamOut.model_validate(row)


@router.post("/today/dream/{dream_id}/accept")
async def accept_dream(
    dream_id: str, request: Request, session: Session, hub: HubDep, runner: RunnerDep
) -> AcceptedDream:
    """Sends its prompt as a new #today conversation. Claimed first (so two clicks start one turn),
    back to pending if the turn is refused (budget, no model, ...)."""
    space_id = await today.today_space_id(session)
    if space_id is None:
        raise services.NotFoundError("the #today space is gone", "no_today")
    suggestion = await _resolve_dream(session, hub, dream_id, "accepted")
    made = await session.get_one(DreamSuggestion, dream_id)
    try:
        posted = await begin_turn(
            request.app.state,
            session,
            hub,
            runner,
            space_id,
            MessageIn(body=suggestion.prompt, new_thread=True),
            sources=privacy.of(made),
            force_mode=full_auto.NEXT,  # a model wrote it: it asks before it deletes
        )
    except BaseException:  # refused or cancelled: the suggestion can be accepted again

        async def reopen(fresh: AsyncSession) -> None:
            changes = {"status": "pending"}
            await services.update(fresh, hub, DreamSuggestion, dream_id, changes, "system")

        sessionmaker = request.app.state.sessionmaker
        await asyncio.shield(fresh_write(session, sessionmaker, reopen))
        raise
    return AcceptedDream(suggestion=suggestion, space_id=space_id, posted=posted)


@router.post("/today/dream/{dream_id}/dismiss")
async def dismiss_dream(dream_id: str, session: Session, hub: HubDep) -> DreamOut:
    return await _resolve_dream(session, hub, dream_id, "dismissed")


# Command bar -----------------------------------------------------------------------------


@router.post("/command")
async def run_command(
    body: CommandIn, request: Request, session: Session, hub: HubDep, runner: RunnerDep
) -> CommandOut:
    """run=false: search hits and what Enter would do (no writes). run=true: a slash command
    creates its item; any other text starts a conversation in the given space or #today."""
    settings = request.app.state.settings
    space_id = body.space_id or await today.today_space_id(session)
    if space_id is None or await session.get(Space, space_id) is None:
        raise services.NotFoundError("space not found")
    slash = command.parse_slash(body.text, space_id, settings.timezone, utcnow())
    if not body.run:
        if slash is not None:
            return CommandOut(kind="preview", action=command.describe(slash, settings.timezone))
        return CommandOut(kind="preview", hits=await command.search(session, body.text))
    if slash is None:
        posted = await start_turn(
            request, session, hub, runner, space_id, MessageIn(body=body.text, new_thread=True)
        )
        sent = t("Argos에게 보냄", "Sent to Argos")
        return CommandOut(kind="agent", space_id=space_id, posted=posted, action=sent)
    created: Any
    if slash.command == "task":
        created = await services.create(session, hub, Task, slash.data, USER)
    elif slash.command == "event":
        created = await services.create(session, hub, Event, slash.data, USER)
    elif slash.command == "note":
        space = await session.get(Space, space_id)
        scoped = space is not None and space.kind != "system"
        data = {"scope": memory_scope(space_id if scoped else None), **slash.data}
        created = await services.create(session, hub, Memory, data, USER)
    else:
        data = {**slash.data, "slug": await command.unique_slug(session, slash.data["slug"])}
        data["position"] = (
            (await session.scalar(select(Space.position).order_by(Space.position.desc()).limit(1)))
            or 0
        ) + 1
        created = await services.create(session, hub, Space, data, USER)
    ref = CreatedRef(
        object_type=slash.command if slash.command != "note" else "memory",
        id=created.id,
        title=slash.title,
        space_id=created.id if slash.command == "space" else getattr(created, "space_id", None),
    )
    return CommandOut(
        kind="created",
        created=ref,
        space_id=ref.space_id,
        action=command.describe(slash, settings.timezone),
    )
