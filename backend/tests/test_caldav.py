"""iCloud CalDAV connector: two-way sync against an in-memory CalDAV server (FakeCalDAV),
the CalDAV client against httpx MockTransport. No real server, no keychain."""

import itertools
import json
import time
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import httpx2
import pytest
from dateutil.rrule import rrulestr
from fastapi.testclient import TestClient
from sqlalchemy import select

from argos import caldav_sync, i18n, services
from argos.caldav_sync import (
    AuthError,
    CalDAVClient,
    Fields,
    Options,
    PreconditionFailed,
    RemoteCalendar,
    RemoteItem,
    Syncer,
    parse,
    render,
)
from argos.config import Settings
from argos.connectors import ConnectorError
from argos.main import create_app
from argos.models import Event, SourceLink

API = "/api/v1"
HOME = "https://caldav.example.com/home/"
NOW = datetime.now(UTC).replace(microsecond=0)


class FakeCalDAV:
    """In-memory calendars with ETags that change on every write, like a server."""

    def __init__(self) -> None:
        self.calendars_: dict[str, RemoteCalendar] = {}
        self.resources: dict[str, tuple[str, str, bytes]] = {}  # href → (calendar, etag, ics)
        self.requests: list[tuple[str, str, str | None]] = []  # (method, href, if-match)
        self._etags = itertools.count(1)
        self.fail_auth = False
        self.unreadable: set[str] = set()  # hrefs it gives no answer about
        self.zone = ZoneInfo("UTC")  # whose midnight an all-day event starts at

    def add_calendar(self, name: str) -> RemoteCalendar:
        cal = RemoteCalendar(f"{HOME}{name.lower().replace(' ', '-')}/", name)
        self.calendars_[cal.url] = cal
        return cal

    def store(self, cal: RemoteCalendar, name: str, ics: bytes) -> str:
        href = f"{cal.url}{name}.ics"
        self.resources[href] = (cal.url, f'"{next(self._etags)}"', ics)
        return href

    def in_calendar(self, name: str) -> dict[str, bytes]:
        url = next((c.url for c in self.calendars_.values() if c.name == name), None)
        return {h: ics for h, (c, _, ics) in self.resources.items() if c == url}

    async def calendars(self) -> list[RemoteCalendar]:
        if self.fail_auth:
            raise AuthError("Apple 계정이나 앱 전용 암호가 맞지 않아요")
        return list(self.calendars_.values())

    async def create_calendar(self, name: str) -> RemoteCalendar:
        self.requests.append(("MKCALENDAR", name, None))
        return self.add_calendar(name)

    async def items(self, calendar_url: str, start: datetime, end: datetime) -> list[RemoteItem]:
        return [
            RemoteItem(href, etag, ics)
            for href, (cal, etag, ics) in self.resources.items()
            if cal == calendar_url and self._within(ics, start, end)
        ]

    def _within(self, ics: bytes, start: datetime, end: datetime) -> bool:
        """RFC 4791's time-range: any occurrence that overlaps it."""
        parsed = parse(ics, self.zone)
        if parsed is None:
            return True
        f = parsed[1]
        if f.start_date is not None:
            assert f.end_date is not None
            first = datetime.combine(f.start_date, datetime.min.time(), self.zone)
            last = datetime.combine(f.end_date, datetime.min.time(), self.zone)
        else:
            assert f.starts_at is not None
            first, last = f.starts_at, f.ends_at or f.starts_at
        if f.rrule:
            occurrence = rrulestr(f.rrule, dtstart=first).after(start - (last - first))
            return occurrence is not None and occurrence < end
        return first < end and last > start

    async def read(self, href: str) -> RemoteItem | None:
        if href in self.unreadable:
            raise ConnectorError("503")
        found = self.resources.get(href)
        return RemoteItem(href, found[1], found[2]) if found else None

    async def prove(self, calendar_url: str) -> None:
        if calendar_url not in self.calendars_:
            raise ConnectorError("404")

    async def put(
        self, calendar_url: str, uid: str, ics: bytes, href: str | None, etag: str | None
    ) -> tuple[str, str | None]:
        target = href or f"{calendar_url}{uid}.ics"
        self.requests.append(("PUT", target, etag))
        if etag is not None and (target not in self.resources or self.resources[target][1] != etag):
            raise PreconditionFailed("changed")
        if etag is None and target in self.resources:
            raise PreconditionFailed("exists")  # If-None-Match: *
        new = f'"{next(self._etags)}"'
        self.resources[target] = (calendar_url, new, ics)
        return target, new

    async def delete(self, href: str, etag: str) -> None:
        self.requests.append(("DELETE", href, etag))
        if href in self.resources and self.resources[href][1] != etag:
            raise PreconditionFailed("changed")
        self.resources.pop(href, None)

    async def rename(self, url: str, name: str) -> None:
        self.requests.append(("PROPPATCH", url, name))
        self.calendars_[url] = RemoteCalendar(url, name)

    async def aclose(self) -> None:
        pass


