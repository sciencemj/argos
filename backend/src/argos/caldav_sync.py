"""Two-way sync with iCloud (or any CalDAV server) calendars, compatible with v0.3.

Every calendar is read into Argos events. Argos writes only to its own calendars: "Argos"
(the name is a setting) and, split by space, "Argos · <space>", where events made in Argos
are created, changed and deleted. Task deadlines go one way to the same calendars: the
half hour before the due time, titled with the task's title alone (no prefix), shown as
free time. UIDs are v0.3's: `event-<id>@argos`, `task-<id>@argos`. Each synced object has
a `source_link` (href, ETag, hash of the fields both sides last had), so a sync can tell
which side changed since (`changed`), whatever else happened to the event meanwhile:

- remote changed only → the Argos event takes the calendar's version
- Argos changed only (an Argos calendar) → the calendar resource is replaced
- both, or Argos only in a calendar it may not write to → nothing is merged; the remote
  version waits on the link until the user picks
- gone remotely → the Argos event is deleted; deleted in Argos → the resource is deleted

Every deletion, on either side, and every write that counts as sent goes through `Gate`,
which proves its target right before acting; what it can't prove stays as it is and is
reported. An event missing from a calendar's list is not gone: the list covers a window of
time, and the calendar's copy may lie outside it. Nor is it when many are gone at once
(`too_many`): then it is kept and the user decides (a conflict with `gone`).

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
from typing import Any, Literal, Protocol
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
    as_hashed,
    get_state,
    personal_space,
    put_state,
    string_map,
)
from argos.i18n import t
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


class Unproven(ConnectorError):
    """The target of a write or a deletion is not certainly the one meant: it was left."""


class PreconditionFailed(Unproven):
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

    # Only `Gate` calls these two. No ETag to match: only where there is nothing yet. No
    # ETag in return: the answer does not prove that it was written.
    async def put(
        self, calendar_url: str, uid: str, ics: bytes, href: str | None, etag: str | None
    ) -> tuple[str, str | None]: ...
    async def delete(self, href: str, etag: str) -> None: ...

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
        raise ConnectorError(
            t(
                "캘린더 서버가 아닌 곳에서 답이 왔어요",
                "Something other than the calendar server answered",
            )
        )
    return root


def _expect(response: httpx2.Response, *codes: int) -> None:
    if response.status_code not in codes:
        what = f"({response.request.method} {response.status_code})"
        raise ConnectorError(
            t(
                f"캘린더 서버가 알 수 없는 답을 했어요 {what}",
                f"The calendar server gave an unexpected answer {what}",
            )
        )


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
    READS = ("PROPFIND", "REPORT", "GET")  # no write follows a redirect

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
            raise ConnectorError(
                t(
                    "캘린더 서버 주소는 https여야 해요",
                    "The calendar server's address must start with https",
                )
            )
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
                    raise ConnectorError(
                        t(
                            "캘린더 서버가 https가 아닌 곳으로 보냈어요",
                            "The calendar server redirected to an address without https",
                        )
                    )
                self._check(str(follow.url))
                # A login page asked with GET says nothing about what was to be done.
                if not follow_redirects or method not in self.READS or follow.method != method:
                    raise ConnectorError(
                        t(
                            "캘린더 서버가 다른 주소로 보냈어요 (로그인 화면일 수 있어요)",
                            "The calendar server redirected elsewhere (maybe to a sign-in page)",
                        )
                    )
                request = follow
            else:
                raise ConnectorError(
                    t(
                        "캘린더 서버가 너무 여러 번 다른 주소로 보냈어요",
                        "The calendar server redirected too many times",
                    )
                )
        except httpx2.HTTPError as exc:
            why = type(exc).__name__
            raise Unreachable(
                t(
                    f"캘린더 서버에 연결하지 못했어요 ({why})",
                    f"Couldn't connect to the calendar server ({why})",
                )
            ) from None
        if response.status_code == 401:
            raise AuthError(
                t(
                    "Apple 계정이나 앱 전용 암호가 맞지 않아요",
                    "The Apple Account or the app-specific password is wrong",
                )
            )
        if response.status_code == 412:
            raise PreconditionFailed(
                t("캘린더에서 그사이 바뀌었어요", "It changed in the calendar in the meantime")
            )
        gone = response.status_code in (404, 410) and method in ("GET", "DELETE")
        if response.status_code >= 400 and not gone:
            what = f"({method} {response.status_code})"
            raise ConnectorError(
                t(
                    f"캘린더 서버가 요청을 거절했어요 {what}",
                    f"The calendar server refused the request {what}",
                )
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
            raise ConnectorError(
                t(
                    "캘린더 서버가 허용된 주소 밖을 가리켜요 (보내지 않았어요)",
                    "The calendar server points outside the allowed address (nothing was sent)",
                )
            )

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
                raise ConnectorError(
                    t("CalDAV 사용자 정보를 찾지 못했어요", "Couldn't find the CalDAV user")
                )
            principal = urljoin(where, href)
            root, where = await self._propfind(principal, "<c:calendar-home-set/>", "0")
            home = root.findtext(".//c:calendar-home-set/d:href", namespaces=NS)
            if not home:
                raise ConnectorError(
                    t(
                        "캘린더 목록 위치를 찾지 못했어요",
                        "Couldn't find where the calendars are listed",
                    )
                )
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
        headers = {"Content-Type": "application/xml; charset=utf-8"}
        _expect(await self._send("MKCALENDAR", url, body, headers), 201)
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
        _expect(response, 200)
        return RemoteItem(href, response.headers.get("ETag"), response.content)

    async def prove(self, calendar_url: str) -> None:
        """The calendar itself answers, as a calendar, to this sign-in."""
        root, _ = await self._propfind(
            calendar_url, "<d:resourcetype/>", "0", follow_redirects=False
        )
        if root.find(".//d:resourcetype/c:calendar", NS) is None:
            raise ConnectorError(
                t(
                    "캘린더 서버가 캘린더를 보여 주지 않았어요",
                    "The calendar server didn't show the calendar",
                )
            )

    async def put(
        self, calendar_url: str, uid: str, ics: bytes, href: str | None, etag: str | None
    ) -> tuple[str, str | None]:
        target = href or urljoin(calendar_url, f"{uuid.uuid5(uuid.NAMESPACE_URL, uid)}.ics")
        headers = {"Content-Type": "text/calendar; charset=utf-8"}
        if etag:
            headers["If-Match"] = etag
        else:
            headers["If-None-Match"] = "*"  # never overwrite something not seen
        response = await self._send("PUT", target, ics, headers)
        _expect(response, 200, 201, 204)
        # A page in the server's place answers 200, maybe with an ETag of its own.
        return target, response.headers.get("ETag") if response.status_code != 200 else None

    async def delete(self, href: str, etag: str) -> None:
        response = await self._send("DELETE", href, None, {"If-Match": etag})
        _expect(response, 200, 204, 404, 410)
        if response.status_code == 200 and await self.read(href) is not None:
            raise ConnectorError(
                t("캘린더 서버가 지우지 않았어요", "The calendar server didn't delete it")
            )

    async def rename(self, url: str, name: str) -> None:
        body = _xml(
            '<d:propertyupdate xmlns:d="DAV:"><d:set><d:prop>'
            f"<d:displayname>{_escape(name)}</d:displayname>"
            "</d:prop></d:set></d:propertyupdate>"
        )
        headers = {"Content-Type": "application/xml; charset=utf-8"}
        _multistatus(await self._send("PROPPATCH", url, body, headers))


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
        data = {**self.to_json(), "title": as_hashed(self.title)}
        return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()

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
            title=str(item.get("SUMMARY", "")).strip() or t("(제목 없음)", "(No title)"),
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


def uid_of(item: RemoteItem) -> str | None:
    """Whose resource this is, also when the rest of it can't be read; None: can't tell."""
    parsed = parse(item.ics, ZoneInfo("UTC"))
    if parsed is not None:
        return parsed[0] or None
    unfolded = re.sub(rb"\r?\n[ \t]", b"", item.ics)
    found = re.search(rb"^UID[^:\r\n]*:(.+?)\r?$", unfolded, re.MULTILINE)
    return found[1].decode(errors="replace") if found else None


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
    returned: int = 0  # deleted in Argos, but not certainly the calendar's: left there

    def counts(self) -> dict[str, int]:
        return {
            "created": self.created,
            "updated": self.updated,
            "pushed": self.pushed,
            "deleted": self.deleted,
            "conflicts": self.conflicts,
            "failed": self.failed,
            "kept": self.kept,
            "returned": self.returned,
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


def _digests(fields: Fields) -> set[str]:
    """An event's hash as it is, and as it comes back from a calendar (without an end it
    gets one, its cancelled occurrences are sorted...)."""
    found = {fields.digest()}
    try:
        there = parse(render("", fields, datetime.now(UTC)), ZoneInfo("UTC"))
    except ValueError:  # a rule of the calendar's that can't be written: only as it is
        there = None
    return found | {there[1].digest()} if there is not None else found


def _hash_of(ics: bytes) -> str:
    """The hash of what was sent, as it will be read back."""
    parsed = parse(ics, ZoneInfo("UTC"))
    assert parsed is not None
    return parsed[1].digest()


def changed(
    event: Event, link: SourceLink, item: RemoteItem, remote: Fields
) -> Literal["neither", "here", "there", "both"]:
    """Which side differs from what both had when they last agreed. By content: neither a
    time stamp nor who may write to the calendar says that an edit was sent."""
    here, there = _digests(Fields.of(event)), remote.digest()
    if there in here:
        return "neither"
    agreed = link.content_hash if link.etag else None  # without an ETag nothing was proved
    if agreed in here:
        return "there"
    # The same ETag is the same version, whatever an older Argos hashed; but it did not
    # keep cancelled occurrences, so those may be news.
    if there == agreed or (agreed and item.etag == link.etag and not remote.exdates):
        return "here"
    return "both"


def _address(link: SourceLink) -> str:
    """Where a link's event is, or was before another one took the address (`_unseat`)."""
    return link.external_id.partition("#")[0]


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


