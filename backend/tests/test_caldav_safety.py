"""What the calendar sync must never do: delete an event nobody deleted, make a second one
of an event it knows, or lose where its text came from. The real client talks to an
in-memory server over HTTP that can also answer wrongly."""

import itertools
import re
from collections.abc import Awaitable, Callable, Iterator
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

import httpx2
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from test_caldav import API, HOME, NOW, FakeCalDAV, connect, events, resolve, space, sync, vevent

from argos import caldav_sync, i18n, services
from argos.caldav_sync import CalDAVClient, PreconditionFailed, parse, too_many
from argos.config import Settings
from argos.main import create_app
from argos.models import Event, SourceLink

BASE = "https://caldav.example.com/"
Answer = Callable[[httpx2.Request], httpx2.Response]


def multistatus(*found: tuple[str, str]) -> httpx2.Response:
    body = "".join(
        f"<d:response><d:href>{href}</d:href><d:propstat><d:prop>{prop}</d:prop>"
        "</d:propstat></d:response>"
        for href, prop in found
    )
    return httpx2.Response(
        207,
        text='<d:multistatus xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav">'
        f"{body}</d:multistatus>",
    )


class DavServer(FakeCalDAV):
    """FakeCalDAV over HTTP. `wrong` answers the requests `when` picks."""

    def __init__(self) -> None:
        super().__init__()
        self.wrong: Answer | None = None
        self.when: Callable[[httpx2.Request], bool] = lambda _r: True
        self.empty_lists = False
        self.login = 404  # what the login page answers
        self.etags = True  # whether a PUT is answered with one
        self.before: Callable[[httpx2.Request], Awaitable[None]] | None = None

    async def handle(self, request: httpx2.Request) -> httpx2.Response:
        method, url, path = request.method, str(request.url), request.url.path
        if self.before is not None:
            await self.before(request)
        if path == "/login":
            page = "<html>sign in</html>"
            return httpx2.Response(self.login, text=page, headers={"ETag": '"page"'})
        if self.wrong is not None and self.when(request):
            return self.wrong(request)
        kind = "<d:resourcetype><d:collection/><c:calendar/></d:resourcetype>"
        if method == "PROPFIND" and path == "/":
            here = "<d:current-user-principal><d:href>/p/</d:href></d:current-user-principal>"
            return multistatus(("/", here))
        if method == "PROPFIND" and path == "/p/":
            home = "<c:calendar-home-set><d:href>/home/</d:href></c:calendar-home-set>"
            return multistatus(("/p/", home))
        if method == "PROPFIND" and url == HOME:
            return multistatus(
                *(
                    (urlsplit(c.url).path, f"{kind}<d:displayname>{c.name}</d:displayname>")
                    for c in self.calendars_.values()
                )
            )
        if method == "PROPFIND":
            return multistatus((path, kind)) if url in self.calendars_ else httpx2.Response(404)
        if method == "MKCALENDAR":
            name = re.search(r"displayname>(.*?)<", request.content.decode())
            assert name
            self.calendars_[url] = caldav_sync.RemoteCalendar(url, name[1])
            return httpx2.Response(201)
        if method == "REPORT":
            start, end = (
                datetime.strptime(t, "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC)
                for t in re.findall(r"\d{8}T\d{6}Z", request.content.decode())
            )
            items = [] if self.empty_lists else await self.items(url, start, end)
            return multistatus(
                *(
                    (
                        urlsplit(i.href).path,
                        f"<d:getetag>{i.etag}</d:getetag>"
                        f"<c:calendar-data>{i.ics.decode()}</c:calendar-data>",
                    )
                    for i in items
                )
            )
        if method == "GET":
            found = await self.read(url)
            if found is None:
                return httpx2.Response(404)
            return httpx2.Response(200, content=found.ics, headers={"ETag": found.etag or ""})
        if method == "PUT":
            new = request.headers.get("If-None-Match") == "*"
            try:
                _, etag = await self.put(
                    f"{url.rpartition('/')[0]}/",
                    "",
                    request.content,
                    url,
                    None if new else request.headers.get("If-Match"),
                )
            except PreconditionFailed:
                return httpx2.Response(412)
            return httpx2.Response(201, headers={"ETag": etag or ""} if self.etags else {})
        assert method == "DELETE", method
        try:
            await self.delete(url, request.headers["If-Match"])
        except PreconditionFailed:
            return httpx2.Response(412)
        return httpx2.Response(204)


@pytest.fixture
def server() -> DavServer:
    return DavServer()


@pytest.fixture
def app(settings: Settings, server: DavServer) -> Iterator[tuple[Any, TestClient]]:
    application = create_app(settings)
    with TestClient(application) as client:
        module = application.state.connectors.module("caldav")
        module.server_factory = lambda *_: CalDAVClient(  # pyright: ignore
            BASE, "me", "pw", httpx2.MockTransport(server.handle)
        )
        yield application, client


def status_of(code: int) -> Answer:
    return lambda _r: httpx2.Response(code, text="<html>sign in</html>")


def redirect(code: int) -> Answer:
    """To a login page of the same host, which is not there: 404 in the end."""
    return lambda _r: httpx2.Response(code, headers={"Location": f"{BASE}login"})


def time_out(request: httpx2.Request) -> httpx2.Response:
    raise httpx2.ReadTimeout("slow", request=request)


def off_line(request: httpx2.Request) -> httpx2.Response:
    raise httpx2.ConnectError("no route", request=request)


WRONG: dict[str, Answer] = {
    **{f"redirect {n}": redirect(n) for n in (301, 302, 303, 307, 308)},
    **{str(n): status_of(n) for n in (200, 401, 403, 404, 410, 429, 500, 502, 503)},
    "time-out": time_out,
    "off-line": off_line,
}
WHERE: dict[str, Callable[[httpx2.Request], bool]] = {
    "everywhere": lambda _r: True,
    "from the lists on": lambda r: r.method != "PROPFIND",
    "at each event": lambda r: r.method == "GET",
    "at events and calendars": lambda r: (
        r.method == "GET" or (r.method == "PROPFIND" and r.headers["Depth"] == "0")
    ),
}


def fill(server: DavServer, count: int, calendar: str = "Home") -> list[str]:
    home = server.add_calendar(calendar)
    start = NOW + timedelta(days=1)
    return [
        server.store(
            home, f"e{n}", vevent(f"{calendar}{n}", f"일정 {n}", start, start + timedelta(hours=1))
        )
        for n in range(count)
    ]


def titles(client: TestClient) -> list[str]:
    return sorted(e["title"] for e in events(client))


def conflicts(client: TestClient) -> list[dict[str, Any]]:
    return client.get(f"{API}/connectors/caldav/conflicts").json()


# Deleting needs proof -------------------------------------------------------------------


@pytest.mark.parametrize("where", WHERE)
@pytest.mark.parametrize("kind", WRONG)
def test_no_wrong_answer_deletes_events(
    app: tuple[Any, TestClient], server: DavServer, kind: str, where: str
) -> None:
    _, client = app
    fill(server, 12)
    connect(client)
    before = titles(client)
    assert len(before) == 12
    server.empty_lists, server.wrong, server.when = True, WRONG[kind], WHERE[where]
    for _ in range(2):
        sync(client)
        assert titles(client) == before
    # All well again: nothing is left to decide, nothing was made twice.
    server.empty_lists, server.wrong = False, None
    assert sync(client)["status"]["state"] == "ok"
    assert titles(client) == before and conflicts(client) == []


@pytest.mark.parametrize("kind", WRONG)
def test_one_event_is_deleted_only_on_404_and_410(
    app: tuple[Any, TestClient], server: DavServer, kind: str
) -> None:
    _, client = app
    gone, *_ = fill(server, 5)
    connect(client)
    server.resources.pop(gone)
    server.wrong, server.when = WRONG[kind], lambda r: r.method == "GET"
    sync(client)
    assert ("일정 0" in titles(client)) is (kind not in ("404", "410"))
    assert len(titles(client)) >= 4


def test_the_calendar_itself_must_answer(app: tuple[Any, TestClient], server: DavServer) -> None:
    _, client = app
    gone, *_ = fill(server, 5)
    connect(client)
    server.resources.pop(gone)
    server.when = lambda r: r.method == "PROPFIND" and str(r.url) == f"{HOME}home/"
    for kind in WRONG:
        server.wrong = WRONG[kind]
        sync(client)
        assert len(titles(client)) == 5, kind
    server.wrong = None
    sync(client)
    assert len(titles(client)) == 4


def test_an_empty_list_alone_deletes_nothing(
    app: tuple[Any, TestClient], server: DavServer
) -> None:
    _, client = app
    fill(server, 12)
    connect(client)
    server.empty_lists = True
    sync(client)
    assert len(titles(client)) == 12 and conflicts(client) == []
    # Not even one calendar: an answer that can't be right.
    server.empty_lists = False
    calendars, server.calendars_ = server.calendars_, {}
    assert "비어 있어요" in sync(client)["status"]["last_error"]
    assert len(titles(client)) == 12 and server.calendars_ == {}
    server.calendars_ = calendars


def test_the_brake(app: tuple[Any, TestClient], server: DavServer) -> None:
    assert [too_many(n, 100) for n in (1, 10, 11)] == [False, False, True]
    assert [too_many(n, 4) for n in (1, 2, 3)] == [False, False, True]
    application, client = app
    told: list[str] = []

    async def notify(_title: str, body: str, _path: str) -> None:
        told.append(body)

    application.state.connectors.notify = notify
    hrefs = fill(server, 30)
    connect(client)
    kept = {h: server.resources.pop(h) for h in hrefs[:11]}
    assert sync(client)["status"]["conflicts"] == 11
    assert len(titles(client)) == 30
    assert len(told) == 1 and "11개" in told[0] and "일정 0" not in told[0]
    sync(client)
    assert len(told) == 1  # once
    # They come back: nothing to decide any more. Gone again, the user decides.
    server.resources.update(kept)
    assert sync(client)["status"]["conflicts"] == 0 and len(titles(client)) == 30
    for href in hrefs[:11]:
        server.resources.pop(href)
    sync(client)
    first, second, *_ = waiting = conflicts(client)
    assert len(waiting) == 11 and all(c["gone"] for c in waiting)
    assert resolve(client, "calendar", [first]) == {"done": 1, "kept": 0}
    assert resolve(client, "app", [second]) == {"done": 1, "kept": 0}
    sync(client)
    assert first["app_title"] not in titles(client) and second["app_title"] in titles(client)
    # What the user kept is Argos's own now, in the calendar Argos writes to.
    [mine] = server.in_calendar("Argos").values()
    assert second["app_title"] in mine.decode()
    # The old one coming back is that same event, not a second one.
    server.resources.update(kept)
    sync(client)
    assert titles(client).count(second["app_title"]) == 1


def test_a_calendar_that_is_not_listed_keeps_its_events(
    app: tuple[Any, TestClient], server: DavServer
) -> None:
    _, client = app
    fill(server, 2)
    fill(server, 6, "Work")
    connect(client)
    server.calendars_.pop(f"{HOME}home/")
    sync(client)
    assert len(titles(client)) == 8 and [c["gone"] for c in conflicts(client)] == [True, True]


@pytest.mark.parametrize(
    ("count", "said"), [(1, "1 event that is gone"), (2, "2 events that are gone")]
)
def test_the_notice_in_english(
    app: tuple[Any, TestClient], server: DavServer, count: int, said: str
) -> None:
    application, client = app
    told: list[str] = []

    async def notify(title: str, body: str, _path: str) -> None:
        told.append(f"{title}: {body}")

    application.state.connectors.notify = notify
    fill(server, count)
    connect(client)
    server.calendars_.pop(f"{HOME}home/")
    i18n.set_language("en")
    sync(client)
    assert len(told) == 1 and told[0].startswith(f"Calendar sync: Argos kept {said}")


def test_an_unsent_change_is_kept_when_the_event_is_gone(
    app: tuple[Any, TestClient], server: DavServer
) -> None:
    _, client = app
    fill(server, 6)
    work = space(client, "Work")["id"]
    body = {"space_id": work, "starts_at": (NOW + timedelta(days=2)).isoformat()}
    mine = [
        client.post(f"{API}/events", json={**body, "title": t}).json()["id"] for t in ("가", "나")
    ]
    connect(client)
    for href in server.in_calendar("Argos · Work"):
        server.resources.pop(href)
    for event_id in mine:
        client.patch(f"{API}/events/{event_id}", json={"title": f"고침 {event_id[:4]}"})
    sync(client)
    assert {f"고침 {i[:4]}" for i in mine} <= set(titles(client))
    waiting = {c["app_title"]: c for c in conflicts(client)}
    assert len(waiting) == 2 and all(c["gone"] for c in waiting.values())
    for event_id, keep in zip(mine, ("app", "calendar"), strict=True):
        assert resolve(client, keep, [waiting[f"고침 {event_id[:4]}"]])["done"] == 1
    sync(client)
    [sent] = server.in_calendar("Argos · Work").values()
    assert f"고침 {mine[0][:4]}" in sent.decode()
    assert f"고침 {mine[1][:4]}" not in titles(client)


def test_a_write_that_ended_at_a_login_page_did_not_happen(
    app: tuple[Any, TestClient], server: DavServer
) -> None:
    _, client = app
    connect(client)
    work = space(client, "Work")["id"]
    body = {"space_id": work, "title": "회의", "starts_at": (NOW + timedelta(days=2)).isoformat()}
    client.post(f"{API}/events", json=body)
    server.wrong = lambda _r: httpx2.Response(302, headers={"Location": f"{HOME}ok"})
    server.when = lambda r: r.method in ("PUT", "DELETE")
    assert sync(client)["status"]["state"] == "error"
    server.wrong = None
    sync(client)
    assert titles(client) == ["회의"] and len(server.in_calendar("Argos · Work")) == 1


# One event, whatever its address --------------------------------------------------------


class Desk:
    """A public and a private space, and an agent that read the private one."""

    def __init__(self, application: Any, client: TestClient) -> None:
        self.app, self.client = application, client
        self.work = space(client, "Work")["id"]
        diary = {"name": "일기", "slug": "diary", "private": True}
        self.diary = client.post(f"{API}/spaces", json=diary).json()["id"]

    def write(self, work: Callable[[Any], Any]) -> Any:
        async def go() -> Any:
            async with self.app.state.sessionmaker() as session:
                return await work(session)

        assert self.client.portal is not None
        return self.client.portal.call(go)

    def add(self, title: str, *sources: str) -> str:
        at = NOW + timedelta(days=2)
        data = {"space_id": self.work, "title": title, "sources": sources, "starts_at": at}

        async def create(session: Any) -> str:
            row = await services.create(session, self.app.state.hub, Event, data, "agent:argos")
            return row.id

        return self.write(create)

    def sources(self, title: str) -> set[str]:
        async def read(session: Any) -> set[str]:
            row = await session.scalar(select(Event).where(Event.title == title))
            return set(row.sources)

        return self.write(read)


@pytest.fixture
def desk(app: tuple[Any, TestClient]) -> Desk:
    return Desk(*app)


def test_an_event_that_comes_back_under_another_address_keeps_its_sources(
    desk: Desk, server: DavServer
) -> None:
    client = desk.client
    event = desk.add("이혼 상담", desk.diary)
    connect(client)
    came = desk.sources("이혼 상담")
    assert desk.diary in came
    home, other = server.add_calendar("Home"), server.add_calendar("Other")
    names = itertools.count()

    def store_at(cal: Any) -> str:
        return server.store(cal, f"new{next(names)}", ics)

    # Moved on the phone, also to a calendar Argos does not write to.
    [(href, ics)] = server.in_calendar("Argos · Work").items()
    server.resources.pop(href)
    moved = store_at(home)
    sync(client)
    [row] = events(client)
    assert row["id"] == event and desk.sources("이혼 상담") == came
    # A copy next to it is not a second event.
    copy = store_at(other)
    sync(client)
    assert [e["id"] for e in events(client)] == [event]
    # Deleted there, and back later at a third address: a new row, the same sources.
    server.resources.pop(moved)
    server.resources.pop(copy)
    fill(server, 3)
    sync(client)
    assert "이혼 상담" not in titles(client)
    store_at(other)
    sync(client)
    [again] = [e for e in events(client) if e["title"] == "이혼 상담"]
    assert again["id"] != event and came <= desk.sources("이혼 상담")
    # Also with every link lost (a new sign-in, a restored database), and when deleted here.
    client.delete(f"{API}/events/{again['id']}")

    async def lose_links(session: Any) -> None:
        for link in await session.scalars(select(SourceLink)):
            await session.delete(link)
        await session.commit()

    desk.write(lose_links)
    sync(client)
    assert came <= desk.sources("이혼 상담")


def test_a_lost_link_is_found_again_by_the_uid(desk: Desk, server: DavServer) -> None:
    client = desk.client
    event = desk.add("발표")
    connect(client)

    async def lose_links(session: Any) -> None:
        for link in await session.scalars(select(SourceLink)):
            await session.delete(link)
        await session.commit()

    desk.write(lose_links)
    server.requests.clear()
    sync(client)
    assert [e["id"] for e in events(client)] == [event]
    assert server.requests == [] and conflicts(client) == []
    client.patch(f"{API}/events/{event}", json={"title": "발표 (연기)"})
    sync(client)
    [ics] = server.in_calendar("Argos · Work").values()
    parsed = parse(ics, ZoneInfo("UTC"))
    assert parsed and parsed[1].title == "발표 (연기)"
