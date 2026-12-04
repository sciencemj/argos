import asyncio
import logging
import re
import secrets
import shutil
import sqlite3
import time as time_module
from collections.abc import AsyncIterator, Sequence
from dataclasses import asdict
from datetime import UTC, date, datetime, time
from pathlib import Path
from typing import Annotated, Any, Literal, cast
from urllib.parse import urlsplit

import httpx2
import keyring.errors
import yaml
from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    FastAPI,
    Form,
    Query,
    Request,
    UploadFile,
    WebSocket,
    WebSocketDisconnect,
    status,
)
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    computed_field,
    field_validator,
)
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.exceptions import HTTPException

from argos import (
    agents,
    attachments,
    caldav_sync,
    chat,
    classifier,
    dreaming,
    ics,
    knowledge,
    lms_canvas,
    lms_digest,
    local_mlx,
    mcp_server,
    notify,
    onboarding,
    ops,
    providers,
    remote,
    services,
    sft_export,
    summarizer,
    today_companion,
    usage,
    vault,
)
from argos import debate as debate_module
from argos.classifier import Classifier
from argos.config import Settings
from argos.db import begin_read, session_scope
from argos.harness import core_tools
from argos.hub import hub
from argos.models import (
    Agent,
    AgentBackend,
    AgentRun,
    Approval,
    ApprovalStatus,
    Attachment,
    AuthorType,
    Channel,
    ChannelKind,
    Debate,
    DebateMode,
    DebateStatus,
    Event,
    InboxItem,
    InboxStatus,
    LmsNotice,
    Message,
    ModelProvider,
    NoteRef,
    Notification,
    RunStatus,
    SourceLink,
    Task,
    TaskStatus,
)
from argos.runner import Runner, chat_agent

USER = "user"


async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    async for session in session_scope(request.app.state.sessionmaker):
        yield session


def get_settings(request: Request) -> Settings:
    return request.app.state.settings


Session = Annotated[AsyncSession, Depends(get_session)]
Config = Annotated[Settings, Depends(get_settings)]

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1")


# --- schemas ------------------------------------------------------------------


