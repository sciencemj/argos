import uuid
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import (
    DDL,
    JSON,
    Boolean,
    Date,
    DateTime,
    Dialect,
    Float,
    ForeignKey,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
    event,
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


# The source of a text nobody recorded one for (privacy.py).
UNKNOWN = "unknown"


def _sources() -> Mapped[list[str]]:
    """Where the row's text came from: space ids and the marks of privacy.py. Not given
    means unknown, never public by omission. `services` fills it in on every write."""
    return mapped_column(JSON, default=lambda: [UNKNOWN], server_default=f'["{UNKNOWN}"]')


def utcnow() -> datetime:
    return datetime.now(UTC)


def new_id() -> str:
    return str(uuid.uuid4())


class Record(Base):
    """Rows with a uuid id and created/updated times."""

    __abstract__ = True

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow)


class Space(Record):
    """A generic workspace (course, project, life area…). kind: system | personal | workspace."""

    __tablename__ = "space"

    name: Mapped[str] = mapped_column(String(200))
    slug: Mapped[str] = mapped_column(String(100), unique=True)
    kind: Mapped[str] = mapped_column(String(20), default="workspace")
    icon: Mapped[str | None] = mapped_column(String(50))
    position: Mapped[int] = mapped_column(Integer, default=0)
    # None = the app-wide default permission mode.
    permission_mode: Mapped[str | None] = mapped_column(String(20))
    workspace_path: Mapped[str | None] = mapped_column(Text)
    # Private: the router never sends this space's turns to a cloud model.
    private: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")


class Task(Record):
    """status: todo | in_progress | review | done."""

    __tablename__ = "task"

    space_id: Mapped[str] = mapped_column(ForeignKey("space.id"), index=True)
    title: Mapped[str] = mapped_column(String(500))
    notes: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20), default="todo", index=True)
    priority: Mapped[int | None] = mapped_column(Integer)
    due_at: Mapped[datetime | None] = mapped_column(UTCDateTime, index=True)
    position: Mapped[int] = mapped_column(Integer, default=0)
    # Delegation (맡긴 일): plain ids, not foreign keys, so deleting a message, run or bot
    # never blocks on a task. The message that asked for it, the latest run that worked
    # on it, its bot and the latest artifact that run drew.
    source_message_id: Mapped[str | None] = mapped_column(String(36))
    run_id: Mapped[str | None] = mapped_column(String(36), index=True)
    bot_id: Mapped[str | None] = mapped_column(String(36))
    artifact_step_id: Mapped[str | None] = mapped_column(String(36))
    # Who acts next, apart from the board column: none | user (a decision waits) | bot.
    waiting_on: Mapped[str] = mapped_column(String(10), default="none", server_default="none")
    sources: Mapped[list[str]] = _sources()


class Event(Record):
    """Timed events use starts_at/ends_at; all-day events use start_date/end_date
    (end exclusive, like iCalendar). Same layout as v0.3 so iCloud CalDAV sync carries over."""

    __tablename__ = "event"

    space_id: Mapped[str] = mapped_column(ForeignKey("space.id"), index=True)
    title: Mapped[str] = mapped_column(String(500))
    notes: Mapped[str | None] = mapped_column(Text)
    location: Mapped[str | None] = mapped_column(String(500))
    starts_at: Mapped[datetime | None] = mapped_column(UTCDateTime, index=True)
    ends_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    start_date: Mapped[date | None] = mapped_column(Date, index=True)
    end_date: Mapped[date | None] = mapped_column(Date)
    rrule: Mapped[str | None] = mapped_column(String(500))
    # Cancelled or moved occurrences (EXDATE / RECURRENCE-ID): ISO dates for all-day
    # series, UTC ISO times for timed ones.
    exdates: Mapped[list[str] | None] = mapped_column(JSON)
    sources: Mapped[list[str]] = _sources()


