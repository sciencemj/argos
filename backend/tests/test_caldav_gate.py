"""The one way to delete a synced event and to count a write as sent (`caldav_sync.Gate`):
its target is proved right before, and what can't be proved stays and is reported."""

# ruff: noqa: F401, F811 (fixtures of test_caldav_safety)
# pyright: reportUnusedImport=false

import ast
from datetime import timedelta
from pathlib import Path
from typing import Any

import httpx2
import pytest
from sqlalchemy import select
from test_caldav import API, HOME, NOW, connect, events, resolve, sync, vevent
from test_caldav_safety import (
    Answer,
    DavServer,
    Desk,
    app,
    conflicts,
    desk,
    fill,
    redirect,
    server,
    status_of,
    titles,
)

import argos
from argos import caldav_sync, services
from argos.caldav_sync import uid_of
from argos.models import Event, SourceLink

AT = NOW + timedelta(days=2)


def event(uid: str, title: str) -> bytes:
    return vevent(uid, title, AT, AT + timedelta(hours=1))


def only(server: DavServer, calendar: str) -> tuple[str, bytes]:
    [found] = server.in_calendar(calendar).items()
    return found


def writes(server: DavServer) -> list[str]:
    return [method for method, _, _ in server.requests]


@pytest.fixture
def told(desk: Desk) -> list[str]:
    bodies: list[str] = []

    async def notify(_title: str, body: str, _path: str) -> None:
        bodies.append(body)

    desk.app.state.connectors.notify = notify
    return bodies


# On the server --------------------------------------------------------------------------


@pytest.mark.parametrize("name", ["same name", "new name"])
def test_an_event_moved_to_a_calendar_that_is_not_ours_is_not_deleted_there(
    desk: Desk, server: DavServer, told: list[str], name: str
) -> None:
    client = desk.client
    made = desk.add("회의")
    connect(client)
    href, ics = only(server, "Argos · Work")
    other = server.add_calendar("Other")
    server.resources.pop(href)
    stem = href.rpartition("/")[2].removesuffix(".ics") if name == "same name" else "x"
    moved = server.store(other, stem, ics)
    client.delete(f"{API}/events/{made}")
    server.requests.clear()
    assert sync(client)["status"]["counts"]["returned"] == 1
    assert moved in server.resources and writes(server) == []
    assert titles(client) == ["회의"] and len(told) == 1 and "1개" in told[0]
    sync(client)
    assert moved in server.resources and len(told) == 1


def test_another_event_at_the_address_is_neither_deleted_nor_overwritten(
    desk: Desk, server: DavServer
) -> None:
    client = desk.client
    deleted, edited = desk.add("지울 일정"), desk.add("고칠 일정")
    connect(client)
    calendar = next(c for c in server.calendars_.values() if c.name == "Argos · Work")
    hrefs = list(server.in_calendar("Argos · Work"))
    for n, href in enumerate(hrefs):  # as a server reusing its names would leave them
        server.resources[href] = (calendar.url, f'"new{n}"', event(f"theirs{n}", f"남의 {n}"))
    client.delete(f"{API}/events/{deleted}")
    client.patch(f"{API}/events/{edited}", json={"title": "고친 일정"})
    server.requests.clear()
    for _ in range(2):
        sync(client)
        assert titles(client) == ["고친 일정", "남의 0", "남의 1"]
        assert writes(server) == [] and len(server.resources) == 2
    # Ours is not at its address: the user decides, and may delete it here.
    [row] = conflicts(client)
    assert row["gone"] and row["app_title"] == "고친 일정"
    assert resolve(client, "calendar", [row]) == {"done": 1, "kept": 0}
    sync(client)
    assert titles(client) == ["남의 0", "남의 1"] and len(server.resources) == 2


def test_two_events_that_swapped_addresses_stay_themselves(desk: Desk, server: DavServer) -> None:
    client = desk.client
    ids = {desk.add("가"), desk.add("나")}
    connect(client)
    a, b = server.in_calendar("Argos · Work")
    server.resources[a], server.resources[b] = server.resources[b], server.resources[a]
    before = {e["id"]: e["title"] for e in events(client)}
    sync(client)
    assert {e["id"]: e["title"] for e in events(client)} == before and set(before) == ids
    assert conflicts(client) == []


