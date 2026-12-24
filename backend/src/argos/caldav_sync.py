"""Two-way sync with iCloud (or any CalDAV server) calendars, compatible with v0.3.

Every calendar is read into Argos events. Argos writes only to its own calendars: "Argos"
(the name is a setting) and, split by space, "Argos · <space>", where events made in Argos
are created, changed and deleted. Task deadlines go one way to the same calendars: the
half hour before the due time, titled with the task's title alone (no prefix), shown as
free time. UIDs are v0.3's: `event-<id>@argos`, `task-<id>@argos`. Each synced object has
a `source_link` (href, ETag, hash of the remote fields), so a sync can tell which side
changed since the last one:

- remote changed only → the Argos event takes the calendar's version
- Argos changed only (an Argos calendar) → the calendar resource is replaced
- both → nothing is merged; the remote version waits on the link until the user picks
- gone remotely → the Argos event is deleted; deleted in Argos → the resource is deleted

An event missing from a calendar's list is not gone: the list covers a window of time, and
the calendar's copy may lie outside it. It is deleted here only when that is certain
(`_settle_unseen`): the server itself answered 404 or 410 for its address, without a
redirect, inside a calendar it listed and that still answers in the same sync; nothing
changed in Argos was left unsent; and not many events are gone at once (`too_many`).
Otherwise it is kept and the user decides (a conflict with `gone`).

An event is known by its UID, whatever address it comes back under. The link of a deleted
event stays (object_type GONE), so what is imported again keeps the sources it had.
"""

# icalendar types its property values as Unknown; the rest of this module is strict.
# pyright: reportUnknownMemberType=false, reportUnknownVariableType=false, reportUnknownArgumentType=false

import hashlib
import json
import logging
import re
import uuid
import xml.etree.ElementTree as ET
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any, Protocol
from urllib.parse import unquote, urljoin, urlsplit
from zoneinfo import ZoneInfo

import httpx2
from icalendar import Calendar, vRecur
from icalendar import Event as VEvent
from icalendar.error import IncompleteComponent, InvalidCalendar
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from argos import privacy, services
from argos.connectors import (
    ConnectorError,
    SyncContext,
    get_state,
    personal_space,
    put_state,
    string_map,
)
from argos.models import UNKNOWN, Event, EventLog, SourceLink, Space, Task
from argos.ws import Hub

log = logging.getLogger(__name__)

KEY = "caldav"
SOURCE = "icloud"  # v0.3's source_link.source
ACTOR = "connector:caldav"
PAST = timedelta(days=90)  # sync window
FUTURE = timedelta(days=365)
DEADLINE_LENGTH = timedelta(minutes=30)
GONE = "gone"  # SourceLink.object_type of an event that is no longer here
MAX_DELETIONS = 10  # events one sync may delete here
CALENDARS_STATE = "caldav:space_calendars"  # {space id: url} of the calendars Argos made

# --- CalDAV client ------------------------------------------------------------------


class AuthError(ConnectorError):
    pass


class Unreachable(ConnectorError):
    """No answer at all: a time-out or no connection."""


class PreconditionFailed(ConnectorError):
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
    async def read(self, href: str) -> RemoteItem | None: ...  # None: it is not there
    async def prove(self, calendar_url: str) -> None: ...  # raises unless it answers
    async def put(
        self, calendar_url: str, uid: str, ics: bytes, href: str | None, etag: str | None
    ) -> tuple[str, str | None]: ...
    async def delete(self, href: str, etag: str | None) -> None: ...
    async def rename(self, url: str, name: str) -> None: ...
    async def aclose(self) -> None: ...


NS = {"d": "DAV:", "c": "urn:ietf:params:xml:ns:caldav"}


def _xml(body: str) -> bytes:
    return f'<?xml version="1.0" encoding="utf-8"?>{body}'.encode()


def _multistatus(response: httpx2.Response) -> ET.Element:
    """The answer of a calendar server, not of a login page or a proxy in its place."""
    try:
        root = ET.fromstring(response.content) if response.status_code == 207 else None
    except ET.ParseError:
        root = None
    if root is None or root.tag != "{DAV:}multistatus":
        raise ConnectorError("캘린더 서버가 아닌 곳에서 답이 왔어요")
    return root


def _inside(href: str, collection: str) -> bool:
    """Whether an address is on the host of a calendar and in it, however both are written."""

    def parts(url: str) -> tuple[str, int, str]:
        split = urlsplit(url)
        return (split.hostname or "").lower(), split.port or 443, unquote(split.path)

    (host, port, path), (its_host, its_port, its_path) = parts(href), parts(collection)
    base = its_path.rstrip("/") + "/"
    return (host, port) == (its_host, its_port) and path.startswith(base) and path != base