class Memory(Record):
    """scope: main (everywhere) | space:<id> | bot:<id>."""

    __tablename__ = "memory"

    scope: Mapped[str] = mapped_column(String(100), default="main", index=True)
    content: Mapped[str] = mapped_column(Text)
    # Where it came from (None: 출처 미지정). Plain ids, not foreign keys: the message or
    # space may be deleted later and the memory outlives it (a gone space counts as private).
    source_message_id: Mapped[str | None] = mapped_column(String(36))
    source_space_id: Mapped[str | None] = mapped_column(String(36), index=True)
    # explicit: the user asked for it; inferred: an agent saved it on its own.
    origin: Mapped[str] = mapped_column(String(20), default="explicit", server_default="explicit")
    # active | pending (waits for the user's 확인) | retracted (사용 중지)
    status: Mapped[str] = mapped_column(String(20), default="active", server_default="active")
    expires_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    # The correction that replaced it (정정); a replaced memory is no longer used.
    superseded_by_id: Mapped[str | None] = mapped_column(String(36))
    sources: Mapped[list[str]] = _sources()


class Message(Base):
    __tablename__ = "message"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    space_id: Mapped[str] = mapped_column(ForeignKey("space.id"), index=True)
    # The thread's root message; None for a root.
    thread_id: Mapped[str | None] = mapped_column(ForeignKey("message.id"), index=True)
    role: Mapped[str] = mapped_column(String(20))  # user | assistant | system
    body: Mapped[str] = mapped_column(Text)
    # Pictures attached to a user message (images.py ids), for in-app vision models.
    images_json: Mapped[list[str] | None] = mapped_column(JSON)
    # The agent_run that wrote this assistant reply.
    run_id: Mapped[str | None] = mapped_column(String(36), index=True)
    sources: Mapped[list[str]] = _sources()
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, index=True)


class ContextSummary(Base):
    """What a model is told in place of the oldest messages of a conversation (compaction.py),
    one for cloud and one for local models. Derived from the messages: not in event_log."""

    __tablename__ = "context_summary"

    id: Mapped[str] = mapped_column(String(50), primary_key=True)  # <thread or space>:<cloud|local>
    space_id: Mapped[str] = mapped_column(ForeignKey("space.id", ondelete="CASCADE"), index=True)
    from_at: Mapped[datetime] = mapped_column(UTCDateTime)  # the first message it covers
    count: Mapped[int] = mapped_column(Integer)  # how many it covers from there
    fingerprint: Mapped[str] = mapped_column(String(64))  # of those messages
    body: Mapped[str] = mapped_column(Text)
    sources: Mapped[list[str]] = _sources()
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class MessageThoughts(Base):
    """What Qwen4 thought before it wrote a reply (thoughts.py). Never shown: only for the next
    prompts of that engine. Derived data: not in event_log."""

    __tablename__ = "message_thoughts"

    id: Mapped[str] = mapped_column(  # the message's
        ForeignKey("message.id", ondelete="CASCADE"), primary_key=True
    )
    body: Mapped[str] = mapped_column(Text)
    sources: Mapped[list[str]] = _sources()


class FollowUp(Record):
    """A one-shot question Argos promised to ask later ("발표는 어땠어?"). status:
    scheduled | snoozed (due again later) | asked (posted, waiting for an answer) |
    answered | dismissed. space_id is a plain id: a deleted space never blocks, its
    follow-ups are dismissed when due."""

    __tablename__ = "follow_up"

    space_id: Mapped[str] = mapped_column(String(36), index=True)
    prompt: Mapped[str] = mapped_column(Text)
    due_at: Mapped[datetime] = mapped_column(UTCDateTime, index=True)
    status: Mapped[str] = mapped_column(String(20), default="scheduled", index=True)
    # What it follows up on (a task, event or message id), for dedupe.
    target_ref: Mapped[str | None] = mapped_column(String(100))
    asked_message_id: Mapped[str | None] = mapped_column(String(36))
    sources: Mapped[list[str]] = _sources()


class Draft(Record):
    """An editable Markdown draft reviewed beside the chat (초안 나란히 검토). revision
    starts at 1 and goes up with every saved change (edits check it: optimistic). Plain
    ids, not foreign keys: the space, task, step or message may go away first."""

    __tablename__ = "draft"

    space_id: Mapped[str] = mapped_column(String(36), index=True)
    title: Mapped[str] = mapped_column(String(200))
    content: Mapped[str] = mapped_column(Text, default="")
    revision: Mapped[int] = mapped_column(Integer, default=1)
    # Where it was opened from: a render_artifact step or an Argos reply (one draft each).
    source_step_id: Mapped[str | None] = mapped_column(String(36), index=True)
    source_message_id: Mapped[str | None] = mapped_column(String(36), index=True)
    task_id: Mapped[str | None] = mapped_column(String(36))
    sources: Mapped[list[str]] = _sources()