async def may_write(session: AsyncSession, calendars: list[RemoteCalendar], name: str) -> set[str]:
    """The listed calendars that are Argos's to write: the base and the remembered ones, any
    named like a space's (the remembered ones can be lost, e.g. a restored backup) and any
    it wrote to."""
    remembered: dict[str, str] = dict(await get_state(session, CALENDARS_STATE) or {})
    names = {name, *(f"{name} · {n}" for n in await session.scalars(select(Space.name)))}
    written = await session.scalars(
        select(SourceLink.container).where(
            SourceLink.source == SOURCE, SourceLink.read_only.is_(False)
        )
    )
    urls = {*remembered.values(), *written}
    return {c.url for c in calendars if c.name in names or c.url in urls}


class Gate:
    """The only way to delete a synced event or deadline, there or here, and to write one
    to a calendar. Each call asks the server about its target right before acting and
    raises, having changed nothing here, unless the answer proves it."""

    def __init__(
        self,
        session: AsyncSession,
        hub: Hub,
        server: CalendarServer,
        *,
        now: datetime,
        tz: ZoneInfo,
    ) -> None:
        self.session = session
        self.hub = hub
        self.server = server
        self.now = now
        self.tz = tz
        self.calendars: list[RemoteCalendar] = []  # those the server listed
        self.owned: set[str] = set()  # those of them Argos may write to
        self.present: set[str | None] | None = None  # the UIDs in them, at the last `look`

    def writable(self, calendar_url: str) -> bool:
        return calendar_url in self.owned and any(c.url == calendar_url for c in self.calendars)

    async def look(self) -> None:
        """What the calendars hold now: an event may be back, or in another one."""
        calendars = await self.server.calendars()
        if not calendars:
            raise ConnectorError(
                t(
                    "캘린더 목록이 비어 있어요. 아무것도 바꾸지 않았어요",
                    "The list of calendars is empty. Nothing was changed.",
                )
            )
        start, end = self.now - PAST, self.now + FUTURE
        self.present = {
            uid_of(item)
            for cal in calendars
            for item in await self.server.items(cal.url, start, end)
        }
        self.calendars[:] = calendars

    async def delete_there(self, calendar_url: str, href: str, uid: str, etag: str | None) -> None:
        """Deletes from a calendar: this UID, in a calendar Argos may write to now, as it was
        when last seen (`etag`). Nothing at the address: nothing to do."""
        item = await self.server.read(href)
        if item is None:
            return
        if not self.writable(calendar_url) or not _inside(href, calendar_url):
            raise Unproven(
                t(
                    "Argos가 쓰는 캘린더가 아니라서 지우지 않았어요",
                    "Not deleted: Argos doesn't write to this calendar",
                )
            )
        if not uid or uid_of(item) != uid:
            raise Unproven(
                t(
                    "그 주소에 다른 일정이 있어 지우지 않았어요",
                    "Not deleted: another event is at that address",
                )
            )
        if not etag:
            raise Unproven(
                t(
                    "캘린더의 어느 내용을 지울지 몰라서 지우지 않았어요",
                    "Not deleted: Argos can't tell which version to delete",
                )
            )
        await self.server.delete(href, etag)

    async def delete_here(self, link: SourceLink, actor: str, version: str | None = None) -> None:
        """Deletes a link's event from Argos: no calendar holds its UID, the server says its
        address is empty and its calendar still answers (needs a `look` first), and nothing
        in Argos is unsent. The user, who was shown the event as `version`, may also delete
        what has an unsent change, another event at its address, or no calendar any more."""
        session, asked = self.session, version is not None
        known = bool(link.uid and link.etag)  # the calendar had it once
        if self.present is None or link.uid in self.present or not (asked or known):
            raise Unproven(
                t(
                    "캘린더에 있는 일정일 수 있어 지우지 않았어요",
                    "Not deleted: the event may still be in a calendar",
                )
            )
        item = await self.server.read(_address(link))
        other = uid_of(item) if item is not None else None
        if item is not None and (not asked or other in (None, link.uid)):
            raise Unproven(
                t(
                    "캘린더에 있는 일정이라 지우지 않았어요",
                    "Not deleted: the event is still in the calendar",
                )
            )
        if any(c.url == link.container for c in self.calendars):
            await self.server.prove(link.container)
        elif not asked:
            raise Unproven(
                t(
                    "일정의 캘린더가 보이지 않아 지우지 않았어요",
                    "Not deleted: the event's calendar isn't listed",
                )
            )
        if not asked and not _inside(_address(link), link.container):
            raise Unproven(
                t(
                    "일정의 캘린더를 알 수 없어 지우지 않았어요",
                    "Not deleted: the event's calendar isn't known",
                )
            )
        async with services.write_lock(session):
            link = await session.get_one(SourceLink, link.id, populate_existing=True)
            event = await session.get(Event, link.object_id, populate_existing=True)
            if event is None or link.object_type != "event":
                raise Unproven(t("이미 정리된 일정이에요", "This event was already handled"))
            if asked:
                newer = version_of(event, link) != version
            else:
                newer = link.conflict is not None or _unsent(event, link)
            if newer:
                raise Unproven(
                    t(
                        "Argos에서 바뀐 일정이라 지우지 않았어요",
                        "Not deleted: the event changed in Argos",
                    )
                )
            link.object_type, link.conflict = GONE, None
            await services.delete(session, self.hub, Event, event.id, actor)

    async def send(
        self,
        calendar_url: str,
        uid: str,
        ics: bytes,
        href: str | None = None,
        etag: str | None = None,
        *,
        latest: bool = False,
    ) -> tuple[str, str | None]:
        """Writes a resource: a new one, or over this UID's at `href` as it was when last
        seen (`latest`: as it is now, or again if it is gone). Returns its address and ETag
        only once it is certainly there."""
        if not self.writable(calendar_url):
            raise Unproven(
                t(
                    "Argos가 쓰는 캘린더가 아니라서 올리지 않았어요",
                    "Not sent: Argos doesn't write to this calendar",
                )
            )
        before = None
        if href is not None:
            if not _inside(href, calendar_url):
                raise Unproven(
                    t(
                        "일정의 캘린더를 알 수 없어 올리지 않았어요",
                        "Not sent: the event's calendar isn't known",
                    )
                )
            before = await self.server.read(href)
            if before is not None and uid_of(before) != uid:
                raise Unproven(
                    t(
                        "그 주소에 다른 일정이 있어 올리지 않았어요",
                        "Not sent: another event is at that address",
                    )
                )
            if latest:
                etag = before.etag if before is not None else None
            elif before is None:
                raise Unproven(
                    t(
                        "캘린더에서 그사이 사라졌어요",
                        "It disappeared from the calendar in the meantime",
                    )
                )
        href, written = await self.server.put(calendar_url, uid, ics, href, etag)
        if written is None:  # no proof in the answer: see what is there
            there = await self.server.read(href)
            ours, found = parse(ics, self.tz), there and parse(there.ics, self.tz)
            if (
                there is None
                or not (ours and found)
                or (ours[0], ours[1].digest()) != (found[0], found[1].digest())
                or (before is not None and there.etag == before.etag)
            ):
                raise ConnectorError(
                    t(
                        "캘린더에 올라갔는지 확인하지 못했어요",
                        "Couldn't confirm that it reached the calendar",
                    )
                )
            written = there.etag
        return href, written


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
        self.gate = Gate(session, hub, server, now=now, tz=tz)
        self.seen: dict[str, str | None] = {}  # every address listed, and whose it is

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
            raise ConnectorError(
                t(
                    "캘린더 목록이 비어 있어요. 아무것도 바꾸지 않았어요",
                    "The list of calendars is empty. Nothing was changed.",
                )
            )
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
        gate = self.gate
        gate.calendars, gate.owned = calendars, await may_write(session, calendars, name)
        start, end = self.now - PAST, self.now + FUTURE
        deadlines: dict[str, str | None] = {}  # href → ETag of the pushed deadlines listed
        orphans: list[tuple[str, RemoteItem, str]] = []  # ours, but their link is gone

        # All of them first: an address missing here is what tells a moved event from a copy.
        listed = [(cal, await server.items(cal.url, start, end)) for cal in list(calendars)]
        self.seen = {item.href: uid_of(item) for _, items in listed for item in items}
        for cal, items in listed:
            writable = gate.writable(cal.url)
            for item in items:
                link = await _link_for(session, item.href)
                if link is not None and link.uid and self.seen[item.href] not in (None, link.uid):
                    await self._unseat(link)
                    link = None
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
                        orphans.append((cal.url, item, uid))
                    continue
                try:
                    if link is None:
                        await self._import(cal, item, uid, remote, writable)
                    else:
                        await self._reconcile(cal, item, link, remote)
                except Unproven:  # changed since it was listed: the next sync sees it
                    result.failed += 1

        await self._settle_unseen({cal.url for cal, _ in listed}, start, end)
        await self._push_new(targets, start, end)
        await self._push_tasks(targets, deadlines, orphans, start, end)
        result.owned = sorted(gate.owned)
        return result

    async def _target(self, targets: Targets, space_id: str) -> RemoteCalendar:
        cal = await targets.for_space(space_id)
        self.gate.owned.add(cal.url)  # it may be new
        return cal

    def _listed(self, link: SourceLink) -> bool:
        """Whether a calendar showed this link's event at its address."""
        href = link.external_id
        return href in self.seen and self.seen[href] in (None, link.uid or self.seen[href])

    async def _unseat(self, link: SourceLink) -> None:
        """Another event has the address of this one now, which is somewhere else or gone."""
        async with services.write_lock(self.session):
            if link.object_type == "task":
                await self.session.delete(link)  # its deadline is written again
            else:
                link.external_id = f"{link.external_id}#{link.id}"

    async def _import(
        self, cal: RemoteCalendar, item: RemoteItem, uid: str, remote: Fields, writable: bool
    ) -> None:
        # Event and link in one commit: a sync stopped halfway never leaves an unlinked
        # event that the next sync would import again.
        match, before = await self._known(uid)
        if match is not None:
            # It only has another address now, or its link was lost.
            if match.external_id == item.href or not self._listed(match):
                await self._reconcile(cal, item, match, remote, moved=True)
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
            return next((x for x in live if not self._listed(x)), live[0]), None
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
        *,
        moved: bool = False,
    ) -> None:
        """Network first, then the database under the write lock (never held across a
        request to the calendar server). `moved`: it has a new address."""
        session, result = self.session, self.result
        event = await session.get(Event, link.object_id, populate_existing=True)
        if event is None:  # deleted in Argos
            if not await self._delete_there(link, cal.url, item.href):
                await self._import(cal, item, link.uid, remote, self.gate.writable(cal.url))
            return
        writable = self.gate.writable(cal.url)
        if moved:
            async with services.write_lock(session):
                await _free(session, item.href)
                link.external_id, link.read_only = item.href, not writable
                link.container, link.container_name = cal.url, cal.name
                session.add(link)
        pushed: tuple[str, str | None] | None = None
        ics, sent = b"", event.updated_at
        if writable and changed(event, link, item, remote) == "here":
            ics = render(link.uid, Fields.of(event), self.now)
            pushed = await self.gate.send(cal.url, link.uid, ics, item.href, item.etag)
        async with services.write_lock(session):
            event = await session.get(Event, link.object_id, populate_existing=True)
            if event is None:  # deleted here meanwhile: the next sync settles it
                if pushed is not None:
                    link.external_id, link.etag = pushed
                return
            link.container_name, link.read_only = cal.name, not writable
            link.last_synced_at = self.now
            if pushed is not None:
                link.external_id, link.etag = pushed
                link.content_hash = _hash_of(ics)
                link.local_updated_at, link.conflict = sent, None
                result.pushed += 1
                return
            which = changed(event, link, item, remote)  # it may have been edited meanwhile
            if which == "here" and writable:
                return  # the next sync sends it
            if which in ("here", "both"):
                # What both sides last had stays: this is decided anew at every sync, until
                # it is sent, the sides agree or the user picks.
                if link.conflict is None or _is_gone(link):
                    result.conflicts += 1
                link.conflict = {"etag": item.etag, "fields": remote.to_json()}
                return
            link.conflict = None
            link.etag, link.content_hash = item.etag, remote.digest()
            if which == "there":
                changes = {k: v for k, v in asdict(remote).items() if getattr(event, k) != v}
                event = await services.update(session, self.hub, Event, event.id, changes, ACTOR)
                result.updated += 1
            if which == "there" or writable:  # else notes added here still hold it back
                link.local_updated_at = event.updated_at

    async def _delete_there(self, link: SourceLink, calendar_url: str, href: str) -> bool:
        """The calendar's copy of an event deleted in Argos. False: it stays there, and so
        belongs in Argos too."""
        try:
            await self.gate.delete_there(calendar_url, href, link.uid, link.etag)
        except Unproven:
            deleted = False
            self.result.returned += 1
        else:
            deleted = True
            self.result.deleted += 1
        async with services.write_lock(self.session):
            link.object_type = GONE
        return deleted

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
            if self._listed(link):
                continue
            event = await session.get(Event, link.object_id, populate_existing=True)
            try:
                if event is None:  # deleted in Argos while outside the window
                    await self._delete_there(link, link.container, _address(link))
                elif _is_gone(link) or not _in_window(event, start, end):
                    continue
                elif link.container not in listed:
                    unsure.append(link)
                elif (item := await self.server.read(_address(link))) is None:
                    inside = _inside(_address(link), link.container)
                    (gone if inside else unsure).append(link)
                elif link.uid and uid_of(item) not in (None, link.uid):
                    unsure.append(link)  # another event has its address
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
        brake = too_many(len(gone), len(links))
        if gone and not brake:
            try:
                await self.gate.look()
            except AuthError:
                raise
            except ConnectorError:
                result.failed += len(gone)
                gone = []
        for link in [*gone, *unsure]:
            async with services.write_lock(session):
                event = await session.get(Event, link.object_id, populate_existing=True)
                if event is None:
                    continue  # deleted here meanwhile: the next sync settles it
                sure = link in gone and not brake and link.uid and link.etag
                if not sure or link.conflict or _unsent(event, link):
                    link.conflict = {"gone": True}
                    result.kept += 1
                    continue
            try:
                await self.gate.delete_here(link, ACTOR)
                result.deleted += 1
            except AuthError:
                raise
            except ConnectorError:  # there after all, or no answer: it stays
                result.failed += 1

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
            cal = await self._target(targets, event.space_id)
            uid = f"event-{event.id}@argos"
            ics, sent = render(uid, Fields.of(event), self.now), event.updated_at
            try:
                href, etag = await self.gate.send(cal.url, uid, ics)
            except Unproven:  # something is there already
                self.result.failed += 1
                continue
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
                        content_hash=_hash_of(ics),
                        read_only=False,
                        local_updated_at=sent,
                        last_synced_at=self.now,
                    )
                )
            self.result.pushed += 1

    async def _push_tasks(
        self,
        targets: Targets,
        deadlines: dict[str, str | None],
        orphans: list[tuple[str, RemoteItem, str]],
        start: datetime,
        end: datetime,
    ) -> None:
        """Task deadlines, one way: Argos is the source, so a deadline changed or deleted
        on the phone is written again, and one whose task is done, undated, deleted or
        out of the window is removed."""
        session, result = self.session, self.result
        for calendar_url, item, uid in orphans:
            try:
                await self.gate.delete_there(calendar_url, item.href, uid, item.etag)
            except Unproven:
                result.failed += 1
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
            href = link.external_id
            try:
                await self.gate.delete_there(
                    link.container, href, link.uid, deadlines.get(href, link.etag)
                )
            except AuthError:
                raise
            except Unproven:  # tried again while it is listed; else it is the calendar's now
                result.failed += 1
                if href in deadlines:
                    continue
            except ConnectorError:
                result.failed += 1
                continue
            else:
                result.deleted += 1
            async with services.write_lock(session):
                await session.delete(link)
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
        gate, now = self.gate, self.now
        cal = await self._target(targets, task.space_id)
        space = names.get(task.space_id)
        digest = deadline_digest(task, space)
        uid = f"task-{task.id}@argos"
        body = render_deadline(task, space, now)
        if link is None:
            href, etag = await gate.send(cal.url, uid, body)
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
            href, etag = await gate.send(cal.url, uid, body)
            if listed:
                try:
                    await gate.delete_there(
                        link.container, link.external_id, uid, deadlines[link.external_id]
                    )
                except Unproven:  # without a link the next sync finds it again
                    self.result.failed += 1
        elif (  # not listed: deleted, moved away or out of the window on the phone
            not listed or digest != link.content_hash or deadlines[link.external_id] != link.etag
        ):  # ours wins, whatever the phone made of it
            href, etag = await gate.send(cal.url, uid, body, link.external_id, latest=True)
        else:
            return False
        link.external_id, link.etag = href, etag
        link.container, link.container_name = cal.url, cal.name
        link.content_hash = digest
        link.local_updated_at = task.updated_at
        link.last_synced_at = now
        return True


