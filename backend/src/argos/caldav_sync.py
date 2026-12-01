"""Two-way sync with iCloud calendars over CalDAV (PLAN Phase 7b).

Every calendar is read into Argos events; Argos writes only to its own calendars —
"Argos" and, split by area, "Argos · <area>" (Phase 18) — where events made in Argos
are created, changed and deleted. Each synced event has a
`source_link` holding the remote href, ETag and a hash of the remote fields, so a sync
can tell what changed on which side since the last one:

- remote changed only → the Argos event takes the calendar's version
- Argos changed only (Argos calendar) → the calendar resource is replaced
- both → nothing is merged; the remote version is kept on the link as a conflict until
  the user picks a side
- gone remotely → the Argos event is deleted; deleted in Argos → the resource is deleted

Syncing twice with no changes in between writes nothing (idempotent).

The CalDAV client only speaks the few requests this needs (PROPFIND, REPORT, PUT,
DELETE, MKCALENDAR). Credentials live in the macOS Keychain; they never reach logs,
errors or WebSocket events."""

# icalendar types its property values as Unknown; the rest of this module is strict.
# pyright: reportUnknownMemberType=false, reportUnknownVariableType=false, reportUnknownArgumentType=false

import asyncio
import hashlib
import json
import logging
import re
import uuid
import xml.etree.ElementTree as ET
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any, Protocol
from urllib.parse import urljoin
from zoneinfo import ZoneInfo

import httpx2
import keyring
from icalendar import Calendar, vRecur
from icalendar import Event as VEvent
from icalendar.error import IncompleteComponent, InvalidCalendar
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from argos import ics, local_mlx, providers, services
from argos.classifier import Classifier, ClassifyContext
from argos.config import Settings
from argos.models import (
    Area,
    Channel,
    ChannelKind,
    Event,
    SourceLink,
    Task,
    TaskStatus,
    utcnow,
)

log = logging.getLogger(__name__)

SOURCE = "icloud"
ACTOR = "sync:icloud"
PAST = timedelta(days=90)  # sync window, like the ICS feed
FUTURE = timedelta(days=365)

# --- CalDAV client ------------------------------------------------------------------


class CalDAVError(Exception):
    """Safe to show: never carries credentials or response bodies."""


class AuthError(CalDAVError):
    pass


class PreconditionFailed(CalDAVError):
    """The resource changed since its ETag was read."""


@dataclass(frozen=True)
class RemoteCalendar:
    url: str
    name: str


@dataclass(frozen=True)
class RemoteItem:
    href: str
    etag: str | None
    ics: bytes


class CalendarServer(Protocol):
    async def calendars(self) -> list[RemoteCalendar]: ...
    async def create_calendar(self, name: str) -> RemoteCalendar: ...
    async def items(
        self, calendar_url: str, start: datetime, end: datetime
    ) -> list[RemoteItem]: ...
    async def put(
        self, calendar_url: str, uid: str, ics: bytes, href: str | None, etag: str | None
    ) -> tuple[str, str | None]: ...
    async def delete(self, href: str, etag: str | None) -> None: ...
    async def rename(self, url: str, name: str) -> None: ...


NS = {"d": "DAV:", "c": "urn:ietf:params:xml:ns:caldav"}


def _xml(body: str) -> bytes:
    return f'<?xml version="1.0" encoding="utf-8"?>{body}'.encode()