class Out(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    @field_validator("*", mode="after")
    @classmethod
    def _utc(cls, value: Any) -> Any:
        # Stored times are UTC (PLAN §5); echo them back as UTC whatever the input offset.
        return value.astimezone(UTC) if isinstance(value, datetime) else value


class AreaOut(Out):
    id: str
    name: str
    icon: str | None
    sort_order: int


class ChannelOut(Out):
    id: str
    area_id: str | None
    name: str
    kind: ChannelKind
    default_agent_id: str | None
    vault_path: str | None
    sort_order: int
    workspace_path: str | None
    permission_mode: Literal["auto_edit", "ask"] | None = None  # None: the app-wide one
    linked_folders: list[str] | None = None  # local folders agents may work in


class AreaCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    icon: str | None = Field(default=None, max_length=20)


class AreaUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    icon: str | None = Field(default=None, max_length=20)
    sort_order: int | None = None


class ChannelCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    area_id: str
    kind: ChannelKind = ChannelKind.COURSE
    vault_path: str | None = None


class ChannelUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    area_id: str | None = None
    kind: ChannelKind | None = None
    vault_path: str | None = None
    sort_order: int | None = None
    default_agent_id: str | None = None  # null = use the app-wide default agent
    workspace_path: str | None = None  # coding mode's project folder; "" or null clears
    # Native harness approvals here; null: the app-wide setting.
    permission_mode: Literal["auto_edit", "ask"] | None = None


class RoutineOut(BaseModel):
    id: str
    title: str
    weekdays: str
    sort_order: int
    scheduled: bool  # repeats on the requested day
    done: bool  # checked on the requested day
    streak: int  # consecutive scheduled days done, as of today


class RoutinesOut(BaseModel):
    day: date
    today: date
    routines: list[RoutineOut]


class RoutineCreate(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    weekdays: str = Field(default="0123456", min_length=1, max_length=7)


class RoutineUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    weekdays: str | None = Field(default=None, min_length=1, max_length=7)
    sort_order: int | None = None


class RoutineCheckIn(BaseModel):
    done: bool


class ClassifierSettingsOut(BaseModel):
    provider: Literal["ollama", "hermes", "mlx"]
    model: str
    # "app": picked in the settings screen, "env": from .env, "none": classification off
    source: Literal["app", "env", "none"]
    enabled: bool
    title_model: str = ""  # chat model naming tasks/events for a decision model
    title_mode: Literal["parallel", "sequential"] = "parallel"
    provider_id: str = ""  # the model provider it runs on ("" before providers load)


class ClassifierSettingsIn(BaseModel):
    # null keeps the current one; "mlx": a downloaded in-app model (local_mlx.py), and
    # "hermes" only when .env configures the Hermes gateway
    provider: Literal["ollama", "hermes", "mlx"] | None = None
    model: str | None = Field(default=None, max_length=200)  # null or "" turns it off
    # null keeps the saved one, "" makes titles from the text itself
    title_model: str | None = Field(default=None, max_length=200)
    # parallel: both models fit in memory; sequential: title written after the suggestion
    title_mode: Literal["parallel", "sequential"] | None = None
    provider_id: str | None = None  # null keeps the saved one


class OllamaModelOut(BaseModel):
    name: str
    remote: bool
    parameter_size: str | None
    decision: bool = False  # a decision model: classifies fast, cannot chat


class OllamaModelsOut(BaseModel):
    reachable: bool
    error: str | None = None
    models: list[OllamaModelOut] = Field(default_factory=list[OllamaModelOut])


class ConfigOut(BaseModel):
    timezone: str
    wip_limit: int
    due_soon_days: int
    classifier_enabled: bool
    job_roots: list[str]
    job_concurrency: int
    # The app-wide native harness permission mode a channel without its own follows.
    permission_mode: Literal["auto_edit", "ask"] = "auto_edit"


class ChannelsOut(BaseModel):
    areas: list[AreaOut]
    channels: list[ChannelOut]


class JobOut(BaseModel):
    """The latest coding job on a card (PLAN Phase 6)."""

    run_id: str
    agent: str
    status: RunStatus
    error: str | None
    instructions: str | None
    workspace: str | None
    log: str | None
    started_at: datetime
    finished_at: datetime | None
    trigger_message_id: str | None
    summary: str | None = None  # start of the agent's final reply, for the card


class TaskOut(Out):
    id: str
    channel_id: str
    title: str
    description: str | None
    status: TaskStatus
    position: float
    due_at: datetime | None
    priority: int | None
    created_at: datetime
    updated_at: datetime
    job: JobOut | None = None


class JobCreate(BaseModel):
    agent: str = Field(min_length=1, max_length=40)
    instructions: str = Field(min_length=1, max_length=10_000)
    directory: str | None = Field(default=None, max_length=500)  # inside ARGOS_JOB_ROOTS


class TaskCreate(BaseModel):
    channel_id: str
    title: str = Field(min_length=1)
    description: str | None = None
    status: TaskStatus = TaskStatus.TODO
    due_at: AwareDatetime | None = None
    priority: int | None = Field(default=None, ge=0, le=3)


class TaskUpdate(BaseModel):
    channel_id: str | None = None
    title: str | None = Field(default=None, min_length=1)
    description: str | None = None
    status: TaskStatus | None = None
    due_at: AwareDatetime | None = None
    priority: int | None = Field(default=None, ge=0, le=3)


class TaskMove(BaseModel):
    status: TaskStatus
    after_id: str | None = None
    before_id: str | None = None


class TaskReorder(BaseModel):
    by: services.TaskSortBy
    direction: services.SortDirection = "asc"
    channel_id: str | None = None


class EventOut(Out):
    id: str
    channel_id: str
    title: str
    all_day: bool
    starts_at: datetime | None
    ends_at: datetime | None
    start_date: date | None
    end_date: date | None
    location: str | None
    rrule: str | None
    calendar_id: str | None
    created_at: datetime
    updated_at: datetime
    source: str | None = None  # Apple calendar it comes from or is mirrored to
    read_only: bool = False  # from another Apple calendar: change it there


class EventCreate(BaseModel):
    channel_id: str
    title: str = Field(min_length=1)
    starts_at: AwareDatetime | None = None
    ends_at: AwareDatetime | None = None
    start_date: date | None = None
    end_date: date | None = None
    location: str | None = None
    rrule: str | None = None
    calendar_id: str | None = None


class EventUpdate(BaseModel):
    channel_id: str | None = None
    title: str | None = Field(default=None, min_length=1)
    starts_at: AwareDatetime | None = None
    ends_at: AwareDatetime | None = None
    start_date: date | None = None
    end_date: date | None = None
    location: str | None = None
    rrule: str | None = None


class InboxOut(Out):
    id: str
    channel_id: str | None
    raw_text: str
    captured_via: str
    status: InboxStatus
    suggestion_json: dict[str, Any] | None
    confidence: float | None
    created_at: datetime
    updated_at: datetime


class InboxCreate(BaseModel):
    raw_text: str = Field(min_length=1)
    captured_via: str = "api"


class InboxUpdate(BaseModel):
    status: InboxStatus | None = None
    suggestion_json: dict[str, Any] | None = None
    confidence: float | None = Field(default=None, ge=0, le=1)


class InboxPage(BaseModel):
    items: list[InboxOut]
    next_cursor: str | None


class ApprovalOut(Out):
    id: str
    requested_by: str
    channel_id: str | None
    action: str
    payload_json: dict[str, Any]
    summary: str
    reason: str | None
    status: ApprovalStatus
    error: str | None
    created_at: datetime
    resolved_at: datetime | None


class DebateOut(Out):
    id: str
    channel_id: str
    topic: str
    mode: DebateMode
    participants: list[str] = Field(validation_alias="participants_json")  # agent names
    moderator: str
    max_rounds: int
    rounds_done: int
    use_tools: bool
    status: DebateStatus
    thread_root_id: str | None
    summary_message_id: str | None
    summary_task_id: str | None
    summary_note_id: str | None
    error: str | None
    summary: str | None = None  # the moderator's summary text, once written


class LmsNoticeOut(Out):
    kind: str | None
    title: str
    text: str
    url: str
    summary: str | None
    summary_state: Literal["pending", "done", "skipped", "failed"]


class RefOut(BaseModel):
    """The object a message renders as a card (PLAN P4); at most one is set."""

    inbox_item: InboxOut | None = None
    task: TaskOut | None = None
    event: EventOut | None = None
    approval: ApprovalOut | None = None
    debate: DebateOut | None = None
    lms_notice: LmsNoticeOut | None = None  # an LMS notice (by message, not ref_id)


class AttachmentOut(Out):
    id: str
    name: str
    mime: str
    size: int
    kind: Literal["image", "text", "pdf", "file"]
    width: int | None
    height: int | None
    missing: bool = False  # the file is gone (e.g. restored from a database-only backup)


def _attachments_out(items: Sequence[Attachment], directory: Path) -> list[AttachmentOut]:
    out: list[AttachmentOut] = []
    for attachment in items:
        item = AttachmentOut.model_validate(attachment)
        item.missing = not (directory / attachment.id).is_file()
        out.append(item)
    return out


class MessageOut(Out):
    id: str
    channel_id: str
    thread_root_id: str | None
    session_id: str | None
    coding: bool
    sticky_agent_id: str | None  # thread root: the agent replies go to
    author_type: AuthorType
    author_id: str | None
    body: str
    ref_type: str | None
    ref_id: str | None
    pinned: bool
    created_at: datetime
    reply_count: int = 0
    ref: RefOut = Field(default_factory=RefOut)
    run: "RunOut | None" = None  # set on an agent's reply
    # First-round agent answers to this message, shown inline under it in the feed.
    agent_replies: list["MessageOut"] = Field(default_factory=list["MessageOut"])
    attachments: list[AttachmentOut] = Field(default_factory=list[AttachmentOut])


class RunOut(Out):
    id: str
    agent_id: str
    kind: str
    status: RunStatus
    error: str | None
    started_at: datetime
    finished_at: datetime | None
    task_id: str | None
    workspace: str | None
    log: str | None
    permission_mode: Literal["auto_edit", "ask"] | None = None
    model: str | None = None  # default chat: the model that answered


class RunStepOut(Out):
    id: str
    seq: int
    kind: Literal["tool_call", "tool_result", "approval"]
    call_id: str | None
    tool_name: str | None
    args_json: dict[str, Any] | None
    output: str | None
    is_error: bool
    approval_id: str | None
    created_at: datetime


class AgentOut(Out):
    id: str
    name: str
    display_name: str
    avatar: str | None
    backend: AgentBackend
    model: str | None
    is_builtin: bool
    system_prompt: str | None = None
    tools: list[str] | None = Field(default=None, validation_alias="tools_json")  # None: all
    channel_ids: list[str] = []  # channels where it answers /ask
    available: bool = True
    problem: str | None = None  # why it cannot answer right now
    provider_id: str | None = None  # local-model agents: None = the default provider
    send_images: bool = False  # OpenAI-compatible providers: send attached images
    private_ok: bool = False  # its DM offers private chat (PLAN Phase 21)


class AgentImportOut(AgentOut):
    notice: str | None = None  # e.g. the YAML's provider is missing here


class AgentIn(BaseModel):
    """Create or change a custom agent (PLAN Phase 10 "봇 만들기")."""

    name: str | None = Field(default=None, max_length=40)
    display_name: str | None = Field(default=None, max_length=100)
    avatar: str | None = Field(default=None, max_length=10)
    backend: AgentBackend | None = None
    model: str | None = Field(default=None, max_length=200)
    system_prompt: str | None = Field(default=None, max_length=20000)
    tools: list[str] | None = None
    channel_ids: list[str] | None = None
    provider_id: str | None = None
    send_images: bool | None = None


class AgentYaml(BaseModel):
    yaml: str = Field(max_length=50000)


class ToolOut(BaseModel):
    name: str
    kind: Literal["read", "write", "approval"]  # approval: always asks the user first
    description: str
    native_only: bool = False  # only Argos-harness (native) agents can use it
    source: str = "core"  # "core" or "plugin:<name>"


class AgentSettingsIn(BaseModel):
    default_agent: str = Field(min_length=1, max_length=40)


class LanguageIn(BaseModel):
    language: Literal["ko", "en"]


class JobSettingsIn(BaseModel):
    """Folders coding jobs may write in; the first one gets jobs without --dir."""

    roots: list[str] = Field(max_length=20)


class MessagePage(BaseModel):
    items: list[MessageOut]
    next_cursor: str | None


class ThreadOut(BaseModel):
    root: MessageOut
    replies: list[MessageOut]


class MessageCreate(BaseModel):
    # May be empty when attachments go with it (chat.post_message checks).
    body: str = Field(default="", max_length=10_000)
    thread_root_id: str | None = None
    # DM: continue this conversation; omitted, the current one (or a new one when idle).
    session_id: str | None = None
    # Coding mode (files, shell, network in the channel's project folder): on a new
    # conversation it starts one; in a thread it switches the thread; null keeps it.
    coding: bool | None = None
    attachment_ids: list[str] = Field(default_factory=list[str], max_length=10)
    # A new top-level message that starts a conversation with the channel's agent (the
    # chat-first channel view, v0.2) instead of going to the inbox.
    agent_session: bool | None = None
    # The agent that answers (its @name), from the chat view's picker; null: as before.
    agent: str | None = Field(default=None, max_length=40)


class SkillOut(BaseModel):
    name: str
    description: str


class DmSessionOut(Out):
    id: str
    channel_id: str
    title: str | None
    created_at: datetime
    last_active_at: datetime


class MessageUpdate(BaseModel):
    pinned: bool | None = None


class PromoteFields(BaseModel):
    """User corrections applied when accepting a suggestion or converting a message."""

    title: str | None = Field(default=None, min_length=1, max_length=500)
    due_at: AwareDatetime | None = None
    starts_at: AwareDatetime | None = None
    ends_at: AwareDatetime | None = None
    start_date: date | None = None
    end_date: date | None = None
    channel_id: str | None = None


class InboxAccept(PromoteFields):
    type: Literal["task", "event", "idea", "study_note"] | None = None


class MessageConvert(PromoteFields):
    kind: Literal["task", "event"]


class PromotedOut(BaseModel):
    object_type: str
    id: str


class ActivityOut(Out):
    id: str
    object_type: str
    object_id: str
    action: str
    before_json: dict[str, Any] | None
    after_json: dict[str, Any] | None
    actor: str
    created_at: datetime


class TodayOut(BaseModel):
    events: list[EventOut]
    due_tasks: list[TaskOut]
    inbox_count: int
    done_this_week: int
    done_last_week: int


NOT_NULL_FIELDS = {
    "weekdays",
    "channel_id",
    "title",
    "status",
    "name",
    "kind",
    "area_id",
    "sort_order",
}


def _changes(body: BaseModel) -> dict[str, Any]:
    """Only the fields the client sent; explicit null clears optional fields."""
    changes = body.model_dump(exclude_unset=True)
    cleared = sorted(k for k in NOT_NULL_FIELDS & changes.keys() if changes[k] is None)
    if cleared:
        raise services.InvalidError(f"cannot clear required field(s): {', '.join(cleared)}")
    return changes


# --- routes -------------------------------------------------------------------


@router.get("/health")
async def health(session: Session) -> dict[str, str]:
    journal_mode = (await session.execute(text("PRAGMA journal_mode"))).scalar_one()
    return {"status": "ok", "db": "ok", "journal_mode": journal_mode}


@router.get("/channels")
async def list_channels(session: Session) -> ChannelsOut:
    return ChannelsOut(
        areas=[AreaOut.model_validate(a) for a in await services.list_areas(session)],
        channels=[ChannelOut.model_validate(c) for c in await services.list_channels(session)],
    )


@router.post("/areas", status_code=status.HTTP_201_CREATED)
async def create_area(session: Session, body: AreaCreate) -> AreaOut:
    area = await services.create_area(session, actor=USER, **body.model_dump())
    return AreaOut.model_validate(area)


@router.patch("/areas/{area_id}")
async def update_area(session: Session, area_id: str, body: AreaUpdate) -> AreaOut:
    area = await services.update_area(session, area_id, _changes(body), USER)
    return AreaOut.model_validate(area)


@router.delete("/areas/{area_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_area(session: Session, area_id: str) -> None:
    await services.delete_area(session, area_id, USER)


@router.post("/channels", status_code=status.HTTP_201_CREATED)
async def create_channel(session: Session, body: ChannelCreate) -> ChannelOut:
    channel = await services.create_channel(session, actor=USER, **body.model_dump())
    return ChannelOut.model_validate(channel)


class ChannelOrder(BaseModel):
    ids: list[str] = Field(max_length=1000)


@router.put("/channels/order", status_code=status.HTTP_204_NO_CONTENT)
async def reorder_channels(session: Session, body: ChannelOrder) -> None:
    await services.reorder_channels(session, body.ids, USER)


@router.get("/channels/unread")
async def unread_channels(session: Session) -> dict[str, int]:
    """Unread message counts by channel id; channels with none are left out."""
    return await services.unread_counts(session)


@router.post("/channels/{channel_id}/read", status_code=status.HTTP_204_NO_CONTENT)
async def mark_channel_read(session: Session, channel_id: str) -> None:
    await services.mark_channel_read(session, channel_id)


@router.patch("/channels/{channel_id}")
async def update_channel(
    request: Request, session: Session, config: Config, channel_id: str, body: ChannelUpdate
) -> ChannelOut:
    changes = _changes(body)
    if "vault_path" in changes:
        changes["vault_path"] = _vault_folder(config, changes["vault_path"])
    if "workspace_path" in changes:
        folder = (changes["workspace_path"] or "").strip()
        changes["workspace_path"] = (
            str(services.coding_workspace(config.job_roots, folder)) if folder else None
        )
    channel = await services.update_channel(session, channel_id, changes, USER)
    if "vault_path" in changes:
        request.app.state.vault_sync.nudge()  # notes and tasks of the new folder
    return ChannelOut.model_validate(channel)


def _vault_folder(config: Settings, folder: str | None) -> str | None:
    """A channel's vault folder, relative with "/" and existing in the vault."""
    folder = (folder or "").strip().strip("/")
    if not folder:
        return None
    root = _vault_root(config)
    if not vault.resolve_inside(root, folder).is_dir():
        raise services.InvalidError(f"볼트에 '{folder}' 폴더가 없어요")
    return folder


def _vault_root(config: Settings) -> Path:
    if config.vault_path is None:
        raise services.InvalidError("설정에서 옵시디언 볼트를 먼저 지정해 주세요")
    root = config.vault_path.expanduser()
    if not root.is_dir():
        raise services.InvalidError(f"볼트 폴더를 찾을 수 없어요: {root}")
    return root


@router.delete("/channels/{channel_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_channel(
    session: Session, config: Config, channel_id: str, force: bool = False
) -> None:
    await services.delete_channel(
        session, channel_id, USER, force=force, attachments_dir=config.attachments_dir
    )


async def _attach_summaries(session: AsyncSession, refs: dict[tuple[str, str], BaseModel]) -> None:
    debates = [r for r in refs.values() if isinstance(r, DebateOut) and r.summary_message_id]
    ids = [d.summary_message_id for d in debates]
    bodies = {
        m.id: m.body for m in (await session.scalars(select(Message).where(Message.id.in_(ids))))
    }
    for d in debates:
        d.summary = bodies.get(d.summary_message_id or "")


async def _messages_out(
    session: AsyncSession, messages: list[Message], directory: Path
) -> list[MessageOut]:
    """Embeds each message's referenced object, reply count and attachments (stored in
    `directory`) in a few small queries."""
    counts = await services.reply_counts(session, [m.id for m in messages])
    files = await services.attachments_for(session, [m.id for m in messages])
    notices = {
        n.message_id: LmsNoticeOut.model_validate(n)
        for n in (
            await session.scalars(
                select(LmsNotice).where(LmsNotice.message_id.in_([m.id for m in messages]))
            )
        ).all()
    }
    by_type: dict[str, set[str]] = {}
    for m in messages:
        if m.ref_type and m.ref_id:
            by_type.setdefault(m.ref_type, set()).add(m.ref_id)
    models = {
        "inbox_item": (InboxItem, InboxOut),
        "task": (Task, TaskOut),
        "event": (Event, EventOut),
        "approval": (Approval, ApprovalOut),
        "debate": (Debate, DebateOut),
    }
    refs: dict[tuple[str, str], BaseModel] = {}
    for ref_type, ids in by_type.items():
        if ref_type not in models:
            continue
        model, schema = models[ref_type]
        for obj in (await session.scalars(select(model).where(model.id.in_(ids)))).all():
            refs[(ref_type, obj.id)] = schema.model_validate(obj)
    await _attach_summaries(session, refs)
    run_ids = [m.run_id for m in messages if m.run_id]
    runs = {
        r.id: RunOut.model_validate(r)
        for r in (await session.scalars(select(AgentRun).where(AgentRun.id.in_(run_ids)))).all()
    }
    # Agent answers triggered by these messages (they live in the message's thread).
    roots = [m.id for m in messages if m.thread_root_id is None]
    triggered = (
        await session.scalars(
            select(AgentRun).where(
                AgentRun.trigger_message_id.in_(roots),
                AgentRun.reply_message_id.is_not(None),
                AgentRun.kind != "debate",  # debate turns stay in the thread
            )
        )
    ).all()
    replies_by_root: dict[str, list[Message]] = {}
    if triggered:
        reply_ids = [r.reply_message_id for r in triggered if r.reply_message_id]
        reply_rows = (
            await session.scalars(
                select(Message).where(Message.id.in_(reply_ids)).order_by(Message.created_at)
            )
        ).all()
        by_reply = {r.reply_message_id: r.trigger_message_id for r in triggered}
        for reply in reply_rows:
            if reply.thread_root_id is not None:  # DM answers are top-level already
                replies_by_root.setdefault(by_reply[reply.id] or "", []).append(reply)
    out: list[MessageOut] = []
    for m in messages:
        item = MessageOut.model_validate(m)
        item.reply_count = counts.get(m.id, 0)
        item.attachments = _attachments_out(files.get(m.id, []), directory)
        if m.ref_type and m.ref_id and (ref := refs.get((m.ref_type, m.ref_id))):
            item.ref = RefOut.model_validate({m.ref_type: ref})
        if notice := notices.get(m.id):
            item.ref.lms_notice = notice
        if m.run_id:
            item.run = runs.get(m.run_id)
        if m.id in replies_by_root:
            item.agent_replies = await _messages_out(session, replies_by_root[m.id], directory)
        out.append(item)
    return out


def _classify_later(
    request: Request, background: BackgroundTasks, config: Settings, item_id: str | None
) -> None:
    classifier: Classifier | None = request.app.state.classifier
    if item_id and classifier is not None:
        background.add_task(
            chat.classify_item,
            request.app.state.sessionmaker,
            classifier,
            item_id,
            config,
            datetime.now(UTC),
        )


@router.get("/channels/{channel_id}/messages")
async def list_messages(
    session: Session,
    config: Config,
    channel_id: str,
    cursor: str | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    include_personal: bool = False,
    session_id: str | None = None,
) -> MessagePage:
    await begin_read(session)  # messages and their runs from one snapshot
    channel = await services.get_channel(session, channel_id)
    personal = (
        await services.get_personal_channel(session)
        if include_personal and channel.kind == ChannelKind.SYSTEM and channel.name == "inbox"
        else None
    )
    messages, next_cursor = await services.list_messages(
        session,
        channel_id,
        also_channel_id=personal.id if personal else None,
        cursor=cursor,
        limit=limit,
        session_id=session_id,
    )
    return MessagePage(
        items=await _messages_out(session, messages, config.attachments_dir),
        next_cursor=next_cursor,
    )


@router.get("/channels/{channel_id}/sessions")
async def list_dm_sessions(session: Session, channel_id: str) -> list[DmSessionOut]:
    """A DM's conversations, most recently active (the current one) first."""
    await services.get_channel(session, channel_id)
    return [
        DmSessionOut.model_validate(s) for s in await services.list_dm_sessions(session, channel_id)
    ]


@router.post("/channels/{channel_id}/sessions", status_code=status.HTTP_201_CREATED)
async def start_dm_session(session: Session, channel_id: str) -> DmSessionOut:
    return DmSessionOut.model_validate(await services.start_dm_session(session, channel_id, "user"))


@router.post("/channels/{channel_id}/messages", status_code=status.HTTP_201_CREATED)
async def post_message(
    request: Request,
    background: BackgroundTasks,
    session: Session,
    config: Config,
    channel_id: str,
    body: MessageCreate,
) -> MessageOut:
    posted = await chat.post_message(
        session,
        channel_id=channel_id,
        body=body.body,
        thread_root_id=body.thread_root_id,
        session_id=body.session_id,
        coding=body.coding,
        now=datetime.now(UTC),
        settings=config,
        attachment_ids=body.attachment_ids,
        agent_session=bool(body.agent_session),
        agent=body.agent,
    )
    _classify_later(request, background, config, posted.classify_item_id)
    runner: Runner = request.app.state.runner
    runner.settings = config
    if posted.agents:
        await runner.respond(session, posted.message, posted.agents)
    if posted.job:
        job = posted.job
        await runner.start_job(
            session, posted.message, job.agent, job.task, job.instructions, job.workspace
        )
    if posted.debate:
        runner.start_debate(posted.debate.id)
    [out] = await _messages_out(session, [posted.message], config.attachments_dir)
    return out


@router.get("/messages/{message_id}/thread")
async def get_thread(session: Session, config: Config, message_id: str) -> ThreadOut:
    await begin_read(session)  # a reply's text and its run's status from one snapshot
    root, replies = await services.list_thread(session, message_id)
    [root_out, *reply_out] = await _messages_out(session, [root, *replies], config.attachments_dir)
    return ThreadOut(root=root_out, replies=reply_out)


@router.patch("/messages/{message_id}")
async def update_message(
    session: Session, config: Config, message_id: str, body: MessageUpdate
) -> MessageOut:
    changes = _changes(body)
    if changes.get("pinned") is None:
        changes.pop("pinned", None)
    message = await services.update_message(session, message_id, changes, USER)
    [out] = await _messages_out(session, [message], config.attachments_dir)
    return out


@router.post("/messages/{message_id}/convert")
async def convert_message(session: Session, message_id: str, body: MessageConvert) -> PromotedOut:
    fields = body.model_dump(exclude_unset=True, exclude={"kind"})
    obj = await services.convert_message(
        session, message_id, kind=body.kind, fields=fields, actor=USER
    )
    return PromotedOut(object_type=obj.__tablename__, id=obj.id)


ATTACHMENT_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    # Even if a browser renders it, an uploaded SVG/HTML runs no script with the API's origin.
    "Content-Security-Policy": "sandbox",
    "Cache-Control": "private, max-age=31536000, immutable",  # an id's file never changes
}


@router.post("/attachments", status_code=status.HTTP_201_CREATED)
async def upload_attachment(session: Session, config: Config, file: UploadFile) -> AttachmentOut:
    attachment = await services.create_attachment(
        session,
        file.file,
        file.filename or "file",
        config.attachments_dir,
        config.attachment_max_mb * 1024 * 1024,
        USER,
    )
    [out] = _attachments_out([attachment], config.attachments_dir)
    return out


@router.get("/attachments/{attachment_id}/content", response_class=FileResponse)
async def attachment_content(session: Session, config: Config, attachment_id: str) -> FileResponse:
    attachment = await services.get_attachment(session, attachment_id)
    path = config.attachments_dir / attachment.id
    if not await asyncio.to_thread(path.is_file):
        raise services.NotFoundError("attachment file", attachment.id)
    inline = attachment.mime in attachments.INLINE_MIMES
    return FileResponse(
        path,
        media_type=attachment.mime,
        filename=attachment.name,
        content_disposition_type="inline" if inline else "attachment",
        headers=ATTACHMENT_HEADERS,
    )


class ChannelSessionOut(BaseModel):
    root_message_id: str
    title: str
    preview: str
    agent_id: str | None
    coding: bool
    reply_count: int
    updated_at: datetime
    active: bool  # an agent run is streaming or queued in it


@router.get("/channels/{channel_id}/threads")
async def channel_sessions(
    session: Session, channel_id: str, limit: Annotated[int, Query(ge=1, le=100)] = 30
) -> list[ChannelSessionOut]:
    """Conversations (threads) in a channel, most recently active first (the sidebar's
    session tree). Not /sessions: that path lists a DM's conversations."""
    rows = await services.channel_sessions(session, channel_id, limit)
    return [ChannelSessionOut(**r) for r in rows]


class LinkFolderIn(BaseModel):
    path: str = Field(min_length=1, max_length=1000)


def from_this_mac(request: Request) -> bool:
    """A request from this computer itself: a loopback client, and not relayed by
    Tailscale serve (identity headers or the remote path prefix)."""
    headers = dict(request.scope.get("headers") or [])
    client = (request.client.host if request.client else "").strip().lower()
    return (
        client in ("", "127.0.0.1", "::1", "localhost", "testclient")
        and b"tailscale-user-login" not in headers
        and b"tailscale-headers-info" not in headers
        and not request.scope.get("state", {}).get("remote_base")
    )


def _this_mac_only(request: Request, message: str) -> None:
    if not from_this_mac(request):
        raise HTTPException(status.HTTP_403_FORBIDDEN, message)


@router.post("/channels/{channel_id}/folders")
async def link_channel_folder(
    request: Request, session: Session, config: Config, channel_id: str, body: LinkFolderIn
) -> ChannelOut:
    """Links a local folder to the channel: its agents' file tools may then read and
    edit there like in the channel's own workspace."""
    _this_mac_only(request, "로컬 폴더 연결은 이 Mac의 Argos에서만 할 수 있어요")
    channel = await services.link_folder(
        session, channel_id, body.path, config.data_dir, config.db_path, USER
    )
    return ChannelOut.model_validate(channel)


@router.delete("/channels/{channel_id}/folders")
async def unlink_channel_folder(
    request: Request,
    session: Session,
    channel_id: str,
    path: Annotated[str, Query(max_length=1000)],
) -> ChannelOut:
    _this_mac_only(request, "로컬 폴더 연결은 이 Mac의 Argos에서만 할 수 있어요")
    channel = await services.unlink_folder(session, channel_id, path, USER)
    return ChannelOut.model_validate(channel)


# --- channel files (v0.2 Stage 1.2): uploads agents can read and search -------------------


class ChannelFileOut(BaseModel):
    path: str  # inside the channel's uploads folder, "/"-separated
    name: str
    size: int
    modified_at: datetime
    indexed: bool  # its text is in the knowledge index (search_knowledge)


def _uploads(config: Settings, channel_id: str) -> Path:
    return knowledge.uploads_dir(config.argos_workspace, channel_id)


def _upload_path(root: Path, relative: str) -> Path:
    try:
        return knowledge.resolve_upload(root, relative)
    except knowledge.PathError as exc:
        raise services.InvalidError(str(exc)) from exc


@router.get("/channels/{channel_id}/files")
async def list_channel_files(
    session: Session, config: Config, channel_id: str
) -> list[ChannelFileOut]:
    await services.get_channel(session, channel_id)
    indexed = await knowledge.indexed_uploads(session, channel_id)
    files = await asyncio.to_thread(knowledge.list_files, _uploads(config, channel_id), indexed)
    return [ChannelFileOut(**asdict(f)) for f in files]


@router.post("/channels/{channel_id}/files", status_code=status.HTTP_201_CREATED)
async def upload_channel_file(
    session: Session,
    config: Config,
    channel_id: str,
    file: UploadFile,
    folder: Annotated[str, Form(max_length=300)] = "",
) -> ChannelFileOut:
    """Stores a file in the channel's uploads folder (an existing name gets a number)
    and indexes its text for search_knowledge."""
    channel = await services.get_channel(session, channel_id)
    if channel.kind == ChannelKind.SYSTEM:
        raise services.InvalidError("이 채널에는 파일을 올릴 수 없어요")
    root = _uploads(config, channel_id)
    try:
        path = await asyncio.to_thread(
            knowledge.save_file,
            root,
            folder,
            file.filename or "file",
            file.file,
            config.attachment_max_mb * 1024 * 1024,
        )
    except knowledge.PathError as exc:
        raise services.InvalidError(str(exc)) from exc
    except attachments.TooLarge as exc:
        raise services.TooLargeError(f"{exc.limit // (1024 * 1024)}MB까지 올릴 수 있어요") from exc
    doc = await knowledge.index_upload(session, config.argos_workspace, channel_id, path)
    stat = await asyncio.to_thread(path.stat)
    return ChannelFileOut(
        path=path.relative_to(root.resolve()).as_posix(),
        name=path.name,
        size=stat.st_size,
        modified_at=datetime.fromtimestamp(stat.st_mtime, UTC),
        indexed=doc.chars > 0,
    )


class KnowledgeDocOut(Out):
    id: str
    source: Literal["upload", "lms"]
    ref: str
    title: str
    mime: str
    size: int
    chars: int  # 0: no text found (scanned PDF, image, binary)
    updated_at: datetime


@router.get("/channels/{channel_id}/knowledge")
async def channel_knowledge(session: Session, channel_id: str) -> list[KnowledgeDocOut]:
    """Files of this channel in the search index (uploads and LMS materials)."""
    await services.get_channel(session, channel_id)
    return [
        KnowledgeDocOut.model_validate(d) for d in await knowledge.channel_docs(session, channel_id)
    ]


@router.delete("/channels/{channel_id}/files", status_code=status.HTTP_204_NO_CONTENT)
async def delete_channel_file(
    session: Session, config: Config, channel_id: str, path: Annotated[str, Query(max_length=500)]
) -> None:
    await services.get_channel(session, channel_id)
    root = _uploads(config, channel_id)
    target = _upload_path(root, path)
    if not await asyncio.to_thread(target.exists):
        raise services.NotFoundError("channel file", path)
    relative = target.relative_to(root.resolve()).as_posix()
    await asyncio.to_thread(knowledge.delete_path, target)
    await knowledge.remove_upload(session, channel_id, relative)


@router.delete("/attachments/{attachment_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_attachment(session: Session, config: Config, attachment_id: str) -> None:
    await services.delete_attachment(session, attachment_id, config.attachments_dir, USER)


@router.post("/inbox/{item_id}/accept")
async def accept_inbox_item(
    request: Request, session: Session, config: Config, item_id: str, body: InboxAccept
) -> PromotedOut:
    overrides = body.model_dump(exclude_unset=True)
    item = await services.get_inbox_item(session, item_id)
    kind = overrides.get("type") or (item.suggestion_json or {}).get("type")
    if kind == "study_note":
        note = await _save_study_note(request, session, config, item_id, overrides)
        return PromotedOut(object_type="note_ref", id=note.id)
    obj = await services.accept_inbox_item(session, item_id, actor=USER, overrides=overrides)
    return PromotedOut(object_type=obj.__tablename__, id=obj.id)


async def _save_study_note(
    request: Request,
    session: AsyncSession,
    config: Settings,
    item_id: str,
    overrides: dict[str, Any],
) -> NoteRef:
    """A study note becomes a new Markdown file right in the channel's vault folder
    (user decision); no existing file is touched."""
    root = _vault_root(config)
    item, channel, title, body = await services.inbox_note_request(session, item_id, overrides)
    if not channel.vault_path:
        raise services.InvalidError(f"#{channel.name} 채널 설정에서 볼트 폴더를 먼저 지정해 주세요")
    today = datetime.now(config.zoneinfo).date()
    relative = await asyncio.to_thread(
        vault.create_note, root, channel.vault_path, title, body, today
    )
    await vault.index(session, root, datetime.now(UTC))
    note = await session.scalar(select(NoteRef).where(NoteRef.vault_path == relative))
    assert note is not None
    await services.mark_inbox_noted(session, item, note.id, USER)
    return note


@router.post("/inbox/{item_id}/classify", status_code=status.HTTP_202_ACCEPTED)
async def reclassify_inbox_item(
    request: Request, background: BackgroundTasks, session: Session, config: Config, item_id: str
) -> InboxOut:
    """Retry after a failure (or after configuring a model): resets to `new` and queues."""
    if request.app.state.classifier is None:
        raise services.InvalidError("분류 모델이 설정되지 않았어요 (ARGOS_CLASSIFIER_MODEL)")
    item = await services.update_inbox_item(
        session, item_id, {"status": InboxStatus.NEW, "suggestion_json": None}, USER
    )
    _classify_later(request, background, config, item.id)
    return InboxOut.model_validate(item)


async def _classifier_settings(request: Request, session: AsyncSession) -> ClassifierSettingsOut:
    config: Settings = request.app.state.settings
    overrides = await services.get_settings_overrides(session)
    if "classifier_model" in overrides:
        source = "app" if config.classifier_model else "none"
    else:
        source = "env" if config.classifier_model else "none"
    return ClassifierSettingsOut(
        provider=config.classifier_provider,
        model=config.classifier_model,
        source=source,
        enabled=request.app.state.classifier is not None,
        title_model=config.classifier_title_model,
        title_mode=config.classifier_title_mode,
        provider_id=providers.classifier_provider(config).id,
    )


def _classifier_on(config: Settings, provider_id: str | None) -> Settings:
    """`config` with the classifier moved to another Ollama provider (None: where it is)."""
    if provider_id is None:
        return config
    chosen = next((p for p in config.model_providers if p.id == provider_id), None)
    if chosen is None:
        raise services.NotFoundError("model_provider", provider_id)
    if chosen.kind != "ollama":
        raise services.InvalidError("인박스 분류는 Ollama 연결만 쓸 수 있어요")
    return config.model_copy(update={"classifier_provider_id": provider_id})


def _today(config: Settings) -> date:
    return datetime.now(config.zoneinfo).date()


@router.get("/approvals")
async def list_approvals(
    session: Session, status: ApprovalStatus | None = None
) -> list[ApprovalOut]:
    return [ApprovalOut.model_validate(a) for a in await services.list_approvals(session, status)]


@router.post("/approvals/{approval_id}/approve")
async def approve(session: Session, approval_id: str) -> ApprovalOut:
    approval = await services.resolve_approval(session, approval_id, approve=True, actor=USER)
    return ApprovalOut.model_validate(approval)


@router.post("/approvals/{approval_id}/reject")
async def reject(session: Session, approval_id: str) -> ApprovalOut:
    approval = await services.resolve_approval(session, approval_id, approve=False, actor=USER)
    return ApprovalOut.model_validate(approval)


async def _agent_status(agent: Agent, config: Settings) -> AgentOut:
    out = AgentOut.model_validate(agent)
    out.private_ok = agents.private_allowed(agent, config)
    try:
        agents.build_adapter(agent, config)
        if agent.backend == AgentBackend.HERMES:
            async with httpx2.AsyncClient(timeout=1.5) as http:
                key = config.hermes_api_key.get_secret_value() if config.hermes_api_key else ""
                response = await http.get(
                    f"{config.hermes_base_url}/models", headers={"Authorization": f"Bearer {key}"}
                )
                if response.status_code >= 400:
                    raise agents.AgentUnavailable(f"Hermes 응답 {response.status_code}")
        elif agent.backend in (AgentBackend.CLAUDE_CODE, AgentBackend.CODEX):
            binary = (
                config.claude_bin if agent.backend == AgentBackend.CLAUDE_CODE else config.codex_bin
            )
            if shutil.which(binary) is None:
                raise agents.AgentUnavailable(f"{binary} 명령을 찾을 수 없어요")
    except agents.AgentUnavailable as exc:
        out.available, out.problem = False, str(exc)
    except httpx2.HTTPError:
        out.available, out.problem = (
            False,
            "Hermes API 서버에 연결할 수 없어요 (docs/hermes-setup.md)",
        )
    return out


@router.get("/agents")
async def list_agents(session: Session, config: Config) -> list[AgentOut]:
    rows = await services.list_agents(session)
    return [await _agent_out(session, a, config) for a in rows]


YAML_BACKENDS = {
    "claude": AgentBackend.CLAUDE_CODE,
    "claude_code": AgentBackend.CLAUDE_CODE,
    "codex": AgentBackend.CODEX,
    "llm": AgentBackend.OLLAMA,
    "local": AgentBackend.OLLAMA,
    "ollama": AgentBackend.OLLAMA,
    "native": AgentBackend.NATIVE,
}
YAML_NAMES = {
    AgentBackend.CLAUDE_CODE: "claude",
    AgentBackend.CODEX: "codex",
    AgentBackend.OLLAMA: "llm",
    AgentBackend.NATIVE: "native",
}


def _tool_names() -> list[str]:
    native = [n for n in core_tools.names() if n not in mcp_server.TOOL_NAMES]
    return [*mcp_server.TOOL_NAMES, *native]


async def _agent_out(session: AsyncSession, agent: Agent, config: Settings) -> AgentOut:
    out = await _agent_status(agent, config)
    rows = await session.scalars(
        select(Channel.id).where(
            Channel.default_agent_id == agent.id, Channel.kind != ChannelKind.DM
        )
    )
    out.channel_ids = list(rows.all())
    return out


async def _save_agent(
    session: AsyncSession, config: Settings, body: AgentIn, agent_id: str | None
) -> AgentOut:
    fields = body.model_dump(exclude_unset=True)
    channel_ids = fields.pop("channel_ids", None)
    if "tools" in fields:
        fields["tools_json"] = fields.pop("tools") or []
    if agent_id is None:
        missing = [k for k in ("name", "display_name", "backend") if not fields.get(k)]
        if missing:
            raise services.InvalidError("이름, 표시 이름, 기반 에이전트를 정해 주세요")
        agent = await services.create_agent(session, fields, _tool_names(), USER)
    else:
        agent = await services.update_agent(session, agent_id, fields, _tool_names(), USER)
    if channel_ids is not None:
        current = await session.scalars(
            select(Channel).where(
                Channel.default_agent_id == agent.id, Channel.kind != ChannelKind.DM
            )
        )
        for channel in current.all():
            if channel.id not in channel_ids:
                await services.update_channel(session, channel.id, {"default_agent_id": None}, USER)
        await services.set_agent_channels(session, agent, channel_ids, USER)
    return await _agent_out(session, agent, config)


async def _custom_agent(session: AsyncSession, name: str) -> Agent:
    agent = await services.find_agent(session, name)
    if agent is None:
        raise services.NotFoundError("agent", name)
    return agent


class PluginOut(BaseModel):
    name: str
    path: str
    tools: list[str]
    error: str | None


@router.get("/plugins")
async def list_plugins(request: Request) -> list[PluginOut]:
    """Tool plugins found in data_dir/plugins at startup, with their tools or error."""
    return [PluginOut(**asdict(p)) for p in getattr(request.app.state, "plugins", [])]


@router.get("/agents/tools")
async def agent_tools(request: Request) -> list[ToolOut]:
    """Tools a custom agent can be allowed: the MCP server's Argos tools, then the
    native harness's own (workspace files, shell, plugins; `native_only`)."""
    listed = {t.name: t.description or "" for t in await request.app.state.mcp.list_tools()}
    out = [
        ToolOut(
            name=name,
            kind="approval"
            if name in mcp_server.DESTRUCTIVE
            else "read"
            if name in mcp_server.READ_ONLY
            else "write",
            description=listed.get(name, "").strip().split("\n")[0],
        )
        for name in mcp_server.TOOL_NAMES
    ]
    out += [
        ToolOut(
            name=t.name,
            kind="approval" if t.kind == "destructive" else t.kind,
            description=t.description.strip().split("\n")[0],
            native_only=True,
            source=t.source,
        )
        for t in core_tools.tools()
        if t.name not in mcp_server.TOOL_NAMES
    ]
    return out


class ModelOut(BaseModel):
    id: str
    label: str
    description: str
    default: bool


class ModelsOut(BaseModel):
    models: list[ModelOut]
    error: str | None = None


MODEL_CACHE_SECONDS = 600
LOCALITY_TEXT = {
    "device": "이 컴퓨터에서 실행",
    "network": "내 네트워크에서 실행",
    "cloud": "클라우드 · 입력이 외부로 전송돼요",
}
UNREACHABLE_TEXT = "연결할 수 없어요. 주소와 서버가 켜져 있는지 확인해 주세요."
NO_MODEL_LIST_TEXT = "모델 목록을 주지 않는 서버예요. 에이전트의 모델 이름을 직접 적어 주세요."


@router.get("/agents/models")
async def agent_models(
    request: Request, config: Config, backend: AgentBackend, provider_id: str | None = None
) -> ModelsOut:
    """Models a custom agent can use on this backend, as the backend itself lists
    them (cached for a few minutes: listing starts the CLI)."""
    cache: dict[str, tuple[float, ModelsOut]] = request.app.state.__dict__.setdefault(
        "model_cache", {}
    )
    now = time_module.monotonic()
    key = f"{backend}:{provider_id or ''}"
    if (hit := cache.get(key)) is not None and now - hit[0] < MODEL_CACHE_SECONDS:
        return hit[1]
    try:
        if backend == AgentBackend.CLAUDE_CODE:
            found = await agents.claude_models(config)
        elif backend == AgentBackend.CODEX:
            found = await agents.codex_models(config)
        elif backend in (AgentBackend.OLLAMA, AgentBackend.NATIVE):
            chosen = providers.resolve(config, provider_id)
            where = LOCALITY_TEXT[chosen.locality]
            found = [
                agents.ModelChoice(
                    m.name,
                    m.name,
                    "클라우드 · 입력이 ollama.com으로 전송돼요" if m.remote else where,
                )
                for m in await providers.list_models(chosen)
            ]
        else:
            return ModelsOut(models=[], error="Hermes 모델은 게이트웨이 설정에서 정해요")
    except (agents.AgentUnavailable, classifier.ClassifierError) as exc:
        return ModelsOut(models=[], error=str(exc))
    except providers.ProviderNoModelList:
        return ModelsOut(models=[], error=NO_MODEL_LIST_TEXT)
    except providers.ProviderError:
        return ModelsOut(models=[], error=UNREACHABLE_TEXT)
    except Exception as exc:  # a CLI that changed its output: say so, keep the form usable
        return ModelsOut(models=[], error=f"모델 목록을 가져오지 못했어요 ({type(exc).__name__})")
    out = ModelsOut(models=[ModelOut(**asdict(m)) for m in found])
    cache[key] = (now, out)
    return out


@router.post("/agents", status_code=status.HTTP_201_CREATED)
async def create_agent(session: Session, config: Config, body: AgentIn) -> AgentOut:
    return await _save_agent(session, config, body, None)


@router.patch("/agents/{name}")
async def update_agent(
    request: Request, session: Session, config: Config, name: str, body: AgentIn
) -> AgentOut:
    agent = await _custom_agent(session, name)
    saved = await _save_agent(session, config, body, agent.id)
    await _reload_settings(request, session)  # a rename moves the morning digest's agent
    return saved


async def _reload_settings(request: Request, session: AsyncSession) -> None:
    overrides = await services.get_settings_overrides(session)
    request.app.state.settings = classifier.apply_overrides(
        request.app.state.base_settings, overrides
    )


class AgentModelIn(BaseModel):
    model: str | None = None  # None: the tool's default


@router.put("/agents/{name}/model")
async def set_agent_model(
    session: Session, config: Config, name: str, body: AgentModelIn
) -> AgentOut:
    """Settings → 기본 에이전트: which model Claude Code, Codex or the local model use."""
    # Listed agents only: default chat's hidden runner takes its model from /settings/chat.
    agent = await services.find_agent(session, name)
    if agent is None:
        raise services.NotFoundError("agent", name)
    agent = await services.set_agent_model(session, agent.id, body.model, USER)
    return await _agent_out(session, agent, config)


@router.delete("/agents/{name}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_agent(request: Request, session: Session, name: str) -> None:
    await services.delete_agent(session, (await _custom_agent(session, name)).id, USER)
    await _reload_settings(request, session)  # the morning digest may have used it


@router.get("/agents/{name}/export", response_class=Response)
async def export_agent(session: Session, name: str) -> Response:
    """The PLAN Phase 10 YAML form, for sharing or backup."""
    agent = await _custom_agent(session, name)
    channels = await session.scalars(
        select(Channel.name).where(
            Channel.default_agent_id == agent.id, Channel.kind != ChannelKind.DM
        )
    )
    data: dict[str, Any] = {
        "name": agent.name,
        "display_name": agent.display_name,
        "avatar": agent.avatar,
        "backend": YAML_NAMES.get(AgentBackend(agent.backend), str(agent.backend)),
        "model": agent.model,
        "provider": await _provider_name(session, agent.provider_id),
        "send_images": True if agent.send_images else None,
        "system_prompt": agent.system_prompt,
        "tools": agent.tools_json or [],
        "default_channels": [f"#{c}" for c in channels.all()],
    }
    text = yaml.safe_dump(
        {k: v for k, v in data.items() if v not in (None, "")}, allow_unicode=True, sort_keys=False
    )
    return Response(
        text,
        media_type="application/yaml; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{agent.name}.yaml"'},
    )


async def _provider_name(session: AsyncSession, provider_id: str | None) -> str | None:
    if provider_id is None:
        return None
    row = await session.get(ModelProvider, provider_id)
    return row.name if row is not None else None


@router.post("/agents/import", status_code=status.HTTP_201_CREATED)
async def import_agent(session: Session, config: Config, body: AgentYaml) -> AgentImportOut:
    try:
        data = yaml.safe_load(body.yaml)
    except yaml.YAMLError as exc:
        raise services.InvalidError(f"YAML을 읽지 못했어요: {exc}") from None
    if not isinstance(data, dict):
        raise services.InvalidError(
            "YAML은 name, display_name, backend … 항목을 가진 객체여야 해요"
        )
    spec = cast(dict[str, Any], data)
    backend = YAML_BACKENDS.get(str(spec.get("backend", "")).lower())
    if backend is None:
        raise services.InvalidError("backend는 claude, codex, llm 중 하나여야 해요")
    channel_ids: list[str] = []
    for raw in cast(list[object], spec.get("default_channels") or []):
        wanted = str(raw).lstrip("#").strip()
        found = await session.scalar(select(Channel.id).where(Channel.name == wanted))
        if found is None:
            raise services.InvalidError(f"없는 채널이에요: #{wanted}")
        channel_ids.append(found)
    raw_tools: object = spec.get("tools")
    if isinstance(raw_tools, list):
        tools = [str(t) for t in cast(list[object], raw_tools)]
    else:
        tools = [str(raw_tools)] if raw_tools else []
    provider_id: str | None = None
    notice: str | None = None
    if spec.get("provider"):
        wanted_provider = str(spec["provider"]).strip()
        provider_id = await session.scalar(
            select(ModelProvider.id).where(ModelProvider.name == wanted_provider)
        )
        if provider_id is None:
            notice = f"'{wanted_provider}' 연결이 없어 기본 연결로 가져왔어요"
    body_in = AgentIn(
        name=str(spec.get("name") or ""),
        display_name=str(spec.get("display_name") or spec.get("name") or ""),
        avatar=str(spec["avatar"]) if spec.get("avatar") else None,
        backend=backend,
        model=str(spec["model"]) if spec.get("model") else None,
        system_prompt=str(spec["system_prompt"]) if spec.get("system_prompt") else None,
        tools=tools,
        channel_ids=channel_ids,
        provider_id=provider_id,
        send_images=spec.get("send_images") is True,
    )
    saved = await _save_agent(session, config, body_in, None)
    return AgentImportOut.model_validate(
        {**saved.model_dump(), "tools_json": saved.tools, "notice": notice}
    )


@router.post("/agents/{name}/dm")
async def open_dm(session: Session, name: str) -> ChannelOut:
    agent = await services.find_agent(session, name)
    if agent is None:
        raise services.NotFoundError("agent", name)
    return ChannelOut.model_validate(await services.ensure_dm_channel(session, agent))


@router.get("/agents/{name}/skills")
async def list_agent_skills(
    request: Request, session: Session, config: Config, name: str
) -> list[SkillOut]:
    """The agent's `/name` skills for the composer; empty when its backend is down."""
    agent = await services.find_agent(session, name)
    if agent is None:
        raise services.NotFoundError("agent", name)
    runner: Runner = request.app.state.runner
    skills = await runner.skill_lister(agent, config)
    return [SkillOut(name=s.name, description=s.description) for s in skills]


@router.get("/runs/{run_id}/steps")
async def run_steps(session: Session, run_id: str) -> list[RunStepOut]:
    """A native harness run's tool calls, results and approvals, in order."""
    await services.get_run(session, run_id)
    return [RunStepOut.model_validate(s) for s in await services.list_run_steps(session, run_id)]


@router.post("/runs/{run_id}/cancel", status_code=status.HTTP_202_ACCEPTED)
async def cancel_run(request: Request, run_id: str) -> dict[str, bool]:
    return {"cancelled": request.app.state.runner.cancel(run_id)}


@router.get(
    "/sft/export",
    response_class=Response,
    responses={200: {"content": {"application/x-ndjson": {}}}},
)
async def export_sft(
    request: Request,
    session: Session,
    split: Literal["all", "train", "eval"] = "all",
    min_tool_steps: Annotated[int, Query(ge=0)] = 0,
    eval_ratio: Annotated[float, Query(ge=0.0, le=1.0)] = 0.1,
    only_success: bool = True,
    native_only: bool = False,
    mask: bool = True,
    metadata: bool = True,
    limit: Annotated[int | None, Query(ge=1, le=10000)] = None,
) -> Response:
    """Exports finished agent runs as OpenAI messages+tools JSONL (local only)."""
    _this_mac_only(request, "SFT 내보내기는 이 Mac에서만 실행할 수 있어요")
    examples = await sft_export.export(
        session,
        sft_export.ExportOptions(
            only_success=only_success,
            min_tool_steps=min_tool_steps,
            mask=mask,
            eval_ratio=eval_ratio,
            native_only=native_only,
            limit=limit,
            split=split,
            metadata=metadata,
        ),
    )
    filename = "sft.jsonl" if split == "all" else f"{split}.jsonl"
    return Response(
        sft_export.to_jsonl(examples),
        media_type="application/x-ndjson; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


class ChatSettingsIn(BaseModel):
    """Default chat's model (v0.2). Omitted: unchanged; null: back to the default."""

    provider_id: str | None = None
    model: str | None = Field(default=None, max_length=200)
    effort: Literal["low", "medium", "high"] | None = None


class ChatSettingsOut(BaseModel):
    provider_id: str | None
    model: str | None
    effort: Literal["low", "medium", "high"] | None
    # What a message would run on now: the connection and model in effect (the
    # classifier's when none is picked), or why it cannot run.
    provider_name: str | None
    resolved_model: str | None
    problem: str | None
    # The resolved connection's kind, and whether its adapter uses the reasoning effort
    # (OpenAI-compatible and Ollama do; in-app MLX, Anthropic and Google ignore it).
    provider_kind: str | None = None
    effort_supported: bool = False


async def _chat_settings_out(session: AsyncSession, config: Settings) -> ChatSettingsOut:
    chat = await services.chat_settings(session)
    runner_row = await services.default_assistant(session) or Agent(
        name=services.DEFAULT_ASSISTANT, display_name="Argos", backend=AgentBackend.NATIVE
    )
    agent, _ = chat_agent(runner_row, chat)
    effort = chat["effort"] if chat["effort"] in services.CHAT_EFFORTS else None
    try:
        provider, model = agents.local_target(agent, config)
        name = provider.name
        if provider.kind == "mlx" and config.language == "en":
            name = "This Mac (MLX)"
        if not model:  # Claude Code or Codex with no model picked: the CLI's own
            model = "Default model" if config.language == "en" else "기본 모델"
        return ChatSettingsOut(
            provider_id=chat["provider_id"],
            model=chat["model"],
            effort=cast(Any, effort),
            provider_name=name,
            resolved_model=model,
            problem=None,
            provider_kind=provider.kind,
            effort_supported=agents.uses_effort(provider.kind),
        )
    except agents.AgentUnavailable as exc:
        return ChatSettingsOut(
            provider_id=chat["provider_id"],
            model=chat["model"],
            effort=cast(Any, effort),
            provider_name=None,
            resolved_model=None,
            problem=str(exc),
        )


@router.get("/settings/chat")
async def get_chat_settings(session: Session, config: Config) -> ChatSettingsOut:
    """The model a chat message with no @mention runs on."""
    return await _chat_settings_out(session, config)


@router.put("/settings/chat")
async def save_chat_settings(
    session: Session, config: Config, body: ChatSettingsIn
) -> ChatSettingsOut:
    """Settings → 기본 채팅 모델, and the composer's model picker."""
    changes = body.model_dump(exclude_unset=True)
    if "provider_id" in changes and "model" not in changes:
        changes["model"] = None  # another connection lists other models
    # No connection chosen: the model is checked where chat would run it (agents.py).
    inherited = agents.inherited_connection(config).id
    await services.save_chat_settings(session, changes, USER, inherited)
    return await _chat_settings_out(session, config)


class ChatModelOut(BaseModel):
    provider_id: str
    provider_name: str
    model: str
    remote: bool  # an Ollama cloud model (the text leaves this computer)
    label: str | None = None  # shown instead of `model` (in-app MLX catalog names)
    in_app: bool = False  # an in-app MLX model: runs inside Argos on this Mac


def mlx_chat_models(config: Settings) -> list[ChatModelOut]:
    """Downloaded in-app MLX models that chat, as the "이 Mac (MLX)" connection."""
    name = "This Mac (MLX)" if config.language == "en" else providers.MLX_PROVIDER.name
    return [
        ChatModelOut(
            provider_id=providers.MLX_PROVIDER_ID,
            provider_name=name,
            model=m.key,
            remote=False,
            label=m.label,
            in_app=True,
        )
        for m in local_mlx.chat_models(config)
    ]


async def cli_models(config: Settings) -> tuple[list[ChatModelOut], list[str]]:
    """The models the signed-in Claude Code and Codex CLIs offer, as the "Claude Code"
    and "Codex" connections. A CLI that is not installed is left out; one that cannot
    list its models is reported like an unreachable server."""
    models: list[ChatModelOut] = []
    errors: list[str] = []
    for p, binary, lister in (
        (providers.CLAUDE_PROVIDER, config.claude_bin, agents.claude_models),
        (providers.CODEX_PROVIDER, config.codex_bin, agents.codex_models),
    ):
        if shutil.which(binary) is None:
            continue
        try:
            found = await lister(config)
        except Exception as exc:  # signed out, or a CLI that changed: keep the others
            errors.append(
                f"{p.name}: {exc if isinstance(exc, agents.AgentUnavailable) else UNREACHABLE_TEXT}"
            )
            continue
        models += [
            ChatModelOut(
                provider_id=p.id,
                provider_name=p.name,
                model=m.id,
                remote=True,  # the text goes to Anthropic / OpenAI
                label=m.label if m.label != m.id else None,
            )
            for m in found
        ]
    return models, errors


class ChatModelsOut(BaseModel):
    models: list[ChatModelOut]
    errors: list[str]  # connections that could not list their models


@router.get("/chat/models")
async def chat_models(request: Request, config: Config) -> ChatModelsOut:
    """Every model the configured connections offer, for the composer's model picker
    (cached for a few minutes like the agent model lists)."""
    cache: dict[str, tuple[float, ChatModelsOut]] = request.app.state.__dict__.setdefault(
        "model_cache", {}
    )
    now = time_module.monotonic()
    # In-app MLX models are read fresh: a download or delete shows at once.
    in_app = mlx_chat_models(config)
    if (hit := cache.get("chat")) is not None and now - hit[0] < MODEL_CACHE_SECONDS:
        return hit[1].model_copy(update={"models": [*in_app, *hit[1].models]})
    models: list[ChatModelOut] = []
    errors: list[str] = []
    for p in config.model_providers:
        try:
            listed = await providers.list_models(p)
        except providers.ProviderNoModelList:
            errors.append(f"{p.name}: {NO_MODEL_LIST_TEXT}")
            continue
        except Exception:  # an unreachable server must not hide the others
            errors.append(f"{p.name}: {UNREACHABLE_TEXT}")
            continue
        models += [
            ChatModelOut(provider_id=p.id, provider_name=p.name, model=m.name, remote=m.remote)
            for m in listed
        ]
    listed_cli, cli_errors = await cli_models(config)
    out = ChatModelsOut(models=[*models, *listed_cli], errors=[*errors, *cli_errors])
    cache["chat"] = (now, out)
    return out.model_copy(update={"models": [*in_app, *out.models]})


@router.get("/settings/agents")
async def get_agent_settings(config: Config) -> AgentSettingsIn:
    return AgentSettingsIn(default_agent=config.default_agent)


@router.put("/settings/language")
async def put_language(request: Request, session: Session, body: LanguageIn) -> LanguageIn:
    if request.app.state.settings.language == body.language:
        return body
    await services.set_setting(session, "language", body.language, USER)
    overrides = await services.get_settings_overrides(session)
    request.app.state.settings = classifier.apply_overrides(
        request.app.state.base_settings, overrides
    )
    request.app.state.runner.settings = request.app.state.settings
    _calendar_sync(request).nudge()  # deadline titles are in the app's language
    return body


@router.put("/settings/agents")
async def put_agent_settings(
    request: Request, session: Session, body: AgentSettingsIn
) -> AgentSettingsIn:
    agent = await services.find_agent(session, body.default_agent)
    if agent is None:
        raise services.InvalidError(f"없는 에이전트예요: {body.default_agent}")
    await services.set_setting(session, "default_agent", agent.name, USER)
    overrides = await services.get_settings_overrides(session)
    request.app.state.settings = classifier.apply_overrides(
        request.app.state.base_settings, overrides
    )
    return AgentSettingsIn(default_agent=agent.name)


class CalendarFeedOut(BaseModel):
    token: str
    path: str  # feed URL path
    url: str | None  # full URL when ARGOS_PUBLIC_URL is set; else the client adds its origin


def _feed_out(token: str, config: Settings) -> CalendarFeedOut:
    path = f"/api/v1/calendar/feed.ics?token={token}"
    base = config.public_url.rstrip("/") if config.public_url else None
    return CalendarFeedOut(token=token, path=path, url=f"{base}{path}" if base else None)


@router.get("/settings/calendar")
async def get_calendar_settings(session: Session, config: Config) -> CalendarFeedOut:
    return _feed_out(await services.feed_token(session), config)


@router.post("/settings/calendar/rotate")
async def rotate_calendar_token(session: Session, config: Config) -> CalendarFeedOut:
    """New feed URL; calendars subscribed to the old one stop updating."""
    return _feed_out(await services.feed_token(session, rotate=True), config)


@router.get(
    "/calendar/feed.ics",
    response_class=Response,
    responses={200: {"content": {"text/calendar": {}}}},
)
async def calendar_feed(
    request: Request, session: Session, config: Config, token: str = ""
) -> Response:
    expected = await services.feed_token(session)
    if not secrets.compare_digest(token.encode(), expected.encode()):
        raise services.NotFoundError("calendar", "feed")  # no hint that the path exists
    # Deadlines the CalDAV sync already writes would show twice (Phase 18).
    synced = (
        await _calendar_sync(request).credentials(session) is not None
        and (await caldav_sync.options(session)).push_tasks
    )
    body = await ics.build_feed(
        session,
        datetime.now(UTC),
        config.timezone,
        deadlines=not synced,
    )
    return Response(
        body,
        media_type="text/calendar; charset=utf-8",
        headers={
            "Cache-Control": "no-cache",
            "Content-Disposition": 'inline; filename="argos.ics"',
        },
    )


class ICloudCalendarOut(BaseModel):
    url: str
    name: str
    channel_id: str | None  # None = #일상
    writable: bool


class SyncStatusOut(BaseModel):
    running: bool
    last_sync_at: datetime | None
    last_error: str | None
    last_result: dict[str, int] | None


class ICloudOut(BaseModel):
    username: str | None
    connected: bool  # a password for username is in the Keychain
    write_calendar: str
    push_tasks: bool  # kanban deadlines go to the calendar (Phase 18)
    split_areas: bool  # one calendar per area
    poll_minutes: int
    calendars: list[ICloudCalendarOut]
    conflicts: int
    status: SyncStatusOut


class ICloudLogin(BaseModel):
    username: str = Field(min_length=3, max_length=200)
    password: str = Field(min_length=1, max_length=200)


class CalendarChannelIn(BaseModel):
    calendar_url: str
    channel_id: str | None


class CalendarOptionsIn(BaseModel):
    push_tasks: bool
    split_areas: bool


class ConflictOut(BaseModel):
    id: str
    calendar_name: str
    event: EventOut
    remote: dict[str, Any]  # the calendar's version: title, times, location


class ConflictChoice(BaseModel):
    keep: Literal["app", "calendar"]


def _calendar_sync(request: Request) -> caldav_sync.CalendarSync:
    return request.app.state.calendar_sync


async def _icloud_out(request: Request, session: AsyncSession, config: Settings) -> ICloudOut:
    sync = _calendar_sync(request)
    username = await services.get_setting(session, caldav_sync.ICLOUD_USERNAME)
    creds = await sync.credentials(session)
    mapping: dict[str, str] = (
        await services.get_setting(session, caldav_sync.CALENDAR_CHANNELS) or {}
    )
    listed: list[dict[str, Any]] = (
        await services.get_setting(session, caldav_sync.ICLOUD_CALENDARS) or []
    )
    conflicts = await session.scalar(
        select(func.count()).select_from(SourceLink).where(SourceLink.conflict.is_not(None))
    )
    opts = await caldav_sync.options(session)
    return ICloudOut(
        username=username,
        connected=creds is not None,
        write_calendar=config.caldav_write_calendar,
        push_tasks=opts.push_tasks,
        split_areas=opts.split_areas,
        poll_minutes=config.caldav_poll_minutes,
        calendars=[
            ICloudCalendarOut(
                url=c["url"],
                name=c["name"],
                channel_id=mapping.get(c["url"]),
                writable=c.get("writable", c["name"] == config.caldav_write_calendar),
            )
            for c in listed
        ],
        conflicts=conflicts or 0,
        status=SyncStatusOut(**asdict(sync.status)),
    )


@router.get("/settings/icloud")
async def get_icloud(request: Request, session: Session, config: Config) -> ICloudOut:
    return await _icloud_out(request, session, config)


@router.put("/settings/icloud")
async def connect_icloud(
    request: Request,
    background: BackgroundTasks,
    session: Session,
    config: Config,
    body: ICloudLogin,
) -> ICloudOut:
    """Checks the Apple ID and app-specific password against iCloud, then keeps the
    password in the Keychain and syncs in the background."""
    sync = _calendar_sync(request)
    username = body.username.strip()
    server = sync.server_factory(config, username, body.password)
    try:
        await server.calendars()
    except caldav_sync.CalDAVError as exc:
        raise services.InvalidError(str(exc)) from None
    finally:
        if isinstance(server, caldav_sync.CalDAVClient):
            await server.aclose()
    try:
        await asyncio.to_thread(sync.keychain.set, username, body.password)
    except keyring.errors.KeyringError:
        raise services.InvalidError(
            "키체인에 암호를 저장하지 못했어요. macOS 키체인 접근을 확인하거나 "
            "기존 Argos iCloud CalDAV 항목을 지운 뒤 다시 시도해 주세요"
        ) from None
    await services.set_setting_quietly(session, caldav_sync.ICLOUD_USERNAME, username)
    background.add_task(sync.run)
    return await _icloud_out(request, session, config)


@router.delete("/settings/icloud")
async def disconnect_icloud(request: Request, session: Session, config: Config) -> ICloudOut:
    """Removes the password from the Keychain. Synced events stay in Argos."""
    sync = _calendar_sync(request)
    username = await services.get_setting(session, caldav_sync.ICLOUD_USERNAME)
    if username:
        try:
            await asyncio.to_thread(sync.keychain.delete, username)
        except keyring.errors.KeyringError:
            raise services.InvalidError(
                "키체인에서 암호를 지우지 못했어요. macOS 키체인 접근을 확인해 주세요"
            ) from None
    await services.set_setting_quietly(session, caldav_sync.ICLOUD_USERNAME, None)
    return await _icloud_out(request, session, config)


@router.put("/settings/icloud/channels")
async def set_calendar_channel(
    request: Request, session: Session, config: Config, body: CalendarChannelIn
) -> ICloudOut:
    """Which channel a calendar's events go to; moves the ones already synced."""
    mapping: dict[str, str] = dict(
        await services.get_setting(session, caldav_sync.CALENDAR_CHANNELS) or {}
    )
    if body.channel_id is None:
        mapping.pop(body.calendar_url, None)
    else:
        await services.get_channel(session, body.channel_id)
        mapping[body.calendar_url] = body.channel_id
    await services.set_setting(session, caldav_sync.CALENDAR_CHANNELS, mapping, USER)
    target = await caldav_sync.channel_for(session, body.calendar_url)
    links = await session.scalars(
        select(SourceLink).where(SourceLink.container == body.calendar_url)
    )
    for link in links.all():
        event = await session.get(Event, link.object_id)
        if event is not None and event.channel_id != target:
            await services.update_event(session, event.id, {"channel_id": target}, USER)
    return await _icloud_out(request, session, config)


CHANGELOG_SEEN = services.CHANGELOG_SEEN
VERSION = r"^\d+\.\d+\.\d+$"


class ChangelogSeen(BaseModel):
    seen: str | None = Field(default=None, pattern=VERSION)


class ChangelogSeenIn(BaseModel):
    seen: str = Field(pattern=VERSION)


@router.get("/settings/changelog")
async def get_changelog_seen(session: Session) -> ChangelogSeen:
    """The last version whose changelog the user dismissed (Phase 19)."""
    return ChangelogSeen(seen=await services.get_setting(session, CHANGELOG_SEEN))


@router.put("/settings/changelog")
async def set_changelog_seen(session: Session, body: ChangelogSeenIn) -> ChangelogSeen:
    await services.set_setting(session, CHANGELOG_SEEN, body.seen, USER)
    return ChangelogSeen(seen=body.seen)


@router.put("/settings/icloud/options")
async def set_calendar_options(
    request: Request, session: Session, config: Config, body: CalendarOptionsIn
) -> ICloudOut:
    """Deadlines to the calendar, one calendar per area (Phase 18); applied right away."""
    await services.set_setting(session, caldav_sync.PUSH_TASKS, body.push_tasks, USER)
    await services.set_setting(session, caldav_sync.SPLIT_AREAS, body.split_areas, USER)
    _calendar_sync(request).nudge()
    return await _icloud_out(request, session, config)


@router.post("/calendar/sync")
async def sync_calendars(request: Request, session: Session, config: Config) -> ICloudOut:
    await _calendar_sync(request).run()
    return await _icloud_out(request, session, config)


@router.get("/calendar/conflicts")
async def list_conflicts(session: Session) -> list[ConflictOut]:
    links = (
        await session.scalars(select(SourceLink).where(SourceLink.conflict.is_not(None)))
    ).all()
    out: list[ConflictOut] = []
    for link in links:
        event = await session.get(Event, link.object_id)
        if event is None or link.conflict is None:
            continue
        [event_out] = await _events_out(session, [event])
        out.append(
            ConflictOut(
                id=link.id,
                calendar_name=link.container_name,
                event=event_out,
                remote=link.conflict["fields"],
            )
        )
    return out


@router.post("/calendar/conflicts/{link_id}")
async def resolve_conflict(
    request: Request, session: Session, config: Config, link_id: str, body: ConflictChoice
) -> EventOut:
    sync = _calendar_sync(request)
    creds = await sync.credentials(session)
    if creds is None:
        raise services.InvalidError("iCloud에 연결한 뒤에 고를 수 있어요")
    server = sync.server_factory(config, *creds)
    try:
        event = await caldav_sync.resolve(session, server, link_id, body.keep, datetime.now(UTC))
    except caldav_sync.CalDAVError as exc:
        raise services.InvalidError(str(exc)) from None
    finally:
        if isinstance(server, caldav_sync.CalDAVClient):
            await server.aclose()
    [out] = await _events_out(session, [event])
    return out


class VaultStatusOut(BaseModel):
    running: bool
    last_run_at: datetime | None
    last_error: str | None
    notes: int
    warnings: list[str]
    last_tasks: dict[str, int] | None


class VaultOut(BaseModel):
    path: str | None
    detected: list[str]  # vaults the Obsidian app knows on this machine
    daily_folder: str | None  # in effect: the setting, else the vault's own
    daily_folder_detected: str | None
    daily_days: int
    status: VaultStatusOut


class VaultIn(BaseModel):
    path: str | None = Field(default=None, max_length=1000)
    daily_folder: str | None = Field(default=None, max_length=500)


class NoteOut(Out):
    id: str
    title: str
    vault_path: str
    channel_id: str | None
    tags: list[str]
    modified_at: datetime
    snippet: str | None = None


class NoteDetailOut(NoteOut):
    body: str


class MaterialOut(BaseModel):
    path: str  # relative to the vault
    name: str
    folder: str  # relative to the channel folder
    size: int
    modified_at: datetime


class LmsMaterialOut(BaseModel):
    attachment_id: str  # read it at /attachments/{id}/content
    message_id: str  # its card in the feed
    name: str  # file name
    size: int
    title: str  # the module item's title
    module: str  # week or unit the LMS lists it under ("" when unknown)
    url: str  # the item in the LMS
    posted_at: datetime  # upload time (the card's place in the feed)


def _vault_sync(request: Request) -> vault.VaultSync:
    return request.app.state.vault_sync


async def _vault_out(request: Request, config: Settings) -> VaultOut:
    root = config.vault_path.expanduser() if config.vault_path else None
    detected_daily = (
        await asyncio.to_thread(vault.detect_daily_folder, root) if root and root.is_dir() else None
    )
    status = _vault_sync(request).status
    return VaultOut(
        path=str(root) if root else None,
        detected=[str(p) for p in await asyncio.to_thread(vault.detect_vaults)],
        daily_folder=config.vault_daily_folder or detected_daily,
        daily_folder_detected=detected_daily,
        daily_days=config.vault_daily_days,
        status=VaultStatusOut(**asdict(status)),
    )


async def _link_daily_notes(session: AsyncSession, root: Path, daily: str | None) -> None:
    """#일상 shows the daily notes: its folder becomes the daily notes folder when it has
    none yet (the user can change it in the channel settings)."""
    personal = await services.get_personal_channel(session)
    folder = daily or await asyncio.to_thread(vault.detect_daily_folder, root)
    if personal is None or personal.vault_path or not folder:
        return
    if await asyncio.to_thread(lambda: (root / folder).is_dir()):
        await services.update_channel(session, personal.id, {"vault_path": folder}, USER)


def _vault_choice(raw: str | None) -> str | None:
    """An existing absolute folder (~ allowed), resolved; None when empty."""
    if not raw or not raw.strip():
        return None
    root = Path(raw.strip()).expanduser()
    if not root.is_absolute() or not root.is_dir():
        raise services.InvalidError(f"폴더를 찾을 수 없어요: {raw}")
    return str(root.resolve())


@router.get("/settings/vault")
async def get_vault_settings(request: Request, config: Config) -> VaultOut:
    return await _vault_out(request, config)


@router.put("/settings/vault")
async def put_vault_settings(
    request: Request, background: BackgroundTasks, session: Session, body: VaultIn
) -> VaultOut:
    current: Settings = request.app.state.settings
    path = await asyncio.to_thread(_vault_choice, body.path)
    try:
        old = await asyncio.to_thread(_vault_choice, str(current.vault_path or ""))
    except services.InvalidError:
        old = None  # the previous vault folder is gone
    daily = (body.daily_folder or "").strip().strip("/") or None
    await services.set_setting(session, "vault_path", path, USER)
    await services.set_setting(session, "vault_daily_folder", daily, USER)
    if path != old:
        await vault.forget_vault(session)
    if path is not None:
        await _link_daily_notes(session, Path(path), daily)
    overrides = await services.get_settings_overrides(session)
    request.app.state.settings = classifier.apply_overrides(
        request.app.state.base_settings, overrides
    )
    sync = _vault_sync(request)
    sync.watch()
    background.add_task(sync.run)
    return await _vault_out(request, request.app.state.settings)


@router.post("/vault/sync")
async def sync_vault(request: Request, config: Config) -> VaultOut:
    await _vault_sync(request).run()
    return await _vault_out(request, config)


@router.get("/vault/folders")
async def vault_folders(config: Config) -> list[str]:
    return await asyncio.to_thread(vault.folders, _vault_root(config))


NoteSort = Literal["relevance", "modified", "title", "path"]


@router.get("/notes")
async def list_notes(
    session: Session,
    channel_id: str | None = None,
    q: str | None = None,
    sort: NoteSort | None = None,
    order: Literal["asc", "desc"] | None = None,
    limit: int = Query(default=500, ge=1, le=2000),
) -> list[NoteOut]:
    """Notes, newest first by default; with `q`, best match first unless `sort` says
    otherwise. `order` defaults to newest first for dates, A first for names."""
    query_text = (q or "").strip()
    sort = sort or ("relevance" if query_text else "modified")
    descending = (order or ("desc" if sort == "modified" else "asc")) == "desc"
    if query_text:
        found = await vault.search(session, query_text, channel_id, limit)
        notes = [NoteOut.model_validate(n).model_copy(update={"snippet": s}) for n, s in found]
        if sort == "relevance":  # best match first ("asc"), or reversed
            return notes[::-1] if descending else notes
    else:
        rows = select(NoteRef)
        if channel_id is not None:
            rows = rows.where(NoteRef.channel_id == channel_id)
        notes = [NoteOut.model_validate(n) for n in (await session.scalars(rows)).all()]

    def key(note: NoteOut) -> str:
        if sort == "title":
            return note.title.casefold()
        if sort == "path":
            return note.vault_path.casefold()
        return note.modified_at.isoformat()

    notes.sort(key=key, reverse=descending)
    return notes[:limit]


@router.get("/notes/{note_id}")
async def get_note(session: Session, config: Config, note_id: str) -> NoteDetailOut:
    note = await session.get(NoteRef, note_id)
    if note is None:
        raise services.NotFoundError("note", note_id)
    try:
        body = await vault.note_body(_vault_root(config), note)
    except OSError:
        raise services.NotFoundError("note", note_id) from None
    return NoteDetailOut(**NoteOut.model_validate(note).model_dump(), body=body)


@router.get("/channels/{channel_id}/materials")
async def list_materials(session: Session, config: Config, channel_id: str) -> list[MaterialOut]:
    """Lecture files (PDF, slides, …) in the channel's vault folder."""
    channel = await services.get_channel(session, channel_id)
    if not channel.vault_path or config.vault_path is None:
        return []
    root = _vault_root(config)
    base = vault.resolve_inside(root, channel.vault_path)

    def scan() -> list[MaterialOut]:
        found: list[MaterialOut] = []
        for relative, path in vault.walk(base):
            if path.suffix.lower() not in vault.MATERIAL_TYPES:
                continue
            stat = path.stat()
            found.append(
                MaterialOut(
                    path=path.relative_to(root.resolve()).as_posix(),
                    name=path.name,
                    folder=Path(relative).parent.as_posix() if "/" in relative else "",
                    size=stat.st_size,
                    modified_at=datetime.fromtimestamp(stat.st_mtime, UTC),
                )
            )
        return sorted(found, key=lambda m: m.modified_at, reverse=True)

    return await asyncio.to_thread(scan)


@router.get("/channels/{channel_id}/lms-materials")
async def list_lms_materials(session: Session, channel_id: str) -> list[LmsMaterialOut]:
    """Weekly learning files saved from the LMS into this channel, newest first."""
    channel = await services.get_channel(session, channel_id)
    rows = await session.execute(
        select(LmsNotice, Message, Attachment)
        .join(Message, LmsNotice.message_id == Message.id)
        .join(Attachment, Attachment.message_id == Message.id)
        .where(Message.channel_id == channel.id, LmsNotice.kind == "material")
        .order_by(Message.created_at.desc(), Attachment.name)
    )
    found: list[LmsMaterialOut] = []
    for notice, message, attachment in rows.tuples():
        module = notice.text.removeprefix("주차/단원: ").strip() if notice.text else ""
        found.append(
            LmsMaterialOut(
                attachment_id=attachment.id,
                message_id=message.id,
                name=attachment.name,
                size=attachment.size,
                title=notice.title,
                module=module,
                url=notice.url,
                posted_at=message.created_at,
            )
        )
    return found


@router.get("/vault/file", response_class=FileResponse)
async def vault_file(config: Config, path: str) -> FileResponse:
    """A file from the vault for reading in the browser (materials, note images)."""
    target = vault.resolve_inside(_vault_root(config), path)
    if not target.is_file():
        raise services.NotFoundError("file", path)
    return FileResponse(target, content_disposition_type="inline", filename=target.name)


class UsageWindowOut(BaseModel):
    name: str
    used_percent: float
    resets_at: datetime | None


class ProviderUsageOut(BaseModel):
    provider: str
    state: Literal["ok", "unavailable", "error"]
    windows: list[UsageWindowOut]
    observed_at: datetime | None
    message: str | None
    plan: str | None


class UsageOut(BaseModel):
    providers: list[ProviderUsageOut]
    jobs_running: int
    jobs_today: int


def _usage_monitor(request: Request) -> usage.UsageMonitor:
    return request.app.state.usage


async def _usage_out(request: Request, session: AsyncSession, config: Settings) -> UsageOut:
    monitor = _usage_monitor(request)
    day_start = datetime.combine(datetime.now(config.zoneinfo).date(), time(), config.zoneinfo)
    counts = (
        await session.execute(
            select(
                func.count().filter(AgentRun.status.in_([RunStatus.RUNNING, RunStatus.QUEUED])),
                func.count().filter(AgentRun.started_at >= day_start.astimezone(UTC)),
            ).where(AgentRun.kind == "job")
        )
    ).one()
    return UsageOut(
        providers=[
            ProviderUsageOut.model_validate(usage.usage_json(p)) for p in monitor.current.values()
        ],
        jobs_running=counts[0],
        jobs_today=counts[1],
    )


@router.get("/usage")
async def get_usage(request: Request, session: Session, config: Config) -> UsageOut:
    return await _usage_out(request, session, config)


@router.post("/usage/refresh")
async def refresh_usage(request: Request, session: Session, config: Config) -> UsageOut:
    monitor = _usage_monitor(request)
    await asyncio.gather(monitor.refresh("claude"), monitor.refresh("codex"))
    return await _usage_out(request, session, config)


async def _debate_out(session: AsyncSession, debate: Debate) -> DebateOut:
    out = DebateOut.model_validate(debate)
    await _attach_summaries(session, {("debate", out.id): out})
    return out


@router.get("/debates/{debate_id}")
async def get_debate(session: Session, debate_id: str) -> DebateOut:
    return await _debate_out(session, await services.get_debate(session, debate_id))


@router.post("/debates/{debate_id}/cancel")
async def cancel_debate(request: Request, session: Session, debate_id: str) -> DebateOut:
    """Stops after the current turn is cut off; no summary is written."""
    debate = await services.get_debate(session, debate_id)
    if debate.status == DebateStatus.RUNNING and not request.app.state.runner.cancel(
        f"debate-{debate_id}"
    ):  # not running here any more (e.g. after a restart)
        debate = await services.update_debate(
            session, debate_id, {"status": DebateStatus.CANCELLED}, USER
        )
    return await _debate_out(session, debate)


async def _finished_debate(session: AsyncSession, debate_id: str) -> tuple[Debate, str]:
    debate = await services.get_debate(session, debate_id)
    out = await _debate_out(session, debate)
    if out.summary is None:
        raise services.ConflictError("토론 요약이 아직 없어요")
    return debate, out.summary


@router.post("/debates/{debate_id}/task")
async def debate_to_task(session: Session, debate_id: str) -> DebateOut:
    """The conclusion as a card to act on (PLAN Phase 10)."""
    debate, summary = await _finished_debate(session, debate_id)
    if debate.summary_task_id is None:
        task = await services.create_task(
            session,
            channel_id=debate.channel_id,
            title=f"토론 결론: {debate.topic}"[:500],
            description=summary,
            actor=USER,
        )
        debate = await services.update_debate(
            session, debate_id, {"summary_task_id": task.id}, USER
        )
    return await _debate_out(session, debate)


@router.post("/debates/{debate_id}/note")
async def debate_to_note(session: Session, config: Config, debate_id: str) -> DebateOut:
    """The summary as a new note in the channel's vault folder."""
    debate, summary = await _finished_debate(session, debate_id)
    if debate.summary_note_id is None:
        root = _vault_root(config)
        channel = await services.get_channel(session, debate.channel_id)
        if not channel.vault_path:
            raise services.InvalidError(
                f"#{channel.name} 채널 설정에서 볼트 폴더를 먼저 지정해 주세요"
            )
        record = await debate_module.debate_record(session, debate.thread_root_id or "")
        body = (
            summary
            + "\n\n---\n\n## 토론 기록\n\n"
            + "\n\n".join(f"**{speaker}**: {text}" for speaker, text in record[:-1])
        )
        today = datetime.now(config.zoneinfo).date()
        relative = await asyncio.to_thread(
            vault.create_note, root, channel.vault_path, f"토론 - {debate.topic}", body, today
        )
        await vault.index(session, root, datetime.now(UTC))
        note = await session.scalar(select(NoteRef).where(NoteRef.vault_path == relative))
        debate = await services.update_debate(
            session, debate_id, {"summary_note_id": note.id if note else None}, USER
        )
    return await _debate_out(session, debate)


# --- notifications, review, numbers, briefing, operations (PLAN Phase 11) -------------------


class NotificationOut(Out):
    id: str
    kind: str
    title: str
    body: str | None
    object_type: str | None
    object_id: str | None
    channel_id: str | None
    read_at: datetime | None
    sent_at: datetime | None
    send_error: str | None
    created_at: datetime


class NotificationsOut(BaseModel):
    items: list[NotificationOut]
    unread: int


class NotifySettingsOut(BaseModel):
    hermes_target: str | None  # None: messenger delivery off
    hermes_available: bool
    weekly_review_weekday: int
    weekly_review_hour: int
    digest_hour: int
    last_run: datetime | None
    morning_digest_enabled: bool
    morning_digest_hour: int
    morning_digest_agent: str  # empty: the default agent


class NotifySettingsIn(BaseModel):
    hermes_target: str | None = Field(default=None, max_length=200)
    weekly_review_weekday: int = Field(ge=0, le=6)
    weekly_review_hour: int = Field(ge=0, le=23)
    # None: leave as is (clients from before Phase 15b don't send these).
    morning_digest_enabled: bool | None = None
    morning_digest_hour: int | None = Field(default=None, ge=0, le=23)
    morning_digest_agent: str | None = Field(default=None, max_length=40)


class NotifyTarget(BaseModel):
    target: str
    label: str


class OpsOut(BaseModel):
    backup_last: datetime | None
    backup_count: int
    backup_keep: int
    backup_dir: str
    backup_error: str | None
    service: dict[str, Any]


class BackupIn(BaseModel):
    keep: int = Field(ge=1, le=365)


class ServiceIn(BaseModel):
    start_now: bool = False


@router.get("/notifications")
async def list_notifications(
    session: Session, limit: int = Query(default=50, le=200)
) -> NotificationsOut:
    rows = await session.scalars(
        select(Notification).order_by(Notification.created_at.desc()).limit(limit)
    )
    unread = await session.scalar(
        select(func.count()).select_from(Notification).where(Notification.read_at.is_(None))
    )
    return NotificationsOut(
        items=[NotificationOut.model_validate(n) for n in rows.all()], unread=unread or 0
    )


@router.post("/notifications/{notification_id}/read")
async def read_notification(session: Session, notification_id: str) -> NotificationOut:
    notice = await session.get(Notification, notification_id)
    if notice is None:
        raise services.NotFoundError("notification", notification_id)
    notice.read_at = notice.read_at or datetime.now(UTC)
    await session.commit()
    await hub.publish("notification.read", {"object_type": "notification", "id": notice.id})
    return NotificationOut.model_validate(notice)


@router.post("/notifications/read-all")
async def read_all_notifications(session: Session) -> NotificationsOut:
    now = datetime.now(UTC)
    for notice in (
        await session.scalars(select(Notification).where(Notification.read_at.is_(None)))
    ).all():
        notice.read_at = now
    await session.commit()
    await hub.publish("notification.read", {"object_type": "notification", "id": None})
    return await list_notifications(session, limit=50)


@router.post("/notifications/check")
async def check_notifications(request: Request) -> list[NotificationOut]:
    """Runs a pass now (normally every few minutes)."""
    fresh = await request.app.state.notifier.run()
    return [NotificationOut.model_validate(n) for n in fresh]


def _notify_settings(request: Request, config: Settings) -> NotifySettingsOut:
    return NotifySettingsOut(
        hermes_target=config.notify_hermes_target,
        hermes_available=shutil.which(config.hermes_bin) is not None,
        weekly_review_weekday=config.weekly_review_weekday,
        weekly_review_hour=config.weekly_review_hour,
        digest_hour=config.notify_digest_hour,
        last_run=request.app.state.notifier.last_run,
        morning_digest_enabled=config.morning_digest_enabled,
        morning_digest_hour=config.morning_digest_hour,
        morning_digest_agent=config.morning_digest_agent,
    )


@router.get("/settings/notify")
async def get_notify_settings(request: Request, config: Config) -> NotifySettingsOut:
    return _notify_settings(request, config)


@router.put("/settings/notify")
async def put_notify_settings(
    request: Request, session: Session, body: NotifySettingsIn
) -> NotifySettingsOut:
    # Check before writing anything: a refused request must leave every setting as it was.
    agent_name = (body.morning_digest_agent or "").strip()
    current = request.app.state.settings.morning_digest_agent
    if (
        body.morning_digest_agent is not None
        and agent_name
        and agent_name != current
        and await services.find_agent(session, agent_name) is None
    ):
        raise services.InvalidError("등록되지 않은 에이전트예요")
    target = (body.hermes_target or "").strip() or None
    await services.set_setting(session, "notify_hermes_target", target, USER)
    await services.set_setting(session, "weekly_review_weekday", body.weekly_review_weekday, USER)
    await services.set_setting(session, "weekly_review_hour", body.weekly_review_hour, USER)
    if body.morning_digest_agent is not None:
        await services.set_setting(session, "morning_digest_agent", agent_name, USER)
    if body.morning_digest_enabled is not None:
        await services.set_setting(
            session, "morning_digest_enabled", body.morning_digest_enabled, USER
        )
    if body.morning_digest_hour is not None:
        await services.set_setting(session, "morning_digest_hour", body.morning_digest_hour, USER)
    overrides = await services.get_settings_overrides(session)
    request.app.state.settings = classifier.apply_overrides(
        request.app.state.base_settings, overrides
    )
    return _notify_settings(request, request.app.state.settings)


@router.get("/notify/targets")
async def notify_targets(config: Config) -> list[NotifyTarget]:
    """Where Hermes can deliver (its configured messaging platforms)."""
    return [NotifyTarget(**t) for t in await notify.hermes_targets(config)]


@router.post("/notify/test")
async def notify_test(config: Config, body: NotifyTarget) -> dict[str, str | None]:
    error = await notify.hermes_send(config, body.target, "Argos 알림 테스트예요. 잘 도착했나요?")
    if error:
        raise services.InvalidError(error)
    return {"error": None}


class DigestStarted(BaseModel):
    message_id: str  # the #today thread root the digest is written into


@router.post("/notify/digest")
async def send_digest_now(request: Request) -> DigestStarted:
    """The settings' "지금 보내기": a morning digest right away, even when it is off or
    today's went out already; the scheduled one still comes."""
    notifier: notify.Notifier = request.app.state.notifier
    return DigestStarted(message_id=await notifier.digest.start(datetime.now(UTC), manual=True))


@router.post("/review/weekly", status_code=status.HTTP_201_CREATED)
async def make_weekly_review(session: Session, config: Config) -> MessageOut:
    """This week's review now, into #today (the automatic one still comes on its day)."""
    text = await notify.weekly_review(session, datetime.now(UTC), config)
    today = await session.scalar(
        select(Channel).where(Channel.name == "today", Channel.kind == ChannelKind.SYSTEM)
    )
    if today is None:
        raise services.NotFoundError("channel", "today")
    message = await services.create_message(
        session, channel_id=today.id, body=text, author_type=AuthorType.SYSTEM, actor=USER
    )
    [out] = await _messages_out(session, [message], config.attachments_dir)
    return out


class ProcessingOut(BaseModel):
    channel: str
    hours: float
    count: int


class WeekDoneOut(BaseModel):
    week: date  # Monday
    count: int


class AnalyticsOut(BaseModel):
    processing: list[ProcessingOut]
    weekly_done: list[WeekDoneOut]


@router.get("/analytics")
async def get_analytics(session: Session, config: Config) -> AnalyticsOut:
    """Average hours from creation to done per channel (30 days), done per week (8)."""
    return AnalyticsOut.model_validate(
        await notify.analytics(session, datetime.now(UTC), config.zoneinfo)
    )


@router.get("/briefing/today", response_model=None)
async def get_briefing(
    session: Session, config: Config, format: Literal["json", "markdown"] = "json"
) -> dict[str, Any] | Response:
    """Today for other tools (e.g. a morning briefing that uses Argos as its source)."""
    data = await notify.briefing(session, datetime.now(UTC), config)
    if format == "markdown":
        return Response(notify.briefing_markdown(data), media_type="text/markdown; charset=utf-8")
    return data


def _ops_out(request: Request, config: Settings) -> OpsOut:
    backups: ops.Backups = request.app.state.backups
    found = ops.list_backups(config.backup_dir)
    last = found[-1] if found else None
    return OpsOut(
        backup_last=datetime.fromtimestamp(last.stat().st_mtime, UTC) if last else None,
        backup_count=len(found),
        backup_keep=config.backup_keep,
        backup_dir=str(config.backup_dir.resolve()),
        backup_error=backups.last_error,
        service=asdict(ops.service_state(config)),
    )


@router.get("/ops")
async def get_ops(request: Request, config: Config) -> OpsOut:
    return await asyncio.to_thread(_ops_out, request, config)


@router.post("/ops/backup")
async def run_backup(request: Request, config: Config) -> OpsOut:
    try:
        await request.app.state.backups.run()
    except (OSError, sqlite3.Error) as exc:
        raise services.InvalidError(f"백업하지 못했어요: {exc}") from None
    return await asyncio.to_thread(_ops_out, request, config)


@router.put("/ops/backup")
async def set_backup_keep(request: Request, session: Session, body: BackupIn) -> OpsOut:
    await services.set_setting(session, "backup_keep", body.keep, USER)
    overrides = await services.get_settings_overrides(session)
    request.app.state.settings = classifier.apply_overrides(
        request.app.state.base_settings, overrides
    )
    return await asyncio.to_thread(_ops_out, request, request.app.state.settings)


@router.post("/ops/service")
async def install_service(request: Request, config: Config, body: ServiceIn) -> OpsOut:
    """Start at login (launchd). Only on the user's request from settings."""
    state = await asyncio.to_thread(ops.install_service, config, body.start_now)
    out = await asyncio.to_thread(_ops_out, request, config)
    out.service = asdict(state)
    return out


@router.delete("/ops/service")
async def uninstall_service(request: Request, config: Config) -> OpsOut:
    await asyncio.to_thread(ops.uninstall_service, config)
    return await asyncio.to_thread(_ops_out, request, config)


# --- phone access over Tailscale serve (PLAN Phase 14) -------------------------------------


class RemoteOut(BaseModel):
    installed: bool
    running: bool
    login: str | None
    host: str | None
    enabled: bool
    proxy: str | None
    target: str
    url: str | None
    allowed: list[str]
    autostart: bool
    problem: str | None
    enable_link: str | None


class RemoteSettingsIn(BaseModel):
    allowed: list[str] = Field(max_length=20)
    autostart: bool

    @field_validator("allowed")
    @classmethod
    def _logins(cls, value: list[str]) -> list[str]:
        cleaned = list(dict.fromkeys(v.strip().lower() for v in value if v.strip()))
        if any(len(v) > 200 or " " in v for v in cleaned):
            raise ValueError("Tailscale 계정은 공백 없는 로그인 이름이어야 해요")
        return cleaned


async def _save_remote(request: Request, session: AsyncSession, **values: Any) -> Settings:
    """Account names stay out of the activity log (set quietly), then apply at once."""
    for key, value in values.items():
        await services.set_setting_quietly(session, key, value)
    overrides = await services.get_settings_overrides(session)
    request.app.state.settings = classifier.apply_overrides(
        request.app.state.base_settings, overrides
    )
    return request.app.state.settings


@router.get("/remote")
async def get_remote(config: Config) -> RemoteOut:
    state = await asyncio.to_thread(lambda: remote.Tailscale(config).state())
    return RemoteOut(**asdict(state))


@router.post("/remote")
async def enable_remote(request: Request, session: Session, config: Config) -> RemoteOut:
    """Serve the app on the tailnet. The first time, this Mac's own Tailscale account
    becomes the allowed one."""
    state = await asyncio.to_thread(lambda: remote.Tailscale(config).state())
    if not state.running:
        return RemoteOut(**asdict(state))
    if not config.remote_allowed and state.login:
        config = await _save_remote(request, session, remote_allowed=[state.login.lower()])
    state = await asyncio.to_thread(lambda: remote.Tailscale(config).serve_on())
    return RemoteOut(**asdict(state))


@router.delete("/remote")
async def disable_remote(config: Config) -> RemoteOut:
    state = await asyncio.to_thread(lambda: remote.Tailscale(config).serve_off())
    return RemoteOut(**asdict(state))


@router.put("/remote/settings")
async def set_remote_settings(
    request: Request, session: Session, body: RemoteSettingsIn
) -> RemoteOut:
    config = await _save_remote(
        request, session, remote_allowed=body.allowed, remote_autostart=body.autostart
    )
    state = await asyncio.to_thread(lambda: remote.Tailscale(config).state())
    return RemoteOut(**asdict(state))


@router.get("/settings/jobs")
async def get_job_settings(config: Config) -> JobSettingsIn:
    return JobSettingsIn(roots=[str(r.expanduser().resolve()) for r in config.job_roots])


@router.put("/settings/jobs")
async def put_job_settings(
    request: Request, session: Session, config: Config, body: JobSettingsIn
) -> JobSettingsIn:
    roots = services.check_job_roots(body.roots, config.db_path, config.job_roots)
    await services.set_setting(session, "job_roots", roots, USER)
    overrides = await services.get_settings_overrides(session)
    request.app.state.settings = classifier.apply_overrides(
        request.app.state.base_settings, overrides
    )
    return JobSettingsIn(roots=roots)


@router.get("/routines")
async def list_routines(session: Session, config: Config, day: date | None = None) -> RoutinesOut:
    today = _today(config)
    rows = await services.list_routines(session, day=day or today, today=today)
    return RoutinesOut(
        day=day or today,
        today=today,
        routines=[
            RoutineOut(
                id=r.id,
                title=r.title,
                weekdays=r.weekdays,
                sort_order=r.sort_order,
                scheduled=scheduled,
                done=done,
                streak=streak,
            )
            for r, scheduled, done, streak in rows
        ],
    )


@router.post("/routines", status_code=status.HTTP_201_CREATED)
async def create_routine(session: Session, body: RoutineCreate) -> PromotedOut:
    routine = await services.create_routine(session, actor=USER, **body.model_dump())
    return PromotedOut(object_type="routine", id=routine.id)


@router.patch("/routines/{routine_id}", status_code=status.HTTP_204_NO_CONTENT)
async def update_routine(session: Session, routine_id: str, body: RoutineUpdate) -> None:
    await services.update_routine(session, routine_id, _changes(body), USER)


@router.delete("/routines/{routine_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_routine(session: Session, routine_id: str) -> None:
    await services.delete_routine(session, routine_id, USER)


@router.put("/routines/{routine_id}/checks/{day}", status_code=status.HTTP_204_NO_CONTENT)
async def set_routine_check(
    session: Session, config: Config, routine_id: str, day: date, body: RoutineCheckIn
) -> None:
    await services.set_routine_check(
        session, routine_id, day=day, done=body.done, today=_today(config), actor=USER
    )


@router.get("/settings/classifier")
async def get_classifier_settings(request: Request, session: Session) -> ClassifierSettingsOut:
    return await _classifier_settings(request, session)


@router.put("/settings/classifier")
async def put_classifier_settings(
    request: Request, session: Session, body: ClassifierSettingsIn
) -> ClassifierSettingsOut:
    """Saves the model choice and swaps the classifier without a restart."""
    model = (body.model or "").strip()
    title = body.title_model.strip() if body.title_model is not None else None
    base: Settings = request.app.state.base_settings
    provider = body.provider or request.app.state.settings.classifier_provider
    if provider == "hermes" and base.classifier_provider != "hermes":
        raise services.InvalidError("Hermes 분류는 .env(ARGOS_CLASSIFIER_PROVIDER)에서 설정해요")
    # Whether the picked model is a decision model (None: not known, e.g. Hermes).
    decision: bool | None = None
    if provider == "mlx":
        _check_mlx_model(request, model)
        title = ""  # the one in-app model writes its own titles
        if model:
            decision = not local_mlx.chats(model)
    target = _classifier_on(request.app.state.settings, body.provider_id)
    asked = target.model_copy(update={"classifier_provider": provider, "classifier_model": model})
    asked_target = classifier.classifier_target(asked)
    chosen_title = title  # what the request says, before an answer about the model
    if (model or title) and provider == "ollama":
        try:
            installed = {
                m.name: m for m in await classifier.list_ollama_models(target, decision=True)
            }
        except classifier.ClassifierError as exc:
            raise services.InvalidError("Ollama에 연결할 수 없어요") from exc
        for name in (model, title):
            if name and name not in installed:
                raise services.InvalidError(f"Ollama에 설치되지 않은 모델이에요: {name}")
        if title and installed[title].decision:
            raise services.InvalidError("제목 모델은 글을 쓸 수 있는 모델이어야 해요")
        if model:
            decision = installed[model].decision
            if not decision:
                title = ""  # a chat model names and summarizes itself: no stale title model
    # Held from the target check to the rebuilt settings (never across the Ollama call
    # above): a connection edit lands wholly before or after this save.
    async with settings_lock(request.app.state):
        moved = (
            classifier.classifier_target(
                _classifier_on(request.app.state.settings, body.provider_id).model_copy(
                    update={"classifier_provider": provider, "classifier_model": model}
                )
            )
            != asked_target
        )
        if moved:
            # A connection edited while Ollama answered: the answer is about the old
            # server, so nothing that depends on it (clearing the title model) is applied;
            # the new server is asked once saved (resettle below).
            title = chosen_title
        if body.provider is not None:
            await services.set_setting(session, "classifier_provider", body.provider, USER)
        await services.set_setting(session, "classifier_model", model, USER)
        if title is not None:
            await services.set_setting(session, "classifier_title_model", title, USER)
        if model:
            # Tagged with what was asked: a connection edited while Ollama answered makes
            # this answer about another server, and apply_overrides then drops it.
            record = (
                classifier.decision_record(decision, asked_target) if decision is not None else None
            )
            await services.set_setting(session, "classifier_decision", record, USER)
        if body.title_mode is not None:
            await services.set_setting(session, "classifier_title_mode", body.title_mode, USER)
        if body.provider_id is not None:
            await services.set_setting(session, "classifier_provider_id", body.provider_id, USER)
        overrides = await services.get_settings_overrides(session)
        # The base read now, not before Ollama answered: a connection edited meanwhile.
        request.app.state.settings = classifier.apply_overrides(
            request.app.state.base_settings, overrides
        )
        request.app.state.runner.settings = request.app.state.settings  # the built-in local agent
        _rebuild_models(request.app.state)
        if model and request.app.state.settings.classifier_decision is None:
            resettle_classifier_kind(request.app.state)  # the answer was about another server
    return await _classifier_settings(request, session)


def settings_lock(state: Any) -> asyncio.Lock:
    """Serializes what decides the classifier's target with what records answers about
    it: a classifier save's target check and write, a probe answer's write, and model
    connection create/edit/delete with their reload. Never held across a network call
    to the model server."""
    lock: asyncio.Lock | None = getattr(state, "settings_lock", None)
    if lock is None:
        lock = state.settings_lock = asyncio.Lock()
    return lock


def _rebuild_models(state: Any) -> None:
    """The classifier and summarizer for the current settings (and MLX runtime)."""
    state.classifier = classifier.build_classifier(state.settings, state.mlx)
    state.summarizer = summarizer.build_summarizer(state.settings, state.mlx)


async def settle_classifier_kind(state: Any) -> bool:
    """For a classifier whose model Argos has not recorded as a decision model or not
    (.env, or saved before it did): asks what the model is, records it and rebuilds
    the summarizer, so a legacy Tev1 is never asked to summarize and a stale title
    model is not used for a chat model, without the user picking the model again.
    True once nothing is left to find out; False to ask again later (Ollama down)."""
    config: Settings = state.settings
    if not config.classifier_model or config.classifier_decision is not None:
        return True
    target = classifier.classifier_target(config)
    decision = await classifier.probe_decision(config)
    if decision is None:
        return False

    def stale() -> bool:
        """The answer is about another model or server than the classifier's now (a
        connection's address edited, the model saved meanwhile): not recorded."""
        now: Settings = state.settings
        return now.classifier_decision is not None or classifier.classifier_target(now) != target

    if stale():
        return state.settings.classifier_decision is not None
    async with settings_lock(state):  # not across the probe above
        async with state.sessionmaker() as session:
            overrides = await services.get_settings_overrides(session)
            if stale():
                return state.settings.classifier_decision is not None
            if "classifier_model" in overrides:  # saved in the app: kept with the model
                record = classifier.decision_record(decision, target)
                await services.set_setting_quietly(session, "classifier_decision", record)
                overrides["classifier_decision"] = record
            else:  # from .env: only for this run (.env may name another model next time)
                state.base_settings = state.base_settings.model_copy(
                    update={"classifier_decision": decision, "classifier_decision_target": target}
                )
        state.settings = classifier.apply_overrides(state.base_settings, overrides)
        state.runner.settings = state.settings
        _rebuild_models(state)
        return True


SETTLE_RETRY_SECONDS = 60.0


async def settle_classifier_kind_later(state: Any, delay: float = SETTLE_RETRY_SECONDS) -> None:
    """settle_classifier_kind again until it knows (Ollama may start after Argos)."""
    while True:
        await asyncio.sleep(delay)
        delay = SETTLE_RETRY_SECONDS
        if await settle_classifier_kind(state):
            return


def resettle_classifier_kind(state: Any) -> None:
    """Asks about the classifier's model again now, in the background, replacing an
    earlier attempt (whose answer would be about the old server anyway)."""
    running: asyncio.Task[None] | None = getattr(state, "classifier_kind", None)
    if running is not None:
        running.cancel()
    state.classifier_kind = asyncio.create_task(settle_classifier_kind_later(state, 0))


def _check_mlx_model(request: Request, key: str) -> None:
    if not key:
        return  # turning classification off
    model = local_mlx.MLX_MODELS.get(key)
    if model is None:
        raise services.InvalidError(f"모르는 MLX 모델이에요: {key}")
    config: Settings = request.app.state.settings
    if (why := local_mlx.unsupported_reason(model, config.language)) is not None:
        raise services.InvalidError(why)
    if not local_mlx.is_downloaded(config, key):
        raise services.InvalidError(f"{model.label}을 먼저 내려받아 주세요")


@router.get("/settings/classifier/models")
async def list_classifier_models(
    request: Request, provider_id: str | None = None
) -> OllamaModelsOut:
    base: Settings = request.app.state.base_settings
    if base.classifier_provider == "hermes":
        return OllamaModelsOut(
            reachable=False, error="모델 목록은 ollama provider에서만 볼 수 있어요"
        )
    target = _classifier_on(request.app.state.settings, provider_id)
    try:
        models = await classifier.list_ollama_models(target, decision=True)
    except classifier.ClassifierError:
        return OllamaModelsOut(
            reachable=False, error="Ollama에 연결할 수 없어요. 실행 중인지 확인해 주세요."
        )
    return OllamaModelsOut(
        reachable=True,
        models=[
            OllamaModelOut(
                name=m.name,
                remote=m.remote,
                parameter_size=m.parameter_size,
                decision=m.decision,
            )
            for m in models
        ],
    )


# --- in-app MLX models (local_mlx.py) --------------------------------------------------------


class MlxModelOut(BaseModel):
    key: str
    label: str
    repo: str
    license: str
    size: int  # bytes to download
    state: Literal["absent", "downloading", "ready", "failed"]
    done: int  # bytes downloaded so far
    error: str | None = None
    supported: bool  # loadable in this build on this Mac
    reason: str | None = None  # why not, when not
    active: bool  # the classifier's model right now
    loaded: bool  # in memory right now
    chat: bool  # also a chat model ("이 Mac (MLX)"); False: a decision model, classifies only


class MlxOut(BaseModel):
    available: bool  # MLX runs here (Apple Silicon + mlx-lm)
    reason: str | None = None
    idle_unload: float  # seconds an unused model stays in memory
    models: list[MlxModelOut]


def _mlx_model_out(request: Request, key: str) -> MlxModelOut:
    state = request.app.state
    config: Settings = state.settings
    model = local_mlx.MLX_MODELS[key]
    download: local_mlx.DownloadState = state.mlx_downloads.status(key)
    reason = local_mlx.unsupported_reason(model, config.language)
    return MlxModelOut(
        key=key,
        label=model.label,
        repo=model.repo,
        license=model.license,
        size=model.size,
        state=download.state,
        done=download.done,
        error=download.error,
        supported=reason is None,
        reason=reason,
        active=config.classifier_provider == "mlx" and config.classifier_model == key,
        loaded=state.mlx.loaded == key,
        chat=model.chat,
    )


def _mlx_key(key: str) -> str:
    if key not in local_mlx.MLX_MODELS:
        raise services.NotFoundError("mlx_model", key)
    return key


@router.get("/settings/mlx")
async def get_mlx(request: Request) -> MlxOut:
    config: Settings = request.app.state.settings
    ready = local_mlx.available()
    return MlxOut(
        available=ready,
        reason=None
        if ready
        else local_mlx.unsupported_reason(local_mlx.MLX_MODELS["qwen3.5-2b"], config.language),
        idle_unload=config.mlx_idle_unload,
        models=[_mlx_model_out(request, key) for key in local_mlx.MLX_MODELS],
    )


@router.post("/settings/mlx/{key}/download", status_code=status.HTTP_202_ACCEPTED)
async def start_mlx_download(request: Request, key: str) -> MlxModelOut:
    """Starts (or keeps) the model's download; progress arrives as `mlx_model` events."""
    try:
        request.app.state.mlx_downloads.start(_mlx_key(key))
    except local_mlx.MlxError as exc:
        raise services.InvalidError(str(exc)) from exc
    return _mlx_model_out(request, key)


@router.delete("/settings/mlx/{key}/download")
async def cancel_mlx_download(request: Request, key: str) -> MlxModelOut:
    await request.app.state.mlx_downloads.cancel(_mlx_key(key))
    return _mlx_model_out(request, key)


@router.delete("/settings/mlx/{key}")
async def delete_mlx_model(request: Request, session: Session, key: str) -> MlxModelOut:
    """Deletes the model's files (unloading it first). The classifier using it is
    turned off, so nothing asks for a model that is gone."""
    _mlx_key(key)
    config: Settings = request.app.state.settings
    if config.classifier_provider == "mlx" and config.classifier_model == key:
        await services.set_setting(session, "classifier_model", "", USER)
        overrides = await services.get_settings_overrides(session)
        request.app.state.settings = classifier.apply_overrides(
            request.app.state.base_settings, overrides
        )
        request.app.state.runner.settings = request.app.state.settings
    await request.app.state.mlx_downloads.delete(key)
    _rebuild_models(request.app.state)
    return _mlx_model_out(request, key)


# --- course LMS digest (lms_digest.py) ------------------------------------------------------


class LmsDigestItemOut(BaseModel):
    id: str
    kind: str
    label: str  # the kind in the app's language
    title: str
    url: str
    date: datetime
    due_at: datetime | None = None
    summary: str | None = None


class LmsDigestOut(BaseModel):
    channel_id: str
    # the last `days` days' notices, materials and assignments, newest first, topped up
    # with older ones to at least 10 (lms_digest.MIN_ITEMS)
    items: list[LmsDigestItemOut]
    days: int = lms_digest.DAYS
    recent_count: int = 0  # how many of `items` are from the last `days` days
    digest: str | None = None  # "- " bullets; None until written (or without a model)
    # ready: digest written; pending: being written; unavailable: no model set up;
    # off: AI notice summaries turned off (the list only); failed: the model failed
    # (tried again later); empty: nothing recent
    state: Literal["ready", "pending", "unavailable", "off", "failed", "empty"]
    stale: bool = False  # the digest shown was written from older items
    generated_at: datetime | None = None


@router.get("/channels/{channel_id}/lms-digest")
async def get_lms_digest(
    request: Request, session: Session, config: Config, channel_id: str
) -> LmsDigestOut:
    """Instant: the recent items and the stored digest. An out-of-date digest is
    rewritten in the background and announced as an `lms_digest` change."""
    await services.get_channel(session, channel_id)
    now = datetime.now(UTC)
    items = await lms_digest.recent_items(session, channel_id, now)
    out_items = [
        LmsDigestItemOut(
            id=i.id,
            kind=i.kind,
            label=i.label(config.language),
            title=i.title,
            url=i.url,
            date=i.date,
            due_at=i.due_at,
            summary=i.summary,
        )
        for i in items
    ]
    if not items:
        return LmsDigestOut(channel_id=channel_id, items=[], state="empty")
    recent = sum(lms_digest.is_recent(i, now) for i in items)
    digests: lms_digest.LmsDigests = request.app.state.lms_digests
    if not await digests.enabled(session):  # no digest shown or written
        return LmsDigestOut(
            channel_id=channel_id, items=out_items, recent_count=recent, state="off"
        )
    row = await services.get_lms_digest(session, channel_id)
    key = lms_digest.source_key(items)
    refresh = lms_digest.needs_digest(row, key, now, digests.model_ready())
    if refresh:
        digests.request(channel_id)
    state: Literal["ready", "pending", "unavailable", "off", "failed", "empty"]
    if refresh:
        state = "pending"
    elif row is not None and row.state in ("ready", "unavailable", "failed"):
        state = cast(Any, row.state)
    else:
        state = "pending"
    return LmsDigestOut(
        channel_id=channel_id,
        items=out_items,
        recent_count=recent,
        digest=row.digest if row is not None else None,
        state=state,
        stale=row is not None and row.source_key != key,
        generated_at=row.updated_at if row is not None and row.digest else None,
    )


# --- model providers (PLAN Phase 20) ----------------------------------------------------


class ProviderOut(Out):
    id: str
    name: str
    kind: Literal["ollama", "openai", "anthropic", "google"]
    base_url: str
    has_api_key: bool
    strict_locality: Literal["network", "cloud"] | None
    locality: Literal["device", "network", "cloud"] = "cloud"  # after strict_locality
    is_default: bool


class ProviderIn(BaseModel):
    name: str | None = Field(default=None, max_length=60)
    kind: Literal["ollama", "openai", "anthropic", "google"] | None = None
    base_url: str | None = Field(default=None, max_length=500)
    # Omitted or null: keep (none for a new provider); "": remove; text: store in Keychain.
    api_key: str | None = Field(default=None, max_length=1000)
    strict_locality: Literal["network", "cloud"] | None = None


class ProviderTestIn(BaseModel):
    kind: Literal["ollama", "openai", "anthropic", "google"]
    base_url: str = Field(max_length=500)
    api_key: str | None = Field(default=None, max_length=1000)
    provider_id: str | None = None  # no key given: try with this provider's saved key


class ProviderModelsOut(BaseModel):
    reachable: bool
    error: str | None = None
    locality: Literal["device", "network", "cloud"]
    models: list[OllamaModelOut] = Field(default_factory=list[OllamaModelOut])


def _provider_out(row: ModelProvider) -> ProviderOut:
    out = ProviderOut.model_validate(row)
    out.locality = providers.effective_locality(
        providers.locality_of(row.base_url), cast(Any, row.strict_locality)
    )
    return out


async def _reload_providers(request: Request, session: AsyncSession) -> None:
    """A provider changed: every holder of a Settings copy gets the new snapshot."""
    state = request.app.state
    before = classifier.classifier_target(state.settings)
    loaded = await providers.load_providers(session, state.provider_keychain)
    state.base_settings = providers.with_providers(state.base_settings, loaded)
    overrides = await services.get_settings_overrides(session)
    # The classifier may now talk to another server (its connection's address edited,
    # another default connection): apply_overrides drops what its model was learned to
    # be on the old one (the record is tagged with its target), and the new one is asked.
    state.settings = classifier.apply_overrides(state.base_settings, overrides)
    state.runner.settings = state.settings
    _rebuild_models(state)
    state.__dict__.pop("model_cache", None)
    moved = classifier.classifier_target(state.settings) != before
    if moved and state.settings.classifier_model and state.settings.classifier_decision is None:
        resettle_classifier_kind(state)


async def _keychain(request: Request, action: str, provider_id: str, key: str = "") -> None:
    keychain: providers.KeyStore = request.app.state.provider_keychain
    try:
        if action == "set":
            await asyncio.to_thread(keychain.set, provider_id, key)
        else:
            await asyncio.to_thread(keychain.delete, provider_id)
    except keyring.errors.KeyringError as exc:
        raise services.InvalidError("키체인에 API 키를 저장하지 못했어요") from exc


async def _models_out(p: providers.ProviderConfig) -> ProviderModelsOut:
    try:
        found = await providers.list_models(p)
    except providers.ProviderNoModelList:
        return ProviderModelsOut(reachable=True, error=NO_MODEL_LIST_TEXT, locality=p.locality)
    except providers.ProviderError:
        return ProviderModelsOut(reachable=False, error=UNREACHABLE_TEXT, locality=p.locality)
    return ProviderModelsOut(
        reachable=True,
        locality=p.locality,
        models=[
            OllamaModelOut(
                name=m.name, remote=m.remote, parameter_size=m.parameter_size, decision=m.decision
            )
            for m in found
        ],
    )


@router.get("/providers")
async def list_providers(session: Session) -> list[ProviderOut]:
    return [_provider_out(p) for p in await services.list_providers(session)]


@router.post("/providers", status_code=status.HTTP_201_CREATED)
async def create_provider(request: Request, session: Session, body: ProviderIn) -> ProviderOut:
    fields = body.model_dump(exclude={"api_key"}, exclude_none=True)
    key = (body.api_key or "").strip()
    async with settings_lock(request.app.state):
        row = await services.create_provider(session, {**fields, "has_api_key": bool(key)}, USER)
        if key:
            try:
                await _keychain(request, "set", row.id, key)
            except services.InvalidError:
                await services.delete_provider(session, row.id, USER)
                raise
        await _reload_providers(request, session)
        return _provider_out(row)


@router.patch("/providers/{provider_id}")
async def update_provider(
    request: Request, session: Session, provider_id: str, body: ProviderIn
) -> ProviderOut:
    changes = body.model_dump(exclude={"api_key"}, exclude_unset=True)
    async with settings_lock(request.app.state):
        # Refuse a bad edit before the Keychain changes: a rejected edit keeps its key.
        await services.check_provider_update(session, provider_id, changes)
        if body.api_key is not None:
            key = body.api_key.strip()
            await _keychain(request, "set" if key else "delete", provider_id, key)
            changes["has_api_key"] = bool(key)
        row = await services.update_provider(session, provider_id, changes, USER)
        await _reload_providers(request, session)
        return _provider_out(row)


@router.delete("/providers/{provider_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_provider(request: Request, session: Session, provider_id: str) -> None:
    async with settings_lock(request.app.state):
        row = await services.get_provider(session, provider_id)
        had_key = row.has_api_key
        await services.delete_provider(session, provider_id, USER)
        if had_key:
            try:
                await _keychain(request, "delete", provider_id)
            except services.InvalidError:  # the provider is gone; a stale item only costs space
                logger.warning("could not remove the Keychain item of a deleted model provider")
        await _reload_providers(request, session)


@router.post("/providers/test")
async def try_provider(request: Request, body: ProviderTestIn) -> ProviderModelsOut:
    """Tries an address before it is saved: reachable, which models, where it runs."""
    try:
        url = providers.normalize_base_url(body.kind, body.base_url)
    except ValueError as exc:
        raise services.InvalidError(str(exc)) from exc
    key = (body.api_key or "").strip() or None
    current: Settings = request.app.state.settings
    saved = next((p for p in current.model_providers if p.id == body.provider_id), None)
    # The saved key goes only to the host it was saved for, never to a mistyped one.
    if (
        key is None
        and saved is not None
        and urlsplit(saved.base_url).netloc == urlsplit(url).netloc
    ):
        key = saved.api_key
    locality = providers.locality_of(url)
    trial = providers.ProviderConfig("", "", body.kind, url, key, locality, False)
    return await _models_out(trial)


@router.get("/providers/{provider_id}/models")
async def provider_models(config: Config, provider_id: str) -> ProviderModelsOut:
    chosen = next((p for p in config.model_providers if p.id == provider_id), None)
    if chosen is None:
        raise services.NotFoundError("model_provider", provider_id)
    return await _models_out(chosen)


# --- first-run setup (PLAN Phase 12) ------------------------------------------------------

ONBOARDED = "onboarded"


class SetupToolOut(BaseModel):
    name: str
    label: str
    installed: bool
    path: str | None
    version: str | None
    connectable: bool
    connected: bool  # MCP server registered
    skill: bool
    skill_supported: bool  # the tool reads skills (MCP only when false)
    skill_path: str | None
    skill_conflict: bool
    hint: str
    shared_with: str | None = None  # a tool whose MCP config file this one shares

    @computed_field
    @property
    def mcp_connected(self) -> bool:
        return self.connected

    @computed_field
    @property
    def skill_installed(self) -> bool:
        return self.skill


class ToolPartsIn(BaseModel):
    """Which parts to add or remove; both when the body is left out."""

    mcp: bool = True
    skill: bool = True


class SetupOut(BaseModel):
    done: bool
    desktop: bool  # running inside the desktop app
    data_dir: str
    tools: list[SetupToolOut]


async def _setup_out(session: AsyncSession, config: Settings) -> SetupOut:
    tools = await asyncio.to_thread(onboarding.statuses, config)
    return SetupOut(
        done=bool(await services.get_setting(session, ONBOARDED)),
        desktop=config.desktop_app is not None,
        data_dir=str(config.data_dir.resolve()),
        tools=[SetupToolOut(**asdict(t)) for t in tools],
    )


@router.get("/setup")
async def get_setup(session: Session, config: Config) -> SetupOut:
    return await _setup_out(session, config)


@router.post("/setup/tools/{name}/connect")
async def connect_tool(name: str, config: Config, body: ToolPartsIn | None = None) -> SetupToolOut:
    """Registers Argos' MCP server and/or installs the argos skill — the user pressed the
    button. No body: both."""
    parts = body or ToolPartsIn()
    if not (parts.mcp or parts.skill):
        raise services.InvalidError("MCP와 스킬 중 하나는 골라 주세요")
    try:
        status = await asyncio.to_thread(onboarding.connect, config, name, parts.mcp, parts.skill)
    except onboarding.ConnectError as exc:
        raise services.InvalidError(str(exc)) from exc
    return SetupToolOut(**asdict(status))


@router.post("/setup/tools/{name}/disconnect")
async def disconnect_tool(
    name: str, config: Config, body: ToolPartsIn | None = None
) -> SetupToolOut:
    """Removes Argos' MCP entry and/or skill from the tool (settings → 에이전트 도구)."""
    parts = body or ToolPartsIn()
    if not (parts.mcp or parts.skill):
        raise services.InvalidError("MCP와 스킬 중 하나는 골라 주세요")
    try:
        status = await asyncio.to_thread(
            onboarding.disconnect, config, name, parts.mcp, parts.skill
        )
    except onboarding.ConnectError as exc:
        raise services.InvalidError(str(exc)) from exc
    return SetupToolOut(**asdict(status))


class UninstallOut(BaseModel):
    removed: list[str]  # what was taken out, in words for the confirmation screen


@router.post("/setup/uninstall")
async def prepare_uninstall(request: Request, session: Session, config: Config) -> UninstallOut:
    """ "Argos 완전 삭제", first half: removes what Argos put outside its own folders —
    agent MCP entries and skills, starting at login, the iCloud password in the
    Keychain. The desktop app then moves itself (and the data, if asked) to the Trash."""
    removed = await asyncio.to_thread(onboarding.remove_everywhere, config)
    state = await asyncio.to_thread(ops.service_state, config)
    if state.installed:
        await asyncio.to_thread(ops.uninstall_service, config)
        removed.append("로그인 시 자동 실행 해제")
    username = await services.get_setting(session, caldav_sync.ICLOUD_USERNAME)
    if username:
        try:
            await asyncio.to_thread(_calendar_sync(request).keychain.delete, username)
        except keyring.errors.KeyringError:
            raise services.InvalidError(
                "키체인에서 암호를 지우지 못했어요. macOS 키체인 접근을 확인해 주세요"
            ) from None
        await services.set_setting_quietly(session, caldav_sync.ICLOUD_USERNAME, None)
        removed.append("키체인의 iCloud 앱 암호 삭제")
    canvas: dict[str, str] | None = await services.get_setting(session, lms_canvas.CANVAS_SETTING)
    if canvas:
        try:
            await asyncio.to_thread(request.app.state.lms_sync.keychain.delete, canvas["url"])
        except keyring.errors.KeyringError:
            raise services.InvalidError(
                "키체인에서 LMS 토큰을 지우지 못했어요. macOS 키체인 접근을 확인해 주세요"
            ) from None
        await services.set_setting_quietly(session, lms_canvas.CANVAS_SETTING, None)
        removed.append("키체인의 LMS 액세스 토큰 삭제")
    return UninstallOut(removed=removed)


@router.post("/setup/done")
async def finish_setup(session: Session, config: Config) -> SetupOut:
    await services.set_setting(session, ONBOARDED, True, USER)
    return await _setup_out(session, config)


@router.get("/config")
async def get_config(request: Request, config: Config) -> ConfigOut:
    return ConfigOut(
        timezone=config.timezone,
        wip_limit=config.wip_limit,
        due_soon_days=config.due_soon_days,
        classifier_enabled=request.app.state.classifier is not None,
        job_roots=[str(r.expanduser().resolve()) for r in config.job_roots],
        job_concurrency=config.job_concurrency,
        permission_mode=config.permission_mode,
    )


def _summary(body: str | None) -> str | None:
    """The reply's conclusion as plain text: its last prose paragraph, since agents
    narrate first and conclude last (lists are details, not the conclusion)."""
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", body or "") if p.strip()]
    prose = [p for p in paragraphs if not re.match(r"[-*+] |\d+\. |#|```|\|", p)]
    chosen = (prose or paragraphs or [""])[-1]
    text = " ".join(re.sub(r"`|\*\*|__", "", chosen).split())
    return text[:140] + ("…" if len(text) > 140 else "") if text else None


async def _tasks_out(session: AsyncSession, tasks: Sequence[Task]) -> list[TaskOut]:
    """Cards with their latest job, in one query."""
    runs = (
        await session.scalars(
            select(AgentRun)
            .where(AgentRun.task_id.in_([t.id for t in tasks]), AgentRun.kind == "job")
            .order_by(AgentRun.created_at)
        )
    ).all()
    agents = {a.id: a.name for a in await services.list_agents(session)}
    latest = {r.task_id: r for r in runs}  # later runs overwrite earlier ones
    reply_ids = [r.reply_message_id for r in latest.values() if r.reply_message_id]
    replies = {
        m.id: m.body
        for m in await session.scalars(select(Message).where(Message.id.in_(reply_ids)))
    }
    out: list[TaskOut] = []
    for t in tasks:
        item = TaskOut.model_validate(t)
        if (run := latest.get(t.id)) is not None:
            item.job = JobOut(
                run_id=run.id,
                agent=agents.get(run.agent_id, "?"),
                status=run.status,
                error=run.error,
                instructions=run.instructions,
                workspace=run.workspace,
                log=run.log,
                started_at=run.started_at,
                finished_at=run.finished_at,
                trigger_message_id=run.trigger_message_id,
                summary=_summary(replies.get(run.reply_message_id or "")),
            )
        out.append(item)
    return out


@router.get("/tasks")
async def list_tasks(
    session: Session, channel_id: str | None = None, status: TaskStatus | None = None
) -> list[TaskOut]:
    tasks = await services.list_tasks(session, channel_id=channel_id, status=status)
    return await _tasks_out(session, tasks)


@router.post("/tasks/reorder")
async def reorder_tasks(session: Session, body: TaskReorder) -> list[TaskOut]:
    tasks = await services.reorder_tasks(
        session,
        by=body.by,
        direction=body.direction,
        actor=USER,
        channel_id=body.channel_id,
    )
    return await _tasks_out(session, tasks)


@router.post("/tasks", status_code=status.HTTP_201_CREATED)
async def create_task(session: Session, body: TaskCreate) -> TaskOut:
    task = await services.create_task(session, actor=USER, **body.model_dump())
    return TaskOut.model_validate(task)


@router.get("/tasks/{task_id}")
async def get_task(session: Session, task_id: str) -> TaskOut:
    [out] = await _tasks_out(session, [await services.get_task(session, task_id)])
    return out


@router.post("/tasks/{task_id}/jobs", status_code=status.HTTP_201_CREATED)
async def start_job(
    request: Request, session: Session, config: Config, task_id: str, body: JobCreate
) -> TaskOut:
    """Hand an existing card to Claude/Codex (or run its job again)."""
    task = await services.get_task(session, task_id)
    agent = await services.find_agent(session, body.agent)
    if agent is None or agent.backend not in (AgentBackend.CLAUDE_CODE, AgentBackend.CODEX):
        raise services.InvalidError("코딩 잡은 claude나 codex에게만 맡길 수 있어요")
    workspace = services.job_workspace(config.job_roots, body.directory, task.title)
    trigger = await services.create_message(
        session,
        channel_id=task.channel_id,
        body=f"@{agent.name} 잡: {body.instructions}",
        ref=task,
        actor=USER,
    )
    runner: Runner = request.app.state.runner
    runner.settings = config
    await runner.start_job(session, trigger, agent, task, body.instructions, workspace)
    [out] = await _tasks_out(session, [task])
    return out


@router.get("/tasks/{task_id}/activity")
async def task_activity(session: Session, task_id: str) -> list[ActivityOut]:
    return [ActivityOut.model_validate(a) for a in await services.list_activity(session, task_id)]


@router.patch("/tasks/{task_id}")
async def update_task(session: Session, task_id: str, body: TaskUpdate) -> TaskOut:
    task = await services.update_task(session, task_id, _changes(body), USER)
    return TaskOut.model_validate(task)


@router.post("/tasks/{task_id}/move")
async def move_task(session: Session, task_id: str, body: TaskMove) -> TaskOut:
    task = await services.move_task(session, task_id, actor=USER, **body.model_dump())
    return TaskOut.model_validate(task)


@router.delete("/tasks/{task_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_task(session: Session, task_id: str) -> None:
    await services.delete_task(session, task_id, USER)


@router.get("/events")
async def list_events(
    session: Session,
    config: Config,
    start: AwareDatetime,
    end: AwareDatetime,
    channel_id: str | None = None,
) -> list[EventOut]:
    events = await services.list_events(
        session, start=start, end=end, tz=config.zoneinfo, channel_id=channel_id
    )
    return await _events_out(session, events)


async def _events_out(session: AsyncSession, events: Sequence[Event]) -> list[EventOut]:
    links = await services.event_sources(session, list({e.id for e in events}))
    out: list[EventOut] = []
    for e in events:
        item = EventOut.model_validate(e)
        if (link := links.get(e.id)) is not None:
            item.source = link.container_name
            item.read_only = link.read_only or bool(e.rrule)
        out.append(item)
    return out


@router.post("/events", status_code=status.HTTP_201_CREATED)
async def create_event(session: Session, body: EventCreate) -> EventOut:
    event = await services.create_event(session, actor=USER, **body.model_dump())
    return EventOut.model_validate(event)


@router.get("/events/{event_id}")
async def get_event(session: Session, event_id: str) -> EventOut:
    [out] = await _events_out(session, [await services.get_event(session, event_id)])
    return out


@router.patch("/events/{event_id}")
async def update_event(session: Session, event_id: str, body: EventUpdate) -> EventOut:
    event = await services.update_event(session, event_id, _changes(body), USER)
    return EventOut.model_validate(event)


@router.delete("/events/{event_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_event(session: Session, event_id: str) -> None:
    await services.delete_event(session, event_id, USER)


@router.get("/inbox")
async def list_inbox(
    session: Session,
    status: Annotated[list[InboxStatus] | None, Query()] = None,
    cursor: str | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> InboxPage:
    items, next_cursor = await services.list_inbox(
        session, statuses=status, cursor=cursor, limit=limit
    )
    return InboxPage(items=[InboxOut.model_validate(i) for i in items], next_cursor=next_cursor)


@router.post("/inbox", status_code=status.HTTP_201_CREATED)
async def create_inbox_item(session: Session, body: InboxCreate) -> InboxOut:
    item = await services.create_inbox_item(session, actor=USER, **body.model_dump())
    return InboxOut.model_validate(item)


@router.patch("/inbox/{item_id}")
async def update_inbox_item(session: Session, item_id: str, body: InboxUpdate) -> InboxOut:
    item = await services.update_inbox_item(session, item_id, _changes(body), USER)
    return InboxOut.model_validate(item)


@router.delete("/inbox/{item_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_inbox_item(session: Session, item_id: str) -> None:
    await services.delete_inbox_item(session, item_id, USER)


@router.get("/today")
async def today(session: Session, config: Config) -> TodayOut:
    result = await services.get_today(
        session, now=datetime.now(UTC), tz=config.zoneinfo, due_soon_days=config.due_soon_days
    )
    return TodayOut(
        events=await _events_out(session, result["events"]),
        due_tasks=[TaskOut.model_validate(t) for t in result["due_tasks"]],
        inbox_count=result["inbox_count"],
        done_this_week=result["done_this_week"],
        done_last_week=result["done_last_week"],
    )


@router.get("/today/companion")
async def get_today_companion(session: Session, config: Config) -> today_companion.TodayCompanion:
    """The v0.3 Today page: briefing, day ribbon, what Argos did, proposals, memories."""
    return await today_companion.build(session, now=datetime.now(UTC), tz=config.zoneinfo)


class SuggestionAct(BaseModel):
    action: Literal["accept", "dismiss", "undo"]
    # The card's `token` as it was shown; a card that changed since is refused (409).
    token: str = Field(max_length=64)
    option: str | None = Field(default=None, max_length=40)  # e.g. overdue: done | postpone
    language: Literal["ko", "en"] = "ko"  # for the title of an event it creates


class SuggestionActed(today_companion.TodayCompanion):
    # An accepted idea from dreaming: what to send into the #today main chat now.
    prompt: str | None = None


@router.post("/today/suggestions/{suggestion_id}/act")
async def act_on_suggestion(
    session: Session, config: Config, suggestion_id: str, body: SuggestionAct
) -> SuggestionActed:
    now = datetime.now(UTC)
    prompt = await today_companion.act(
        session,
        suggestion_id,
        action=body.action,
        token=body.token,
        option=body.option,
        language=body.language,
        now=now,
        tz=config.zoneinfo,
    )
    companion = await today_companion.build(session, now=now, tz=config.zoneinfo)
    return SuggestionActed(**companion.model_dump(), prompt=prompt)


class DreamOut(BaseModel):
    created: int  # new ideas from this pass (0: nothing new, or no model)
    model_ready: bool


@router.post("/today/dream")
async def dream_now(request: Request) -> DreamOut:
    """ "지금 생각해보기": one dreaming pass now (joins one that is already running)."""
    dreamer: dreaming.Dreamer = request.app.state.dreamer
    return DreamOut(created=await dreamer.dream(), model_ready=dreamer.model_ready())


class DreamSettings(BaseModel):
    interval_hours: int  # 0: no periodic dreaming
    model_ready: bool


class DreamSettingsIn(BaseModel):
    interval_hours: int = Field(ge=0, le=168)


@router.get("/today/dream/settings")
async def get_dream_settings(request: Request) -> DreamSettings:
    dreamer: dreaming.Dreamer = request.app.state.dreamer
    return DreamSettings(
        interval_hours=await dreamer.interval_hours(), model_ready=dreamer.model_ready()
    )


@router.put("/today/dream/settings")
async def save_dream_settings(
    request: Request, session: Session, body: DreamSettingsIn
) -> DreamSettings:
    await services.set_dream_interval_hours(session, body.interval_hours, USER)
    return await get_dream_settings(request)


@router.post("/today/actions/{activity_id}/undo")
async def undo_today_action(
    session: Session, config: Config, activity_id: str
) -> today_companion.TodayCompanion:
    now = datetime.now(UTC)
    await today_companion.undo_action(session, activity_id, now=now, tz=config.zoneinfo)
    return await today_companion.build(session, now=now, tz=config.zoneinfo)


@router.delete("/memories/{memory_id}", status_code=status.HTTP_204_NO_CONTENT)
async def forget_memory(session: Session, memory_id: str) -> None:
    await services.forget(session, memory_id, USER, scope=services.MAIN_MEMORY)


ws_router = APIRouter()


@ws_router.websocket("/ws")
async def websocket(ws: WebSocket) -> None:
    await hub.connect(ws)
    try:
        while True:
            raw: Any = await ws.receive_json()
            event = cast(dict[str, Any], raw) if isinstance(raw, dict) else {}
            if event.get("type") == "run.cancel":
                data = cast(dict[str, Any], event.get("data") or {})
                run_id = data.get("run_id")
                if isinstance(run_id, str):
                    ws.app.state.runner.cancel(run_id)
    except (WebSocketDisconnect, ValueError):
        hub.disconnect(ws)


# --- errors (PLAN §7.1: {"error": {"code", "message"}}) -------------------------


def _error(status_code: int, code: str, message: str) -> JSONResponse:
    return JSONResponse({"error": {"code": code, "message": message}}, status_code=status_code)


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(services.NotFoundError)
    async def not_found(_: Request, exc: services.NotFoundError) -> JSONResponse:
        return _error(404, "not_found", str(exc))

    @app.exception_handler(services.ConflictError)
    async def conflict(_: Request, exc: services.ConflictError) -> JSONResponse:
        return _error(409, "conflict", str(exc))

    @app.exception_handler(services.TooLargeError)
    async def too_large(_: Request, exc: services.TooLargeError) -> JSONResponse:
        return _error(413, "too_large", str(exc))

    @app.exception_handler(services.InvalidError)
    async def invalid(_: Request, exc: services.InvalidError) -> JSONResponse:
        return _error(422, "invalid", str(exc))

    @app.exception_handler(RequestValidationError)
    async def validation(_: Request, exc: RequestValidationError) -> JSONResponse:
        message = "; ".join(
            f"{'.'.join(str(p) for p in err['loc'])}: {err['msg']}" for err in exc.errors()
        )
        return _error(422, "validation_error", message)

    @app.exception_handler(HTTPException)
    async def http_error(_: Request, exc: HTTPException) -> JSONResponse:
        return _error(exc.status_code, "http_error", str(exc.detail))