class DraftComment(Record):
    """A revision request on one paragraph (blocks split as `drafts.paragraphs`) of a
    given revision; quote is the start of that paragraph, checked again on apply.
    status: open | applied | dismissed. proposed_text: the replacement a model proposed
    (never written into the draft until the user applies it)."""

    __tablename__ = "draft_comment"

    draft_id: Mapped[str] = mapped_column(String(36), index=True)
    revision: Mapped[int] = mapped_column(Integer)
    paragraph_index: Mapped[int] = mapped_column(Integer)
    quote: Mapped[str] = mapped_column(String(300))
    body: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(20), default="open")
    proposed_text: Mapped[str | None] = mapped_column(Text)
    sources: Mapped[list[str]] = _sources()


class Bot(Record):
    __tablename__ = "bot"

    name: Mapped[str] = mapped_column(String(100), unique=True)
    display_name: Mapped[str] = mapped_column(String(200))
    avatar: Mapped[str | None] = mapped_column(String(200))
    system_prompt: Mapped[str] = mapped_column(Text, default="")
    provider_id: Mapped[str | None] = mapped_column(String(36))
    model: Mapped[str | None] = mapped_column(String(200))
    tools_json: Mapped[list[str] | None] = mapped_column(JSON)
    # None: the space's (or app's) mode. When both are set, the stricter one applies.
    permission_mode: Mapped[str | None] = mapped_column(String(20))


class Approval(Base):
    """status: pending | approved | denied | expired | failed (approved, not carried out)."""

    __tablename__ = "approval"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    action: Mapped[str] = mapped_column(String(100))
    payload_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(20), default="pending", index=True)
    # A tool approval's agent_run (action="tool").
    run_id: Mapped[str | None] = mapped_column(String(36), index=True)
    sources: Mapped[list[str]] = _sources()
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    resolved_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class ModelProvider(Record):
    """A model connection. kind: mlx_local | ollama | openai | anthropic | claude_code |
    codex. locality (device | lan | cloud) is computed from kind and host on write. The
    API key lives in the keychain, never here."""

    __tablename__ = "model_provider"

    name: Mapped[str] = mapped_column(String(200))
    kind: Mapped[str] = mapped_column(String(20))
    base_url: Mapped[str | None] = mapped_column(String(500))
    model_id: Mapped[str] = mapped_column(String(200))
    locality: Mapped[str] = mapped_column(String(10))
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    # prices: {"<model id or *>": {"input": usd, "output": usd}} per 1M tokens.
    config_json: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)