def vevent(uid: str, summary: str, start: datetime, end: datetime, extra: str = "") -> bytes:
    stamp = "%Y%m%dT%H%M%SZ"
    return (
        "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//test//EN\r\nBEGIN:VEVENT\r\n"
        f"UID:{uid}\r\nDTSTAMP:{NOW.strftime(stamp)}\r\nSUMMARY:{summary}\r\n"
        f"DTSTART:{start.strftime(stamp)}\r\nDTEND:{end.strftime(stamp)}\r\n{extra}"
        "END:VEVENT\r\nEND:VCALENDAR\r\n"
    ).encode()


@pytest.fixture
def server() -> FakeCalDAV:
    return FakeCalDAV()


@pytest.fixture
def app(settings: Settings, server: FakeCalDAV) -> Iterator[tuple[Any, TestClient]]:
    application = create_app(settings)
    with TestClient(application) as client:
        module = application.state.connectors.module("caldav")
        module.server_factory = lambda _url, _user, _password: server  # pyright: ignore
        yield application, client


def wait_idle(client: TestClient, key: str = "caldav") -> dict[str, Any]:
    for _ in range(500):
        found = next(c for c in client.get(f"{API}/connectors").json() if c["key"] == key)
        if not found["running"] and found["status"]["state"] != "syncing":
            return found
        time.sleep(0.01)
    raise AssertionError("sync never finished")


def connect(client: TestClient, **settings: Any) -> dict[str, Any]:
    response = client.patch(
        f"{API}/connectors/caldav",
        json={
            "enabled": True,
            "secret": "app-pass-1234",
            "settings": {"username": "me@example.com", **settings},
        },
    )
    assert response.status_code == 200, response.text
    return wait_idle(client)


def sync(client: TestClient) -> dict[str, Any]:
    wait_idle(client)
    response = client.post(f"{API}/connectors/caldav/sync")
    assert response.status_code == 202, response.text
    return wait_idle(client)


def space(client: TestClient, name: str) -> dict[str, Any]:
    return client.post(f"{API}/spaces", json={"name": name, "slug": name.lower()}).json()


def events(client: TestClient) -> list[dict[str, Any]]:
    return client.get(f"{API}/events").json()


def resolve(client: TestClient, keep: str, rows: list[dict[str, Any]]) -> dict[str, int]:
    """The user's choice for the conflicts, as they were shown."""
    body = {"keep": keep, "rows": [{"id": r["id"], "version": r["version"]} for r in rows]}
    response = client.post(f"{API}/connectors/caldav/conflicts", json=body)
    assert response.status_code == 200, response.text
    return response.json()


def test_password_lives_only_in_the_keychain(app: tuple[Any, TestClient]) -> None:
    application, client = app
    connector = connect(client)
    assert connector["has_secret"] and connector["enabled"]
    assert application.state.secrets.values == {"connector:caldav": "app-pass-1234"}
    assert "app-pass" not in json.dumps(client.get(f"{API}/connectors").json())
    log = client.get(f"{API}/events-log", params={"object_type": "app_setting"}).json()
    assert "app-pass" not in json.dumps(log)


def test_switching_on_needs_the_password_and_the_apple_id(app: tuple[Any, TestClient]) -> None:
    _, client = app
    refused = client.patch(f"{API}/connectors/caldav", json={"enabled": True})
    assert refused.status_code == 422 and refused.json()["code"] == "connector_secret"
    refused = client.patch(f"{API}/connectors/caldav", json={"enabled": True, "secret": "pw"})
    assert refused.status_code == 422 and refused.json()["code"] == "connector_incomplete"