def version_of(event: Event, link: SourceLink) -> str:
    """What the list of conflicts showed of an event: its last edit here and the calendar's
    side of it."""
    shown = json.dumps([event.updated_at.isoformat(), link.conflict], sort_keys=True)
    return hashlib.sha256(shown.encode()).hexdigest()[:16]


async def resolve(
    session: AsyncSession,
    hub: Hub,
    server: CalendarServer,
    rows: dict[str, str],
    keep: str,
    *,
    calendar_name: str,
    now: datetime,
    tz: ZoneInfo,
) -> tuple[int, int]:
    """Ends conflicts, each only as it was shown ({link id: version}): keep="app" writes the
    Argos version over the calendar's (or, in a calendar that is not Argos's, keeps it as a
    new event next to the calendar's), keep="calendar" takes the calendar's version, or
    deletes what is gone there. Returns how many were ended and how many left as they are."""
    gate = Gate(session, hub, server, now=now, tz=tz)
    done = 0
    for link_id, version in rows.items():
        try:
            await _resolve(gate, link_id, version, keep, calendar_name)
            done += 1
        except Unreachable:
            if not done:
                raise
            break  # the others would only wait for it too
        except Unproven:
            pass
        except ConnectorError:
            if gate.present is None:  # nothing can be asked of this server
                raise
    return done, len(rows) - done