def _escape(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _utc_stamp(value: datetime) -> str:
    return value.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")


class CalDAVClient:
    """iCloud (or any CalDAV server) with HTTP basic auth and an app-specific password."""

    def __init__(
        self,
        base_url: str,
        username: str,
        password: str,
        transport: httpx2.AsyncBaseTransport | None = None,
    ) -> None:
        self._base = base_url
        self._http = httpx2.AsyncClient(
            auth=httpx2.BasicAuth(username, password),
            follow_redirects=True,
            timeout=30,
            transport=transport,
            headers={"User-Agent": "Argos"},
        )
        self._home: str | None = None

    async def aclose(self) -> None:
        await self._http.aclose()

    async def _send(
        self,
        method: str,
        url: str,
        body: bytes | None = None,
        headers: dict[str, str] | None = None,
    ) -> httpx2.Response:
        try:
            response = await self._http.request(method, url, content=body, headers=headers or {})
        except httpx2.HTTPError as exc:
            raise CalDAVError(f"iCloud에 연결하지 못했어요 ({type(exc).__name__})") from None
        if response.status_code == 401:
            raise AuthError("애플 ID나 앱 전용 암호가 맞지 않아요")
        if response.status_code == 412:
            raise PreconditionFailed("캘린더에서 그사이 바뀌었어요")
        if response.status_code >= 400 and not (method == "DELETE" and response.status_code == 404):
            raise CalDAVError(f"iCloud가 요청을 거절했어요 ({method} {response.status_code})")
        return response

    async def _propfind(self, url: str, props: str, depth: str) -> tuple[ET.Element, str]:
        body = _xml(
            f'<d:propfind xmlns:d="DAV:" xmlns:c="{NS["c"]}"><d:prop>{props}</d:prop></d:propfind>'
        )
        headers = {"Depth": depth, "Content-Type": "application/xml; charset=utf-8"}
        response = await self._send("PROPFIND", url, body, headers)
        return ET.fromstring(response.content), str(response.url)

    async def _calendar_home(self) -> str:
        if self._home is None:
            root, where = await self._propfind(self._base, "<d:current-user-principal/>", "0")
            href = root.findtext(".//d:current-user-principal/d:href", namespaces=NS)
            if not href:
                raise CalDAVError("CalDAV 사용자 정보를 찾지 못했어요")
            principal = urljoin(where, href)
            root, where = await self._propfind(principal, "<c:calendar-home-set/>", "0")
            home = root.findtext(".//c:calendar-home-set/d:href", namespaces=NS)
            if not home:
                raise CalDAVError("캘린더 목록 위치를 찾지 못했어요")
            self._home = urljoin(where, home)
        return self._home

    async def calendars(self) -> list[RemoteCalendar]:
        home = await self._calendar_home()
        props = "<d:resourcetype/><d:displayname/><c:supported-calendar-component-set/>"
        root, where = await self._propfind(home, props, "1")
        found: list[RemoteCalendar] = []
        for resp in root.findall("d:response", NS):
            href = resp.findtext("d:href", namespaces=NS)
            prop = resp.find(".//d:prop", NS)
            if not href or prop is None or prop.find("d:resourcetype/c:calendar", NS) is None:
                continue
            components = [c.get("name") for c in prop.findall(".//c:comp", NS)]
            if components and "VEVENT" not in components:
                continue  # reminders lists
            name = prop.findtext("d:displayname", namespaces=NS) or href.rstrip("/").split("/")[-1]
            found.append(RemoteCalendar(urljoin(where, href), name))
        return found

    async def create_calendar(self, name: str) -> RemoteCalendar:
        url = urljoin(await self._calendar_home(), f"{uuid.uuid4()}/")
        escaped = _escape(name)
        body = _xml(
            f'<c:mkcalendar xmlns:d="DAV:" xmlns:c="{NS["c"]}"><d:set><d:prop>'
            f"<d:displayname>{escaped}</d:displayname>"
            '<c:supported-calendar-component-set><c:comp name="VEVENT"/>'
            "</c:supported-calendar-component-set></d:prop></d:set></c:mkcalendar>"
        )
        await self._send(
            "MKCALENDAR", url, body, {"Content-Type": "application/xml; charset=utf-8"}
        )
        return RemoteCalendar(url, name)

    async def items(self, calendar_url: str, start: datetime, end: datetime) -> list[RemoteItem]:
        body = _xml(
            f'<c:calendar-query xmlns:d="DAV:" xmlns:c="{NS["c"]}">'
            "<d:prop><d:getetag/><c:calendar-data/></d:prop>"
            '<c:filter><c:comp-filter name="VCALENDAR"><c:comp-filter name="VEVENT">'
            f'<c:time-range start="{_utc_stamp(start)}" end="{_utc_stamp(end)}"/>'
            "</c:comp-filter></c:comp-filter></c:filter></c:calendar-query>"
        )
        headers = {"Depth": "1", "Content-Type": "application/xml; charset=utf-8"}
        response = await self._send("REPORT", calendar_url, body, headers)
        root = ET.fromstring(response.content)
        found: list[RemoteItem] = []
        for resp in root.findall("d:response", NS):
            href = resp.findtext("d:href", namespaces=NS)
            data = resp.findtext(".//c:calendar-data", namespaces=NS)
            if not href or not data:
                continue
            etag = resp.findtext(".//d:getetag", namespaces=NS)
            found.append(RemoteItem(urljoin(str(response.url), href), etag, data.encode()))
        return found

    async def put(
        self, calendar_url: str, uid: str, ics: bytes, href: str | None, etag: str | None
    ) -> tuple[str, str | None]:
        target = href or urljoin(calendar_url, f"{uuid.uuid5(uuid.NAMESPACE_URL, uid)}.ics")
        headers = {"Content-Type": "text/calendar; charset=utf-8"}
        if etag:
            headers["If-Match"] = etag
        elif href is None:
            headers["If-None-Match"] = "*"  # never overwrite something we did not make
        response = await self._send("PUT", target, ics, headers)
        return target, response.headers.get("ETag")

    async def delete(self, href: str, etag: str | None) -> None:
        await self._send("DELETE", href, None, {"If-Match": etag} if etag else None)

    async def rename(self, url: str, name: str) -> None:
        body = _xml(
            '<d:propertyupdate xmlns:d="DAV:"><d:set><d:prop>'
            f"<d:displayname>{_escape(name)}</d:displayname>"
            "</d:prop></d:set></d:propertyupdate>"
        )
        await self._send("PROPPATCH", url, body, {"Content-Type": "application/xml; charset=utf-8"})


# --- iCalendar <-> event fields --------------------------------------------------------


@dataclass
class Fields:
    """The event fields a calendar resource carries (stored on conflicts as JSON)."""

    title: str
    starts_at: datetime | None = None
    ends_at: datetime | None = None
    start_date: date | None = None
    end_date: date | None = None
    location: str | None = None
    rrule: str | None = None
    exdates: list[str] | None = None  # cancelled or moved occurrences of a series

    def digest(self) -> str:
        return hashlib.sha256(json.dumps(self.to_json(), sort_keys=True).encode()).hexdigest()

    def to_json(self) -> dict[str, Any]:
        data = {k: v.isoformat() if isinstance(v, date) else v for k, v in asdict(self).items()}
        if not data["exdates"]:
            del data["exdates"]  # hashes of events without any stay as they were
        return data

    @staticmethod
    def from_json(data: dict[str, Any]) -> "Fields":
        def when(key: str) -> datetime | None:
            return datetime.fromisoformat(data[key]) if data.get(key) else None

        def day(key: str) -> date | None:
            return date.fromisoformat(data[key]) if data.get(key) else None

        return Fields(
            title=data["title"],
            starts_at=when("starts_at"),
            ends_at=when("ends_at"),
            start_date=day("start_date"),
            end_date=day("end_date"),
            location=data.get("location"),
            rrule=data.get("rrule"),
            exdates=data.get("exdates"),
        )

    @staticmethod
    def of(event: Event) -> "Fields":
        return Fields(
            title=event.title,
            starts_at=event.starts_at,
            ends_at=event.ends_at,
            start_date=event.start_date,
            end_date=event.end_date,
            location=event.location,
            rrule=event.rrule,
            exdates=event.exdates or None,
        )


def _moment(value: date | datetime, tz: ZoneInfo) -> datetime:
    if isinstance(value, datetime):
        # Floating times (no TZID) are wall-clock times in the user's zone.
        return (value if value.tzinfo else value.replace(tzinfo=tz)).astimezone(UTC)
    return datetime(value.year, value.month, value.day, tzinfo=tz).astimezone(UTC)


def _text(value: bytes | str) -> str:
    return value.decode() if isinstance(value, bytes) else value


def parse(ics: bytes, tz: ZoneInfo) -> tuple[str, Fields] | None:
    """UID and fields of the resource's main VEVENT. Changed single occurrences of a
    series (RECURRENCE-ID) are skipped: recurring events are read-only for now."""
    try:
        cal = Calendar.from_ical(ics)
    except ValueError:
        return None
    # Changed occurrences are not read, but their original slots are no longer the
    # series' (nor are cancelled ones): no phantom occurrence there.
    moved = [_dt(item.get("RECURRENCE-ID")) for item in cal.events if "RECURRENCE-ID" in item]
    for item in cal.events:
        if "RECURRENCE-ID" in item:
            continue
        try:
            start = item.DTSTART
            end = item.end  # from DTEND or DURATION; all-day defaults to the next day
        except (IncompleteComponent, InvalidCalendar):
            end = None
            start = item.get("DTSTART") and item.DTSTART
        if start is None:
            continue
        fields = Fields(
            title=str(item.get("SUMMARY", "")).strip() or "(제목 없음)",
            location=str(item["LOCATION"]) if item.get("LOCATION") else None,
            rrule=_text(item["RRULE"].to_ical()) if "RRULE" in item else None,
        )
        if isinstance(start, datetime):
            fields.starts_at = _moment(start, tz)
            fields.ends_at = _moment(end, tz) if isinstance(end, datetime) else None
        else:
            fields.start_date = start
            fields.end_date = (
                end if isinstance(end, date) and end > start else start + timedelta(days=1)
            )
        if fields.rrule:
            skipped = {_occurrence_key(v, tz) for v in [*_exdates(item), *moved] if v}
            fields.exdates = sorted(skipped) or None
        return str(item.get("UID", "")), fields
    return None


def description(ics: bytes) -> str | None:
    """DESCRIPTION of the resource's main VEVENT: not synced, only read to pick the
    channel of an event seen for the first time."""
    try:
        cal = Calendar.from_ical(ics)
    except ValueError:
        return None
    for item in cal.events:
        if "RECURRENCE-ID" not in item:
            text = str(item.get("DESCRIPTION", "")).strip()
            return text or None
    return None


def render(uid: str, fields: Fields, now: datetime) -> bytes:
    cal = Calendar()
    cal.add("prodid", "-//Argos//Argos//KO")
    cal.add("version", "2.0")
    item = VEvent()
    item.add("uid", uid)
    item.add("dtstamp", now)
    item.add("summary", fields.title)
    if fields.start_date is not None:
        item.add("dtstart", fields.start_date)
        item.add("dtend", fields.end_date or fields.start_date + timedelta(days=1))
    else:
        item.add("dtstart", fields.starts_at)
        if fields.ends_at is not None:
            item.add("dtend", fields.ends_at)
    if fields.location:
        item.add("location", fields.location)
    if fields.rrule:
        item.add("rrule", vRecur.from_ical(fields.rrule))
        for value in fields.exdates or ():
            item.add("exdate", _from_key(value))
    cal.add_component(item)
    return cal.to_ical()


def _dt(prop: Any) -> date | datetime | None:
    """The date or time an iCalendar date property holds (a period or garbage: None)."""
    value = getattr(prop, "dt", None)
    return value if isinstance(value, date) else None


def _exdates(item: VEvent) -> list[date | datetime | None]:
    """EXDATE values of a VEVENT (one property or several, each with one or more)."""
    raw: Any = item.get("EXDATE")
    if raw is None:
        return []
    return [_dt(d) for prop in (raw if isinstance(raw, list) else [raw]) for d in prop.dts]


def _occurrence_key(value: date | datetime, tz: ZoneInfo) -> str:
    """How `Event.exdates` names an occurrence: a date, or a UTC time."""
    if isinstance(value, datetime):
        return _moment(value, tz).isoformat()
    return value.isoformat()


def _from_key(value: str) -> date | datetime:
    return datetime.fromisoformat(value) if "T" in value else date.fromisoformat(value)


DEADLINE_UID = re.compile(r"task-(.+)@argos")


def render_deadline(task: Task, channel: str | None, now: datetime) -> bytes:
    cal = Calendar()
    cal.add("prodid", "-//Argos//Argos//KO")
    cal.add("version", "2.0")
    cal.add_component(ics.deadline_event(task, channel, now))
    return cal.to_ical()


def deadline_digest(task: Task, channel: str | None) -> str:
    """What a pushed deadline shows; a change means the resource must be rewritten."""
    data = {
        "title": task.title,
        "due_at": task.due_at.isoformat() if task.due_at else None,
        "description": task.description,
        "channel": channel,
    }
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


# --- sync -------------------------------------------------------------------------------


@dataclass
class SyncResult:
    calendars: list[RemoteCalendar] = field(default_factory=list)
    owned: list[str] = field(default_factory=list)  # URLs of the calendars Argos writes
    created: int = 0  # new in Argos
    updated: int = 0  # changed in Argos from the calendar
    pushed: int = 0  # written to an Argos calendar
    deleted: int = 0  # removed on either side
    conflicts: int = 0
    failed: int = 0  # deadlines that could not be written; tried again next sync


PUSH_TASKS = "calendar_push_tasks"
SPLIT_AREAS = "calendar_split_areas"
CALENDAR_AREAS = "calendar_areas"  # {area id: url} of the area calendars Argos made


@dataclass
class Options:
    push_tasks: bool = True  # kanban deadlines go to the calendar (Phase 18)
    split_areas: bool = True  # one "<Argos> · <area>" calendar per area


async def options(session: AsyncSession) -> Options:
    push = await services.get_setting(session, PUSH_TASKS)
    split = await services.get_setting(session, SPLIT_AREAS)
    return Options(push_tasks=push is not False, split_areas=split is not False)


class Targets:
    """The calendars Argos writes to: the Argos calendar and, split by area, one
    "<Argos> · <area>" calendar per area, made the first time something goes there.
    An area calendar is remembered by URL, so renaming the area renames it."""

    def __init__(
        self,
        session: AsyncSession,
        server: CalendarServer,
        base: RemoteCalendar,
        calendars: list[RemoteCalendar],
        *,
        split: bool,
        remembered: dict[str, str],
    ) -> None:
        self._session = session
        self._server = server
        self.base = base
        self.calendars = calendars
        self._split = split
        self._remembered = remembered
        self._areas: dict[str, RemoteCalendar] = {}
        self._channel_areas: dict[str, str | None] = {}

    @property
    def owned(self) -> set[str]:
        return {self.base.url, *self._remembered.values()}

    async def for_channel(self, channel_id: str) -> RemoteCalendar:
        if not self._split:
            return self.base
        if channel_id not in self._channel_areas:
            channel = await self._session.get(Channel, channel_id)
            self._channel_areas[channel_id] = channel.area_id if channel else None
        area_id = self._channel_areas[channel_id]
        if area_id is None:
            return self.base
        if area_id not in self._areas:
            area = await self._session.get(Area, area_id)
            if area is None:
                return self.base
            self._areas[area_id] = await self._area_calendar(area)
        return self._areas[area_id]

    async def _area_calendar(self, area: Area) -> RemoteCalendar:
        name = f"{self.base.name} · {area.name}"
        cal = next((c for c in self.calendars if c.url == self._remembered.get(area.id)), None)
        if cal is not None and cal.name != name:
            try:
                await self._server.rename(cal.url, name)
            except AuthError:
                raise
            except CalDAVError:
                log.warning("could not rename calendar to %r; trying again next sync", name)
            else:
                renamed = RemoteCalendar(cal.url, name)
                self.calendars[:] = [renamed if c.url == cal.url else c for c in self.calendars]
                cal = renamed
        if cal is None:
            cal = next((c for c in self.calendars if c.name == name), None)
        if cal is None:
            cal = await self._server.create_calendar(name)
            self.calendars.append(cal)
        if self._remembered.get(area.id) != cal.url:
            self._remembered[area.id] = cal.url
            await services.set_setting_quietly(
                self._session, CALENDAR_AREAS, dict(self._remembered)
            )
        return cal


def _in_window(event: Event, start: datetime, end: datetime) -> bool:
    if event.rrule:
        return True
    if event.start_date is not None:
        return (
            event.start_date <= end.date() and (event.end_date or event.start_date) >= start.date()
        )
    begin = event.starts_at
    finish = event.ends_at or begin
    return begin is not None and finish is not None and begin < end and finish >= start


async def _link_for(session: AsyncSession, href: str) -> SourceLink | None:
    return await session.scalar(
        select(SourceLink).where(SourceLink.source == SOURCE, SourceLink.external_id == href)
    )


async def sync(
    session: AsyncSession,
    server: CalendarServer,
    *,
    write_calendar: str,
    channel_for: Callable[[str, Fields, str | None], Awaitable[str]],
    now: datetime,
    tz: ZoneInfo,
    language: str = "ko",
) -> SyncResult:
    result = SyncResult()
    calendars = await server.calendars()
    target = next((c for c in calendars if c.name == write_calendar), None)
    if target is None:
        target = await server.create_calendar(write_calendar)
        calendars.append(target)
    result.calendars = calendars
    opts = await options(session)
    remembered: dict[str, str] = dict(await services.get_setting(session, CALENDAR_AREAS) or {})
    targets = Targets(
        session, server, target, calendars, split=opts.split_areas, remembered=remembered
    )
    # Ours to write: the Argos and remembered calendars, any named like an area's
    # (remembered ones can be lost, e.g. a restored backup) and any we wrote to.
    area_names = {
        f"{target.name} · {name}" for name in (await session.scalars(select(Area.name))).all()
    }
    written = await session.scalars(
        select(SourceLink.container).where(
            SourceLink.source == SOURCE, SourceLink.read_only.is_(False)
        )
    )
    owned = (
        targets.owned
        | {c.url for c in calendars if c.name in area_names}
        | {url for url in written.all() if url}
    )
    start, end = now - PAST, now + FUTURE
    seen: set[str] = set()
    deadlines: dict[str, str | None] = {}  # href → ETag of the pushed deadlines listed
    orphans: list[tuple[str, str | None]] = []  # our deadlines whose link is gone

    for cal in list(calendars):
        writable = cal.url in owned
        for item in await server.items(cal.url, start, end):
            seen.add(item.href)
            link = await _link_for(session, item.href)
            if link is not None and link.object_type == "task":
                deadlines[item.href] = item.etag  # even if unreadable: rewritten below
                continue
            parsed = parse(item.ics, tz)
            if parsed is None:
                continue
            uid, remote = parsed
            if link is None and (ours := DEADLINE_UID.fullmatch(uid)):
                # A deadline is never an event. One of this database's tasks whose
                # link was lost is replaced below; another Argos's is left alone.
                if writable and await session.get(Task, ours.group(1)) is not None:
                    orphans.append((item.href, item.etag))
                continue
            if link is None:
                # A channel Argos chose for this calendar event before (by UID) wins over
                # the calendar's default: moving it in Argos never wrote the calendar.
                channel_id = await services.remembered_event_channel(
                    session, SOURCE, uid
                ) or await channel_for(cal.url, remote, description(item.ics))
                await services.remember_event_channel(session, SOURCE, uid, channel_id)
                # Event, link and channel overlay in one commit: a sync stopped halfway
                # never leaves an unlinked event that the next sync would import again.
                await services.create_event(
                    session,
                    channel_id=channel_id,
                    title=remote.title,
                    starts_at=remote.starts_at,
                    ends_at=remote.ends_at,
                    start_date=remote.start_date,
                    end_date=remote.end_date,
                    location=remote.location,
                    rrule=remote.rrule,
                    exdates=remote.exdates,
                    calendar_id=cal.url,
                    actor=ACTOR,
                    link=SourceLink(
                        source=SOURCE,
                        external_id=item.href,
                        container=cal.url,
                        container_name=cal.name,
                        uid=uid,
                        etag=item.etag,
                        content_hash=remote.digest(),
                        read_only=not writable,
                        last_synced_at=now,
                    ),
                )
                result.created += 1
                continue

            link.container_name = cal.name
            event = await session.get(Event, link.object_id)
            if event is None:  # deleted in Argos
                if not link.read_only:
                    await server.delete(item.href, item.etag)
                    result.deleted += 1
                await session.delete(link)
                await session.commit()
                continue
            if link.conflict is not None:
                continue  # waiting for the user
            remote_changed = item.etag != link.etag and remote.digest() != link.content_hash
            local_changed = (
                not link.read_only
                and link.local_updated_at is not None
                and event.updated_at > link.local_updated_at
            )
            if not remote_changed and remote.rrule and remote.exdates != (event.exdates or None):
                # A series linked before Argos kept its cancelled and moved occurrences:
                # its ETag has not changed, so the calendar version is read from what
                # was just listed. Not an Argos-side change, so nothing is pushed for it.
                link.content_hash = remote.digest()
                event = await _apply(
                    session, event, {"exdates": remote.exdates}, link, synced=not local_changed
                )
            if remote_changed and local_changed:
                # Keep the old ETag: the calendar's change stays pending until resolved.
                link.conflict = {"etag": item.etag, "fields": remote.to_json()}
                result.conflicts += 1
            elif remote_changed:
                link.etag, link.content_hash = item.etag, remote.digest()
                event = await _apply(session, event, asdict(remote), link)
                result.updated += 1
            elif local_changed:
                ours = Fields.of(event)
                link.external_id, link.etag = await server.put(
                    cal.url, link.uid, render(link.uid, ours, now), item.href, item.etag
                )
                link.content_hash = ours.digest()
                link.local_updated_at = event.updated_at
                seen.add(link.external_id)
                result.pushed += 1
            else:
                link.etag = item.etag  # e.g. re-saved without changes
            link.last_synced_at = now
            await session.commit()

    await _settle_unseen(session, server, seen, start, end, result)
    await _push_new(session, server, targets, now, start, end, result)
    await _push_tasks(
        session,
        server,
        targets,
        deadlines,
        orphans,
        enabled=opts.push_tasks,
        now=now,
        start=start,
        end=end,
        result=result,
    )
    result.owned = sorted(owned | targets.owned)
    return result


async def _apply(
    session: AsyncSession,
    event: Event,
    fields: dict[str, Any],
    link: SourceLink,
    *,
    synced: bool = True,
) -> Event:
    """Takes the calendar's version of `fields`. The caller sets the link's new state
    first and it is written in the event's commit: a sync stopped between two commits
    would leave the event newer than its link, which the next sync reads as an Argos-side
    change and writes back (a series without its moved occurrences). `synced=False`
    keeps a pending Argos-side change pending."""
    changes = {k: v for k, v in fields.items() if getattr(event, k) != v}
    if not changes:
        if synced:
            link.local_updated_at = event.updated_at
        return event
    stamp = utcnow()  # set here, so the link can hold the same time in the same commit
    if synced:
        link.local_updated_at = stamp
    return await services.update_event(session, event.id, changes | {"updated_at": stamp}, ACTOR)


async def _settle_unseen(
    session: AsyncSession,
    server: CalendarServer,
    seen: set[str],
    start: datetime,
    end: datetime,
    result: SyncResult,
) -> None:
    """Links the calendars did not list: gone remotely, deleted in Argos, or just
    outside the sync window."""
    links = (
        await session.scalars(
            select(SourceLink).where(SourceLink.source == SOURCE, SourceLink.object_type == "event")
        )
    ).all()
    for link in links:
        if link.external_id in seen:
            continue
        event = await session.get(Event, link.object_id)
        if event is None:  # deleted in Argos while outside the window
            if not link.read_only:
                await server.delete(link.external_id, None)
            await session.delete(link)
            result.deleted += 1
        elif _in_window(event, start, end):  # deleted in the calendar
            await session.delete(link)
            await session.commit()
            await services.delete_event(session, event.id, ACTOR)
            result.deleted += 1
            continue
        await session.commit()


async def _push_new(
    session: AsyncSession,
    server: CalendarServer,
    targets: Targets,
    now: datetime,
    start: datetime,
    end: datetime,
    result: SyncResult,
) -> None:
    """Events made in Argos (no link, no source calendar) go to their channel's Argos
    calendar."""
    linked = select(SourceLink.object_id).where(SourceLink.source == SOURCE)
    events = (
        await session.scalars(
            select(Event).where(Event.calendar_id.is_(None), Event.id.not_in(linked))
        )
    ).all()
    for event in events:
        if not _in_window(event, start, end):
            continue
        cal = await targets.for_channel(event.channel_id)
        uid = f"event-{event.id}@argos"
        ours = Fields.of(event)
        href, etag = await server.put(cal.url, uid, render(uid, ours, now), None, None)
        session.add(
            SourceLink(
                object_type="event",
                object_id=event.id,
                source=SOURCE,
                external_id=href,
                container=cal.url,
                container_name=cal.name,
                uid=uid,
                etag=etag,
                content_hash=ours.digest(),
                read_only=False,
                local_updated_at=event.updated_at,
                last_synced_at=now,
            )
        )
        await session.commit()
        result.pushed += 1


async def _push_tasks(
    session: AsyncSession,
    server: CalendarServer,
    targets: Targets,
    deadlines: dict[str, str | None],
    orphans: list[tuple[str, str | None]],
    *,
    enabled: bool,
    now: datetime,
    start: datetime,
    end: datetime,
    result: SyncResult,
) -> None:
    """Kanban deadlines, one way (Phase 18): the kanban is the source, so a deadline
    changed or deleted on the phone is written again, and one whose task is done,
    undated, deleted or out of the window is removed."""
    for href, etag in orphans:
        await server.delete(href, etag)
    wanted: dict[str, Task] = {}
    if enabled:
        tasks = await session.scalars(
            select(Task).where(
                Task.due_at.is_not(None),
                Task.due_at >= start,
                Task.due_at < end,
                Task.status != TaskStatus.DONE,
            )
        )
        wanted = {task.id: task for task in tasks}
    links = {
        link.object_id: link
        for link in (
            await session.scalars(
                select(SourceLink).where(
                    SourceLink.source == SOURCE, SourceLink.object_type == "task"
                )
            )
        ).all()
    }
    names = {c.id: c.name for c in (await session.scalars(select(Channel))).all()}

    for task_id, link in links.items():
        if task_id in wanted:
            continue
        try:
            await server.delete(link.external_id, deadlines.get(link.external_id))
        except AuthError:
            raise
        except CalDAVError:
            result.failed += 1
            continue
        await session.delete(link)
        await session.commit()
        result.deleted += 1

    for task in wanted.values():
        try:
            written = await _push_task(
                session,
                server,
                targets,
                task,
                links.get(task.id),
                deadlines,
                names,
                now,
            )
        except AuthError:
            raise
        except CalDAVError:
            await session.rollback()
            result.failed += 1
            continue
        await session.commit()
        result.pushed += written


async def _push_task(
    session: AsyncSession,
    server: CalendarServer,
    targets: Targets,
    task: Task,
    link: SourceLink | None,
    deadlines: dict[str, str | None],
    names: dict[str, str],
    now: datetime,
) -> bool:
    """Writes one deadline if the calendar does not show it as it is; True if it did."""
    cal = await targets.for_channel(task.channel_id)
    channel = names.get(task.channel_id)
    digest = deadline_digest(task, channel)
    uid = f"task-{task.id}@argos"
    body = render_deadline(task, channel, now)
    if link is None:
        href, etag = await server.put(cal.url, uid, body, None, None)
        session.add(
            SourceLink(
                object_type="task",
                object_id=task.id,
                source=SOURCE,
                external_id=href,
                container=cal.url,
                container_name=cal.name,
                uid=uid,
                etag=etag,
                content_hash=digest,
                read_only=False,
                local_updated_at=task.updated_at,
                last_synced_at=now,
            )
        )
        return True
    listed = link.external_id in deadlines
    if link.container != cal.url:  # the channel moved to another area
        href, etag = await server.put(cal.url, uid, body, None, None)
        if listed:
            await server.delete(link.external_id, deadlines[link.external_id])
    elif not listed:  # deleted, moved away or out of the window on the phone
        # No precondition: whatever is (or is not) at our href is replaced.
        href, etag = await server.put(cal.url, uid, body, link.external_id, None)
    elif digest != link.content_hash or deadlines[link.external_id] != link.etag:
        try:
            href, etag = await server.put(
                cal.url, uid, body, link.external_id, deadlines[link.external_id]
            )
        except PreconditionFailed:  # changed again since it was listed: ours wins
            href, etag = await server.put(cal.url, uid, body, link.external_id, None)
    else:
        return False
    link.external_id, link.etag = href, etag
    link.container, link.container_name = cal.url, cal.name
    link.content_hash = digest
    link.local_updated_at = task.updated_at
    link.last_synced_at = now
    return True


async def resolve(
    session: AsyncSession,
    server: CalendarServer,
    link_id: str,
    keep: str,
    now: datetime,
) -> Event:
    """Ends a conflict: keep="app" writes the Argos version over the calendar's,
    keep="calendar" takes the calendar's version."""
    link = await session.get(SourceLink, link_id)
    if link is None or link.conflict is None:
        raise services.NotFoundError("conflict", link_id)
    event = await session.get(Event, link.object_id)
    if event is None:
        raise services.NotFoundError("event", link.object_id)
    remote = Fields.from_json(link.conflict["fields"])
    remote_etag = link.conflict.get("etag")
    if keep == "calendar":
        link.content_hash = remote.digest()
        link.etag = remote_etag
        link.conflict = None
        link.last_synced_at = now
        event = await _apply(session, event, asdict(remote), link)
    else:
        ours = Fields.of(event)
        link.external_id, link.etag = await server.put(
            link.container, link.uid, render(link.uid, ours, now), link.external_id, remote_etag
        )
        link.content_hash = ours.digest()
    link.local_updated_at = event.updated_at
    link.conflict = None
    link.last_synced_at = now
    await session.commit()
    return event


# --- credentials and the background loop ---------------------------------------------------

KEYCHAIN_SERVICE = "Argos iCloud CalDAV"


class Keychain:
    """App-specific password in the macOS Keychain (user decision), via `keyring`."""

    def get(self, username: str) -> str | None:
        return keyring.get_password(KEYCHAIN_SERVICE, username)

    def set(self, username: str, password: str) -> None:
        # keyring replaces a macOS item by deleting it first. A previously installed
        # app may still read its item but be unable to delete it (Security -25244).
        if self.get(username) != password:
            keyring.set_password(KEYCHAIN_SERVICE, username, password)

    def delete(self, username: str) -> None:
        if self.get(username) is not None:
            keyring.delete_password(KEYCHAIN_SERVICE, username)


ServerFactory = Callable[[Settings, str, str], CalendarServer]


def icloud_server(settings: Settings, username: str, password: str) -> CalendarServer:
    return CalDAVClient(settings.caldav_url, username, password)


@dataclass
class SyncStatus:
    running: bool = False
    last_sync_at: datetime | None = None
    last_error: str | None = None
    last_result: dict[str, int] | None = None


class CalendarSync:
    """Runs sync on a timer and on demand, one at a time."""

    def __init__(
        self,
        sessionmaker: async_sessionmaker[AsyncSession],
        settings: Callable[[], Settings],
        keychain: Keychain,
        server_factory: ServerFactory = icloud_server,
        classifier: Callable[[], Classifier | None] = lambda: None,
    ) -> None:
        self._sessionmaker = sessionmaker
        self._settings = settings
        self.keychain = keychain
        self.server_factory = server_factory
        self.classifier = classifier  # read per run: the model can change in 설정
        self.status = SyncStatus()
        self._lock = asyncio.Lock()
        self._loop: asyncio.Task[None] | None = None
        self.debounce = 3.0  # seconds after an Argos-side change before syncing it
        self._soon: asyncio.TimerHandle | None = None
        self._tasks: set[asyncio.Task[SyncStatus]] = set()
        self._again = False  # nudged while running: run once more when it ends
        self._stopped = False

    def nudge(self) -> None:
        """Something changed in Argos: sync shortly instead of at the next poll, so a
        created or deleted event or deadline reaches the phone in seconds. Bursts
        collapse into one run. A nudge during a run (the sync's own changes, or the
        user's) means one more run afterwards, which finds nothing to do if only the
        sync's changes came in."""
        if self._stopped or self._soon is not None:
            return
        if self.status.running:
            self._again = True
            return

        def fire() -> None:
            self._soon = None
            if self._stopped:
                return
            task = asyncio.create_task(self.run())
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)

        self._soon = asyncio.get_running_loop().call_later(self.debounce, fire)

    async def credentials(self, session: AsyncSession) -> tuple[str, str] | None:
        username = await services.get_setting(session, ICLOUD_USERNAME)
        if not username:
            return None
        password = await asyncio.to_thread(self.keychain.get, username)
        return (username, password) if password else None

    async def run(self) -> SyncStatus:
        if self._stopped:  # shutting down: the database is about to close
            return self.status
        async with self._lock:
            if self._stopped:  # stopped while waiting for the previous run
                return self.status
            self.status.running = True
            try:
                async with self._sessionmaker() as session:
                    creds = await self.credentials(session)
                    if creds is None:
                        return self.status
                    config = self._settings()
                    server = self.server_factory(config, *creds)
                    now = datetime.now(UTC)
                    channels = ImportChannels(session, config, self.classifier(), now)
                    try:
                        result = await sync(
                            session,
                            server,
                            write_calendar=config.caldav_write_calendar,
                            channel_for=channels,
                            now=now,
                            tz=config.zoneinfo,
                            language=config.language,
                        )
                    finally:
                        if isinstance(server, CalDAVClient):
                            await server.aclose()
                    await services.set_setting_quietly(
                        session,
                        ICLOUD_CALENDARS,
                        [
                            {"url": c.url, "name": c.name, "writable": c.url in result.owned}
                            for c in result.calendars
                        ],
                    )
                counts = asdict(result)
                counts.pop("calendars")
                counts.pop("owned")
                self.status.last_result = counts
                self.status.last_error = None
            except CalDAVError as exc:
                self.status.last_error = str(exc)
            except Exception:
                log.exception("calendar sync failed")
                self.status.last_error = "동기화 중 오류가 났어요. 서버 로그를 확인하세요"
            finally:
                self.status.running = False
                self.status.last_sync_at = datetime.now(UTC)
                if self._again:
                    self._again = False
                    self.nudge()
            return self.status

    def start(self) -> None:
        async def loop() -> None:
            while True:
                await self.run()
                await asyncio.sleep(self._settings().caldav_poll_minutes * 60)

        self._loop = asyncio.create_task(loop())

    async def stop(self) -> None:
        """Cancels the poll loop and any nudged run, and waits for them to end: a run
        still inside its session when the engine is disposed fails ("no active
        connection") and can hang shutdown."""
        self._stopped = True
        if self._soon is not None:
            self._soon.cancel()
            self._soon = None
        tasks: list[asyncio.Task[Any]] = list(self._tasks)
        if self._loop is not None:
            tasks.append(self._loop)
            self._loop = None
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


