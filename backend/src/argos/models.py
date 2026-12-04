import uuid
from datetime import UTC, date, datetime
from enum import StrEnum
from typing import Any, Literal

from sqlalchemy import (
    JSON,
    Boolean,
    Date,
    DateTime,
    Dialect,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import TypeDecorator

from argos.db import Base


class UTCDateTime(TypeDecorator[datetime]):
    """Stores aware datetimes as naive UTC (SQLite has no tz) and returns them aware."""

    impl = DateTime
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            raise ValueError("naive datetime; pass a timezone-aware value")
        return value.astimezone(UTC).replace(tzinfo=None)

    def process_result_value(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        return value.replace(tzinfo=UTC) if value is not None else None


def utcnow() -> datetime:
    return datetime.now(UTC)


def new_id() -> str:
    return str(uuid.uuid4())


class ChannelKind(StrEnum):
    COURSE = "course"
    PROJECT = "project"
    # The single built-in #일상 channel for everyday things outside courses/projects.
    PERSONAL = "personal"
    DM = "dm"  # one-to-one conversation with an agent
    SYSTEM = "system"


class TaskStatus(StrEnum):
    BACKLOG = "backlog"
    TODO = "todo"
    IN_PROGRESS = "in_progress"
    REVIEW = "review"
    DONE = "done"


class InboxStatus(StrEnum):
    NEW = "new"
    SUGGESTED = "suggested"
    ACCEPTED = "accepted"
    DISMISSED = "dismissed"


class ApprovalStatus(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    FAILED = "failed"  # approved, but running the action failed


class AuthorType(StrEnum):
    USER = "user"
    AGENT = "agent"
    SYSTEM = "system"


class Record(Base):
    __abstract__ = True

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow)


class Area(Record):
    __tablename__ = "area"

    name: Mapped[str] = mapped_column(String(100), unique=True)
    icon: Mapped[str | None] = mapped_column(String(20))
    sort_order: Mapped[int] = mapped_column(Integer, default=0)


class Channel(Record):
    __tablename__ = "channel"

    area_id: Mapped[str | None] = mapped_column(ForeignKey("area.id", ondelete="SET NULL"))
    name: Mapped[str] = mapped_column(String(100), unique=True)
    kind: Mapped[ChannelKind] = mapped_column(String(20))
    default_agent_id: Mapped[str | None] = mapped_column(String(36))
    vault_path: Mapped[str | None] = mapped_column(String(500))
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    # The project folder coding-mode threads work in (inside ARGOS_JOB_ROOTS).
    workspace_path: Mapped[str | None] = mapped_column(String(500))
    # Native harness approvals (PermissionMode); None: the app-wide setting.
    permission_mode: Mapped[str | None] = mapped_column(String(20))
    # Local folders the user linked to this channel: agents' file tools treat them like
    # the channel's own workspace (v0.2). Absolute, checked paths.
    linked_folders: Mapped[list[str] | None] = mapped_column(JSON)


class ChannelRead(Base):
    """How far the user has read a channel (PLAN Phase 16b). Bookkeeping, not a user
    change: no activity log. No row yet: read up to the channel's creation."""

    __tablename__ = "channel_read"

    channel_id: Mapped[str] = mapped_column(
        ForeignKey("channel.id", ondelete="CASCADE"), primary_key=True
    )
    read_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class Task(Record):
    __tablename__ = "task"

    channel_id: Mapped[str] = mapped_column(
        ForeignKey("channel.id", ondelete="CASCADE"), index=True
    )
    title: Mapped[str] = mapped_column(String(500))
    description: Mapped[str | None] = mapped_column(Text)
    status: Mapped[TaskStatus] = mapped_column(String(20), default=TaskStatus.TODO)
    position: Mapped[float] = mapped_column(Float)
    due_at: Mapped[datetime | None] = mapped_column(UTCDateTime, index=True)
    priority: Mapped[int | None] = mapped_column(Integer)


class Event(Record):
    """Timed events use starts_at/ends_at; all-day events use start_date/end_date
    (end exclusive, like iCalendar) so no timezone shift can move them a day."""

    __tablename__ = "event"

    channel_id: Mapped[str] = mapped_column(
        ForeignKey("channel.id", ondelete="CASCADE"), index=True
    )
    title: Mapped[str] = mapped_column(String(500))
    starts_at: Mapped[datetime | None] = mapped_column(UTCDateTime, index=True)
    ends_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    start_date: Mapped[date | None] = mapped_column(Date, index=True)
    end_date: Mapped[date | None] = mapped_column(Date)
    location: Mapped[str | None] = mapped_column(String(500))
    rrule: Mapped[str | None] = mapped_column(String(500))
    # Occurrences of a series the calendar cancelled (EXDATE) or moved (RECURRENCE-ID):
    # ISO dates for all-day series, UTC ISO times for timed ones.
    exdates: Mapped[list[str] | None] = mapped_column(JSON)
    calendar_id: Mapped[str | None] = mapped_column(String(200))

    @property
    def all_day(self) -> bool:
        return self.start_date is not None


class InboxItem(Record):
    __tablename__ = "inbox_item"

    # Channel the text was typed in (classification context); None for outside capture.
    channel_id: Mapped[str | None] = mapped_column(
        ForeignKey("channel.id", ondelete="SET NULL"), index=True
    )
    raw_text: Mapped[str] = mapped_column(Text)
    captured_via: Mapped[str] = mapped_column(String(50))
    status: Mapped[InboxStatus] = mapped_column(String(20), default=InboxStatus.NEW, index=True)
    suggestion_json: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    confidence: Mapped[float | None] = mapped_column(Float)


class DmSession(Record):
    """One conversation in an agent's DM channel. Each has its own transcript and
    backend session, so an old conversation doesn't grow forever. The most recently
    active one is the current conversation."""

    __tablename__ = "dm_session"

    channel_id: Mapped[str] = mapped_column(
        ForeignKey("channel.id", ondelete="CASCADE"), index=True
    )
    title: Mapped[str | None] = mapped_column(String(100))
    last_active_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class Message(Record):
    __tablename__ = "message"

    channel_id: Mapped[str] = mapped_column(
        ForeignKey("channel.id", ondelete="CASCADE"), index=True
    )
    # Top-level DM messages: the conversation they belong to (DmSession).
    session_id: Mapped[str | None] = mapped_column(ForeignKey("dm_session.id"), index=True)
    thread_root_id: Mapped[str | None] = mapped_column(ForeignKey("message.id"), index=True)
    author_type: Mapped[AuthorType] = mapped_column(String(20))
    author_id: Mapped[str | None] = mapped_column(String(36))
    body: Mapped[str] = mapped_column(Text)
    ref_type: Mapped[str | None] = mapped_column(String(50))
    ref_id: Mapped[str | None] = mapped_column(String(36))
    run_id: Mapped[str | None] = mapped_column(String(36))
    pinned: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    # On a thread root: the agent the thread is stuck to after an @mention (PLAN Phase 5).
    sticky_agent_id: Mapped[str | None] = mapped_column(String(36))
    # On a thread root: agents answer in coding mode (files, shell, network) in the
    # channel's project folder.
    coding: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")


SummaryState = Literal["pending", "done", "skipped", "failed"]


class LmsNotice(Record):
    """An LMS notice behind a system message (PLAN Phase 15a): the original text the
    card shows under "원문 보기" and the AI summary once it is written."""

    __tablename__ = "lms_notice"

    message_id: Mapped[str] = mapped_column(
        ForeignKey("message.id", ondelete="CASCADE"), unique=True
    )
    kind: Mapped[str | None] = mapped_column(String(20))  # None: imported before 15a
    title: Mapped[str] = mapped_column(String(500))
    text: Mapped[str] = mapped_column(Text)
    url: Mapped[str] = mapped_column(String(2000))
    # When the LMS posted it (PLAN Phase 16d: agents cite it); None before 16d or unknown.
    posted_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    summary: Mapped[str | None] = mapped_column(Text)
    summary_state: Mapped[str] = mapped_column(String(10))  # SummaryState
    summary_hash: Mapped[str | None] = mapped_column(String(64))  # sha256 of summarized text
    # Failed tries of this text; retries stop at services.MAX_SUMMARY_ATTEMPTS.
    summary_attempts: Mapped[int] = mapped_column(Integer, default=0, server_default="0")


class LmsDigest(Record):
    """A course channel's summary of its recent LMS notices and new assignments, kept so
    opening the channel shows it at once (lms_digest.py). `source_key` names the items
    it was written from; a different key means it is out of date."""

    __tablename__ = "lms_digest"

    channel_id: Mapped[str] = mapped_column(
        ForeignKey("channel.id", ondelete="CASCADE"), unique=True
    )
    source_key: Mapped[str] = mapped_column(String(64))
    digest: Mapped[str | None] = mapped_column(Text)
    state: Mapped[str] = mapped_column(String(12))  # ready | failed | unavailable
    item_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")


class Attachment(Record):
    """A file attached to a chat message (PLAN Phase 13). Stored at
    data_dir/attachments/<id>; `message_id` stays empty between upload and send."""

    __tablename__ = "attachment"

    message_id: Mapped[str | None] = mapped_column(
        ForeignKey("message.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(255))
    mime: Mapped[str] = mapped_column(String(100))
    size: Mapped[int] = mapped_column(Integer)
    kind: Mapped[str] = mapped_column(String(10))  # image | text | pdf | file
    width: Mapped[int | None] = mapped_column(Integer)
    height: Mapped[int | None] = mapped_column(Integer)


class ActivityLog(Record):
    __tablename__ = "activity_log"

    object_type: Mapped[str] = mapped_column(String(50))
    object_id: Mapped[str] = mapped_column(String(36), index=True)
    action: Mapped[str] = mapped_column(String(50))
    before_json: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    after_json: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    actor: Mapped[str] = mapped_column(String(100))


class EventChannel(Record):
    """Which channel an event read from an outside calendar belongs to: Argos's own
    choice, kept apart from the calendar (which Argos may not write) and keyed by the
    calendar event's iCalendar UID, so it survives re-syncs, a new href (moved between
    calendars) and the event being re-created after its link was lost."""

    __tablename__ = "event_channel"
    __table_args__ = (UniqueConstraint("source", "uid", name="uq_event_channel_uid"),)

    source: Mapped[str] = mapped_column(String(20))  # "icloud"
    uid: Mapped[str] = mapped_column(String(500))
    channel_id: Mapped[str] = mapped_column(ForeignKey("channel.id", ondelete="CASCADE"))


class SourceLink(Record):
    """Where an Argos object came from or is mirrored to outside (PLAN §5): a CalDAV
    resource per synced event (Phase 7b), a note line per imported task (Phase 8).
    Change detection compares the outside state (ETag, checkbox) and the object's
    updated_at with what they were at the last sync."""

    __tablename__ = "source_link"
    __table_args__ = (UniqueConstraint("source", "external_id", name="uq_source_link_external"),)

    object_type: Mapped[str] = mapped_column(String(20))
    object_id: Mapped[str] = mapped_column(String(36), index=True)
    source: Mapped[str] = mapped_column(String(20))  # "icloud"
    external_id: Mapped[str] = mapped_column(String(1000))  # CalDAV href / vault block id
    # Where it lives: the calendar (URL, name) or the note (vault path, title).
    container: Mapped[str] = mapped_column(String(1000))
    container_name: Mapped[str] = mapped_column(String(200))
    uid: Mapped[str] = mapped_column(String(500))
    etag: Mapped[str | None] = mapped_column(String(200))
    content_hash: Mapped[str | None] = mapped_column(String(64))
    # Only the Argos calendar is written to; everything else is shown, not edited.
    read_only: Mapped[bool] = mapped_column(default=True)
    local_updated_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    last_synced_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    # Remote fields waiting for the user when both sides changed since the last sync.
    conflict: Mapped[dict[str, Any] | None] = mapped_column(JSON)


class NoteRef(Record):
    """A Markdown note in the Obsidian vault (PLAN §5). The body stays in the file; its
    text is only in the `note_fts` search index."""

    __tablename__ = "note_ref"

    vault_path: Mapped[str] = mapped_column(String(1000), unique=True)  # relative, "/"
    title: Mapped[str] = mapped_column(String(500))
    channel_id: Mapped[str | None] = mapped_column(
        ForeignKey("channel.id", ondelete="SET NULL"), index=True
    )
    tags: Mapped[list[str]] = mapped_column(JSON, default=list)
    content_hash: Mapped[str] = mapped_column(String(64))
    modified_at: Mapped[datetime] = mapped_column(UTCDateTime)
    indexed_at: Mapped[datetime] = mapped_column(UTCDateTime)


class AppSetting(Record):
    """User-changeable settings that override .env (e.g. the classifier model)."""

    __tablename__ = "app_setting"

    key: Mapped[str] = mapped_column(String(100), unique=True)
    value: Mapped[Any] = mapped_column(JSON)


class Routine(Record):
    """A daily checklist item (데일리 루틴), not a kanban task."""

    __tablename__ = "routine"

    title: Mapped[str] = mapped_column(String(200))
    # Days it repeats, Monday=0 … Sunday=6 as digits: "0123456" every day, "01234" weekdays.
    weekdays: Mapped[str] = mapped_column(String(7), default="0123456")
    sort_order: Mapped[int] = mapped_column(Integer, default=0)


class RoutineCheck(Record):
    """One routine done on one local calendar day."""

    __tablename__ = "routine_check"
    __table_args__ = (UniqueConstraint("routine_id", "day", name="uq_routine_check_day"),)

    routine_id: Mapped[str] = mapped_column(
        ForeignKey("routine.id", ondelete="CASCADE"), index=True
    )
    day: Mapped[date] = mapped_column(Date)


class Approval(Record):
    """A destructive action an agent asked for, waiting for the user (PLAN P5)."""

    __tablename__ = "approval"

    requested_by: Mapped[str] = mapped_column(String(100))  # actor, e.g. "agent:claude"
    # The agent_run waiting on it (native harness tool calls), else None.
    run_id: Mapped[str | None] = mapped_column(String(36), index=True)
    channel_id: Mapped[str | None] = mapped_column(
        ForeignKey("channel.id", ondelete="SET NULL"), index=True
    )
    action: Mapped[str] = mapped_column(String(50))  # e.g. "delete_task"
    payload_json: Mapped[dict[str, Any]] = mapped_column(JSON)
    summary: Mapped[str] = mapped_column(String(500))  # what the card shows
    reason: Mapped[str | None] = mapped_column(Text)
    status: Mapped[ApprovalStatus] = mapped_column(
        String(20), default=ApprovalStatus.PENDING, index=True
    )
    error: Mapped[str | None] = mapped_column(Text)
    resolved_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class PermissionMode(StrEnum):
    """When the native harness asks the user before running a tool (v0.2)."""

    # Reads and edits inside the workspace run on their own; deleting, shell commands
    # and anything outside the workspace wait for approval.
    AUTO_EDIT = "auto_edit"
    ASK = "ask"  # every write and shell command waits for approval


class AgentBackend(StrEnum):
    NATIVE = "native"  # Argos's own harness: provider model + Argos tool loop (v0.2)
    HERMES = "hermes"  # Hermes gateway, OpenAI-compatible API
    OLLAMA = "ollama"  # local model through Ollama's OpenAI-compatible API
    CLAUDE_CODE = "claude_code"  # `claude -p` headless
    CODEX = "codex"  # `codex exec --json`


class RunStatus(StrEnum):
    QUEUED = "queued"  # a job waiting for a free slot (settings.job_concurrency)
    RUNNING = "running"
    DONE = "done"
    ERROR = "error"
    CANCELLED = "cancelled"


class ModelProvider(Record):
    """A named model server agents and the classifier choose between (PLAN Phase 20).
    The API key, if any, is in the Keychain (providers.Keychain), never here."""

    __tablename__ = "model_provider"

    name: Mapped[str] = mapped_column(String(60), unique=True)
    kind: Mapped[str] = mapped_column(String(20))  # providers.ProviderKind
    base_url: Mapped[str] = mapped_column(String(500))  # normalized, ends with /v1 for ollama
    has_api_key: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    strict_locality: Mapped[str | None] = mapped_column(String(20))  # user marked it stricter
    is_default: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")


class Agent(Record):
    __tablename__ = "agent"

    name: Mapped[str] = mapped_column(String(40), unique=True)  # @mention handle
    display_name: Mapped[str] = mapped_column(String(100))
    avatar: Mapped[str | None] = mapped_column(String(10))
    backend: Mapped[AgentBackend] = mapped_column(String(20))
    model: Mapped[str | None] = mapped_column(String(200))  # None = the backend's default
    system_prompt: Mapped[str | None] = mapped_column(Text)
    tools_json: Mapped[list[str] | None] = mapped_column(JSON)  # Phase 10 whitelist
    is_builtin: Mapped[bool] = mapped_column(Boolean, default=False)
    # Local-model agents: which provider (None = the default one) and, for
    # OpenAI-compatible providers that cannot say, whether to send images.
    provider_id: Mapped[str | None] = mapped_column(
        ForeignKey("model_provider.id", ondelete="SET NULL")
    )
    send_images: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")


class Memory(Record):
    """Something an agent was asked to remember (v0.2). `scope` is "main" for the
    built-in default assistant (Argos's main memory) or "agent:<name>" for one agent's
    own memory, so a called agent never reads another's notes."""

    __tablename__ = "memory"

    scope: Mapped[str] = mapped_column(String(80), index=True)
    text: Mapped[str] = mapped_column(Text)


class DreamSuggestion(Record):
    """An idea from a background "dreaming" pass (dreaming.py, v0.3) for the Today page's
    "같이 정할 일". `prompt` is what accepting sends into the #today main chat;
    `fingerprint` keeps a dismissed or still-open idea from being proposed again."""

    __tablename__ = "dream_suggestion"

    title: Mapped[str] = mapped_column(String(200))
    reason: Mapped[str] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(String(12))  # prep | follow_up | focus | routine | check_in
    channel_id: Mapped[str | None] = mapped_column(
        ForeignKey("channel.id", ondelete="SET NULL"), index=True
    )
    action_label: Mapped[str] = mapped_column(String(60))
    prompt: Mapped[str] = mapped_column(Text)
    fingerprint: Mapped[str] = mapped_column(String(64), index=True)
    # pending | accepted | dismissed
    status: Mapped[str] = mapped_column(String(12), default="pending", server_default="pending")
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime, index=True)


class AgentRun(Record):
    """One agent answering one message; the reply message fills in as it streams."""

    __tablename__ = "agent_run"

    agent_id: Mapped[str] = mapped_column(ForeignKey("agent.id", ondelete="CASCADE"), index=True)
    channel_id: Mapped[str] = mapped_column(ForeignKey("channel.id", ondelete="CASCADE"))
    thread_root_id: Mapped[str | None] = mapped_column(String(36), index=True)
    trigger_message_id: Mapped[str | None] = mapped_column(String(36), index=True)
    reply_message_id: Mapped[str | None] = mapped_column(String(36))
    kind: Mapped[str] = mapped_column(String(20), default="chat")  # chat | job | debate
    status: Mapped[RunStatus] = mapped_column(String(20), default=RunStatus.RUNNING)
    started_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    error: Mapped[str | None] = mapped_column(Text)
    task_id: Mapped[str | None] = mapped_column(String(36), index=True)  # jobs: the card
    # Jobs (PLAN Phase 6): what was asked, where the agent may write, what it did.
    instructions: Mapped[str | None] = mapped_column(Text)
    workspace: Mapped[str | None] = mapped_column(String(500))
    log: Mapped[str | None] = mapped_column(Text)  # tool-use trace, one line per step
    permission_mode: Mapped[str | None] = mapped_column(String(20))  # native runs: in effect
    # ask_agent (v0.2): the run that delegated this one, and how deep the chain is.
    parent_run_id: Mapped[str | None] = mapped_column(String(36), index=True)
    depth: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    # Default chat (v0.2): the model it answered with, shown in place of an agent name.
    model: Mapped[str | None] = mapped_column(String(200))


class AgentRunStep(Base):
    """One structured step of a native harness run: a tool call, its result, or an
    approval it waited for. Bookkeeping like the run log: no activity log."""

    __tablename__ = "agent_run_step"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    run_id: Mapped[str] = mapped_column(ForeignKey("agent_run.id", ondelete="CASCADE"), index=True)
    seq: Mapped[int] = mapped_column(Integer)  # order within the run
    kind: Mapped[str] = mapped_column(String(20))  # tool_call | tool_result | approval
    call_id: Mapped[str | None] = mapped_column(String(100))  # pairs call and result
    tool_name: Mapped[str | None] = mapped_column(String(100))
    args_json: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    output: Mapped[str | None] = mapped_column(Text)
    is_error: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    approval_id: Mapped[str | None] = mapped_column(String(36))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class DebateMode(StrEnum):
    ROUND_ROBIN = "round_robin"  # everyone speaks once per round, in order
    PRO_CON = "pro_con"  # two sides, alternating
    MODERATED = "moderated"  # the moderator picks the next speaker and when to stop


class DebateStatus(StrEnum):
    RUNNING = "running"
    DONE = "done"
    CANCELLED = "cancelled"
    ERROR = "error"


class Debate(Record):
    """Agents discussing a topic in one thread (PLAN Phase 10). The root message
    references the debate; turns and the moderator's summary are replies."""

    __tablename__ = "debate"

    channel_id: Mapped[str] = mapped_column(ForeignKey("channel.id", ondelete="CASCADE"))
    topic: Mapped[str] = mapped_column(Text)
    mode: Mapped[DebateMode] = mapped_column(String(20), default=DebateMode.ROUND_ROBIN)
    participants_json: Mapped[list[str]] = mapped_column(JSON)  # agent names, in order
    moderator: Mapped[str] = mapped_column(String(40))  # agent name
    max_rounds: Mapped[int] = mapped_column(Integer, default=3)
    rounds_done: Mapped[int] = mapped_column(Integer, default=0)
    use_tools: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[DebateStatus] = mapped_column(String(20), default=DebateStatus.RUNNING)
    thread_root_id: Mapped[str | None] = mapped_column(String(36))
    summary_message_id: Mapped[str | None] = mapped_column(String(36))
    summary_task_id: Mapped[str | None] = mapped_column(String(36))
    summary_note_id: Mapped[str | None] = mapped_column(String(36))
    error: Mapped[str | None] = mapped_column(Text)


class Notification(Record):
    """Something Argos brings up on its own (PLAN Phase 11): a deadline coming or
    passed, a stale inbox, undated tasks, the weekly review. `key` makes each one
    happen once (e.g. "due:<task>:D-1")."""

    __tablename__ = "notification"

    key: Mapped[str] = mapped_column(String(200), unique=True)
    kind: Mapped[str] = mapped_column(String(30))  # due_soon | overdue | inbox_stale | …
    title: Mapped[str] = mapped_column(String(300))
    body: Mapped[str | None] = mapped_column(Text)
    object_type: Mapped[str | None] = mapped_column(String(30))
    object_id: Mapped[str | None] = mapped_column(String(36))
    channel_id: Mapped[str | None] = mapped_column(String(36))
    read_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    sent_at: Mapped[datetime | None] = mapped_column(UTCDateTime)  # to the messenger
    send_error: Mapped[str | None] = mapped_column(Text)


class KnowledgeDoc(Record):
    """A file whose text agents can search (v0.2 Stage 1.2): an upload in a channel's
    files, or an LMS course material. The text lives in the knowledge_fts index."""

    __tablename__ = "knowledge_doc"
    __table_args__ = (UniqueConstraint("source", "ref", name="uq_knowledge_doc_ref"),)

    channel_id: Mapped[str | None] = mapped_column(
        ForeignKey("channel.id", ondelete="CASCADE"), index=True
    )
    source: Mapped[str] = mapped_column(String(20))  # upload | lms
    # upload: the path inside the channel's uploads folder; lms: the attachment id
    ref: Mapped[str] = mapped_column(String(500))
    title: Mapped[str] = mapped_column(String(255))
    mime: Mapped[str] = mapped_column(String(100))
    size: Mapped[int] = mapped_column(Integer)
    content_hash: Mapped[str] = mapped_column(String(64))
    chars: Mapped[int] = mapped_column(Integer, default=0)  # 0: no text found


class AgentSession(Record):
    """A backend's own conversation id for one Argos thread/DM (e.g. a Codex thread id),
    for backends that pick their ids themselves."""

    __tablename__ = "agent_session"
    __table_args__ = (UniqueConstraint("agent_id", "session_key", name="uq_agent_session_key"),)

    agent_id: Mapped[str] = mapped_column(ForeignKey("agent.id", ondelete="CASCADE"))
    session_key: Mapped[str] = mapped_column(String(100))
    external_id: Mapped[str] = mapped_column(String(200))