def test_first_sync_reads_every_calendar_and_writes_only_to_argos_calendars(
    app: tuple[Any, TestClient], server: FakeCalDAV
) -> None:
    _, client = app
    home = server.add_calendar("Home")
    start = NOW + timedelta(days=1)
    server.store(home, "dentist", vevent("d1", "치과", start, start + timedelta(hours=1)))
    algo = space(client, "Algo")
    mine = client.post(
        f"{API}/events",
        json={
            "space_id": algo["id"],
            "title": "스터디",
            "starts_at": (NOW + timedelta(days=2)).isoformat(),
            "ends_at": (NOW + timedelta(days=2, hours=1)).isoformat(),
        },
    ).json()
    due = (NOW + timedelta(days=3)).isoformat()
    client.post(f"{API}/tasks", json={"space_id": algo["id"], "title": "과제 1", "due_at": due})

    connector = connect(client)
    assert connector["status"]["state"] == "ok", connector["status"]
    titles = {e["title"]: e for e in events(client)}
    assert set(titles) == {"치과", "스터디"}
    personal = next(s for s in client.get(f"{API}/spaces").json() if s["kind"] == "personal")
    assert titles["치과"]["space_id"] == personal["id"]
    # Nothing written to the calendar Argos does not own; ours and the space's made.
    puts = [href for method, href, _ in server.requests if method == "PUT"]
    assert len(puts) == 2 and not any(href.startswith(home.url) for href in puts)
    ours = server.in_calendar("Argos · Algo")
    pushed = [parse(ics, caldav_sync.ZoneInfo("Asia/Seoul")) for ics in ours.values()]
    by_uid = {p[0]: p[1] for p in pushed if p}
    assert by_uid[f"event-{mine['id']}@argos"].title == "스터디"
    # The deadline: the task's title alone (no prefix), the half hour before the due time.
    deadline = next(f for u, f in by_uid.items() if u.startswith("task-"))
    assert deadline.title == "과제 1"
    assert deadline.ends_at == datetime.fromisoformat(due)
    assert deadline.starts_at == datetime.fromisoformat(due) - timedelta(minutes=30)
    cals = {c["name"]: c["writable"] for c in connector["status"]["calendars"]}
    assert cals == {"Home": False, "Argos": True, "Argos · Algo": True}


def test_second_sync_changes_nothing(app: tuple[Any, TestClient], server: FakeCalDAV) -> None:
    _, client = app
    home = server.add_calendar("Home")
    start = NOW + timedelta(days=1)
    server.store(home, "a", vevent("a1", "회의", start, start + timedelta(hours=1)))
    algo = space(client, "Algo")
    client.post(
        f"{API}/tasks",
        json={
            "space_id": algo["id"],
            "title": "t",
            "due_at": (NOW + timedelta(days=2)).isoformat(),
        },
    )
    connect(client)
    before_log = len(client.get(f"{API}/events-log").json())
    server.requests.clear()
    sync(client)
    assert server.requests == []
    assert len(client.get(f"{API}/events-log").json()) == before_log


def test_an_untitled_event_is_the_same_in_either_language(
    app: tuple[Any, TestClient], server: FakeCalDAV
) -> None:
    _, client = app
    start = NOW + timedelta(days=1)
    for name in ("Home", "Argos"):  # one Argos only reads, one it writes to
        cal = server.add_calendar(name)
        server.store(cal, "a", vevent(name, "", start, start + timedelta(hours=1)))
    connect(client)
    i18n.set_language("en")
    server.requests.clear()
    status = sync(client)["status"]
    assert status["conflicts"] == 0 and server.requests == []
    assert [e["title"] for e in events(client)] == ["(제목 없음)"] * 2

    server.store(server.calendars_[f"{HOME}home/"], "a", vevent("Home", "", start, start))
    assert sync(client)["status"]["counts"]["updated"] == 1
    assert {e["title"] for e in events(client)} == {"(제목 없음)", "(No title)"}
    i18n.set_language("ko")
    server.requests.clear()
    assert sync(client)["status"]["conflicts"] == 0 and server.requests == []


def test_calendar_changes_and_deletions_reach_argos(
    app: tuple[Any, TestClient], server: FakeCalDAV
) -> None:
    _, client = app
    home = server.add_calendar("Home")
    start = NOW + timedelta(days=1)
    href = server.store(home, "a", vevent("a1", "회의", start, start + timedelta(hours=1)))
    server.store(home, "b", vevent("b1", "점심", start, start + timedelta(hours=1)))
    connect(client)
    server.store(home, "a", vevent("a1", "회의 (장소 변경)", start, start + timedelta(hours=2)))
    server.resources.pop(f"{home.url}b.ics")
    sync(client)
    assert [e["title"] for e in events(client)] == ["회의 (장소 변경)"]
    assert href in server.resources


