import re
from datetime import UTC, date, datetime
from typing import Annotated, Any, Literal

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    model_validator,
)

from argos.i18n import Language
from argos.runtime import (
    ANSWER_TOKENS,
    ANSWER_TOKENS_RANGE,
    CONTEXT,
    POOL,
    TURBO,
    Context,
    Effort,
    Pool,
    RepeatChoice,
    TurboMode,
)

SpaceKind = Literal["system", "personal", "workspace"]
PermissionMode = Literal["ask", "auto_edit", "full_auto"]
TaskStatus = Literal["todo", "in_progress", "review", "done"]


def _exdate(value: str) -> str:
    """One cancelled occurrence, stored as v0.3 CalDAV sync does: an ISO date (all-day
    series) or a UTC ISO time (timed). Also takes iCal YYYYMMDD / YYYYMMDDTHHMMSSZ."""
    if re.fullmatch(r"\d{8}", value):
        return datetime.strptime(value, "%Y%m%d").date().isoformat()
    if re.fullmatch(r"\d{8}T\d{6}Z", value):
        return datetime.strptime(value, "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC).isoformat()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        return date.fromisoformat(value).isoformat()
    parsed = datetime.fromisoformat(value)  # ValueError -> 422
    if parsed.tzinfo is None:
        raise ValueError("exdate time needs a timezone")
    return parsed.astimezone(UTC).isoformat()


ExDate = Annotated[str, AfterValidator(_exdate)]


class Out(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class Health(BaseModel):
    status: Literal["ok"] = "ok"
    version: str
    # A v0.3 database sits in the data folder: the screen says it was not imported.
    legacy_db: bool = False


class LanguageIn(BaseModel):
    language: Language


class LanguageOut(BaseModel):
    language: Language | None  # None: not chosen yet, a new install


class SpaceIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    slug: str = Field(min_length=1, max_length=100, pattern=r"^[\w-]+$")
    # System spaces are built in; users make personal or workspace ones.
    kind: Literal["personal", "workspace"] = "workspace"
    icon: str | None = None
    # None: after the last space.
    position: int | None = None
    permission_mode: PermissionMode | None = None
    workspace_path: str | None = None
    private: bool = False


class SpacePatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    slug: str | None = Field(default=None, min_length=1, max_length=100, pattern=r"^[\w-]+$")
    icon: str | None = None
    position: int | None = None
    permission_mode: PermissionMode | None = None
    workspace_path: str | None = None
    private: bool | None = None


class SpaceOut(Out):
    id: str
    name: str
    slug: str
    kind: SpaceKind
    icon: str | None
    position: int
    permission_mode: PermissionMode | None
    workspace_path: str | None
    private: bool
    created_at: datetime
    updated_at: datetime


# Who acts next on a task, apart from its board column (내 결정 대기 / 봇 작업 중).
WaitingOn = Literal["none", "user", "bot"]


class TaskIn(BaseModel):
    space_id: str
    title: str = Field(min_length=1, max_length=500)
    notes: str | None = None
    status: TaskStatus = "todo"
    priority: int | None = None
    due_at: AwareDatetime | None = None
    position: int = 0


class TaskPatch(BaseModel):
    space_id: str | None = None
    title: str | None = Field(default=None, min_length=1, max_length=500)
    notes: str | None = None
    status: TaskStatus | None = None
    priority: int | None = None
    due_at: AwareDatetime | None = None
    position: int | None = None
    waiting_on: WaitingOn | None = None


class TaskOut(Out):
    id: str
    space_id: str
    title: str
    notes: str | None
    status: TaskStatus
    priority: int | None
    due_at: datetime | None
    position: int
    created_at: datetime
    updated_at: datetime
    waiting_on: WaitingOn
    source_message_id: str | None
    run_id: str | None
    bot_id: str | None
    artifact_step_id: str | None


class EventIn(BaseModel):
    """Timed: starts_at (+ ends_at). All day: start_date (+ end_date, exclusive)."""

    space_id: str
    title: str = Field(min_length=1, max_length=500)
    notes: str | None = None
    location: str | None = None
    starts_at: AwareDatetime | None = None
    ends_at: AwareDatetime | None = None
    start_date: date | None = None
    end_date: date | None = None
    rrule: str | None = None
    exdates: list[ExDate] | None = None


class EventPatch(BaseModel):
    space_id: str | None = None
    title: str | None = Field(default=None, min_length=1, max_length=500)
    notes: str | None = None
    location: str | None = None
    starts_at: AwareDatetime | None = None
    ends_at: AwareDatetime | None = None
    start_date: date | None = None
    end_date: date | None = None
    rrule: str | None = None
    exdates: list[ExDate] | None = None


class EventOut(Out):
    id: str
    space_id: str
    title: str
    notes: str | None
    location: str | None
    starts_at: datetime | None
    ends_at: datetime | None
    start_date: date | None
    end_date: date | None
    rrule: str | None
    exdates: list[str] | None
    created_at: datetime
    updated_at: datetime


class EventLogOut(Out):
    id: str
    seq: int
    kind: str
    object_type: str
    object_id: str
    actor: str
    before_json: dict[str, Any] | None
    after_json: dict[str, Any] | None
    undone_at: datetime | None
    created_at: datetime


JobStatus = Literal["running", "done", "failed", "cancelled"]


class JobOut(Out):
    id: str
    name: str
    kind: str
    status: JobStatus
    started_at: datetime
    finished_at: datetime | None
    error: str | None
    # What it works on (an agent run id), and its latest log lines, oldest first.
    ref: str | None = None
    log: list[str] = []
    done: int | None = None  # progress: done out of total (bytes for downloads)
    total: int | None = None


# Runtime: providers, router, budgets ---------------------------------------------------

ProviderKind = Literal[
    "mlx_local", "ollama", "openai", "anthropic", "claude_code", "codex", "strata"
]
Locality = Literal["device", "lan", "cloud"]


class ProviderIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    kind: ProviderKind
    base_url: str | None = Field(default=None, max_length=500)
    model_id: str = Field(min_length=1, max_length=200)
    enabled: bool = True
    config_json: dict[str, Any] = {}
    # Write-only: kept in the keychain, never returned.
    api_key: str | None = None


class ProviderPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    base_url: str | None = Field(default=None, max_length=500)
    model_id: str | None = Field(default=None, min_length=1, max_length=200)
    enabled: bool | None = None
    config_json: dict[str, Any] | None = None
    # "" removes the saved key.
    api_key: str | None = None


class ProviderOut(Out):
    id: str
    name: str
    kind: ProviderKind
    base_url: str | None
    model_id: str
    locality: Locality
    enabled: bool
    config_json: dict[str, Any]
    has_key: bool = False
    efforts: list[Effort] = []  # what the composer may ask of it (`efforts.py`)
    effort_default: Effort | None = None  # what no choice stands for, when that is known
    # It runs an in-app model that reads attached pictures (its default, or for the in-app
    # connection another downloaded one): a routed turn with pictures goes there.
    images: bool = False
    created_at: datetime
    updated_at: datetime


class ProviderProbe(BaseModel):
    """A connection as typed so far, to ask for its models before it is saved."""

    kind: ProviderKind
    base_url: str | None = Field(default=None, max_length=500)
    config_json: dict[str, Any] = {}
    api_key: str | None = None
    # A saved connection being edited: its key is used when none is typed.
    provider_id: str | None = None


class ProviderModel(BaseModel):
    id: str
    label: str
    locality: Locality
    efforts: list[Effort] = []
    effort_default: Effort | None = None
    images: bool = False  # an in-app model that reads the pictures attached to a message
    vision: bool = False  # it can see: an in-app model with eyes, or the provider says so


class ProviderModels(BaseModel):
    models: list[ProviderModel]
    # False: other names may work too (the list failed, or the provider has none).
    complete: bool = True
    error: str | None = None  # why only the default is here (an error code)


class AntStatus(BaseModel):
    installed: bool
    signed_in: bool
    running: bool  # a browser sign-in is waiting for the user
    failed: bool  # the last one did not finish


class BudgetPatch(BaseModel):
    scope: Literal["global", "space", "bot"] = "global"
    scope_id: str | None = None
    daily_token_limit: int | None = Field(default=None, ge=0)
    monthly_cost_usd_limit: float | None = Field(default=None, ge=0)
    max_concurrent_jobs: int | None = Field(default=None, ge=1, le=32)
    # Minutes until an unused in-app model leaves memory; None: 5, -1: never.
    idle_unload_minutes: float | None = Field(default=None, ge=-1)


class BudgetOut(Out):
    id: str
    scope: Literal["global", "space", "bot"]
    scope_id: str | None
    daily_token_limit: int | None
    monthly_cost_usd_limit: float | None
    max_concurrent_jobs: int | None
    idle_unload_minutes: float | None
    updated_at: datetime


class BudgetUsage(BaseModel):
    scope: Literal["global", "space", "bot"]
    scope_id: str | None
    today_tokens: int
    month_cost_usd: float
    daily_token_limit: int | None
    monthly_cost_usd_limit: float | None


# Chat, runs, approvals ------------------------------------------------------------------


class MessageIn(BaseModel):
    body: str = Field(min_length=1, max_length=100_000)
    # Pin a model (bypasses the router; logged as source "pinned").
    provider_id: str | None = None
    model_id: str | None = None
    bot_id: str | None = None
    # The conversation (its first message's id); None: the space's default one.
    thread_id: str | None = None
    # Start a conversation with this message.
    new_thread: bool = False
    # The composer's thinking choice; applied only where the chosen model takes it.
    effort: Effort | None = None
    # Pictures uploaded with POST /images; only an in-app model that reads them answers.
    images: list[str] = Field(default_factory=list[str], max_length=4)


class ImageOut(BaseModel):
    id: str


class ThreadOut(BaseModel):
    # The first message's id, or "default" (messages without a thread).
    id: str
    title: str
    last_at: datetime


class MessageOut(Out):
    id: str
    space_id: str
    thread_id: str | None
    role: Literal["user", "assistant", "system"]
    body: str
    images: Annotated[list[str], BeforeValidator(lambda v: v or [])] = Field(
        default_factory=list[str], validation_alias="images_json"
    )
    run_id: str | None
    created_at: datetime


class StepOut(Out):
    id: str
    seq: int
    kind: Literal["tool_call", "tool_result", "status"]
    tool_name: str | None
    args_json: Any
    result_json: Any
    approval_id: str | None
    created_at: datetime


RunStatus = Literal[
    "queued", "running", "waiting_approval", "repeating", "done", "error", "cancelled"
]


class RepeatingIn(BaseModel):
    """anew: write on from before the loop, in another way. on: go on as it is, without
    looking for loops in this answer any more. end: end it before the loop."""

    choice: RepeatChoice


class RunOut(Out):
    id: str
    space_id: str | None  # None once its space is deleted
    message_id: str | None
    bot_id: str | None
    provider_id: str | None
    model_id: str | None
    router_decision_json: dict[str, Any] | None
    status: RunStatus
    permission_mode: PermissionMode
    input_tokens: int
    output_tokens: int
    cost_usd: float
    # Tokens of the last model call with its answer, and how many the model may read at once;
    # None before the first call.
    context_used: int | None = None
    context_room: int | None = None
    error_text: str | None
    created_at: datetime
    finished_at: datetime | None
    steps: list[StepOut] = []


class PostedOut(BaseModel):
    message: MessageOut
    run: RunOut


class ApprovalOut(Out):
    id: str
    action: str
    payload_json: dict[str, Any]
    # failed: approved, but the deferred action could not be carried out.
    status: Literal["pending", "approved", "denied", "expired", "failed"]
    run_id: str | None
    created_at: datetime
    resolved_at: datetime | None
    # A decision's linked task, read when listed (the title may have changed since).
    task_title: str | None = None
    # The message whose turn asked: a decision's answer goes to its conversation.
    message_id: str | None = None


class ApprovalResolve(BaseModel):
    approve: bool
    # A decision (action "decision"): the option picked, and/or the user's own words.
    choice: str | None = Field(default=None, min_length=1, max_length=200)
    note: str | None = Field(default=None, max_length=2000)


# OS shell: bots, memories, Today, Dreaming, command bar --------------------------------

BotName = Annotated[str, Field(min_length=1, max_length=40, pattern=r"^[a-z0-9_-]+$")]


class BotIn(BaseModel):
    name: BotName
    display_name: str = Field(min_length=1, max_length=200)
    avatar: str | None = Field(default=None, max_length=200)
    system_prompt: str = Field(default="", max_length=20_000)
    provider_id: str | None = None
    model: str | None = Field(default=None, max_length=200)
    permission_mode: PermissionMode | None = None


class BotPatch(BaseModel):
    name: BotName | None = None
    display_name: str | None = Field(default=None, min_length=1, max_length=200)
    avatar: str | None = Field(default=None, max_length=200)
    system_prompt: str | None = Field(default=None, max_length=20_000)
    provider_id: str | None = None
    model: str | None = Field(default=None, max_length=200)
    permission_mode: PermissionMode | None = None


class BotOut(Out):
    id: str
    name: str
    display_name: str
    avatar: str | None
    system_prompt: str
    provider_id: str | None
    model: str | None
    permission_mode: PermissionMode | None
    created_at: datetime
    updated_at: datetime
    # What the composer may ask of its own connection and model; None: routed.
    efforts: list[Effort] | None = None
    effort_default: Effort | None = None
    images: bool | None = None  # its model reads attached pictures; None: routed


class MemoryIn(BaseModel):
    content: str = Field(min_length=1, max_length=10_000)
    # None: a main memory (everywhere); else this space's.
    space_id: str | None = None


MemoryStatus = Literal["active", "pending", "retracted"]


class MemoryPatch(BaseModel):
    """content: a correction (정정) — a new memory replaces this one (superseded_by_id),
    the old one stays in the audit log. status: active confirms a pending one, retracted
    stops using it (사용 중지). expires_at: null clears it."""

    content: str | None = Field(default=None, min_length=1, max_length=10_000)
    status: MemoryStatus | None = None
    expires_at: AwareDatetime | None = None


class MemorySourceOut(BaseModel):
    """The message a memory came from, when it is still there."""

    message_id: str
    space_id: str
    space_name: str | None
    snippet: str


class MemoryOut(Out):
    id: str
    scope: str
    content: str
    created_at: datetime
    origin: Literal["explicit", "inferred"]
    status: MemoryStatus
    expires_at: datetime | None
    source_message_id: str | None
    source_space_id: str | None
    superseded_by_id: str | None
    source: MemorySourceOut | None = None


class MemoryConfig(BaseModel):
    """app_setting "memory". ask_first: a memory the user did not ask for waits for their
    confirmation instead of being used at once."""

    ask_first: bool = False


class FullAutoConfig(BaseModel):
    """app_setting "full_auto". allowed: the permission mode of that name can be chosen, in
    which Argos deletes without asking (full_auto.py)."""

    allowed: bool = False


DreamStatus = Literal["pending", "accepted", "dismissed", "expired"]


class DreamOut(Out):
    id: str
    title: str
    body: str
    prompt: str
    status: DreamStatus
    expires_at: datetime
    created_at: datetime


class DreamConfig(BaseModel):
    # 0 = off.
    interval_hours: float = Field(ge=0, le=168)


class DreamRunOut(BaseModel):
    created: list[DreamOut]
    # Why nothing was made: no_local_provider | model_error | none_new.
    skipped: str | None = None


class AcceptedDream(BaseModel):
    suggestion: DreamOut
    # The #today space the prompt went to, and the turn it started there.
    space_id: str
    posted: PostedOut


FollowUpStatus = Literal["scheduled", "snoozed", "asked", "answered", "dismissed"]


class FollowUpIn(BaseModel):
    space_id: str
    prompt: str = Field(min_length=1, max_length=500)
    due_at: AwareDatetime
    target_ref: str | None = Field(default=None, max_length=100)


class FollowUpPatch(BaseModel):
    """answered (with `answer`: posted in its space, starting a turn), snoozed (asked
    again at `due_at`, default a day from now) or dismissed (never asked)."""

    status: Literal["answered", "snoozed", "dismissed"]
    answer: str | None = Field(default=None, max_length=4000)
    due_at: AwareDatetime | None = None


class FollowUpOut(Out):
    id: str
    space_id: str
    prompt: str
    due_at: datetime
    status: FollowUpStatus
    target_ref: str | None
    # The question as posted, or the answer given before it was due.
    asked_message_id: str | None
    created_at: datetime


class WeeklyReviewOut(BaseModel):
    """The last 7 days from the database, newest first in each list."""

    since: datetime
    until: datetime
    done_tasks: list[TaskOut]
    decisions: list[ApprovalOut]  # resolved by the user (approved or denied)
    memories: list[MemoryOut]  # in use, confirmed or saved in the window
    # 남은 질문 · 미결
    open_approvals: list[ApprovalOut]
    overdue_tasks: list[TaskOut]
    open_follow_ups: list[FollowUpOut]


class WeeklySummaryOut(BaseModel):
    summary: str | None
    # no_local_provider: no model on this Mac or the user's network; model_error;
    # empty: nothing happened this week.
    skipped: Literal["no_local_provider", "model_error", "empty"] | None = None
    model: str | None = None


MAX_DRAFT = 200_000


class DraftIn(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    content: str = Field(default="", max_length=MAX_DRAFT)
    source_step_id: str | None = None
    source_message_id: str | None = None
    task_id: str | None = None


class DraftPatch(BaseModel):
    expected_revision: int  # the revision the edit was made on (else 409 draft_conflict)
    title: str | None = Field(default=None, min_length=1, max_length=200)
    content: str | None = Field(default=None, max_length=MAX_DRAFT)


DraftCommentStatus = Literal["open", "applied", "dismissed"]


class DraftCommentIn(BaseModel):
    revision: int  # the revision the user was looking at
    paragraph_index: int = Field(ge=0)
    body: str = Field(min_length=1, max_length=4000)
    # Ask the space's agent in the chat to propose a replacement for just this paragraph.
    request_revision: bool = True


class DraftCommentPatch(BaseModel):
    """applied: replaces the paragraph with `text` (or the proposal) on revision
    `expected_revision`; dismissed: leaves the draft alone."""

    status: Literal["applied", "dismissed"]
    expected_revision: int | None = None
    text: str | None = Field(default=None, min_length=1, max_length=MAX_DRAFT)


class DraftCommentOut(Out):
    id: str
    draft_id: str
    revision: int
    paragraph_index: int
    quote: str
    body: str
    status: DraftCommentStatus
    proposed_text: str | None
    created_at: datetime
    updated_at: datetime


class DraftOut(Out):
    id: str
    space_id: str
    title: str
    content: str
    revision: int
    source_step_id: str | None
    source_message_id: str | None
    task_id: str | None
    created_at: datetime
    updated_at: datetime


class DraftHandoffIn(BaseModel):
    bot_id: str
    instruction: str = Field(min_length=1, max_length=2000)
    # A draft tied to a task: the task points at the review turn ("봇 작업 중").
    include_task: bool = True


class DraftDetailOut(DraftOut):
    comments: list[DraftCommentOut] = []


class TodayOut(BaseModel):
    day: date
    timezone: str
    today_space_id: str | None
    events: list[EventOut]
    # Not done, due by the end of today; overdue ones first (they sort earliest).
    due_tasks: list[TaskOut]
    # Done in the last 24 hours ("먼저 해 둔 일").
    done_tasks: list[TaskOut]
    approvals: list[ApprovalOut]
    suggestions: list[DreamOut]
    memories: list[MemoryOut]  # in use only
    # Guessed by a model, waiting for the user's 확인 or 거절.
    pending_memories: list[MemoryOut]
    # Asked and waiting for an answer (답하기 / 내일로 미루기 / 그만 받기).
    follow_ups: list[FollowUpOut]


SearchKind = Literal["space", "task", "event", "memory", "bot"]


class SearchHit(BaseModel):
    kind: SearchKind
    id: str
    title: str
    subtitle: str | None = None
    space_id: str | None = None


class CommandIn(BaseModel):
    text: str = Field(min_length=1, max_length=10_000)
    # The space the user is in; slash commands and agent turns default to it, else #today.
    space_id: str | None = None
    # False: only search and describe what running would do (no writes).
    run: bool = False


class CreatedRef(BaseModel):
    object_type: Literal["task", "event", "memory", "space"]
    id: str
    title: str
    space_id: str | None = None


class CommandOut(BaseModel):
    # preview: search results only; created: a slash command wrote something;
    # agent: an agent turn started in `space_id`.
    kind: Literal["preview", "created", "agent"]
    hits: list[SearchHit] = []
    # What Enter would do (preview) or did (created/agent), in Korean.
    action: str | None = None
    created: CreatedRef | None = None
    space_id: str | None = None
    posted: PostedOut | None = None


# Knowledge ----------------------------------------------------------------------------------

SourceType = Literal["upload", "linked_folder", "obsidian"]
DocStatus = Literal["pending", "indexing", "ready", "error"]


class KnowledgeDocOut(Out):
    id: str
    space_id: str
    source_type: SourceType
    source_id: str | None
    rel_path: str
    title: str
    size: int
    status: DocStatus
    error: str | None
    parser: str | None
    chunk_count: int
    page_count: int | None
    embed_model: str | None
    indexed_at: datetime | None
    updated_at: datetime


class KnowledgeSourceOut(Out):
    id: str
    space_id: str
    kind: Literal["folder", "obsidian"]
    path: str
    created_at: datetime


class SpaceKnowledgeOut(BaseModel):
    docs: list[KnowledgeDocOut]
    sources: list[KnowledgeSourceOut]


class FolderIn(BaseModel):
    path: str = Field(min_length=1, max_length=4096)


class KnowledgeConfig(BaseModel):
    """app_setting "knowledge". The embedding model must run on this Mac or my network:
    every document, private ones included, is embedded with it. source: off (lexical
    search only), mlx (an in-app catalog model, `mlx_model`) or provider (an Ollama or
    OpenAI-compatible connection and its model)."""

    source: Literal["off", "mlx", "provider"] = "off"
    mlx_model: str | None = Field(default=None, max_length=100)
    embedding_provider_id: str | None = None
    embedding_model: str | None = Field(default=None, max_length=200)

    @model_validator(mode="before")
    @classmethod
    def _source_of_older_settings(cls, data: Any) -> Any:
        # Saved before the in-app models: a provider meant source "provider".
        if isinstance(data, dict) and "source" not in data:
            chosen: dict[str, Any] = data  # pyright: ignore[reportUnknownVariableType]
            if chosen.get("embedding_provider_id"):
                return {**chosen, "source": "provider"}
        return data  # pyright: ignore[reportUnknownVariableType]


class ObsidianIn(BaseModel):
    # None or "" unlinks the vault.
    path: str | None = Field(default=None, max_length=4096)
    space_id: str | None = None


class KnowledgeStatus(BaseModel):
    docling: bool
    vector_backend: Literal["sqlite-vec", "python"]
    # ready: vectors are made; off: no model chosen; unavailable: the model is off,
    # missing or not local (search is lexical only).
    embedder: Literal["ready", "off", "unavailable"]
    docs: dict[str, int]  # by status


class MlxEmbeddingModelOut(BaseModel):
    key: str
    label: str
    repo: str
    size: int  # bytes
    dim: int
    license: str
    note: str
    state: Literal["absent", "downloading", "ready"]
    job_id: str | None  # the running download (progress in its log)


class MlxEmbeddingsOut(BaseModel):
    # Why in-app models cannot run here (not an Apple Silicon Mac; mlx-embeddings missing).
    unavailable: Literal["mlx_platform", "mlx_missing"] | None
    models: list[MlxEmbeddingModelOut]


class MlxModelOut(BaseModel):
    """An in-app MLX chat or router model of the curated catalog."""

    key: str
    label: str
    repo: str
    role: Literal["chat", "router"]
    size: int  # bytes
    fit: Literal["ok", "tight", "too_big"]  # against this Mac's memory; only a warning
    # Quantizations of one model share `family` (shown as one row with a variant picker).
    family: str
    variant: str  # "" for a model with one variant
    quality: str
    verified: bool  # loaded and run here (the others: same architecture, not run)
    recommended: bool  # the best variant of its family that fits this Mac comfortably
    license: str
    note: str
    vision: bool  # it can see pictures: from its files, before the download as listed
    state: Literal["absent", "downloading", "ready"]
    # An enabled connection serves it, or the router or a tier points at it: not deletable.
    in_use: bool
    provider_id: str | None  # the in-app connection naming this repo, if any
    job_id: str | None  # the running download (progress in its log)
    # Bytes of a file that came out later and this downloaded model can still get; else 0.
    extra_size: int
    # Bytes the server takes at most with the settings as they are, calculated; only for a
    # model that stays on the SSD, else 0.
    peak_memory: int


class MlxModelsOut(BaseModel):
    # Why in-app models cannot run here (not an Apple Silicon Mac; mlx-lm missing).
    unavailable: Literal["mlx_platform", "mlx_missing"] | None
    models: list[MlxModelOut]


class MlxMemoryOut(BaseModel):
    """What in-app MLX holds now: a chat, router, embedding or speech model."""

    model: str | None  # its name; None: nothing is loaded
    bytes: int  # weights, kept prompts and buffers
    busy: bool  # it is being used: it cannot be unloaded now


class ModelsLocationOut(BaseModel):
    """Where every in-app model (chat, router, embeddings, speech) lives."""

    path: str
    default_path: str
    is_default: bool
    missing: bool  # a picked folder that is not there (a drive unplugged)
    size: int  # bytes of the complete downloads there
    job_id: str | None  # a running "모델 옮기기" (progress in its log)


class ModelsLocationIn(BaseModel):
    path: str | None = Field(default=None, max_length=1024)  # None: the default
    move: bool = False  # move the downloaded models there first, else only switch


ModelStore = Literal["mlx", "mlx-embeddings", "mlx-voice"]


class DownloadedModelOut(BaseModel):
    """A model downloaded into the models folder, of any in-app catalog."""

    store: ModelStore
    key: str
    label: str
    kind: Literal["chat", "router", "embeddings", "voice"]
    size: int  # bytes on disk
    # What keeps it from being deleted: an enabled connection runs it, the router or a
    # tier points at it, or it is the chosen search or speech model.
    used_by: Literal["connection", "router", "bot", "embeddings", "voice"] | None


class ModelRef(BaseModel):
    store: ModelStore
    key: str = Field(max_length=200)


class DeleteModelsIn(BaseModel):
    models: list[ModelRef] = Field(min_length=1, max_length=64)


# Voice: in-app speech recognition and dictation cleanup ----------------------------------


def _turbo_mode(value: Any) -> Any:
    """It was a yes or no in trial builds. What it cannot be is the default: a wrong word here
    must not keep the settings from loading."""
    if isinstance(value, bool):
        return "on" if value else "off"
    return value if value in ("off", "extreme") else TURBO


class MlxChatConfig(BaseModel):
    """app_setting "mlx_chat": how long an in-app model's answer may get, in tokens (the
    thinking budget comes on top), and whether one that repeats itself endlessly is
    stopped. Other connection kinds keep their own limits. `qwen4_pool`: GB of Qwen4 kept in
    memory. `qwen4_context`: tokens it reads at once at most. `pool_notice_closed`: the user
    closed the advice to take the smaller pool. `qwen4_turbo`: its faster modes, whose
    answers may be a little different (`extreme` is `on` without `matrices.safetensors`).
    `qwen4_thoughts`: it gets back what it thought before its earlier answers; off, none of
    that is stored."""

    answer_tokens: int = Field(
        default=ANSWER_TOKENS, ge=ANSWER_TOKENS_RANGE[0], le=ANSWER_TOKENS_RANGE[1]
    )
    stop_repeats: bool = True
    qwen4_pool: Pool = POOL
    qwen4_context: Context = CONTEXT
    pool_notice_closed: bool = False
    qwen4_turbo: Annotated[TurboMode, BeforeValidator(_turbo_mode)] = TURBO
    qwen4_thoughts: bool = True


class VoiceConfig(BaseModel):
    """app_setting "voice". model: a downloaded speech catalog model, or None (the
    browser's own speech recognition). polish: clean dictation with a local model."""

    model: str | None = Field(default=None, max_length=100)
    polish_enabled: bool = True


class VoiceModelOut(BaseModel):
    key: str
    label: str
    repo: str
    size: int  # bytes
    license: str
    note: str
    state: Literal["absent", "downloading", "ready", "in_use"]
    job_id: str | None  # the running download (progress in its log)


class VoiceSettingsOut(BaseModel):
    model: str | None
    polish_enabled: bool
    # Why in-app speech recognition cannot run here (not an Apple Silicon Mac; mlx-audio
    # missing).
    unavailable: Literal["mlx_platform", "mlx_missing"] | None
    models: list[VoiceModelOut]


class VoicePolishIn(BaseModel):
    text: str = Field(max_length=10_000)


class VoiceTextOut(BaseModel):
    raw_text: str
    text: str  # cleaned when polished, else the raw text
    polished: bool
    # disabled: cleanup is off; no_local_provider: no model on this Mac or the user's
    # network; model_error; empty: nothing was said.
    polish_skipped_reason: (
        Literal["disabled", "no_local_provider", "model_error", "empty"] | None
    ) = None


class KnowledgeSettingsOut(BaseModel):
    config: KnowledgeConfig
    obsidian: KnowledgeSourceOut | None
    status: KnowledgeStatus
    mlx: MlxEmbeddingsOut


class IndexReport(BaseModel):
    added: int = 0
    changed: int = 0
    removed: int = 0
    indexed: int = 0
    failed: int = 0


class Citation(BaseModel):
    doc_id: str
    chunk_id: str
    space_id: str
    title: str
    rel_path: str
    source_type: SourceType
    page: int | None
    section: str | None
    snippet: str
    score: float
    # Which searches found it: lexical (FTS5 trigram), semantic (embeddings).
    matched: list[Literal["lexical", "semantic"]]


# Connectors, automations, notifications, backups (Phase 4) --------------------------------


class NamedRef(BaseModel):
    id: str
    name: str


class CalendarRef(BaseModel):
    url: str
    name: str
    writable: bool = False


class ConnectorStatus(BaseModel):
    """never: not synced yet. idle: a sync was stopped (cancelled or the server quit)."""

    state: Literal["never", "syncing", "ok", "error", "idle"] = "never"
    last_sync_at: datetime | None = None
    last_attempt_at: datetime | None = None
    last_error: str | None = None
    counts: dict[str, int] = {}
    account: str | None = None
    courses: list[NamedRef] = []  # Canvas: active courses, to map to spaces
    calendars: list[CalendarRef] = []  # CalDAV: the calendars found
    conflicts: int = 0  # CalDAV: events changed on both sides, waiting for the user


class ConnectorOut(BaseModel):
    key: Literal["caldav", "canvas", "github"]
    label: str
    enabled: bool
    interval_minutes: int
    # The connector's own settings (never its secret).
    settings: dict[str, Any]
    has_secret: bool
    running: bool
    status: ConnectorStatus


class ConnectorPatch(BaseModel):
    enabled: bool | None = None
    interval_minutes: int | None = Field(None, ge=1, le=1440)
    settings: dict[str, Any] | None = None
    # A new token or app password ("" deletes it and switches the connector off).
    secret: str | None = Field(None, max_length=4000)


class CalendarConflictOut(BaseModel):
    id: str
    calendar: str
    app_title: str
    calendar_title: str
    gone: bool  # missing from the calendar: "app" keeps it here, "calendar" deletes it
    # The calendar is not Argos's: "app" keeps the Argos version as a new event of its own.
    read_only: bool
    version: str  # of both sides as shown: sent back with the choice


class ConflictRow(BaseModel):
    id: str
    version: str


class ConflictResolve(BaseModel):
    keep: Literal["app", "calendar"]
    rows: list[ConflictRow] = Field(min_length=1)


class ConflictsResolved(BaseModel):
    done: int
    kept: int  # changed since they were shown, or there after all: left as they are


class EventFilter(BaseModel):
    object_type: str | None = Field(None, max_length=50)
    kind: Literal["created", "updated", "deleted"] | None = None
    actor: str | None = Field(None, max_length=100)  # prefix: "user", "connector:canvas"
    space_id: str | None = None


class AutomationIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    enabled: bool = True
    trigger_kind: Literal["cron", "event"]
    cron_expr: str | None = Field(None, max_length=100)
    event_filter: EventFilter | None = None
    space_id: str
    bot_id: str | None = None
    prompt_template: str = Field(min_length=1, max_length=8000)
    require_approval: bool = True


class AutomationPatch(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=200)
    enabled: bool | None = None
    trigger_kind: Literal["cron", "event"] | None = None
    cron_expr: str | None = Field(None, max_length=100)
    event_filter: EventFilter | None = None
    space_id: str | None = None
    bot_id: str | None = None
    prompt_template: str | None = Field(None, min_length=1, max_length=8000)
    require_approval: bool | None = None


class AutomationRunOut(Out):
    id: str
    rule_id: str
    trigger: Literal["cron", "event", "test"]
    status: Literal["pending", "starting", "started", "error", "skipped"]
    run_id: str | None
    message_id: str | None
    error: str | None
    created_at: AwareDatetime


class AutomationOut(Out):
    id: str
    name: str
    enabled: bool
    trigger_kind: Literal["cron", "event"]
    cron_expr: str | None
    event_filter: EventFilter | None
    space_id: str
    bot_id: str | None
    prompt_template: str
    require_approval: bool
    created_at: AwareDatetime
    updated_at: AwareDatetime
    last_run: AutomationRunOut | None = None
    next_run_at: datetime | None = None


class NotificationConfig(BaseModel):
    push: bool = False
    mac: bool = False
    approvals: bool = True
    # "HH:MM" in the app's timezone; None = no daily briefing notice.
    briefing_time: str | None = Field(None, pattern=r"^([01]\d|2[0-3]):[0-5]\d$")


class NotificationsOut(BaseModel):
    config: NotificationConfig
    vapid_public_key: str
    subscriptions: int
    mac_available: bool


class PushKeys(BaseModel):
    p256dh: str = Field(min_length=20, max_length=200)
    auth: str = Field(min_length=8, max_length=100)


class PushSubscriptionIn(BaseModel):
    endpoint: str = Field(min_length=10, max_length=2000)
    keys: PushKeys
    label: str = Field("", max_length=200)


class PushSubscriptionDelete(BaseModel):
    endpoint: str = Field(min_length=10, max_length=2000)


class NotifyTestOut(BaseModel):
    push: int
    failed: int
    mac: bool


class BackupOut(BaseModel):
    name: str
    size: int
    created_at: AwareDatetime


class BackupsOut(BaseModel):
    keep: int
    interval_hours: float
    backups: list[BackupOut]
    last_error: str | None


class BackupConfig(BaseModel):
    keep: int = Field(ge=1, le=365)


class ArtifactStateIn(BaseModel):
    state: Any
    # The updated_at of the state this write builds on (None: there was none yet). A
    # different stored version means another writer got there first: 409 state_conflict.
    expected_updated_at: datetime | None = None


class ArtifactStateOut(BaseModel):
    id: str  # the render_artifact tool_call step
    state: Any = None
    updated_at: datetime | None = None


class PerceptionItem(BaseModel):
    at: datetime
    blocked: bool  # nothing was read: see reason
    reason: Literal["denylisted", "unknown_app"] | None = None
    redacted: list[str] = []  # kinds of secrets masked
    app: str | None = None
    bundle_id: str | None = None
    title: str | None = None
    clipboard: str | None = None


class ShortcutIn(BaseModel):
    text: str = Field(min_length=1, max_length=8000)
    url: str | None = Field(default=None, max_length=2000)
    action: Literal["task", "note", "ask"] = "note"
    space_id: str | None = None  # defaults: #today for ask, the personal space otherwise


class ShortcutOut(BaseModel):
    action: Literal["task", "note", "ask"]
    id: str  # the task, memory or message made
    space_id: str | None = None


class ShortcutToken(BaseModel):
    token: str  # shown once, after a rotate


# First-run setup ------------------------------------------------------------------------


class LegacyCalendar(BaseModel):
    username: str


class LegacyLms(BaseModel):
    url: str
    user: str | None


class LegacyProvider(BaseModel):
    id: str
    name: str
    kind: ProviderKind
    model_id: str | None


class LegacyOut(BaseModel):
    calendar: LegacyCalendar | None
    lms: LegacyLms | None
    providers: list[LegacyProvider]


class SetupOut(BaseModel):
    done: bool
    legacy: LegacyOut | None


class SetupIn(BaseModel):
    done: bool


class ImportProvider(BaseModel):
    id: str
    model_id: str = Field(min_length=1, max_length=200)


class ImportIn(BaseModel):
    calendar: bool = False
    lms: bool = False
    providers: list[ImportProvider] = []


class ImportResult(BaseModel):
    item: str
    label: str
    ok: bool
    message: str


class ImportOut(BaseModel):
    results: list[ImportResult]


class DeadlineOut(BaseModel):
    href: str
    title: str
    due_at: datetime | None
    calendar: str


class DeadlineDelete(BaseModel):
    hrefs: list[str]


class DeadlineDeleted(BaseModel):
    deleted: int
    kept: int  # changed since, or not in a calendar of Argos's: left in the calendar


# The agent's browser -------------------------------------------------------------------


class BrowserOut(BaseModel):
    installed: bool
    installing: bool
    open: bool
    url: str
    title: str
    action: str
    controlled: bool
    run_id: str | None
    space_id: str | None
    height: int  # of the page's view, 1000 wide
    can_back: bool
    can_forward: bool
    loading: bool
    problem: str  # why the address the user gave did not open