class AgentRun(Base):
    """One agent turn, or one cloud router call metered on its own (kind="router", so a
    turn refused after routing still counts). Runtime telemetry: written directly, not
    through event_log. status: queued | running | waiting_approval | repeating | done |
    error | cancelled."""

    __tablename__ = "agent_run"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    kind: Mapped[str] = mapped_column(String(10), default="turn", server_default="turn")
    # SET NULL: a space with nothing left but metering rows can still be deleted; the
    # usage stays counted globally.
    space_id: Mapped[str | None] = mapped_column(
        ForeignKey("space.id", ondelete="SET NULL"), index=True
    )
    # The user message this run answers.
    message_id: Mapped[str | None] = mapped_column(String(36), index=True)
    bot_id: Mapped[str | None] = mapped_column(String(36))
    provider_id: Mapped[str | None] = mapped_column(String(36))
    model_id: Mapped[str | None] = mapped_column(String(200))
    router_decision_json: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(20), default="queued", index=True)
    permission_mode: Mapped[str] = mapped_column(String(20), default="auto_edit")
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cost_usd: Mapped[float] = mapped_column(Float, default=0.0)
    # Tokens this run sent to or got from cloud models: what budgets count.
    cloud_tokens: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    # Of its last model call alone (the counts above are sums over all of them): how much that
    # request and its answer took, of what the model was planned to read at once.
    context_used: Mapped[int | None] = mapped_column(Integer)
    context_room: Mapped[int | None] = mapped_column(Integer)
    error_text: Mapped[str | None] = mapped_column(Text)
    # Of everything that was ever in its prompts; what it writes gets them (runner.py).
    sources: Mapped[list[str]] = _sources()
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, index=True)
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class AgentRunStep(Base):
    """kind: tool_call | tool_result | status."""

    __tablename__ = "agent_run_step"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    run_id: Mapped[str] = mapped_column(ForeignKey("agent_run.id"), index=True)
    seq: Mapped[int] = mapped_column(Integer)
    kind: Mapped[str] = mapped_column(String(20))
    tool_name: Mapped[str | None] = mapped_column(String(100))
    args_json: Mapped[Any] = mapped_column(JSON, nullable=True)
    result_json: Mapped[Any] = mapped_column(JSON, nullable=True)
    approval_id: Mapped[str | None] = mapped_column(String(36))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class BudgetPolicy(Base):
    """Limits on cloud use. scope: global (scope_id None) | space | bot. None = no limit."""

    __tablename__ = "budget_policy"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    scope: Mapped[str] = mapped_column(String(10))
    scope_id: Mapped[str | None] = mapped_column(String(36))
    daily_token_limit: Mapped[int | None] = mapped_column(Integer)
    monthly_cost_usd_limit: Mapped[float | None] = mapped_column(Float)
    max_concurrent_jobs: Mapped[int | None] = mapped_column(Integer)
    idle_unload_minutes: Mapped[float | None] = mapped_column(Float)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow)


class AppSetting(Base):
    __tablename__ = "app_setting"

    key: Mapped[str] = mapped_column(String(100), primary_key=True)
    value_json: Mapped[Any] = mapped_column(JSON)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow)


class DreamSuggestion(Record):
    """A suggestion the background Dreamer made for Today. status: pending | accepted |
    dismissed | expired. fingerprint: the normalised title, so the same idea is never
    offered twice (dismissed ones included)."""

    __tablename__ = "dream_suggestion"

    fingerprint: Mapped[str] = mapped_column(String(64), index=True)
    title: Mapped[str] = mapped_column(String(200))
    body: Mapped[str] = mapped_column(Text, default="")
    # What the #today chat sends when the user accepts it.
    prompt: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20), default="pending", index=True)
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime, index=True)
    sources: Mapped[list[str]] = _sources()


class KnowledgeSource(Record):
    """A folder a space indexes read-only. kind: folder (linked by the user per space) |
    obsidian (the vault from Settings; one at most). Uploads need no row: every space's
    uploads folder is a source of its own."""

    __tablename__ = "knowledge_source"
    __table_args__ = (UniqueConstraint("space_id", "path"),)

    space_id: Mapped[str] = mapped_column(ForeignKey("space.id"), index=True)
    kind: Mapped[str] = mapped_column(String(20))
    path: Mapped[str] = mapped_column(Text)  # absolute, resolved