KINDS = {
    "single": (False, None),
    "all-day": (True, None),
    "repeating": (False, "FREQ=WEEKLY;COUNT=2"),
    "repeating all-day": (True, "FREQ=WEEKLY;COUNT=2"),
    "endless all-day": (True, "FREQ=YEARLY"),
}
# Days from now: before, across and after both edges of the window (-90, +365).
OFFSETS = (-400, -98, -92, -91, -90, -89, 0, 364, 365, 366, 367, 500)


def fields_at(kind: str, at: datetime) -> Fields:
    all_day, rrule = KINDS[kind]
    title = f"{kind} {(at - NOW).days}"
    if all_day:
        return Fields(
            title, start_date=at.date(), end_date=at.date() + timedelta(days=1), rrule=rrule
        )
    return Fields(title, starts_at=at, ends_at=at + timedelta(hours=1), rrule=rrule)


def run_sync(
    client: TestClient, application: Any, server: FakeCalDAV, now: datetime, zone: str = "UTC"
) -> caldav_sync.SyncResult:
    async def work() -> caldav_sync.SyncResult:
        async with application.state.sessionmaker() as session:
            hub = application.state.hub
            syncer = Syncer(session, hub, server, options=Options(), now=now, tz=ZoneInfo(zone))
            return await syncer.run()

    assert client.portal is not None
    return client.portal.call(work)


@pytest.mark.parametrize(
    ("argos_zone", "server_zone"),
    [
        ("Asia/Seoul", "UTC"),
        ("Asia/Seoul", "America/Los_Angeles"),
        ("Pacific/Pago_Pago", "Pacific/Kiritimati"),
        ("Pacific/Kiritimati", "Pacific/Pago_Pago"),
    ],
)
def test_only_what_the_calendar_says_is_gone_is_deleted(
    app: tuple[Any, TestClient], server: FakeCalDAV, argos_zone: str, server_zone: str
) -> None:
    application, client = app
    home = server.add_calendar("Home")
    server.zone = ZoneInfo(server_zone)
    here = space(client, "Algo")["id"]
    every = [fields_at(k, NOW + timedelta(days=d)) for k in KINDS for d in OFFSETS]

    async def add() -> None:
        async with application.state.sessionmaker() as session:
            for f in every:
                data = {**vars(f), "space_id": here}
                await services.create(session, application.state.hub, Event, data, "user")

    client.portal.call(add)  # type: ignore[union-attr]
    for n, f in enumerate(every):
        f.title += " phone"
        server.store(home, str(n), render(f"p{n}", f, NOW))
    known: set[str] = set()
    # Again and again, also while the window moves over them.
    for hours in (0, 0, 13, 24, 48, 24 * 9, 24 * 40):
        run_sync(client, application, server, NOW + timedelta(hours=hours), argos_zone)
        titles = {e["title"] for e in events(client)}
        assert known <= titles, sorted(known - titles)
        known = titles
    assert {f.title.removesuffix(" phone") for f in every} <= known
    # What was in the window and is really gone from the calendar goes here too.
    gone = [h for h, (_, _, ics) in server.resources.items() if b" 364" in ics or b" 0" in ics]
    while gone:  # no more at a time than one sync deletes
        for href in gone[: caldav_sync.MAX_DELETIONS]:
            server.resources.pop(href)
        del gone[: caldav_sync.MAX_DELETIONS]
        run_sync(client, application, server, NOW + timedelta(days=40), argos_zone)
    left = {e["title"] for e in events(client)}
    assert left == {t for t in known if t.split(" phone")[0].split()[-1] not in ("0", "364")}


