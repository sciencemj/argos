import logging
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from argos import __version__, drafts, full_auto, i18n, services
from argos.files import replace_with
from argos.models import Event, EventLog, Space, Task
from argos.schemas import (
    EventIn,
    EventLogOut,
    EventOut,
    EventPatch,
    FullAutoConfig,
    Health,
    JobOut,
    JobStatus,
    LanguageIn,
    LanguageOut,
    SpaceIn,
    SpaceOut,
    SpacePatch,
    TaskIn,
    TaskOut,
    TaskPatch,
)
from argos.supervisor import JobSupervisor
from argos.ws import Hub

router = APIRouter(prefix="/api/v1")
log = logging.getLogger(__name__)

USER = "user"
SETUP_DONE = "setup_done"  # app_setting: the first-run setup was finished


async def _session(request: Request) -> AsyncIterator[AsyncSession]:
    async with request.app.state.sessionmaker() as session:
        yield session


def _hub(request: Request) -> Hub:
    return request.app.state.hub


def _supervisor(request: Request) -> JobSupervisor:
    return request.app.state.supervisor


Session = Annotated[AsyncSession, Depends(_session)]
HubDep = Annotated[Hub, Depends(_hub)]
Supervisor = Annotated[JobSupervisor, Depends(_supervisor)]


@router.get("/health")
async def health(request: Request) -> Health:
    legacy = request.app.state.settings.data_dir / "argos.db"
    return Health(version=__version__, legacy_db=legacy.is_file())


# Spaces ------------------------------------------------------------------------------


@router.get("/spaces")
async def list_spaces(session: Session) -> list[SpaceOut]:
    rows = await session.scalars(select(Space).order_by(Space.position, Space.created_at))
    return await full_auto.shown(session, *map(SpaceOut.model_validate, rows))


@router.post("/spaces", status_code=201)
async def create_space(body: SpaceIn, session: Session, hub: HubDep) -> SpaceOut:
    data = body.model_dump()
    if data["position"] is None:
        data["position"] = (await session.scalar(select(func.max(Space.position)))) or 0
        data["position"] += 1
    async with services.write_lock(session):
        await full_auto.check(session, body.permission_mode)
        space = await services.create(session, hub, Space, data, USER)
    return SpaceOut.model_validate(space)


@router.patch("/spaces/{space_id}")
async def update_space(space_id: str, body: SpacePatch, session: Session, hub: HubDep) -> SpaceOut:
    changes = body.model_dump(exclude_unset=True)
    async with services.write_lock(session):
        await full_auto.check(session, body.permission_mode)
        space = await services.update(session, hub, Space, space_id, changes, USER)
    return (await full_auto.shown(session, SpaceOut.model_validate(space)))[0]


@router.delete("/spaces/{space_id}", status_code=204)
async def delete_space(space_id: str, session: Session, hub: HubDep) -> Response:
    await services.delete(session, hub, Space, space_id, USER)
    return Response(status_code=204)


@router.get("/settings/full-auto")
async def get_full_auto(session: Session) -> FullAutoConfig:
    """Whether the permission mode full_auto can be chosen (it deletes without asking)."""
    return FullAutoConfig(allowed=await full_auto.allowed(session))


@router.put("/settings/full-auto")
async def put_full_auto(body: FullAutoConfig, session: Session, hub: HubDep) -> FullAutoConfig:
    """Off -> on: spaces and bots still saved as full_auto become auto_edit."""
    await full_auto.allow(session, hub, body.allowed, USER)
    return body


# Tasks -------------------------------------------------------------------------------


@router.get("/tasks")
async def list_tasks(session: Session, space_id: str | None = None) -> list[TaskOut]:
    query = select(Task).order_by(Task.position, Task.created_at)
    if space_id is not None:
        query = query.where(Task.space_id == space_id)
    return [TaskOut.model_validate(r) for r in await session.scalars(query)]


@router.post("/tasks", status_code=201)
async def create_task(
    body: TaskIn, session: Session, hub: HubDep, source_step_id: str | None = None
) -> TaskOut:
    """`source_step_id`: the artifact that asked for it (its words, not the user's)."""
    data = {**body.model_dump(), "sources": await drafts.artifact_sources(session, source_step_id)}
    task = await services.create(session, hub, Task, data, USER)
    return TaskOut.model_validate(task)


@router.patch("/tasks/{task_id}")
async def update_task(task_id: str, body: TaskPatch, session: Session, hub: HubDep) -> TaskOut:
    changes = body.model_dump(exclude_unset=True)
    task = await services.update(session, hub, Task, task_id, changes, USER)
    return TaskOut.model_validate(task)


@router.delete("/tasks/{task_id}", status_code=204)
async def delete_task(task_id: str, session: Session, hub: HubDep) -> Response:
    await services.delete(session, hub, Task, task_id, USER)
    return Response(status_code=204)