def test_a_version_argos_has_not_seen_is_not_deleted(desk: Desk, server: DavServer) -> None:
    client = desk.client
    made = desk.add("회의")
    connect(client)
    href, ics = only(server, "Argos · Work")
    # A note added on the phone: nothing Argos shows, but it would be lost.
    noted = ics.replace(b"END:VEVENT", b"DESCRIPTION:note\r\nEND:VEVENT")
    server.resources[href] = (server.resources[href][0], '"phone"', noted)
    client.delete(f"{API}/events/{made}")
    sync(client)
    assert server.resources[href][2] == noted and titles(client) == ["회의"]
    # Seen now: deleting it again does it.
    client.delete(f"{API}/events/{events(client)[0]['id']}")
    sync(client)
    assert href not in server.resources and titles(client) == []


def test_a_deadline_leaves_another_event_at_its_address_alone(
    desk: Desk, server: DavServer
) -> None:
    client = desk.client
    body = {"space_id": desk.work, "due_at": AT.isoformat()}
    tasks = [
        client.post(f"{API}/tasks", json={**body, "title": t}).json()["id"] for t in ("가", "나")
    ]
    connect(client)
    url = next(c.url for c in server.calendars_.values() if c.name == "Argos · Work")
    for n, href in enumerate(server.in_calendar("Argos · Work")):
        server.resources[href] = (url, f'"new{n}"', event(f"theirs{n}", f"남의 {n}"))
    client.patch(f"{API}/tasks/{tasks[0]}", json={"status": "done"})
    client.patch(f"{API}/tasks/{tasks[1]}", json={"title": "나 (수정)"})
    for _ in range(2):
        sync(client)
        assert {uid_of(caldav_sync.RemoteItem("", None, i)) for i in contents(server)} >= {
            "theirs0",
            "theirs1",
        }
    assert titles(client) == ["남의 0", "남의 1"]


def contents(server: DavServer) -> list[bytes]:
    return [ics for _, _, ics in server.resources.values()]


# In Argos -------------------------------------------------------------------------------


def test_delete_all_takes_only_the_rows_shown_as_they_were_shown(
    desk: Desk, server: DavServer
) -> None:
    client = desk.client
    hrefs = fill(server, 26)
    connect(client)
    stored = {h: server.resources.pop(h) for h in hrefs[:14]}
    sync(client)
    shown = conflicts(client)
    assert len(shown) == 14 and len(titles(client)) == 26
    by_title = {r["app_title"]: r for r in shown}
    # Meanwhile: ten are back, one of them in another calendar and one with a new name...
    for href in hrefs[:8]:
        server.resources[href] = stored[href]
    server.store(server.add_calendar("Other"), "x", stored[hrefs[8]][2])
    server.store(server.calendars_[f"{HOME}home/"], "y", stored[hrefs[9]][2])
    # ...one was edited in Argos, and one is gone that was not on the list.
    edited = next(e["id"] for e in events(client) if e["title"] == "일정 10")
    client.patch(f"{API}/events/{edited}", json={"title": "고침"})
    server.resources.pop(hrefs[25])
    assert resolve(client, "calendar", shown) == {"done": 3, "kept": 11}
    left = set(titles(client))
    assert {f"일정 {n}" for n in (*range(10), 25)} | {"고침"} <= left and len(left) == 23
    assert not {"일정 11", "일정 12", "일정 13"} & left and len(by_title) == 14
    # An old list again does nothing, and what is back needs no decision any more.
    assert resolve(client, "calendar", shown) == {"done": 0, "kept": 14}
    sync(client)
    assert [c["app_title"] for c in conflicts(client)] == ["고침"]