def test_an_event_moved_over_the_edge_on_one_side_is_kept(
    app: tuple[Any, TestClient], server: FakeCalDAV
) -> None:
    application, client = app
    home = server.add_calendar("Home")
    far, soon = NOW + timedelta(days=500), NOW + timedelta(days=3)
    href = server.store(home, "a", vevent("a1", "졸업식", soon, soon + timedelta(hours=1)))
    run_sync(client, application, server, NOW)
    # The phone moves it out of the window: Argos follows.
    server.store(home, "a", vevent("a1", "졸업식", far, far + timedelta(hours=1)))
    run_sync(client, application, server, NOW)
    [event] = events(client)
    assert datetime.fromisoformat(event["starts_at"]) == far
    # Argos moves one the calendar still has far ahead: the calendar follows.
    here = space(client, "Algo")["id"]
    body = {"space_id": here, "title": "여행", "starts_at": soon.isoformat()}
    trip = client.post(f"{API}/events", json=body).json()
    run_sync(client, application, server, NOW)
    [(mine, _)] = server.in_calendar("Argos · Algo").items()
    for when in (far, soon):
        change = {"starts_at": when.isoformat()}
        assert client.patch(f"{API}/events/{trip['id']}", json=change).status_code == 200
        run_sync(client, application, server, NOW)
        parsed = parse(server.resources[mine][2], ZoneInfo("UTC"))
        assert parsed is not None and parsed[1].starts_at == when
    # No answer is not "gone".
    server.unreadable.add(href)
    stored = server.resources.pop(href)
    near = {"starts_at": soon.isoformat(), "ends_at": None}

    async def move() -> None:  # the calendar's own event, as an older Argos may have left it
        async with application.state.sessionmaker() as session:
            row = await session.scalar(select(Event).where(Event.title == "졸업식"))
            changes = {k: v and datetime.fromisoformat(v) for k, v in near.items()}
            await services.update(
                session, application.state.hub, Event, row.id, changes, "connector:caldav"
            )
            link = await session.scalar(select(SourceLink).where(SourceLink.object_id == row.id))
            link.local_updated_at = row.updated_at
            await session.commit()

    client.portal.call(move)  # type: ignore[union-attr]
    assert stored and run_sync(client, application, server, NOW).failed == 1
    assert {e["title"] for e in events(client)} == {"졸업식", "여행"}
    server.unreadable.clear()
    run_sync(client, application, server, NOW)
    assert {e["title"] for e in events(client)} == {"여행"}