async def _resolve(gate: Gate, link_id: str, version: str, keep: str, calendar_name: str) -> None:
    session = gate.session

    async def shown() -> tuple[SourceLink, Event]:
        link = await session.get(SourceLink, link_id, populate_existing=True)
        event = link and await session.get(Event, link.object_id, populate_existing=True)
        if not link or not event or not link.conflict or version_of(event, link) != version:
            raise Unproven(t("그사이 바뀐 일정이에요", "The event changed in the meantime"))
        return link, event

    link, event = await shown()
    gone = _is_gone(link)
    if gone != (keep == "app") and gate.present is None:  # the server has a part in it
        await gate.look()
        gate.owned = await may_write(session, gate.calendars, calendar_name)
    if gone and keep == "calendar":
        return await gate.delete_here(link, "user", version)
    if gone:
        async with services.write_lock(session):
            link, _ = await shown()
            # Without a link it goes to the Argos calendar as a new one.
            link.object_type, link.conflict = GONE, None
        return None
    conflict = link.conflict or {}

    async def take(link: SourceLink, event: Event) -> None:
        """The calendar's version, in the caller's write lock."""
        remote = Fields.from_json(conflict["fields"])
        changes = {k: v for k, v in asdict(remote).items() if getattr(event, k) != v}
        if changes:
            event = await services.update(session, gate.hub, Event, event.id, changes, "user")
        link.content_hash, link.etag = remote.digest(), conflict.get("etag")
        link.local_updated_at, link.conflict = event.updated_at, None
        link.last_synced_at = gate.now

    if keep == "calendar":
        async with services.write_lock(session):
            await take(*await shown())
        return None
    listed = any(c.url == link.container for c in gate.calendars)
    if listed and not gate.writable(link.container):
        async with services.write_lock(session):
            link, event = await shown()
            kept = {
                **asdict(Fields.of(event)),
                "space_id": event.space_id,
                "notes": event.notes,
                "sources": list(event.sources),
            }
            await services.create(session, gate.hub, Event, kept, "user")
            await take(link, event)
        return None
    ics, sent = render(link.uid, Fields.of(event), gate.now), event.updated_at
    href, etag = await gate.send(
        link.container, link.uid, ics, link.external_id, conflict.get("etag")
    )
    async with services.write_lock(session):
        link.external_id, link.etag = href, etag
        link.content_hash, link.local_updated_at = _hash_of(ics), sent
        link.conflict, link.last_synced_at = None, gate.now
    return None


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
                    "read_only": link.read_only,
                    "version": version_of(event, link),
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
    default_interval = 10

    def __init__(self, server_factory: ServerFactory | None = None) -> None:
        # Tests give a fake server; the app talks CalDAV.
        self.server_factory: ServerFactory = server_factory or (
            lambda url, user, password: CalDAVClient(url, user, password)
        )

    @property
    def label(self) -> str:
        return t("iCloud 캘린더", "iCloud Calendar")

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
        return (
            None
            if config.get("username")
            else t("Apple 계정을 적어 주세요", "Enter your Apple Account")
        )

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
            t(
                f"가져옴 {result.created} · 바뀜 {result.updated} · 올림 {result.pushed} · "
                f"지움 {result.deleted} · 충돌 {result.conflicts} · 남겨 둠 {result.kept}",
                f"Imported: {result.created} · updated: {result.updated} · sent: {result.pushed} · "
                f"deleted: {result.deleted} · conflicts: {result.conflicts} · kept: {result.kept}",
            )
        )
        notices: list[str] = []
        if n := result.kept:
            notices.append(
                t(
                    f"캘린더에서 사라진 일정 {n}개를 지우지 않고 남겨 뒀어요. "
                    "설정에서 지울지 남길지 골라 주세요.",
                    "Argos kept 1 event that is gone from the calendar. "
                    "Choose in Settings whether to delete or keep it."
                    if n == 1
                    else f"Argos kept {n} events that are gone from the calendar. "
                    "Choose in Settings whether to delete or keep them.",
                )
            )
        if n := result.returned:
            notices.append(
                t(
                    f"Argos에서 지운 일정 {n}개는 캘린더에 그대로 뒀어요. "
                    "Argos가 쓰지 않는 캘린더에 있거나 그사이 캘린더에서 바뀐 일정이에요.",
                    "1 event you deleted in Argos is still in the calendar. Argos doesn't write "
                    "to its calendar, or it changed there in the meantime."
                    if n == 1
                    else f"{n} events you deleted in Argos are still in the calendar. Argos "
                    "doesn't write to their calendar, or they changed there in the meantime.",
                )
            )
        if notices:
            try:
                await ctx.notify(
                    t("캘린더 동기화", "Calendar sync"),
                    " ".join(notices),
                    "/settings?tab=knowledge",
                )
            except Exception:
                log.exception("calendar notice failed")
        return result.counts()
