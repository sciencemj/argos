import re
from datetime import UTC, date, datetime
from typing import Annotated, Any, Literal

from pydantic import AfterValidator, AwareDatetime, BaseModel, ConfigDict, Field

SpaceKind = Literal["system", "personal", "workspace"]
PermissionMode = Literal["auto_edit", "ask"]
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


class SpacePatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    slug: str | None = Field(default=None, min_length=1, max_length=100, pattern=r"^[\w-]+$")
    icon: str | None = None
    position: int | None = None
    permission_mode: PermissionMode | None = None
    workspace_path: str | None = None


class SpaceOut(Out):
    id: str
    name: str
    slug: str
    kind: SpaceKind
    icon: str | None
    position: int
    permission_mode: PermissionMode | None
    workspace_path: str | None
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


class JobOut(Out):
    id: str
    name: str
    kind: str
    status: Literal["running", "done", "failed", "cancelled"]
    started_at: datetime
    finished_at: datetime | None
    error: str | None