class KnowledgeDoc(Record):
    """One indexed file. source_type: upload | linked_folder | obsidian. status: pending
    (new or changed, waits for the indexer) | indexing | ready | error. content_hash
    (SHA-256) decides whether a file whose mtime or size moved really changed."""

    __tablename__ = "knowledge_doc"
    __table_args__ = (UniqueConstraint("space_id", "path"),)

    space_id: Mapped[str] = mapped_column(ForeignKey("space.id"), index=True)
    source_type: Mapped[str] = mapped_column(String(20))
    source_id: Mapped[str | None] = mapped_column(ForeignKey("knowledge_source.id"), index=True)
    path: Mapped[str] = mapped_column(Text)  # absolute, under its source's resolved root
    # Relative to the source (uploads folder, linked folder, vault): what citations show,
    # so no absolute path of the user's disk reaches a model.
    rel_path: Mapped[str] = mapped_column(Text)
    title: Mapped[str] = mapped_column(String(500))
    size: Mapped[int] = mapped_column(Integer, default=0)
    mtime: Mapped[float] = mapped_column(Float, default=0.0)
    content_hash: Mapped[str | None] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(20), default="pending", index=True)
    error: Mapped[str | None] = mapped_column(Text)
    parser: Mapped[str | None] = mapped_column(String(20))  # docling | pypdf | ooxml | text
    chunk_count: Mapped[int] = mapped_column(Integer, default=0)
    page_count: Mapped[int | None] = mapped_column(Integer)
    # The embedding model its chunks' vectors come from (None: lexical search only).
    embed_model: Mapped[str | None] = mapped_column(String(200))
    indexed_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class KnowledgeChunk(Base):
    """A piece of a document, with where it came from (page, section). Derived data:
    written by the indexer without event_log entries (the document's status changes are
    logged). embedding: float32 little-endian, read by sqlite-vec or numpy-free Python."""

    __tablename__ = "knowledge_chunk"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    doc_id: Mapped[str] = mapped_column(
        ForeignKey("knowledge_doc.id", ondelete="CASCADE"), index=True
    )
    chunk_index: Mapped[int] = mapped_column(Integer)
    content: Mapped[str] = mapped_column(Text)
    page: Mapped[int | None] = mapped_column(Integer)
    section: Mapped[str | None] = mapped_column(String(500))
    token_count: Mapped[int] = mapped_column(Integer, default=0)
    embedding: Mapped[bytes | None] = mapped_column(LargeBinary)
    embed_dim: Mapped[int | None] = mapped_column(Integer)
    # knowledge_fts rowid: chunk_id is not indexed there, so rows are deleted by rowid.
    fts_rowid: Mapped[int | None] = mapped_column(Integer)


class SourceLink(Record):
    """Where an Argos object came from or is mirrored to outside (a connector): a CalDAV
    resource per synced event or pushed deadline, a Canvas assignment or announcement, a
    GitHub issue or notification. Sync bookkeeping, written by the connector next to the
    object's own (logged) write, in its transaction. Change detection compares the outside
    state (ETag, content hash) and the object's updated_at with what they were at the last
    sync. Same layout as v0.3's, so the CalDAV rules carry over."""

    __tablename__ = "source_link"
    __table_args__ = (UniqueConstraint("source", "external_id", name="uq_source_link_external"),)

    object_type: Mapped[str] = mapped_column(String(20))  # event | task | message
    object_id: Mapped[str] = mapped_column(String(36), index=True)
    source: Mapped[str] = mapped_column(String(20))  # icloud | canvas | github
    external_id: Mapped[str] = mapped_column(String(1000))  # CalDAV href, "assignment:12"…
    # Where it lives outside: the calendar (URL, name), the course, the repository.
    container: Mapped[str] = mapped_column(String(1000), default="")
    container_name: Mapped[str] = mapped_column(String(200), default="")
    uid: Mapped[str] = mapped_column(String(500), default="")
    etag: Mapped[str | None] = mapped_column(String(200))
    content_hash: Mapped[str | None] = mapped_column(String(64))
    # Only Argos's own calendars are written to; everything else is shown, not edited.
    read_only: Mapped[bool] = mapped_column(Boolean, default=True)
    local_updated_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    last_synced_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    # Remote fields waiting for the user when both sides changed since the last sync.
    conflict: Mapped[dict[str, Any] | None] = mapped_column(JSON)


class ArtifactState(Record):
    """The saved state of an interactive artifact (a render_artifact mini app). id is the
    tool_call step that drew it; its code stays on that step. Written through services,
    so every save is in event_log and reaches other screens over /ws."""

    __tablename__ = "artifact_state"

    space_id: Mapped[str] = mapped_column(ForeignKey("space.id", ondelete="CASCADE"), index=True)
    state_json: Mapped[Any] = mapped_column(JSON, nullable=True)