ICLOUD_USERNAME = "icloud_username"
ICLOUD_CALENDARS = "icloud_calendars"
CALENDAR_CHANNELS = "calendar_channels"


async def mapped_channel(session: AsyncSession, calendar_url: str) -> str | None:
    """The channel the user picked for a calendar's events, if it still exists."""
    mapping: dict[str, str] = await services.get_setting(session, CALENDAR_CHANNELS) or {}
    if (chosen := mapping.get(calendar_url)) and await services.channel_exists(session, chosen):
        return chosen
    return None


async def _personal(session: AsyncSession) -> str:
    personal = await services.get_personal_channel(session)
    if personal is None:
        raise CalDAVError("일정을 넣을 #일상 채널이 없어요")
    return personal.id


async def channel_for(session: AsyncSession, calendar_url: str) -> str:
    """Channel for events of a calendar: the user's pick, else #일상."""
    return await mapped_channel(session, calendar_url) or await _personal(session)


CLASSIFY_DESCRIPTION = 500  # characters of an event's notes sent to the classifier
MAX_CLASSIFY_FAILURES = 3  # per sync run, then the rest go to #일상 unasked


class ImportChannels:
    """Channel for a calendar event seen for the first time: the one the user picked for
    its calendar, else the inbox classifier's pick from the event's text, else #일상.

    Only called on import; later syncs never move an event (a move in Argos is kept).
    The classifier is best effort: no model, a low-confidence or unknown pick, or a past
    event (a first sync reads 90 days back) goes to #일상 without asking it, and after
    a timeout or a few failures it is not asked again in this run, so a model that is
    down costs little and never fails the sync."""

    def __init__(
        self,
        session: AsyncSession,
        settings: Settings,
        classifier: Classifier | None,
        now: datetime,
    ) -> None:
        self._session = session
        self._settings = settings
        self._classifier = classifier
        self._now = now
        self._context: ClassifyContext | None = None
        self._ids: dict[str, str] = {}  # channel name → id
        self._failures = 0
        self._notes: bool | None = None  # asked once, the first time an event has notes

    async def __call__(self, calendar_url: str, fields: Fields, notes: str | None) -> str:
        if (chosen := await mapped_channel(self._session, calendar_url)) is not None:
            return chosen
        if (picked := await self._classify(fields, notes)) is not None:
            return picked
        return await _personal(self._session)

    def _ended(self, fields: Fields) -> bool:
        if fields.rrule:
            return False  # a series may still have occurrences ahead
        if fields.end_date is not None:
            return fields.end_date <= self._now.astimezone(self._settings.zoneinfo).date()
        last = fields.ends_at or fields.starts_at
        return last is not None and last < self._now

    async def _classify(self, fields: Fields, notes: str | None) -> str | None:
        if self._classifier is None or self._ended(fields):
            return None
        context = await self._classify_context()
        if notes and self._notes is None:
            self._notes = await notes_stay_local(self._settings)
        text = event_text(fields, notes if self._notes else None, context.tz)
        try:
            # In this task, not a new one: a timeout cancels the request and waits for
            # it to end, so nothing keeps running after the sync.
            async with asyncio.timeout(self._settings.classifier_timeout):
                suggestion = await self._classifier.classify(text, context)
        except Exception as exc:  # never fails the sync; #일상 instead
            log.warning("calendar event not classified (%s); using #일상", type(exc).__name__)
            self._failures += 1
            if isinstance(exc, TimeoutError) or self._failures >= MAX_CLASSIFY_FAILURES:
                self._classifier = None  # down or too slow: not asked again this run
            return None
        if suggestion.confidence < self._settings.classifier_threshold:
            return None
        picked = self._ids.get(suggestion.channel_hint or "")
        # Deleted while the model was thinking: #일상 rather than a failed sync.
        if picked is None or not await services.channel_exists(self._session, picked):
            return None
        return picked

    async def _classify_context(self) -> ClassifyContext:
        if self._context is None:
            rows = (
                await self._session.execute(
                    select(Channel.id, Channel.name, Channel.kind)
                    .where(Channel.kind.not_in([ChannelKind.SYSTEM, ChannelKind.DM]))
                    .order_by(Channel.name)
                )
            ).all()
            for channel_id, name, _ in rows:
                self._ids.setdefault(name, channel_id)
            personal = await services.get_personal_channel(self._session)
            self._context = ClassifyContext(
                now=self._now,
                tz=self._settings.zoneinfo,
                channel_name=None,
                channel_kind=None,
                channel_names=[name for _, name, _ in rows],
                personal_channel=personal.name if personal else None,
                channel_kinds={name: str(kind) for _, name, kind in rows},
                language=self._settings.language,
            )
        return self._context