# Events ------------------------------------------------------------------------------


@router.get("/events")
async def list_events(session: Session, space_id: str | None = None) -> list[EventOut]:
    query = select(Event).order_by(Event.start_date, Event.starts_at)
    if space_id is not None:
        query = query.where(Event.space_id == space_id)
    return [EventOut.model_validate(r) for r in await session.scalars(query)]


@router.post("/events", status_code=201)
async def create_event(body: EventIn, session: Session, hub: HubDep) -> EventOut:
    event = await services.create(session, hub, Event, body.model_dump(), USER)
    return EventOut.model_validate(event)


@router.patch("/events/{event_id}")
async def update_event(event_id: str, body: EventPatch, session: Session, hub: HubDep) -> EventOut:
    changes = body.model_dump(exclude_unset=True)
    event = await services.update(session, hub, Event, event_id, changes, USER)
    return EventOut.model_validate(event)


@router.delete("/events/{event_id}", status_code=204)
async def delete_event(event_id: str, session: Session, hub: HubDep) -> Response:
    await services.delete(session, hub, Event, event_id, USER)
    return Response(status_code=204)


# Language ----------------------------------------------------------------------------


async def stored_language(session: AsyncSession) -> i18n.Language | None:
    """None: nobody has chosen yet, and the first screen picks the browser's. An install set
    up before there was a choice is Korean."""
    saved = await services.get_setting(session, i18n.SETTING)
    return saved or ("ko" if await services.get_setting(session, SETUP_DONE, False) else None)


async def load_language(session: AsyncSession, data_dir: Path) -> None:
    """Makes the stored language the server's."""
    i18n.set_language(await stored_language(session) or "ko")
    _tell_mac_app(data_dir)


def _tell_mac_app(data_dir: Path) -> None:
    """Its menu and first messages come before the server answers, so it reads a file."""
    try:
        data_dir.mkdir(parents=True, exist_ok=True)
        replace_with(data_dir / i18n.SETTING, i18n.language().encode())
    except OSError as exc:
        log.warning("could not write the language file: %s", exc)


@router.get("/settings/language")
async def get_language(session: Session) -> LanguageOut:
    return LanguageOut(language=await stored_language(session))


@router.put("/settings/language")
async def put_language(
    body: LanguageIn, request: Request, session: Session, hub: HubDep
) -> LanguageOut:
    await services.set_setting(session, hub, i18n.SETTING, body.language, USER)
    await load_language(session, request.app.state.settings.data_dir)
    return LanguageOut(language=body.language)


# Event log (audit, undo, replay) -----------------------------------------------------


@router.get("/events-log")
async def list_event_log(
    session: Session,
    after_seq: int | None = None,
    before_seq: int | None = None,
    object_type: str | None = None,
    actor: str | None = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> list[EventLogOut]:
    """Newest first; `before_seq` pages back (pass the last seq you got). With
    `after_seq`, oldest first from there: a client replays what it missed (durable event
    bus). `actor`: user, system, agent (any agent) or an exact agent:<name>."""
    query = select(EventLog).limit(limit)
    if object_type is not None:
        query = query.where(EventLog.object_type == object_type)
    if actor == "agent":
        query = query.where(EventLog.actor.startswith("agent:"))
    elif actor is not None:
        query = query.where(EventLog.actor == actor)
    if before_seq is not None:
        query = query.where(EventLog.seq < before_seq)
    if after_seq is None:
        query = query.order_by(EventLog.seq.desc())
    else:
        query = query.where(EventLog.seq > after_seq).order_by(EventLog.seq)
    return [EventLogOut.model_validate(r) for r in await session.scalars(query)]


@router.post("/events-log/{entry_id}/undo")
async def undo_event(entry_id: str, request: Request, session: Session, hub: HubDep) -> EventLogOut:
    """Reverts the entry; returns it with `undone_at` set."""
    entry = EventLogOut.model_validate(await services.undo(session, hub, entry_id, USER))
    if (entry.object_type, entry.object_id) == ("app_setting", i18n.SETTING):
        await load_language(session, request.app.state.settings.data_dir)
    return entry


# Jobs --------------------------------------------------------------------------------


@router.get("/jobs")
async def list_jobs(
    supervisor: Supervisor, status: JobStatus | None = None, kind: str | None = None
) -> list[JobOut]:
    """Running and recent jobs, newest first, with their latest log lines."""
    return [JobOut.model_validate(j) for j in supervisor.list(status, kind)]


@router.post("/jobs/{job_id}/cancel", status_code=202)
async def cancel_job(job_id: str, supervisor: Supervisor) -> JobOut:
    job = supervisor.get(job_id)
    if job is None:
        raise HTTPException(404, "job not found")
    if not supervisor.cancel(job_id):
        raise HTTPException(409, "job is not running")
    return JobOut.model_validate(job)