def _escape(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _utc_stamp(value: datetime) -> str:
    return value.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")


ICLOUD_HOST = "caldav.icloud.com"
ICLOUD_SHARD = re.compile(r"p\d{1,4}-caldav\.icloud\.com")


class CalDAVClient:
    """HTTP basic auth with an app-specific password. The password only goes to the
    configured https host (and, for iCloud, its per-account pNN-caldav.icloud.com
    shards): every URL, whether the user gave it, a redirect
    points to or a server response names, is checked before the request is sent.
    Redirects are followed by hand, at most MAX_REDIRECTS, with the same check."""

    MAX_REDIRECTS = 5

    def __init__(
        self,
        base_url: str,
        username: str,
        password: str,
        transport: httpx2.AsyncBaseTransport | None = None,
    ) -> None:
        self._base = base_url
        origin = urlsplit(base_url)
        self._host = (origin.hostname or "").lower()
        self._port = origin.port or 443
        # iCloud answers from per-account shards; no other host is trusted by pattern
        # (siblings on a shared domain may belong to someone else).
        self._shards = ICLOUD_SHARD if self._host == ICLOUD_HOST else None
        self._http = httpx2.AsyncClient(
            auth=httpx2.BasicAuth(username, password),
            follow_redirects=False,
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
        *,
        follow_redirects: bool = True,
    ) -> httpx2.Response:
        if urlsplit(url).scheme != "https":
            raise ConnectorError("캘린더 서버 주소는 https여야 해요")
        self._check(url)
        try:
            request = self._http.build_request(method, url, content=body, headers=headers or {})
            for _ in range(self.MAX_REDIRECTS + 1):
                response = await self._http.send(request)
                if not response.has_redirect_location:
                    break
                follow = response.next_request
                if follow is None:
                    break
                if follow.url.scheme != "https":
                    raise ConnectorError("캘린더 서버가 https가 아닌 곳으로 보냈어요")
                self._check(str(follow.url))
                # A login page asked with GET says nothing about what was to be done.
                if not follow_redirects or follow.method != method:
                    raise ConnectorError(
                        "캘린더 서버가 다른 주소로 보냈어요 (로그인 화면일 수 있어요)"
                    )
                request = follow
            else:
                raise ConnectorError("캘린더 서버가 너무 여러 번 다른 주소로 보냈어요")
        except httpx2.HTTPError as exc:
            raise Unreachable(f"캘린더 서버에 연결하지 못했어요 ({type(exc).__name__})") from None
        if response.status_code == 401:
            raise AuthError("애플 ID나 앱 전용 암호가 맞지 않아요")
        if response.status_code == 412:
            raise PreconditionFailed("캘린더에서 그사이 바뀌었어요")
        gone = response.status_code in (404, 410) and method in ("GET", "DELETE")
        if response.status_code >= 400 and not gone:
            raise ConnectorError(
                f"캘린더 서버가 요청을 거절했어요 ({method} {response.status_code})"
            )
        return response

    def allowed(self, url: str) -> bool:
        """https on the configured host (for caldav.icloud.com also its pNN-caldav
        shards), same port, no user info: the only places the password may go."""
        parts = urlsplit(url)
        host = (parts.hostname or "").lower()
        try:
            port = parts.port or 443
        except ValueError:
            return False
        if parts.scheme != "https" or parts.username or parts.password or port != self._port:
            return False
        return host == self._host or (
            self._shards is not None and self._shards.fullmatch(host) is not None
        )

    def _check(self, url: str) -> None:
        if not self.allowed(url):
            raise ConnectorError("캘린더 서버가 허용된 주소 밖을 가리켜요 (보내지 않았어요)")

    async def _propfind(
        self, url: str, props: str, depth: str, *, follow_redirects: bool = True
    ) -> tuple[ET.Element, str]:
        body = _xml(
            f'<d:propfind xmlns:d="DAV:" xmlns:c="{NS["c"]}"><d:prop>{props}</d:prop></d:propfind>'
        )
        headers = {"Depth": depth, "Content-Type": "application/xml; charset=utf-8"}
        response = await self._send(
            "PROPFIND", url, body, headers, follow_redirects=follow_redirects
        )
        return _multistatus(response), str(response.url)

    async def _calendar_home(self) -> str:
        if self._home is None:
            root, where = await self._propfind(self._base, "<d:current-user-principal/>", "0")
            href = root.findtext(".//d:current-user-principal/d:href", namespaces=NS)
            if not href:
                raise ConnectorError("CalDAV 사용자 정보를 찾지 못했어요")
            principal = urljoin(where, href)
            root, where = await self._propfind(principal, "<c:calendar-home-set/>", "0")
            home = root.findtext(".//c:calendar-home-set/d:href", namespaces=NS)
            if not home:
                raise ConnectorError("캘린더 목록 위치를 찾지 못했어요")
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
            url = urljoin(where, href)
            if self.allowed(url):  # a calendar elsewhere would get the password
                found.append(RemoteCalendar(url, name))
        return found

    async def create_calendar(self, name: str) -> RemoteCalendar:
        url = urljoin(await self._calendar_home(), f"{uuid.uuid4()}/")
        body = _xml(
            f'<c:mkcalendar xmlns:d="DAV:" xmlns:c="{NS["c"]}"><d:set><d:prop>'
            f"<d:displayname>{_escape(name)}</d:displayname>"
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
        root = _multistatus(response)
        found: list[RemoteItem] = []
        for resp in root.findall("d:response", NS):
            href = resp.findtext("d:href", namespaces=NS)
            data = resp.findtext(".//c:calendar-data", namespaces=NS)
            if not href or not data:
                continue
            etag = resp.findtext(".//d:getetag", namespaces=NS)
            url = urljoin(str(response.url), href)
            if self.allowed(url):
                found.append(RemoteItem(url, etag, data.encode()))
        return found

    async def read(self, href: str) -> RemoteItem | None:
        response = await self._send("GET", href, follow_redirects=False)
        if response.status_code in (404, 410):
            return None
        return RemoteItem(href, response.headers.get("ETag"), response.content)

    async def prove(self, calendar_url: str) -> None:
        """The calendar itself answers, as a calendar, to this sign-in."""
        root, _ = await self._propfind(
            calendar_url, "<d:resourcetype/>", "0", follow_redirects=False
        )
        if root.find(".//d:resourcetype/c:calendar", NS) is None:
            raise ConnectorError("캘린더 서버가 캘린더를 보여 주지 않았어요")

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
            del data["exdates"]  # v0.3's hashes of events without any stay as they were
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


def _dt(prop: Any) -> date | datetime | None:
    value = getattr(prop, "dt", None)
    return value if isinstance(value, date) else None


def _exdates(item: VEvent) -> list[date | datetime | None]:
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


def parse(ics: bytes, tz: ZoneInfo) -> tuple[str, Fields] | None:
    """UID and fields of the resource's main VEVENT. Changed single occurrences of a
    series (RECURRENCE-ID) are not read, but their original slots leave the series."""
    try:
        cal = Calendar.from_ical(ics)
    except ValueError:
        return None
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


def _calendar(item: VEvent) -> bytes:
    cal = Calendar()
    cal.add("prodid", "-//Argos//Argos//KO")
    cal.add("version", "2.0")
    cal.add_component(item)
    return cal.to_ical()


def render(uid: str, fields: Fields, now: datetime) -> bytes:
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
    return _calendar(item)


def render_deadline(task: Task, space: str | None, now: datetime) -> bytes:
    """The half hour before the due time, shown as free time. The summary is the task's
    title alone: a prefix would push it out of view in a narrow calendar column."""
    assert task.due_at is not None
    item = VEvent()
    item.add("uid", f"task-{task.id}@argos")  # stable: calendars update, not duplicate
    item.add("summary", task.title)
    item.add("dtstamp", now)
    item.add("last-modified", task.updated_at)
    item.add("dtstart", task.due_at - DEADLINE_LENGTH)
    item.add("dtend", task.due_at)
    item.add("transp", "TRANSPARENT")  # a deadline does not make the user busy
    if task.notes:
        item.add("description", task.notes)
    if space:
        item.add("categories", [space])
    return _calendar(item)


def deadline_digest(task: Task, space: str | None) -> str:
    data = {
        "title": task.title,
        "due_at": task.due_at.isoformat() if task.due_at else None,
        "description": task.notes,
        "channel": space,  # v0.3's key, so its hashes still match
    }
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


def is_event_uid(uid: str) -> str | None:
    """The event id of an Argos event's UID (`event-<id>@argos`), else None."""
    if uid.startswith("event-") and uid.endswith("@argos"):
        return uid[len("event-") : -len("@argos")]
    return None


def is_deadline_uid(uid: str) -> str | None:
    """The task id of a deadline UID (`task-<id>@argos`), else None."""
    if uid.startswith("task-") and uid.endswith("@argos"):
        return uid[len("task-") : -len("@argos")]
    return None


# --- sync -------------------------------------------------------------------------------


@dataclass
class SyncResult:
    calendars: list[RemoteCalendar] = field(default_factory=list[RemoteCalendar])
    owned: list[str] = field(default_factory=list[str])  # URLs Argos writes to
    created: int = 0
    updated: int = 0
    pushed: int = 0
    deleted: int = 0
    conflicts: int = 0
    failed: int = 0
    kept: int = 0  # gone from the calendar, but not certainly: left to the user

    def counts(self) -> dict[str, int]:
        return {
            "created": self.created,
            "updated": self.updated,
            "pushed": self.pushed,
            "deleted": self.deleted,
            "conflicts": self.conflicts,
            "failed": self.failed,
            "kept": self.kept,
        }


@dataclass
class Options:
    calendar_name: str = "Argos"
    split_spaces: bool = True  # one "<Argos> · <space>" calendar per workspace space
    push_tasks: bool = True  # task deadlines go to the calendar
    calendar_spaces: dict[str, str] = field(default_factory=dict[str, str])  # url → space


class Targets:
    """The calendars Argos writes to: the base calendar and, split by space, one
    "<base> · <space>" calendar per workspace space, made the first time something goes
    there and remembered by URL (renaming the space renames it)."""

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
        self._spaces: dict[str, RemoteCalendar] = {}

    @property
    def owned(self) -> set[str]:
        return {self.base.url, *self._remembered.values()}

    async def for_space(self, space_id: str) -> RemoteCalendar:
        if not self._split:
            return self.base
        if space_id not in self._spaces:
            space = await self._session.get(Space, space_id)
            if space is None or space.kind != "workspace":
                return self.base
            self._spaces[space_id] = await self._space_calendar(space)
        return self._spaces[space_id]

    async def _space_calendar(self, space: Space) -> RemoteCalendar:
        name = f"{self.base.name} · {space.name}"
        cal = next((c for c in self.calendars if c.url == self._remembered.get(space.id)), None)
        if cal is not None and cal.name != name:
            try:
                await self._server.rename(cal.url, name)
            except AuthError:
                raise
            except ConnectorError:
                pass  # tried again next sync
            else:
                renamed = RemoteCalendar(cal.url, name)
                self.calendars[:] = [renamed if c.url == cal.url else c for c in self.calendars]
                cal = renamed
        if cal is None:
            cal = next((c for c in self.calendars if c.name == name), None)
        if cal is None:
            cal = await self._server.create_calendar(name)
            self.calendars.append(cal)
        if self._remembered.get(space.id) != cal.url:
            self._remembered[space.id] = cal.url
            await put_state(self._session, CALENDARS_STATE, dict(self._remembered))
        return cal


def _in_window(event: Event, start: datetime, end: datetime) -> bool:
    """Whether to send an event to the calendar, or to ask after one it did not list. Never
    enough to call that one deleted: this is Argos's copy, not the calendar's."""
    if event.rrule:
        return True
    if event.start_date is not None:
        # A day's hours depend on the time zone: only days inside the window in every zone.
        day = timedelta(days=1)
        last = event.end_date or event.start_date + day  # exclusive
        return event.start_date < end.date() and last > start.date() + day
    begin = event.starts_at
    finish = event.ends_at or begin
    return begin is not None and finish is not None and begin < end and finish >= start


async def _link_for(session: AsyncSession, href: str) -> SourceLink | None:
    return await session.scalar(
        select(SourceLink).where(
            SourceLink.source == SOURCE,
            SourceLink.external_id == href,
            SourceLink.object_type != GONE,
        )
    )


async def _free(session: AsyncSession, href: str) -> None:
    """Makes room for a link at an address a deleted event had."""
    await session.execute(
        delete(SourceLink).where(
            SourceLink.source == SOURCE,
            SourceLink.external_id == href,
            SourceLink.object_type == GONE,
        )
    )


def _unsent(event: Event, link: SourceLink) -> bool:
    """Changed in Argos since the calendar and Argos last agreed."""
    return link.local_updated_at is None or event.updated_at > link.local_updated_at


def _is_gone(link: SourceLink) -> bool:
    """Missing from the calendar, waiting for the user to say what to do here."""
    return link.conflict is not None and bool(link.conflict.get("gone"))


def too_many(gone: int, linked: int) -> bool:
    """More than one sync may delete: over MAX_DELETIONS events, or three and more that are
    over half of all synced ones. A server in trouble looks like that; a user rarely."""
    return gone > MAX_DELETIONS or (gone >= 3 and gone * 2 > linked)


async def _sources_of(session: AsyncSession, event_id: str) -> set[str]:
    """Where an event's text came from, also after it was deleted."""
    event = await session.get(Event, event_id, populate_existing=True)
    if event is not None:
        return privacy.of(event)
    entry = await session.scalar(
        select(EventLog)
        .where(EventLog.object_type == "event", EventLog.object_id == event_id)
        .order_by(EventLog.seq.desc())
        .limit(1)
    )
    was = (entry.before_json or entry.after_json or {}) if entry else {}
    return {*(was.get("sources") or [UNKNOWN]), *privacy.place(was)}


class Syncer:
    """One sync run: the session, the server, the hub and the clock."""

    def __init__(
        self,
        session: AsyncSession,
        hub: Hub,
        server: CalendarServer,
        *,
        options: Options,
        now: datetime,
        tz: ZoneInfo,
    ) -> None:
        self.session = session
        self.hub = hub
        self.server = server
        self.options = options
        self.now = now
        self.tz = tz
        self.result = SyncResult()
        self.seen: set[str] = set()  # every address the calendars listed

    async def space_for(self, calendar_url: str) -> str:
        mapped = self.options.calendar_spaces.get(calendar_url)
        if mapped and await self.session.get(Space, mapped) is not None:
            return mapped
        return await personal_space(self.session)

    async def run(self) -> SyncResult:
        session, server, result = self.session, self.server, self.result
        calendars = await server.calendars()
        if not calendars and await session.scalar(
            select(SourceLink.id).where(SourceLink.source == SOURCE).limit(1)
        ):
            raise ConnectorError("캘린더 목록이 비어 있어요. 아무것도 바꾸지 않았어요")
        name = self.options.calendar_name
        target = next((c for c in calendars if c.name == name), None)
        if target is None:
            target = await server.create_calendar(name)
            calendars.append(target)
        result.calendars = calendars
        remembered: dict[str, str] = dict(await get_state(session, CALENDARS_STATE) or {})
        targets = Targets(
            session,
            server,
            target,
            calendars,
            split=self.options.split_spaces,
            remembered=remembered,
        )
        # Ours to write: the base and remembered calendars, any named like a space's (the
        # remembered ones can be lost, e.g. a restored backup) and any we wrote to.
        space_names = {
            f"{target.name} · {n}" for n in (await session.scalars(select(Space.name))).all()
        }
        written = await session.scalars(
            select(SourceLink.container).where(
                SourceLink.source == SOURCE, SourceLink.read_only.is_(False)
            )
        )
        owned = (
            targets.owned
            | {c.url for c in calendars if c.name in space_names}
            | {url for url in written.all() if url}
        )
        start, end = self.now - PAST, self.now + FUTURE
        deadlines: dict[str, str | None] = {}  # href → ETag of the pushed deadlines listed
        orphans: list[tuple[str, str | None]] = []  # our deadlines whose link is gone

        # All of them first: an address missing here is what tells a moved event from a copy.
        listed = [(cal, await server.items(cal.url, start, end)) for cal in list(calendars)]
        self.seen = {item.href for _, items in listed for item in items}
        for cal, items in listed:
            writable = cal.url in owned
            for item in items:
                link = await _link_for(session, item.href)
                if link is not None and link.object_type == "task":
                    deadlines[item.href] = item.etag  # even if unreadable: rewritten below
                    continue
                parsed = parse(item.ics, self.tz)
                if parsed is None:
                    continue
                uid, remote = parsed
                if link is None and (task_id := is_deadline_uid(uid)) is not None:
                    # A deadline is never an event. One of this database's tasks whose link
                    # was lost is replaced below; another Argos's is left alone.
                    if writable and await session.get(Task, task_id) is not None:
                        orphans.append((item.href, item.etag))
                    continue
                if link is None:
                    await self._import(cal, item, uid, remote, writable)
                else:
                    await self._reconcile(cal, item, link, remote)

        await self._settle_unseen({cal.url for cal, _ in listed}, start, end)
        await self._push_new(targets, start, end)
        await self._push_tasks(targets, deadlines, orphans, start, end)
        result.owned = sorted(owned | targets.owned)
        return result

    async def _import(
        self, cal: RemoteCalendar, item: RemoteItem, uid: str, remote: Fields, writable: bool
    ) -> None:
        # Event and link in one commit: a sync stopped halfway never leaves an unlinked
        # event that the next sync would import again.
        match, before = await self._known(uid)
        if match is not None:
            if match.external_id not in self.seen:  # it only has another address now
                await self._reconcile(cal, item, match, remote, read_only=not writable)
            return  # else a copy of an event that is here already
        space_id = await self.space_for(cal.url)
        async with services.write_lock(self.session):
            data = {**asdict(remote), "space_id": space_id}
            if before is not None:  # never a fresh, public event: it may still quote
                data["sources"] = sorted(await _sources_of(self.session, before))
            event = await services.create(self.session, self.hub, Event, data, ACTOR)
            await _free(self.session, item.href)
            self.session.add(
                SourceLink(
                    object_type="event",
                    object_id=event.id,
                    source=SOURCE,
                    external_id=item.href,
                    container=cal.url,
                    container_name=cal.name,
                    uid=uid,
                    etag=item.etag,
                    content_hash=remote.digest(),
                    read_only=not writable,
                    local_updated_at=event.updated_at,
                    last_synced_at=self.now,
                )
            )
        self.result.created += 1

    async def _known(self, uid: str) -> tuple[SourceLink | None, str | None]:
        """The link of the event a UID belongs to, if it is here; else the id of the event
        that was here under it."""
        session = self.session
        links = (
            await session.scalars(
                select(SourceLink)
                .where(
                    SourceLink.source == SOURCE,
                    SourceLink.uid == uid,
                    SourceLink.object_type.in_(("event", GONE)),
                )
                .order_by(SourceLink.created_at.desc())
            )
        ).all()
        live = [link for link in links if link.object_type == "event"] if uid else []
        if live:
            return next((x for x in live if x.external_id not in self.seen), live[0]), None
        before = links[0].object_id if uid and links else is_event_uid(uid)
        if before is None or await session.get(Event, before, populate_existing=True) is None:
            return None, before
        # The event is here without a link of this UID: the user kept it when it was gone
        # from the calendar, or the link was lost.
        link = await session.scalar(
            select(SourceLink).where(
                SourceLink.source == SOURCE,
                SourceLink.object_type == "event",
                SourceLink.object_id == before,
            )
        )
        if link is None:
            link = links[0] if links else SourceLink(source=SOURCE, external_id="", uid=uid)
            link.object_type, link.object_id = "event", before
            link.etag = link.content_hash = link.conflict = None
        return link, None

    async def _reconcile(
        self,
        cal: RemoteCalendar,
        item: RemoteItem,
        link: SourceLink,
        remote: Fields,
        read_only: bool | None = None,
    ) -> None:
        """Network first, then the database under the write lock (never held across a
        request to the calendar server). `read_only` is given with a new address."""
        session, result = self.session, self.result
        event = await session.get(Event, link.object_id, populate_existing=True)
        if event is None:  # deleted in Argos
            if not link.read_only:
                await self.server.delete(item.href, item.etag)
                result.deleted += 1
            async with services.write_lock(session):
                link.object_type = GONE
            return
        if read_only is not None:
            async with services.write_lock(session):
                await _free(session, item.href)
                link.external_id, link.read_only = item.href, read_only
                link.container, link.container_name = cal.url, cal.name
                session.add(link)
        back = _is_gone(link)  # there after all: nothing to decide
        if link.conflict is not None and not back:
            return  # waiting for the user
        remote_changed = item.etag != link.etag and remote.digest() != link.content_hash
        local_changed = not link.read_only and _unsent(event, link)
        pushed: tuple[str, str | None] | None = None
        ours = Fields.of(event)
        if local_changed and not remote_changed:
            pushed = await self.server.put(
                cal.url, link.uid, render(link.uid, ours, self.now), item.href, item.etag
            )
        async with services.write_lock(session):
            link.container_name = cal.name
            if back:
                link.conflict = None
            if not remote_changed and remote.rrule and remote.exdates != (event.exdates or None):
                # A series linked before its cancelled and moved occurrences were kept:
                # its ETag has not changed, so the listed version is taken.
                link.content_hash = remote.digest()
                await self._apply(
                    event, {"exdates": remote.exdates}, link, synced=not local_changed
                )
            if remote_changed and local_changed and not self._same(ours, remote):
                # Keep the old ETag: the calendar's change stays pending until resolved.
                link.conflict = {"etag": item.etag, "fields": remote.to_json()}
                result.conflicts += 1
            elif remote_changed:
                link.etag, link.content_hash = item.etag, remote.digest()
                await self._apply(event, asdict(remote), link)
                result.updated += 1
            elif pushed is not None:
                link.external_id, link.etag = pushed
                link.content_hash = ours.digest()
                link.local_updated_at = event.updated_at
                result.pushed += 1
            else:
                link.etag = item.etag  # e.g. re-saved without changes
            link.last_synced_at = self.now

    def _same(self, ours: Fields, remote: Fields) -> bool:
        """Whether the calendar's version is what Argos's looks like once it was there (an
        event without an end comes back with one)."""
        there = parse(render("", ours, self.now), self.tz)
        return there is not None and there[1].digest() == remote.digest()

    async def _apply(
        self, event: Event, fields: dict[str, Any], link: SourceLink, *, synced: bool = True
    ) -> None:
        """Takes the calendar's version of `fields`, in the caller's write lock (the link's
        new state lands in the event's commit). `synced=False` keeps a pending Argos-side
        change pending."""
        changes = {k: v for k, v in fields.items() if getattr(event, k) != v}
        if changes:
            event = await services.update(self.session, self.hub, Event, event.id, changes, ACTOR)
        if synced:
            link.local_updated_at = event.updated_at

    async def _settle_unseen(self, listed: set[str], start: datetime, end: datetime) -> None:
        """Links the calendars did not list: gone remotely, deleted in Argos, or just
        outside the sync window (there, or in Argos: either side may have moved it). All
        questions first; what is certainly gone is deleted at the end, or none of it."""
        session, result = self.session, self.result
        links = (
            await session.scalars(
                select(SourceLink).where(
                    SourceLink.source == SOURCE, SourceLink.object_type == "event"
                )
            )
        ).all()
        gone: list[SourceLink] = []
        unsure: list[SourceLink] = []  # its calendar is missing too
        for link in links:
            if link.external_id in self.seen or _is_gone(link):
                continue
            event = await session.get(Event, link.object_id, populate_existing=True)
            try:
                if event is None:  # deleted in Argos while outside the window
                    if not link.read_only:
                        await self.server.delete(link.external_id, None)
                    async with services.write_lock(session):
                        link.object_type = GONE
                    result.deleted += 1
                elif not _in_window(event, start, end):
                    continue
                elif link.container not in listed:
                    unsure.append(link)
                elif (item := await self.server.read(link.external_id)) is None:
                    inside = _inside(link.external_id, link.container)
                    (gone if inside else unsure).append(link)
                elif (parsed := parse(item.ics, self.tz)) is not None:
                    cal = RemoteCalendar(link.container, link.container_name)
                    await self._reconcile(cal, item, link, parsed[1])
            except AuthError:
                raise
            except Unreachable:  # the others would only wait for it too
                result.failed += 1
                break
            except ConnectorError:  # no answer about this one: it stays
                result.failed += 1
        for calendar in {link.container for link in gone}:
            try:
                await self.server.prove(calendar)
            except AuthError:
                raise
            except ConnectorError:
                result.failed += 1
                gone = [link for link in gone if link.container != calendar]
        brake = too_many(len(gone), len(links))
        for link in [*gone, *unsure]:
            async with services.write_lock(session):
                event = await session.get(Event, link.object_id, populate_existing=True)
                if event is None:
                    continue  # deleted here meanwhile: the next sync settles it
                if brake or link in unsure or link.conflict or _unsent(event, link):
                    link.conflict = {"gone": True}
                    result.kept += 1
                else:
                    link.object_type = GONE
                    await services.delete(session, self.hub, Event, event.id, ACTOR)
                    result.deleted += 1

    async def _push_new(self, targets: Targets, start: datetime, end: datetime) -> None:
        """Events made in Argos (no link) go to their space's Argos calendar."""
        session = self.session
        linked = select(SourceLink.object_id).where(
            SourceLink.source == SOURCE, SourceLink.object_type == "event"
        )
        events = (await session.scalars(select(Event).where(Event.id.not_in(linked)))).all()
        for event in events:
            if not _in_window(event, start, end):
                continue
            cal = await targets.for_space(event.space_id)
            uid = f"event-{event.id}@argos"
            ours = Fields.of(event)
            href, etag = await self.server.put(
                cal.url, uid, render(uid, ours, self.now), None, None
            )
            async with services.write_lock(session):
                await _free(session, href)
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
                        last_synced_at=self.now,
                    )
                )
            self.result.pushed += 1

    async def _push_tasks(
        self,
        targets: Targets,
        deadlines: dict[str, str | None],
        orphans: list[tuple[str, str | None]],
        start: datetime,
        end: datetime,
    ) -> None:
        """Task deadlines, one way: Argos is the source, so a deadline changed or deleted
        on the phone is written again, and one whose task is done, undated, deleted or
        out of the window is removed."""
        session, result = self.session, self.result
        for href, etag in orphans:
            await self.server.delete(href, etag)
        wanted: dict[str, Task] = {}
        if self.options.push_tasks:
            tasks = await session.scalars(
                select(Task).where(
                    Task.due_at.is_not(None),
                    Task.due_at >= start,
                    Task.due_at < end,
                    Task.status != "done",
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
        names = {s.id: s.name for s in (await session.scalars(select(Space))).all()}
        for task_id, link in links.items():
            if task_id in wanted:
                continue
            try:
                await self.server.delete(link.external_id, deadlines.get(link.external_id))
            except AuthError:
                raise
            except ConnectorError:
                result.failed += 1
                continue
            async with services.write_lock(session):
                await session.delete(link)
            result.deleted += 1
        for task in wanted.values():
            try:
                written = await self._push_task(targets, task, links.get(task.id), deadlines, names)
            except AuthError:
                raise
            except ConnectorError:
                await session.rollback()
                result.failed += 1
                continue
            async with services.write_lock(session):  # commits the link it set (no network)
                pass
            result.pushed += written

    async def _push_task(
        self,
        targets: Targets,
        task: Task,
        link: SourceLink | None,
        deadlines: dict[str, str | None],
        names: dict[str, str],
    ) -> bool:
        """Writes one deadline if the calendar does not show it as it is; True if it did."""
        server, now = self.server, self.now
        cal = await targets.for_space(task.space_id)
        space = names.get(task.space_id)
        digest = deadline_digest(task, space)
        uid = f"task-{task.id}@argos"
        body = render_deadline(task, space, now)
        if link is None:
            href, etag = await server.put(cal.url, uid, body, None, None)
            self.session.add(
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
        if link.container != cal.url:  # the task moved to another space's calendar
            href, etag = await server.put(cal.url, uid, body, None, None)
            if listed:
                await server.delete(link.external_id, deadlines[link.external_id])
        elif not listed:  # deleted, moved away or out of the window on the phone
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
    session: AsyncSession, hub: Hub, server: CalendarServer, link_id: str, keep: str, now: datetime
) -> Event:
    """Ends a conflict: keep="app" writes the Argos version over the calendar's,
    keep="calendar" takes the calendar's version."""
    link = await session.get(SourceLink, link_id, populate_existing=True)
    if link is None or link.conflict is None:
        raise services.NotFoundError("conflict not found", "conflict_gone")
    event = await session.get(Event, link.object_id, populate_existing=True)
    if event is None:
        raise services.NotFoundError("event not found")
    if _is_gone(link):
        async with services.write_lock(session):
            link.object_type, link.conflict = GONE, None
            if keep == "calendar":
                await services.delete(session, hub, Event, event.id, "user")
        return event  # kept: without a link it goes to the Argos calendar as a new one
    remote = Fields.from_json(link.conflict["fields"])
    remote_etag = link.conflict.get("etag")
    ours = Fields.of(event)
    pushed: tuple[str, str | None] | None = None
    if keep != "calendar":
        pushed = await server.put(
            link.container, link.uid, render(link.uid, ours, now), link.external_id, remote_etag
        )
    async with services.write_lock(session):
        if pushed is None:
            changes = {k: v for k, v in asdict(remote).items() if getattr(event, k) != v}
            if changes:
                event = await services.update(session, hub, Event, event.id, changes, "user")
            link.content_hash = remote.digest()
            link.etag = remote_etag
        else:
            link.external_id, link.etag = pushed
            link.content_hash = ours.digest()
        link.local_updated_at = event.updated_at
        link.conflict = None
        link.last_synced_at = now
    return event


async def conflicts(session: AsyncSession) -> list[dict[str, Any]]:
    links = await session.scalars(
        select(SourceLink).where(SourceLink.source == SOURCE, SourceLink.conflict.is_not(None))
    )
    found: list[dict[str, Any]] = []
    for link in links:
        event = await session.get(Event, link.object_id)
        if event is not None and link.conflict is not None:
            found.append(
                {
                    "id": link.id,
                    "calendar": link.container_name,
                    "app_title": event.title,
                    "calendar_title": link.conflict.get("fields", {}).get("title", ""),
                    "gone": _is_gone(link),
                }
            )
    return found


# --- the connector module ------------------------------------------------------------------

ServerFactory = Callable[[str, str, str], CalendarServer]


def _https_origin(value: str) -> str:
    url = urlsplit(value.strip())
    if url.scheme != "https" or not url.hostname or url.username or url.password:
        raise services.InvalidError("the CalDAV address must be https", "connector_url")
    return value.strip().rstrip("/") + "/"


class CalDAVConnector:
    key = KEY
    label = "iCloud 캘린더"
    default_interval = 10

    def __init__(self, server_factory: ServerFactory | None = None) -> None:
        # Tests give a fake server; the app talks CalDAV.
        self.server_factory: ServerFactory = server_factory or (
            lambda url, user, password: CalDAVClient(url, user, password)
        )

    def validate(self, config: dict[str, Any]) -> dict[str, Any]:
        username = str(config.get("username") or "").strip()
        name = str(config.get("calendar_name") or "Argos").strip()
        if not name or len(name) > 100:
            raise services.InvalidError("calendar name", "connector_calendar")
        out: dict[str, Any] = {
            "username": username,
            "calendar_name": name,
            "split_spaces": bool(config.get("split_spaces", True)),
            "push_tasks": bool(config.get("push_tasks", True)),
            "calendar_spaces": string_map(config.get("calendar_spaces") or {}),
        }
        if config.get("server_url"):
            out["server_url"] = _https_origin(str(config["server_url"]))
        return out

    def missing(self, config: dict[str, Any]) -> str | None:
        return None if config.get("username") else "애플 ID를 적어 주세요"

    async def sync(self, ctx: SyncContext) -> dict[str, int]:
        options = Options(
            calendar_name=ctx.config.get("calendar_name") or "Argos",
            split_spaces=ctx.config.get("split_spaces", True),
            push_tasks=ctx.config.get("push_tasks", True),
            calendar_spaces=ctx.config.get("calendar_spaces") or {},
        )
        url = ctx.config.get("server_url") or ctx.settings.caldav_url
        server = self.server_factory(url, ctx.config["username"], ctx.secret)
        try:
            async with ctx.sessionmaker() as session:
                syncer = Syncer(
                    session,
                    ctx.hub,
                    server,
                    options=options,
                    now=ctx.now,
                    tz=ZoneInfo(ctx.settings.timezone),
                )
                try:
                    result = await syncer.run()
                finally:
                    found = syncer.result
                    ctx.found["calendars"] = [
                        {"url": c.url, "name": c.name, "writable": c.url in found.owned}
                        for c in found.calendars
                    ]
                ctx.found["conflicts"] = len(await conflicts(session))
        finally:
            await server.aclose()
        ctx.note(
            f"가져옴 {result.created} · 바뀜 {result.updated} · 올림 {result.pushed} · "
            f"지움 {result.deleted} · 충돌 {result.conflicts} · 남겨 둠 {result.kept}"
        )
        if result.kept:
            try:
                await ctx.notify(
                    "캘린더 동기화",
                    f"캘린더에서 사라진 일정 {result.kept}개를 지우지 않고 남겨 뒀어요. "
                    "설정에서 지울지 남길지 골라 주세요.",
                    "/settings?tab=knowledge",
                )
            except Exception:
                log.exception("calendar notice failed")
        return result.counts()
