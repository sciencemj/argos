import re
from datetime import UTC, date, datetime
from typing import Annotated, Any, Literal

from pydantic import AfterValidator, AwareDatetime, BaseModel, ConfigDict, Field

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


# Runtime: providers, router, budgets ---------------------------------------------------

ProviderKind = Literal["mlx_local", "ollama", "openai", "anthropic", "claude_code", "codex"]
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
    created_at: datetime
    updated_at: datetime


class BudgetPatch(BaseModel):
    scope: Literal["global", "space", "bot"] = "global"
    scope_id: str | None = None
    daily_token_limit: int | None = Field(default=None, ge=0)
    monthly_cost_usd_limit: float | None = Field(default=None, ge=0)
    max_concurrent_jobs: int | None = Field(default=None, ge=1, le=32)
    idle_unload_minutes: float | None = Field(default=None, ge=0)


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


class MessageOut(Out):
    id: str
    space_id: str
    thread_id: str | None
    role: Literal["user", "assistant", "system"]
    body: str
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


RunStatus = Literal["queued", "running", "waiting_approval", "done", "error", "cancelled"]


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


class ApprovalResolve(BaseModel):
    approve: bool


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


class MemoryIn(BaseModel):
    content: str = Field(min_length=1, max_length=10_000)
    # None: a main memory (everywhere); else this space's.
    space_id: str | None = None


class MemoryOut(Out):
    id: str
    scope: str
    content: str
    created_at: datetime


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
    memories: list[MemoryOut]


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
