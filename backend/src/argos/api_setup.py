"""First-run setup: whether it is done, importing v0.3's connections, and removing the
deadlines v0.3 pushed that this version has pushed again."""

import asyncio
from typing import Annotated
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Request
from sqlalchemy import select

from argos import caldav_sync, legacy, services
from argos.api import SETUP_DONE, USER, HubDep, Session
from argos.api_agents import Secrets
from argos.connectors import ConnectorError, Connectors, secret_key
from argos.i18n import t
from argos.keychain import provider_key
from argos.models import ModelProvider, SourceLink, utcnow
from argos.providers import locality
from argos.schemas import (
    DeadlineDelete,
    DeadlineDeleted,
    DeadlineOut,
    ImportIn,
    ImportOut,
    ImportResult,
    LegacyCalendar,
    LegacyLms,
    LegacyOut,
    LegacyProvider,
    SetupIn,
    SetupOut,
)

router = APIRouter(prefix="/api/v1/setup")


def _connectors(request: Request) -> Connectors:
    return request.app.state.connectors


ConnectorsDep = Annotated[Connectors, Depends(_connectors)]


async def _legacy(request: Request) -> legacy.Legacy | None:
    path = request.app.state.settings.data_dir / "argos.db"
    return await asyncio.to_thread(legacy.read, path)


def _legacy_out(old: legacy.Legacy | None) -> LegacyOut | None:
    if old is None:
        return None
    return LegacyOut(
        calendar=LegacyCalendar(username=old.caldav_username) if old.caldav_username else None,
        lms=LegacyLms(url=old.lms_url, user=old.lms_user) if old.lms_url else None,
        providers=[
            LegacyProvider(id=p.id, name=p.name, kind=p.kind, model_id=p.model_id)  # pyright: ignore[reportArgumentType]
            for p in old.providers
        ],
    )


@router.get("")
async def get_setup(request: Request, session: Session) -> SetupOut:
    done = bool(await services.get_setting(session, SETUP_DONE, False))
    return SetupOut(done=done, legacy=_legacy_out(await _legacy(request)))


@router.put("")
async def put_setup(body: SetupIn, request: Request, session: Session, hub: HubDep) -> SetupOut:
    await services.set_setting(session, hub, SETUP_DONE, body.done, USER)
    return await get_setup(request, session)


async def _import_connector(
    request: Request,
    session: Session,
    connectors: Connectors,
    key: str,
    label: str,
    service: str,
    account: str,
    settings: dict[str, object],
) -> ImportResult:
    """Saved switched off: the user turns it on in the next step."""

    def result(ok: bool, message: str) -> ImportResult:
        return ImportResult(item=key, label=label, ok=ok, message=message)

    if await connectors.secrets.get(secret_key(key)):
        return result(
            False,
            t("이미 연결 정보가 있어 그대로 뒀어요", "Already set up, so nothing was changed"),
        )
    secret = await request.app.state.legacy_keys.get(service, account)
    if not secret:
        return result(
            False,
            t(
                "키체인에서 암호를 읽지 못했어요. 직접 입력해 주세요",
                "Couldn't read the password from the keychain. Enter it yourself.",
            ),
        )
    async with connectors.lock:
        await connectors.save(
            session,
            key,
            enabled=None,
            interval_minutes=None,
            settings=settings,
            secret=secret,
            actor_name=USER,
        )
    return result(True, t("가져왔어요", "Imported"))


@router.post("/import")
async def import_legacy(
    body: ImportIn,
    request: Request,
    session: Session,
    hub: HubDep,
    secrets: Secrets,
    connectors: ConnectorsDep,
) -> ImportOut:
    old = await _legacy(request)
    if old is None:
        raise services.InvalidError("no v0.3 database", "legacy_missing")
    results: list[ImportResult] = []
    if body.calendar and old.caldav_username:
        settings: dict[str, object] = {
            "username": old.caldav_username,
            "split_spaces": old.split_spaces,
            "push_tasks": old.push_tasks,
        }
        results.append(
            await _import_connector(
                request,
                session,
                connectors,
                caldav_sync.KEY,
                t("iCloud 캘린더", "iCloud Calendar"),
                legacy.CALDAV_SERVICE,
                old.caldav_username,
                settings,
            )
        )
    if body.lms and old.lms_url:
        results.append(
            await _import_connector(
                request,
                session,
                connectors,
                "canvas",
                t("학교 LMS", "School LMS"),
                legacy.LMS_SERVICE,
                old.lms_url,
                {"url": old.lms_url},
            )
        )
    by_id = {p.id: p for p in old.providers}
    names = set(await session.scalars(select(ModelProvider.name)))
    for wanted in body.providers:
        if (found := by_id.get(wanted.id)) is None:
            continue
        item = f"provider:{found.id}"
        if found.name in names:
            message = t("같은 이름의 연결이 있어요", "There's already a connection with this name")
            results.append(ImportResult(item=item, label=found.name, ok=False, message=message))
            continue
        data = {
            "name": found.name,
            "kind": found.kind,
            "base_url": found.base_url,
            "model_id": wanted.model_id,
            "locality": locality(found.kind, found.base_url),
        }
        provider = await services.create(session, hub, ModelProvider, data, USER)
        names.add(found.name)
        message = t("가져왔어요", "Imported")
        if found.has_key:
            key = await request.app.state.legacy_keys.get(legacy.PROVIDER_SERVICE, found.id)
            if key:
                await secrets.set(provider_key(provider.id), key)
            else:
                message = t(
                    "가져왔지만 API 키는 다시 입력해 주세요",
                    "Imported, but enter its API key again",
                )
        results.append(ImportResult(item=item, label=found.name, ok=True, message=message))
    return ImportOut(results=results)