@pytest.mark.parametrize("code", [200, 302, 403, 500, 503])
def test_delete_all_needs_an_answer_of_the_calendar(
    desk: Desk, server: DavServer, code: int
) -> None:
    client = desk.client
    fill(server, 12)
    connect(client)
    server.resources.clear()
    sync(client)
    shown = conflicts(client)
    assert len(shown) == 12
    server.wrong = redirect(code) if code == 302 else status_of(code)
    server.when = lambda r: r.method == "GET"
    assert resolve(client, "calendar", shown) == {"done": 0, "kept": 12}
    server.when = lambda _r: True
    body = {"keep": "calendar", "rows": [{k: r[k] for k in ("id", "version")} for r in shown]}
    response = client.post(f"{API}/connectors/caldav/conflicts", json=body)
    assert response.status_code == 422 and response.json()["code"] == "calendar_unreachable"
    assert len(titles(client)) == 12


@pytest.mark.parametrize("change", ["moved on the phone", "edited in Argos"])
def test_a_change_at_the_last_moment_keeps_the_event(
    desk: Desk, server: DavServer, change: str
) -> None:
    client = desk.client
    gone, *_ = fill(server, 5)
    other = server.add_calendar("Other")
    connect(client)
    ics = server.resources.pop(gone)[2]
    asked: list[str] = []

    async def before(request: httpx2.Request) -> None:
        if request.method != "GET":
            return
        asked.append(str(request.url))
        if change == "moved on the phone" and len(asked) == 1:
            server.store(other, "x", ics)  # after the calendars were listed
        if change == "edited in Argos" and len(asked) == 2:  # the last look at it
            async with desk.app.state.sessionmaker() as session:
                row = await session.scalar(select(Event).where(Event.title == "일정 0"))
                await services.update(
                    session, desk.app.state.hub, Event, row.id, {"title": "고침"}, "user"
                )

    server.before = before
    ids = {e["id"] for e in events(client)}
    sync(client)
    assert asked and {e["id"] for e in events(client)} == ids
    server.before = None
    sync(client)
    assert {e["id"] for e in events(client)} == ids


def test_an_event_the_calendar_never_showed_is_not_deleted(desk: Desk, server: DavServer) -> None:
    client = desk.client
    desk.add("유일한 사본")
    fill(server, 5)
    connect(client)

    async def as_sent_by_an_older_argos(session: Any) -> None:
        uid = "event-%@argos"
        link = await session.scalar(select(SourceLink).where(SourceLink.uid.like(uid)))
        link.etag = None  # it ended at a login page and counted as sent
        await session.commit()

    desk.write(as_sent_by_an_older_argos)
    server.resources.pop(only(server, "Argos · Work")[0])
    sync(client)
    assert "유일한 사본" in titles(client)
    assert [c["app_title"] for c in conflicts(client)] == ["유일한 사본"]


# Sent -----------------------------------------------------------------------------------

NOT_WRITTEN: dict[str, Answer] = {
    **{f"redirect {n}": redirect(n) for n in (301, 302, 303, 307, 308)},
    "page": status_of(200),
    "page with an ETag": lambda _r: httpx2.Response(200, text="<html>", headers={"ETag": '"p"'}),
    "created, but no ETag and nothing there": status_of(201),
    "accepted": status_of(202),
    "not modified": status_of(304),
}


@pytest.mark.parametrize("kind", NOT_WRITTEN)
def test_a_write_that_did_not_happen_does_not_count(
    desk: Desk, server: DavServer, kind: str
) -> None:
    client = desk.client
    kept = desk.add("있던 일정")
    due = {"space_id": desk.work, "title": "과제", "due_at": AT.isoformat()}
    task = client.post(f"{API}/tasks", json=due).json()["id"]
    fill(server, 5)
    connect(client)
    old = dict(server.resources)
    desk.add("새 일정")
    client.patch(f"{API}/events/{kept}", json={"title": "고친 일정"})
    client.patch(f"{API}/tasks/{task}", json={"title": "고친 과제"})
    gone = desk.add("지울 일정")
    server.login, server.wrong = 200, NOT_WRITTEN[kind]
    server.when = lambda r: r.method in ("PUT", "DELETE", "MKCALENDAR", "PROPPATCH")
    before = titles(client)
    for _ in range(3):
        sync(client)
        assert titles(client) == before and server.resources == old
    client.delete(f"{API}/events/{gone}")
    server.wrong = None
    assert sync(client)["status"]["state"] == "ok"
    assert sync(client)["status"]["conflicts"] == 0
    assert titles(client) == [t for t in before if t != "지울 일정"]
    there = b"".join(server.in_calendar("Argos · Work").values()).decode()
    assert all(t in there for t in ("새 일정", "고친 일정", "고친 과제"))
    assert len(server.in_calendar("Argos · Work")) == 3