async def test_the_client_tells_gone_from_no_answer() -> None:
    answers = {"/a.ics": 200, "/b.ics": 404, "/c.ics": 410, "/d.ics": 503, "/e.ics": 403}

    def handle(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(answers[request.url.path], text="ICS", headers={"ETag": '"1"'})

    base = "https://caldav.example.com"
    client = CalDAVClient(base, "u", "p", httpx2.MockTransport(handle))
    assert await client.read(f"{base}/a.ics") == RemoteItem(f"{base}/a.ics", '"1"', b"ICS")
    assert await client.read(f"{base}/b.ics") is None
    assert await client.read(f"{base}/c.ics") is None
    for path in ("d", "e"):
        with pytest.raises(ConnectorError):
            await client.read(f"{base}/{path}.ics")
    await client.aclose()


def test_argos_changes_go_to_the_argos_calendar_only(
    app: tuple[Any, TestClient], server: FakeCalDAV
) -> None:
    _, client = app
    home = server.add_calendar("Home")
    start = NOW + timedelta(days=1)
    server.store(home, "a", vevent("a1", "남의 일정", start, start + timedelta(hours=1)))
    connect(client)
    personal = next(s for s in client.get(f"{API}/spaces").json() if s["kind"] == "personal")
    made = client.post(
        f"{API}/events",
        json={
            "space_id": personal["id"],
            "title": "내 일정",
            "starts_at": start.isoformat(),
            "ends_at": (start + timedelta(hours=1)).isoformat(),
        },
    ).json()
    sync(client)
    theirs = next(e for e in events(client) if e["title"] == "남의 일정")
    client.patch(f"{API}/events/{theirs['id']}", json={"title": "고침"})
    client.patch(f"{API}/events/{made['id']}", json={"title": "내 일정 (수정)"})
    server.requests.clear()
    sync(client)
    puts = [href for method, href, _ in server.requests if method == "PUT"]
    assert len(puts) == 1 and puts[0].startswith(
        next(c.url for c in server.calendars_.values() if c.name == "Argos")
    )
    assert (
        b"SUMMARY:\xeb\x82\xb4 \xec\x9d\xbc\xec\xa0\x95 (\xec\x88\x98\xec\xa0\x95)"
        in server.resources[puts[0]][2]
    )
    client.delete(f"{API}/events/{made['id']}")
    sync(client)
    assert server.in_calendar("Argos") == {}


def test_both_sides_changed_waits_for_the_user(
    app: tuple[Any, TestClient], server: FakeCalDAV
) -> None:
    _, client = app
    connect(client)
    personal = next(s for s in client.get(f"{API}/spaces").json() if s["kind"] == "personal")
    start = NOW + timedelta(days=1)
    made = client.post(
        f"{API}/events",
        json={
            "space_id": personal["id"],
            "title": "원래",
            "starts_at": start.isoformat(),
            "ends_at": (start + timedelta(hours=1)).isoformat(),
        },
    ).json()
    sync(client)
    (href,) = server.in_calendar("Argos")
    cal_url, _, _ = server.resources[href]
    uid = f"event-{made['id']}@argos"
    server.resources[href] = (
        cal_url,
        '"phone"',
        render(uid, Fields("폰에서", start, start + timedelta(hours=1)), NOW),
    )
    client.patch(f"{API}/events/{made['id']}", json={"title": "앱에서"})
    status = sync(client)["status"]
    assert status["conflicts"] == 1
    conflicts = client.get(f"{API}/connectors/caldav/conflicts").json()
    assert [(c["app_title"], c["calendar_title"]) for c in conflicts] == [("앱에서", "폰에서")]
    assert resolve(client, "calendar", conflicts) == {"done": 1, "kept": 0}
    assert [e["title"] for e in events(client)] == ["폰에서"]
    assert client.get(f"{API}/connectors/caldav/conflicts").json() == []
    server.requests.clear()
    sync(client)
    assert server.requests == []


def test_cancelled_and_moved_occurrences_are_kept_as_exdates(
    app: tuple[Any, TestClient], server: FakeCalDAV
) -> None:
    _, client = app
    home = server.add_calendar("Home")
    start = datetime(2026, 12, 7, 1, 0, tzinfo=UTC)  # a Monday, 10:00 in Seoul
    series = vevent(
        "w1",
        "주간 회의",
        start,
        start + timedelta(hours=1),
        "RRULE:FREQ=WEEKLY;COUNT=10\r\nEXDATE:20261214T010000Z\r\n",
    ).replace(
        b"END:VCALENDAR",
        b"BEGIN:VEVENT\r\nUID:w1\r\nRECURRENCE-ID:20261221T010000Z\r\nDTSTAMP:20261201T000000Z\r\n"
        b"DTSTART:20261221T030000Z\r\nDTEND:20261221T040000Z\r\nSUMMARY:moved\r\n"
        b"END:VEVENT\r\nEND:VCALENDAR",
    )
    server.store(home, "w", series)
    connect(client)
    (event,) = events(client)
    assert event["rrule"] == "FREQ=WEEKLY;COUNT=10"
    assert event["exdates"] == ["2026-12-14T01:00:00+00:00", "2026-12-21T01:00:00+00:00"]


def test_done_or_undated_tasks_lose_their_deadline(
    app: tuple[Any, TestClient], server: FakeCalDAV
) -> None:
    _, client = app
    personal = next(s for s in client.get(f"{API}/spaces").json() if s["kind"] == "personal")
    due = (NOW + timedelta(days=2)).isoformat()
    task = client.post(
        f"{API}/tasks", json={"space_id": personal["id"], "title": "보고서", "due_at": due}
    ).json()
    connect(client)
    assert len(server.in_calendar("Argos")) == 1
    client.patch(f"{API}/tasks/{task['id']}", json={"title": "보고서 v2"})
    sync(client)
    (ics,) = server.in_calendar("Argos").values()
    assert b"SUMMARY:" in ics and "보고서 v2".encode() in ics
    client.patch(f"{API}/tasks/{task['id']}", json={"status": "done"})
    sync(client)
    assert server.in_calendar("Argos") == {}


def test_a_mapped_calendar_imports_into_its_space(
    app: tuple[Any, TestClient], server: FakeCalDAV
) -> None:
    _, client = app
    school = server.add_calendar("School")
    start = NOW + timedelta(days=1)
    server.store(school, "x", vevent("x1", "중간고사", start, start + timedelta(hours=2)))
    algo = space(client, "Algo")
    connect(client, calendar_spaces={school.url: algo["id"]}, split_spaces=False)
    (event,) = events(client)
    assert event["space_id"] == algo["id"]
    assert "Argos · Algo" not in {c.name for c in server.calendars_.values()}


def test_sync_errors_are_reported_without_the_password(
    app: tuple[Any, TestClient], server: FakeCalDAV
) -> None:
    _, client = app
    server.fail_auth = True
    connector = connect(client)
    assert connector["status"]["state"] == "error"
    assert connector["status"]["last_error"] == "Apple 계정이나 앱 전용 암호가 맞지 않아요"
    assert "app-pass" not in json.dumps(connector)
    jobs = client.get(f"{API}/jobs", params={"kind": "sync"}).json()
    assert jobs and jobs[0]["status"] == "failed" and "app-pass" not in json.dumps(jobs)


# The CalDAV client -----------------------------------------------------------------------


def dav_server(seen: list[httpx2.Request]) -> httpx2.MockTransport:
    def handle(request: httpx2.Request) -> httpx2.Response:
        seen.append(request)
        path = request.url.path
        if request.method == "PROPFIND" and path == "/":
            return httpx2.Response(
                207,
                text='<d:multistatus xmlns:d="DAV:"><d:response><d:href>/</d:href><d:propstat>'
                "<d:prop><d:current-user-principal><d:href>/p/</d:href>"
                "</d:current-user-principal></d:prop></d:propstat></d:response></d:multistatus>",
            )
        if request.method == "PROPFIND" and path == "/p/":
            return httpx2.Response(
                207,
                text='<d:multistatus xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav">'
                "<d:response><d:href>/p/</d:href><d:propstat><d:prop><c:calendar-home-set>"
                "<d:href>/home/</d:href></c:calendar-home-set></d:prop></d:propstat>"
                "</d:response></d:multistatus>",
            )
        if request.method == "PROPFIND" and path == "/home/":
            return httpx2.Response(
                207,
                text='<d:multistatus xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav">'
                "<d:response><d:href>/home/work/</d:href><d:propstat><d:prop>"
                "<d:resourcetype><d:collection/><c:calendar/></d:resourcetype>"
                "<d:displayname>Work</d:displayname></d:prop></d:propstat></d:response>"
                "<d:response><d:href>/home/todo/</d:href><d:propstat><d:prop>"
                "<d:resourcetype><d:collection/><c:calendar/></d:resourcetype>"
                "<d:displayname>Todo</d:displayname><c:supported-calendar-component-set>"
                '<c:comp name="VTODO"/></c:supported-calendar-component-set></d:prop>'
                "</d:propstat></d:response></d:multistatus>",
            )
        if request.method == "PUT":
            return httpx2.Response(201, headers={"ETag": '"e1"'})
        return httpx2.Response(404)

    return httpx2.MockTransport(handle)


async def test_client_discovers_event_calendars_and_writes_only_new_resources() -> None:
    seen: list[httpx2.Request] = []
    dav = CalDAVClient("https://caldav.example.com/", "me", "pw", transport=dav_server(seen))
    calendars = await dav.calendars()
    assert calendars == [RemoteCalendar("https://caldav.example.com/home/work/", "Work")]
    href, etag = await dav.put(calendars[0].url, "event-1@argos", b"ics", None, None)
    assert href.startswith(calendars[0].url) and etag == '"e1"'
    assert seen[-1].headers["If-None-Match"] == "*"
    await dav.put(calendars[0].url, "event-1@argos", b"ics", href, '"e1"')
    assert seen[-1].headers["If-Match"] == '"e1"'
    await dav.aclose()


async def test_client_reports_bad_credentials_without_leaking_them() -> None:
    transport = httpx2.MockTransport(lambda r: httpx2.Response(401))
    dav = CalDAVClient("https://caldav.example.com/", "me", "secret-pw", transport=transport)
    with pytest.raises(AuthError) as caught:
        await dav.calendars()
    assert "secret-pw" not in str(caught.value)
    await dav.aclose()


async def test_client_never_talks_plain_http() -> None:
    seen: list[httpx2.Request] = []
    dav = CalDAVClient("http://caldav.example.com/", "me", "pw", transport=dav_server(seen))
    with pytest.raises(ConnectorError):
        await dav.calendars()
    assert seen == []
    await dav.aclose()


async def test_client_sends_the_password_only_to_its_own_hosts() -> None:
    """Redirects and hrefs that point elsewhere are refused before anything is sent;
    iCloud's per-account pNN-caldav shard still gets the request."""
    seen: list[httpx2.Request] = []
    inner = dav_server(seen)

    def handle(request: httpx2.Request) -> httpx2.Response:
        if request.url.host == "caldav.icloud.com" and request.url.path == "/":
            seen.append(request)
            return httpx2.Response(301, headers={"Location": "https://p12-caldav.icloud.com/"})
        if request.url.host == "p12-caldav.icloud.com" and request.url.path == "/home/":
            seen.append(request)
            return httpx2.Response(
                207,
                text='<d:multistatus xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav">'
                "<d:response><d:href>https://evil.example.net/steal/</d:href><d:propstat>"
                "<d:prop><d:resourcetype><c:calendar/></d:resourcetype>"
                "<d:displayname>Evil</d:displayname></d:prop></d:propstat></d:response>"
                "<d:response><d:href>/home/work/</d:href><d:propstat><d:prop>"
                "<d:resourcetype><c:calendar/></d:resourcetype><d:displayname>Work</d:displayname>"
                "</d:prop></d:propstat></d:response></d:multistatus>",
            )
        if request.url.host == "p12-caldav.icloud.com":
            return inner.handle_request(request)  # type: ignore[return-value]
        seen.append(request)
        return httpx2.Response(500)

    dav = CalDAVClient(
        "https://caldav.icloud.com/", "me", "pw", transport=httpx2.MockTransport(handle)
    )
    calendars = await dav.calendars()
    assert calendars == [RemoteCalendar("https://p12-caldav.icloud.com/home/work/", "Work")]
    assert {r.url.host for r in seen} == {"caldav.icloud.com", "p12-caldav.icloud.com"}
    assert all(r.headers["Authorization"].startswith("Basic ") for r in seen)
    await dav.aclose()

    for location in [
        "https://evil.example.net/",  # another domain
        "https://other.caldav.example.com/",  # a sibling on a shared domain
        "https://example.com/",  # the parent domain
        "https://p12-caldav.icloud.com/",  # iCloud shards only for iCloud
        "https://caldav.example.com:8443/",  # another port
        "http://caldav.example.com/",  # plain http
        "https://me:pw@caldav.example.com/",  # user info
    ]:
        sent: list[httpx2.Request] = []

        def redirect(
            request: httpx2.Request, to: str = location, log: list[httpx2.Request] = sent
        ) -> httpx2.Response:
            log.append(request)
            return httpx2.Response(302, headers={"Location": to})

        dav = CalDAVClient(
            "https://caldav.example.com/", "me", "pw", transport=httpx2.MockTransport(redirect)
        )
        with pytest.raises(ConnectorError):
            await dav.calendars()
        assert [str(r.url) for r in sent] == ["https://caldav.example.com/"], location
        await dav.aclose()

    # A principal on another domain: refused before the request.
    sent = []

    def foreign_principal(request: httpx2.Request) -> httpx2.Response:
        sent.append(request)
        return httpx2.Response(
            207,
            text='<d:multistatus xmlns:d="DAV:"><d:response><d:href>/</d:href><d:propstat>'
            "<d:prop><d:current-user-principal><d:href>https://evil.example.net/p/</d:href>"
            "</d:current-user-principal></d:prop></d:propstat></d:response></d:multistatus>",
        )

    dav = CalDAVClient(
        "https://caldav.example.com/", "me", "pw", transport=httpx2.MockTransport(foreign_principal)
    )
    with pytest.raises(ConnectorError, match="허용된 주소 밖"):
        await dav.calendars()
    assert {r.url.host for r in sent} == {"caldav.example.com"}
    await dav.aclose()
    # A stored href elsewhere (a crafted link) is never written to or deleted.
    dav = CalDAVClient(
        "https://caldav.example.com/", "me", "pw", transport=httpx2.MockTransport(foreign_principal)
    )
    sent.clear()
    with pytest.raises(ConnectorError):
        await dav.delete("https://evil.example.net/x.ics", '"1"')
    with pytest.raises(ConnectorError):
        await dav.put("https://evil.example.net/cal/", "u", b"ics", None, None)
    assert sent == []
    await dav.aclose()


def test_only_icloud_shards_are_trusted_by_pattern() -> None:
    mine = CalDAVClient("https://my.caldav.example.com/", "me", "pw")
    assert mine.allowed("https://my.caldav.example.com/cal/")
    assert not mine.allowed("https://other.caldav.example.com/cal/")
    assert not mine.allowed("https://p123-caldav.icloud.com/")
    icloud = CalDAVClient("https://caldav.icloud.com/", "me", "pw")
    assert icloud.allowed("https://p123-caldav.icloud.com/123/calendars/")
    for host in [
        "evil.icloud.com",
        "p123-caldav.icloud.com.evil.net",
        "xp123-caldav.icloud.com",
        "p-caldav.icloud.com",
    ]:
        assert not icloud.allowed(f"https://{host}/"), host


def test_render_round_trips_through_parse() -> None:
    start = datetime(2026, 12, 8, 1, 0, tzinfo=UTC)
    fields = Fields("수업", start, start + timedelta(hours=1), location="공학관")
    uid, back = parse(render("event-x@argos", fields, NOW), caldav_sync.ZoneInfo("Asia/Seoul")) or (
        "",
        None,
    )
    assert uid == "event-x@argos" and back == fields