# Deadlines v0.3 pushed ----------------------------------------------------------------


async def _pushed_again(session: Session, old: legacy.Legacy) -> list[legacy.OldDeadline]:
    """Old deadlines whose assignment this version also has in the calendar."""
    links = list(await session.scalars(select(SourceLink).where(SourceLink.object_type == "task")))
    in_calendar = {x.object_id for x in links if x.source == caldav_sync.SOURCE}
    again = {
        legacy.lms_key(
            old.lms_account,
            "assignment",
            x.container or "",
            x.external_id.removeprefix("assignment:"),
        )
        for x in links
        if x.source == "canvas" and x.object_id in in_calendar
    }
    return [d for d in old.deadlines if d.lms_id in again]


async def _old_duplicates(
    request: Request, session: Session, connectors: Connectors
) -> tuple[caldav_sync.CalendarServer | None, list[tuple[legacy.OldDeadline, str | None]]]:
    """(server, [(deadline, its ETag now)]) for those still in the calendar. The caller
    closes the server."""
    old = await _legacy(request)
    candidates = await _pushed_again(session, old) if old else []
    if not candidates:
        return None, []
    module = connectors.module(caldav_sync.KEY)
    assert isinstance(module, caldav_sync.CalDAVConnector)
    config = await connectors.config(session, caldav_sync.KEY)
    password = await connectors.secrets.get(secret_key(caldav_sync.KEY))
    if not password or not config.get("username"):
        return None, []
    settings = connectors.settings
    server = module.server_factory(
        config.get("server_url") or settings.caldav_url, config["username"], password
    )
    now, tz = utcnow(), ZoneInfo(settings.timezone)
    wanted = {d.href: d for d in candidates}
    found: list[tuple[legacy.OldDeadline, str | None]] = []
    try:
        for url in {d.calendar_url for d in candidates}:
            start, end = now - caldav_sync.PAST, now + caldav_sync.FUTURE
            for item in await server.items(url, start, end):
                deadline = wanted.get(item.href)
                parsed = caldav_sync.parse(item.ics, tz) if deadline else None
                if deadline and parsed and parsed[0] == deadline.uid:  # still that entry
                    found.append((deadline, item.etag))
    except ConnectorError as exc:
        await _close(server)
        raise services.InvalidError(str(exc), "calendar_unreachable") from None
    return server, sorted(found, key=lambda pair: pair[0].title)


async def _close(server: caldav_sync.CalendarServer | None) -> None:
    if server is not None:
        await server.aclose()


@router.get("/duplicates")
async def list_duplicates(
    request: Request, session: Session, connectors: ConnectorsDep
) -> list[DeadlineOut]:
    server, found = await _old_duplicates(request, session, connectors)
    await _close(server)
    return [
        DeadlineOut(href=d.href, title=d.title, due_at=d.due_at, calendar=d.calendar)
        for d, _ in found
    ]


@router.post("/duplicates/delete")
async def delete_duplicates(
    body: DeadlineDelete,
    request: Request,
    session: Session,
    hub: HubDep,
    connectors: ConnectorsDep,
) -> DeadlineDeleted:
    """Deletes from the calendar, only entries the list above would show, in a calendar that
    is still v0.3's or Argos's own."""
    server, found = await _old_duplicates(request, session, connectors)
    chosen = [(d, etag) for d, etag in found if d.href in body.hrefs]
    deleted = 0
    try:
        if server is not None and chosen:
            tz = ZoneInfo(connectors.settings.timezone)
            gate = caldav_sync.Gate(session, hub, server, now=utcnow(), tz=tz)
            gate.calendars = await server.calendars()
            theirs = {(d.calendar_url, d.calendar) for d, _ in chosen}
            config = await connectors.config(session, caldav_sync.KEY)
            name = config.get("calendar_name") or "Argos"
            gate.owned = await caldav_sync.may_write(session, gate.calendars, name) | {
                c.url for c in gate.calendars if (c.url, c.name) in theirs
            }
            for d, etag in chosen:
                try:
                    await gate.delete_there(d.calendar_url, d.href, d.uid, etag)
                    deleted += 1
                except caldav_sync.Unproven:
                    pass
    except ConnectorError as exc:
        raise services.InvalidError(str(exc), "calendar_unreachable") from None
    finally:
        await _close(server)
    return DeadlineDeleted(deleted=deleted, kept=len(chosen) - deleted)