async def notes_stay_local(settings: Settings) -> bool:
    """An event's notes (DESCRIPTION) are private, unlike its title, time and place: they
    go only to an Ollama classifier whose models run on this Mac. Hermes forwards to its
    own model; a provider on the network or in the cloud (or marked so) is not this Mac;
    and a local Ollama still sends a cloud model (`*:cloud`, `*-cloud`, or a copy under
    another name: Ollama's `remote_host`) to ollama.com. Any doubt: no notes. An in-app
    MLX model (local_mlx.py) runs inside Argos itself, so it always stays on this Mac."""
    if settings.classifier_provider == "mlx":
        return settings.classifier_model in local_mlx.MLX_MODELS
    if settings.classifier_provider != "ollama":
        return False
    try:
        p = providers.classifier_provider(settings)
        if p.locality != "device":
            return False
        for model in {settings.classifier_model, settings.classifier_title_model} - {""}:
            if providers.cloud_model_name(model) or await providers.remote_host(p, model):
                return False
    except Exception:
        return False
    return True


def event_text(fields: Fields, notes: str | None, tz: ZoneInfo) -> str:
    """A calendar event as the line a user would type into the inbox."""
    if fields.start_date is not None:
        when = f"{fields.start_date:%Y-%m-%d}"
    elif fields.starts_at is not None:
        when = f"{fields.starts_at.astimezone(tz):%Y-%m-%d %H:%M}"
    else:
        when = ""
    parts = [fields.title, when]
    if fields.location:
        parts.append(fields.location)
    text = " · ".join(p for p in parts if p)
    if notes:
        text += "\n" + notes[:CLASSIFY_DESCRIPTION]
    return text