class AutomationRule(Record):
    """A trigger (cron in the app's timezone, or an event_log filter) that sends a prompt to
    a bot in a space. require_approval: the run's writes all wait for the user (the turn
    runs in "ask" mode). event_filter: {object_type?, kind? (created|updated|deleted),
    actor? (prefix, e.g. "connector:canvas"), space_id?}."""

    __tablename__ = "automation_rule"

    name: Mapped[str] = mapped_column(String(200))
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    trigger_kind: Mapped[str] = mapped_column(String(10))  # cron | event
    cron_expr: Mapped[str | None] = mapped_column(String(100))
    event_filter: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    space_id: Mapped[str] = mapped_column(ForeignKey("space.id"), index=True)
    bot_id: Mapped[str | None] = mapped_column(String(36))
    prompt_template: Mapped[str] = mapped_column(Text)
    require_approval: Mapped[bool] = mapped_column(Boolean, default=True)


class AutomationRun(Base):
    """One firing of a rule (telemetry, like agent_run: not in event_log, so a rule's own
    row only changes when the user edits it). trigger: cron | event | test. status:
    pending (matched, not started) | starting (claimed; message_id is the message it
    posts) | started | error | skipped. event_seq: the event_log entry, or for cron the
    minute (Unix time // 60) it fired for."""

    __tablename__ = "automation_run"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    rule_id: Mapped[str] = mapped_column(String(36), index=True)
    trigger: Mapped[str] = mapped_column(String(10))
    event_seq: Mapped[int | None] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(10))
    run_id: Mapped[str | None] = mapped_column(String(36))
    message_id: Mapped[str | None] = mapped_column(String(36))
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, index=True)


class PushSubscription(Base):
    """A browser's Web Push subscription. Written directly, not through event_log: its
    keys (p256dh, auth) would otherwise reach the audit log and every /ws client."""

    __tablename__ = "push_subscription"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    endpoint: Mapped[str] = mapped_column(Text, unique=True)
    p256dh: Mapped[str] = mapped_column(String(200))
    auth: Mapped[str] = mapped_column(String(100))
    label: Mapped[str] = mapped_column(String(200), default="")
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class RuntimeState(Base):
    """Background bookkeeping that is not user data: connector status, the automation
    and notifier event_log cursors, the calendars Argos made. Written directly."""

    __tablename__ = "runtime_state"

    key: Mapped[str] = mapped_column(String(100), primary_key=True)
    value_json: Mapped[Any] = mapped_column(JSON)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow)


# Lexical index of knowledge_chunk.content (trigram: substrings of 3+ characters, so
# Korean words match without a tokenizer). Kept in step by the indexer; the migration
# creates the same table.
KNOWLEDGE_FTS = (
    "CREATE VIRTUAL TABLE knowledge_fts USING fts5(content, chunk_id UNINDEXED, tokenize='trigram')"
)
event.listen(KnowledgeChunk.__table__, "after_create", DDL(KNOWLEDGE_FTS))
event.listen(KnowledgeChunk.__table__, "before_drop", DDL("DROP TABLE IF EXISTS knowledge_fts"))


class EventLog(Base):
    """Every write: audit trail, undo ledger, durable event bus (replay by seq) and the
    source of the realtime WebSocket events. kind: object.created|updated|deleted."""

    __tablename__ = "event_log"
    # AUTOINCREMENT: seq is never reused, so a reader resuming "after seq N" misses nothing.
    __table_args__ = {"sqlite_autoincrement": True}

    seq: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    id: Mapped[str] = mapped_column(String(36), unique=True, default=new_id)
    kind: Mapped[str] = mapped_column(String(50), index=True)
    object_type: Mapped[str] = mapped_column(String(50), index=True)
    object_id: Mapped[str] = mapped_column(String(100), index=True)
    actor: Mapped[str] = mapped_column(String(100))  # user | agent:<name> | system
    before_json: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    after_json: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    # Set when this entry was undone (by the entry that undid it).
    undone_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, index=True)


# Object types undo can restore, by table name (event_log.object_type).
MODELS: dict[str, type[Base]] = {
    m.__tablename__: m
    for m in (
        Space,
        Task,
        Event,
        Memory,
        Message,
        Bot,
        Approval,
        AppSetting,
        ModelProvider,
        BudgetPolicy,
        DreamSuggestion,
        # Not knowledge_doc: the index is derived from the files; a rescan restores it.
        KnowledgeSource,
        AutomationRule,
        ArtifactState,
    )
}