@pytest.mark.parametrize("kind", NOT_WRITTEN)
def test_a_deletion_that_did_not_happen_does_not_count(
    desk: Desk, server: DavServer, kind: str
) -> None:
    client = desk.client
    made = desk.add("회의")
    connect(client)
    client.delete(f"{API}/events/{made}")
    server.login, server.wrong = 200, NOT_WRITTEN[kind]
    server.when = lambda r: r.method == "DELETE"
    sync(client)
    assert titles(client) == []
    server.wrong = None
    sync(client)
    assert server.in_calendar("Argos · Work") == {} and titles(client) == []


def test_a_write_answered_without_an_etag_is_read_back(desk: Desk, server: DavServer) -> None:
    client = desk.client
    made = desk.add("회의")
    server.etags = False
    connect(client)
    href, _ = only(server, "Argos · Work")

    async def etag(session: Any) -> str:
        return (await session.scalar(select(SourceLink))).etag

    assert desk.write(etag) == server.resources[href][1]
    client.patch(f"{API}/events/{made}", json={"title": "회의 2"})
    sync(client)
    assert desk.write(etag) == server.resources[href][1]
    server.requests.clear()
    sync(client)
    assert writes(server) == [] and "회의 2" in server.resources[href][2].decode()


# No way around it -----------------------------------------------------------------------

# Every place that deletes, forgets or marks as sent, by (function, what it does). A new one
# goes through `Gate`, and is added here once it does.
PLACES = {
    ("Gate.delete_there", "server.delete"),
    ("Gate.delete_here", "services.delete"),
    ("Gate.delete_here", "GONE"),
    ("Gate.send", "server.put"),
    ("Syncer._delete_there", "GONE"),  # the event is not in Argos any more
    ("_resolve", "GONE"),  # keeps the event: only its link is dropped
    ("Syncer._unseat", "session.delete"),  # a deadline's link
    ("Syncer._push_tasks", "session.delete"),  # a deadline's link
    ("_free", "delete()"),  # links of events that are gone
    # ETag and hash of what the calendar itself showed, or of what `Gate.send` returned:
    ("Syncer._import", "sent"),
    ("Syncer._known", "sent"),
    ("Syncer._reconcile", "sent"),
    ("Syncer._push_new", "sent"),
    ("Syncer._push_task", "sent"),
    ("_resolve", "sent"),
    ("_resolve.take", "sent"),
}


def places(path: Path) -> set[tuple[str, str]]:
    found: set[tuple[str, str]] = set()

    def visit(node: ast.AST, where: str) -> None:
        for child in ast.iter_child_nodes(node):
            inside = where
            if isinstance(child, ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef):
                inside = f"{where}.{child.name}".lstrip(".")
            if isinstance(child, ast.Call):
                call = ast.unparse(child.func)
                owner, _, name = call.rpartition(".")
                last = owner.rpartition(".")[2].lstrip("_")
                if name in ("delete", "put") and last in ("server", "services", "session"):
                    found.add((where, f"{last}.{name}"))
                elif call == "delete":
                    found.add((where, "delete()"))
                if any(k.arg in ("etag", "content_hash") for k in child.keywords):
                    found.add((where, "sent"))
            if isinstance(child, ast.Assign):
                targets = " ".join(ast.unparse(t) for t in child.targets)
                if ".object_type" in targets and "GONE" in ast.unparse(child.value):
                    found.add((where, "GONE"))
                if ".etag" in targets or ".content_hash" in targets:
                    found.add((where, "sent"))
            visit(child, inside)

    visit(ast.parse(path.read_text()), "")
    return found


def test_nothing_is_deleted_or_marked_as_sent_around_the_gate() -> None:
    root = Path(argos.__file__).parent
    assert places(root / "caldav_sync.py") == PLACES
    for path in root.glob("*.py"):  # whoever else has a calendar server at hand
        if path.name != "caldav_sync.py" and "server_factory" in path.read_text():
            assert not {p for p in places(path) if p[1].startswith("server.")}, path.name


# Edits --------------------------------------------------------------------------------------


def test_an_unsent_edit_survives_a_move_to_a_calendar_that_is_not_ours(
    desk: Desk, server: DavServer
) -> None:
    client = desk.client
    made = desk.add("회의")
    connect(client)
    href, ics = only(server, "Argos · Work")
    other = server.add_calendar("Other")
    client.patch(f"{API}/events/{made}", json={"title": "앱에서 고침", "notes": "준비물"})
    server.resources.pop(href)
    moved = server.store(other, "x", ics)
    assert sync(client)["status"]["conflicts"] == 1 and titles(client) == ["앱에서 고침"]
    # The phone edits it too: the choice shows that version, and nothing is overwritten.
    server.store(other, "x", ics.replace("회의".encode(), "폰에서 고침".encode()))
    assert sync(client)["status"]["conflicts"] == 1 and titles(client) == ["앱에서 고침"]
    [row] = conflicts(client)
    assert row["read_only"] and row["calendar_title"] == "폰에서 고침"
    # Argos can't write there: its version goes on as an event of its own.
    assert resolve(client, "app", [row]) == {"done": 1, "kept": 0}
    server.requests.clear()
    sync(client)
    assert titles(client) == ["앱에서 고침", "폰에서 고침"] and conflicts(client) == []
    assert writes(server) == ["PUT"] and moved in server.resources
    assert "앱에서 고침" in only(server, "Argos · Work")[1].decode()
    [kept] = [e for e in events(client) if e["title"] == "앱에서 고침"]
    assert kept["notes"] == "준비물" and kept["id"] != made
    server.requests.clear()
    sync(client)
    assert writes(server) == [] and len(events(client)) == 2


def test_skipped_days_are_sent_once_and_stay(desk: Desk, server: DavServer) -> None:
    client = desk.client
    days = [(AT + timedelta(days=n)).date().isoformat() for n in range(5)]
    body = {"title": "약 먹기", "start_date": days[0], "end_date": days[1], "rrule": "FREQ=DAILY"}
    made = client.post(f"{API}/events", json={**body, "space_id": desk.work}).json()["id"]
    connect(client)
    for skipped in ([days[1]], [days[3], days[1]], []):  # in the order they were skipped
        client.patch(f"{API}/events/{made}", json={"exdates": skipped or None})
        server.requests.clear()
        sync(client)
        assert writes(server) == ["PUT"]
        for _ in range(3):
            sync(client)
        assert writes(server) == ["PUT"]
        there = caldav_sync.parse(only(server, "Argos · Work")[1], caldav_sync.ZoneInfo("UTC"))
        assert there and (there[1].exdates or []) == sorted(skipped)
        assert (events(client)[0]["exdates"] or []) == skipped


def test_an_undone_event_goes_back_to_the_calendar(desk: Desk, server: DavServer) -> None:
    """Back in the calendar, without what only the
    calendar knew."""
    client = desk.client
    desk.add("회의")
    connect(client)
    [(href, ics)] = server.in_calendar("Argos · Work").items()
    alarm = b"BEGIN:VALARM\r\nACTION:DISPLAY\r\nTRIGGER:-PT10M\r\nEND:VALARM\r\nEND:VEVENT"
    server.resources.pop(href)
    server.store(
        next(c for c in server.calendars_.values() if c.name == "Argos · Work"),
        href.rsplit("/", 1)[1].removesuffix(".ics"),
        ics.replace(b"END:VEVENT", alarm),
    )
    sync(client)
    [row] = events(client)
    client.delete(f"{API}/events/{row['id']}")
    sync(client)
    assert server.in_calendar("Argos · Work") == {}
    log = client.get(f"{API}/events-log", params={"object_type": "event"}).json()
    client.post(f"{API}/events-log/{log[0]['id']}/undo")
    sync(client)
    [back] = server.in_calendar("Argos · Work").values()
    assert "회의".encode() in back and b"VALARM" not in back
    assert [e["id"] for e in events(client)] == [row["id"]]
