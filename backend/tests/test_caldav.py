"""Two-way iCloud calendar sync (PLAN Phase 7b) against a fake CalDAV server, plus the
CalDAV client's requests against canned iCloud-style responses."""

# pyright: reportUnknownMemberType=false

import asyncio
import base64
import hashlib
import itertools
import json
import threading
import time
from collections.abc import Callable, Iterator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import httpx2
import keyring.errors
import pytest
from fastapi.testclient import TestClient
from icalendar import Calendar
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from argos import caldav_sync, providers, services
from argos.caldav_sync import (
    AuthError,
    CalDAVClient,
    PreconditionFailed,
    RemoteCalendar,
    RemoteItem,
)
from argos.classifier import ClassifierError, ClassifyContext, Suggestion
from argos.config import Settings
from argos.main import create_app
from argos.models import AppSetting, Event, SourceLink, Task

PASSWORD = "abcd-efgh-ijkl-mnop"
HOME = "https://p01-caldav.icloud.com/123/calendars/"


class FakeCalDAV:
    """In-memory calendars with ETags that change on every write, like a server."""

    def __init__(self) -> None:
        self.calendars_: dict[str, RemoteCalendar] = {}
        self.resources: dict[str, tuple[str, str, bytes]] = {}  # href → (calendar, etag, ics)
        self.requests: list[tuple[str, str, str | None]] = []  # (method, href, if-match)
        self._etags = itertools.count(1)

    def add_calendar(self, name: str) -> RemoteCalendar:
        cal = RemoteCalendar(f"{HOME}{name.lower()}/", name)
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
        return list(self.calendars_.values())

    async def create_calendar(self, name: str) -> RemoteCalendar:
        self.requests.append(("MKCALENDAR", name, None))
        return self.add_calendar(name)

    async def items(self, calendar_url: str, start: datetime, end: datetime) -> list[RemoteItem]:
        return [
            RemoteItem(href, etag, ics)
            for href, (cal, etag, ics) in self.resources.items()
            if cal == calendar_url
        ]

    async def put(
        self, calendar_url: str, uid: str, ics: bytes, href: str | None, etag: str | None
    ) -> tuple[str, str | None]:
        target = href or f"{calendar_url}{uid}.ics"
        self.requests.append(("PUT", target, etag))
        if etag is not None and self.resources[target][1] != etag:
            raise PreconditionFailed("changed")
        if href is None and target in self.resources:
            raise PreconditionFailed("exists")  # If-None-Match: *
        new = f'"{next(self._etags)}"'
        self.resources[target] = (calendar_url, new, ics)
        return target, new

    async def delete(self, href: str, etag: str | None) -> None:
        self.requests.append(("DELETE", href, etag))
        self.resources.pop(href, None)

    async def rename(self, url: str, name: str) -> None:
        self.requests.append(("PROPPATCH", url, name))
        self.calendars_[url] = RemoteCalendar(url, name)


class FakeKeychain:
    def __init__(self) -> None:
        self.saved: dict[str, str] = {}

    def get(self, username: str) -> str | None:
        return self.saved.get(username)

    def set(self, username: str, password: str) -> None:
        self.saved[username] = password

    def delete(self, username: str) -> None:
        self.saved.pop(username, None)


def vevent(
    uid: str,
    summary: str,
    start: str,
    end: str | None = None,
    *,
    rrule: str | None = None,
    extra: str = "",
) -> bytes:
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//Apple Inc.//iPhone//EN",
        "BEGIN:VEVENT",
        f"UID:{uid}",
        "DTSTAMP:20260901T000000Z",
        f"SUMMARY:{summary}",
        f"DTSTART{start}",
    ]
    if end:
        lines.append(f"DTEND{end}")
    if rrule:
        lines.append(f"RRULE:{rrule}")
    if extra:
        lines.append(extra)
    lines += ["END:VEVENT", "END:VCALENDAR", ""]
    return "\r\n".join(lines).encode()


@pytest.fixture
def server() -> FakeCalDAV:
    fake = FakeCalDAV()
    fake.add_calendar("개인")
    fake.add_calendar("학교")
    return fake


@pytest.fixture
def keychain() -> FakeKeychain:
    return FakeKeychain()


@pytest.fixture
def app(settings: Settings, server: FakeCalDAV, keychain: FakeKeychain) -> Iterator[TestClient]:
    def factory(config: Settings, username: str, password: str) -> FakeCalDAV:
        if password != PASSWORD:

            class Refusing(FakeCalDAV):
                async def calendars(self) -> list[RemoteCalendar]:
                    raise AuthError("애플 ID나 앱 전용 암호가 맞지 않아요")

            return Refusing()
        return server

    with TestClient(create_app(settings)) as client:
        sync = client.app.state.calendar_sync  # type: ignore[attr-defined]
        sync.keychain = keychain
        sync.server_factory = factory
        yield client


def connect(client: TestClient) -> dict[str, Any]:
    response = client.put(
        "/api/v1/settings/icloud", json={"username": "me@icloud.com", "password": PASSWORD}
    )
    assert response.status_code == 200, response.text
    return response.json()


def sync(client: TestClient) -> dict[str, int]:
    status = client.post("/api/v1/calendar/sync").json()["status"]
    assert status["last_error"] is None, status["last_error"]
    return status["last_result"]


def events(client: TestClient, days: int = 30) -> list[dict[str, Any]]:
    start = datetime(2026, 10, 1, tzinfo=UTC)
    return client.get(
        "/api/v1/events",
        params={"start": start.isoformat(), "end": (start + timedelta(days=days)).isoformat()},
    ).json()


def channel_named(client: TestClient, name: str) -> str:
    channels = client.get("/api/v1/channels").json()["channels"]
    return next(c["id"] for c in channels if c["name"] == name)


def area_named(client: TestClient, name: str) -> str:
    areas = client.get("/api/v1/channels").json()["areas"]
    return next(a["id"] for a in areas if a["name"] == name)


def set_options(client: TestClient, *, push_tasks: bool = True, split_areas: bool = True) -> None:
    response = client.put(
        "/api/v1/settings/icloud/options",
        json={"push_tasks": push_tasks, "split_areas": split_areas},
    )
    assert response.status_code == 200, response.text


def event_on(client: TestClient, channel: str, title: str, day: str) -> dict[str, Any]:
    response = client.post(
        "/api/v1/events",
        json={"channel_id": channel_named(client, channel), "title": title, "start_date": day},
    )
    assert response.status_code == 201, response.text
    return response.json()


def task_on(client: TestClient, channel: str, title: str, due: str, **extra: Any) -> dict[str, Any]:
    response = client.post(
        "/api/v1/tasks",
        json={"channel_id": channel_named(client, channel), "title": title, "due_at": due, **extra},
    )
    assert response.status_code == 201, response.text
    return response.json()


def deadlines_in(server: FakeCalDAV, calendar: str) -> list[bytes]:
    return [ics for ics in server.in_calendar(calendar).values() if b"UID:task-" in ics]


def deadline_href(server: FakeCalDAV) -> str:
    [href] = [h for h, (_, _, ics) in server.resources.items() if b"UID:task-" in ics]
    return href


def test_wrong_password_is_refused_and_not_kept(app: TestClient, keychain: FakeKeychain) -> None:
    refused = app.put(
        "/api/v1/settings/icloud", json={"username": "me@icloud.com", "password": "nope"}
    )
    assert refused.status_code == 422
    assert "앱 전용 암호" in refused.json()["error"]["message"]
    assert keychain.saved == {}
    assert app.get("/api/v1/settings/icloud").json()["connected"] is False


def test_password_lives_only_in_the_keychain(
    app: TestClient, keychain: FakeKeychain, settings: Settings
) -> None:
    body = connect(app)
    assert body["connected"] is True and body["username"] == "me@icloud.com"
    assert keychain.saved == {"me@icloud.com": PASSWORD}
    assert PASSWORD not in app.get("/api/v1/settings/icloud").text
    for path in Path(settings.db_path).parent.glob("test.db*"):
        assert PASSWORD.encode() not in path.read_bytes()

    app.delete("/api/v1/settings/icloud")
    assert keychain.saved == {}
    assert app.get("/api/v1/settings/icloud").json()["connected"] is False


def test_existing_keychain_password_does_not_need_replacing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def saved_password(_service: str, _username: str) -> str:
        return PASSWORD

    monkeypatch.setattr(caldav_sync.keyring, "get_password", saved_password)

    def cannot_replace(*_args: str) -> None:
        raise keyring.errors.PasswordSetError("Security -25244")

    monkeypatch.setattr(caldav_sync.keyring, "set_password", cannot_replace)
    caldav_sync.Keychain().set("me@icloud.com", PASSWORD)


def test_keychain_write_failure_does_not_connect(app: TestClient) -> None:
    class FailingKeychain(FakeKeychain):
        def set(self, username: str, password: str) -> None:
            raise keyring.errors.PasswordSetError("Security -25244")

    app.app.state.calendar_sync.keychain = FailingKeychain()  # type: ignore[attr-defined]
    response = app.put(
        "/api/v1/settings/icloud", json={"username": "me@icloud.com", "password": PASSWORD}
    )
    assert response.status_code == 422
    assert "키체인" in response.json()["error"]["message"]
    assert PASSWORD not in response.text
    assert app.get("/api/v1/settings/icloud").json()["connected"] is False


def test_keychain_delete_failure_keeps_connection(app: TestClient, keychain: FakeKeychain) -> None:
    connect(app)

    def cannot_delete(_username: str) -> None:
        raise keyring.errors.PasswordDeleteError("Security -25244")

    keychain.delete = cannot_delete  # type: ignore[method-assign]
    response = app.delete("/api/v1/settings/icloud")
    assert response.status_code == 422
    assert app.get("/api/v1/settings/icloud").json()["connected"] is True


def test_first_sync_reads_every_calendar_and_writes_only_to_argos_calendars(
    app: TestClient, server: FakeCalDAV
) -> None:
    personal = server.calendars_[f"{HOME}개인/"]
    school = server.calendars_[f"{HOME}학교/"]
    server.store(
        personal,
        "dentist",
        vevent(
            "d1", "치과", ";TZID=Asia/Seoul:20261005T150000", ";TZID=Asia/Seoul:20261005T160000"
        ),
    )
    server.store(
        school, "exam", vevent("e1", "중간고사", ";VALUE=DATE:20261020", ";VALUE=DATE:20261023")
    )
    course = channel_named(app, "컴퓨터구조")
    ours = app.post(
        "/api/v1/events",
        json={
            "channel_id": course,
            "title": "스터디",
            "starts_at": "2026-10-07T10:00:00Z",
            "ends_at": "2026-10-07T11:00:00Z",
        },
    ).json()

    connect(app)  # syncs in the background right after connecting
    status = app.get("/api/v1/settings/icloud").json()
    assert {c["name"] for c in status["calendars"]} == {"개인", "학교", "Argos", "Argos · 학업"}
    assert ("MKCALENDAR", "Argos", None) in server.requests
    assert ("MKCALENDAR", "Argos · 학업", None) in server.requests
    writable = {c["name"] for c in status["calendars"] if c["writable"]}
    assert writable == {"Argos", "Argos · 학업"}

    shown = {e["title"]: e for e in events(app)}
    dentist = shown["치과"]
    assert dentist["starts_at"] == "2026-10-05T06:00:00Z"  # 15:00 KST
    assert (dentist["source"], dentist["read_only"]) == ("개인", True)
    assert dentist["channel_id"] == channel_named(app, "일상")
    assert (shown["중간고사"]["start_date"], shown["중간고사"]["end_date"]) == (
        "2026-10-20",
        "2026-10-23",
    )
    assert (shown["스터디"]["source"], shown["스터디"]["read_only"]) == ("Argos · 학업", False)

    [pushed] = server.in_calendar("Argos · 학업").values()
    assert f"UID:event-{ours['id']}@argos".encode() in pushed
    assert b"SUMMARY:\xec\x8a\xa4\xed\x84\xb0\xeb\x94\x94" in pushed  # 스터디
    assert server.in_calendar("개인") and all(
        method != "PUT" or href.startswith(f"{HOME}argos") for method, href, _ in server.requests
    )


def test_second_sync_changes_nothing(app: TestClient, server: FakeCalDAV) -> None:
    """PLAN 7b done-criterion: syncing twice leaves no duplicates."""
    server.store(
        server.calendars_[f"{HOME}개인/"],
        "gym",
        vevent("g1", "헬스", ":20261006T010000Z", ":20261006T020000Z"),
    )
    connect(app)
    before = (events(app), len(server.requests))
    assert sync(app) == {
        "created": 0,
        "updated": 0,
        "pushed": 0,
        "deleted": 0,
        "conflicts": 0,
        "failed": 0,
    }
    assert sync(app)["created"] == 0
    assert (events(app), len(server.requests)) == before


def test_calendar_changes_and_deletions_reach_argos(app: TestClient, server: FakeCalDAV) -> None:
    personal = server.calendars_[f"{HOME}개인/"]
    href = server.store(
        personal, "lunch", vevent("l1", "점심 약속", ":20261008T030000Z", ":20261008T040000Z")
    )
    connect(app)
    server.store(
        personal,
        "lunch",
        vevent(
            "l1",
            "점심 약속 (장소 변경)",
            ":20261008T040000Z",
            ":20261008T050000Z",
            extra="LOCATION:학생회관",
        ),
    )
    assert sync(app)["updated"] == 1
    [lunch] = events(app)
    assert (lunch["title"], lunch["starts_at"], lunch["location"]) == (
        "점심 약속 (장소 변경)",
        "2026-10-08T04:00:00Z",
        "학생회관",
    )

    del server.resources[href]
    assert sync(app)["deleted"] == 1
    assert events(app) == []


def test_argos_changes_go_to_the_argos_calendar_only(app: TestClient, server: FakeCalDAV) -> None:
    connect(app)
    course = channel_named(app, "컴퓨터구조")
    event = app.post(
        "/api/v1/events",
        json={
            "channel_id": course,
            "title": "실습",
            "starts_at": "2026-10-09T01:00:00Z",
            "ends_at": "2026-10-09T02:00:00Z",
        },
    ).json()
    assert sync(app)["pushed"] == 1
    [(href, (_, etag, _))] = [
        (h, r) for h, r in server.resources.items() if h.startswith(f"{HOME}argos · 학업/")
    ]

    app.patch(
        f"/api/v1/events/{event['id']}",
        json={"title": "실습 (연장)", "ends_at": "2026-10-09T03:00:00Z"},
    )
    assert sync(app)["pushed"] == 1
    assert server.requests[-1] == ("PUT", href, etag)  # If-Match: only over what we saw
    assert "실습 (연장)".encode() in server.resources[href][2]

    app.delete(f"/api/v1/events/{event['id']}")
    assert sync(app)["deleted"] == 1
    assert href not in server.resources
    assert server.requests[-1][0] == "DELETE"


def test_argos_changes_sync_within_seconds(app: TestClient, server: FakeCalDAV) -> None:
    """Creating or deleting in Argos must not wait for the 10-minute poll (user report:
    a deleted event stayed on the phone until the next poll)."""
    connect(app)
    app.app.state.calendar_sync.debounce = 0.05  # type: ignore[attr-defined]
    course = channel_named(app, "컴퓨터구조")
    event = app.post(
        "/api/v1/events",
        json={"channel_id": course, "title": "곧바로", "start_date": "2026-10-21"},
    ).json()
    wait_until(lambda: len(server.in_calendar("Argos · 학업")) == 1)

    app.delete(f"/api/v1/events/{event['id']}")
    wait_until(lambda: server.in_calendar("Argos · 학업") == {})


def wait_until(check: Callable[[], bool]) -> None:
    deadline = time.monotonic() + 10
    while not check():
        assert time.monotonic() < deadline, "sync did not follow the change"
        time.sleep(0.02)


def test_other_calendars_are_read_only_in_argos(app: TestClient, server: FakeCalDAV) -> None:
    server.store(
        server.calendars_[f"{HOME}학교/"],
        "class",
        vevent("c1", "수업", ":20261012T000000Z", ":20261012T013000Z"),
    )
    connect(app)
    [event] = events(app)
    refused = app.patch(f"/api/v1/events/{event['id']}", json={"title": "고침"})
    assert refused.status_code == 409
    assert "'학교' 캘린더" in refused.json()["error"]["message"]
    assert app.delete(f"/api/v1/events/{event['id']}").status_code == 409

    course = channel_named(app, "컴퓨터구조")  # filing it under a channel is Argos-only
    assert (
        app.patch(f"/api/v1/events/{event['id']}", json={"channel_id": course}).status_code == 200
    )


def test_calendar_channel_choice_moves_its_events(app: TestClient, server: FakeCalDAV) -> None:
    school = server.calendars_[f"{HOME}학교/"]
    server.store(school, "class", vevent("c1", "수업", ":20261012T000000Z", ":20261012T013000Z"))
    connect(app)
    course = channel_named(app, "컴퓨터구조")
    app.put(
        "/api/v1/settings/icloud/channels", json={"calendar_url": school.url, "channel_id": course}
    )
    assert [e["channel_id"] for e in events(app)] == [course]
    server.store(school, "lab", vevent("c2", "실험", ":20261013T000000Z", ":20261013T013000Z"))
    sync(app)
    assert {e["channel_id"] for e in events(app)} == {course}


def test_both_sides_changed_waits_for_the_user(app: TestClient, server: FakeCalDAV) -> None:
    connect(app)
    course = channel_named(app, "컴퓨터구조")
    event = app.post(
        "/api/v1/events",
        json={
            "channel_id": course,
            "title": "면담",
            "starts_at": "2026-10-14T05:00:00Z",
            "ends_at": "2026-10-14T06:00:00Z",
        },
    ).json()
    sync(app)
    [href] = server.in_calendar("Argos · 학업")
    argos = server.calendars_[f"{HOME}argos · 학업/"]
    uid = f"event-{event['id']}@argos"
    server.store(
        argos,
        href.rsplit("/", 1)[1].removesuffix(".ics"),
        vevent(uid, "면담 (폰에서 수정)", ":20261014T070000Z", ":20261014T080000Z"),
    )
    app.patch(f"/api/v1/events/{event['id']}", json={"title": "면담 (앱에서 수정)"})

    assert sync(app)["conflicts"] == 1
    assert sync(app)["conflicts"] == 0  # still pending, not reported again
    [conflict] = app.get("/api/v1/calendar/conflicts").json()
    assert conflict["event"]["title"] == "면담 (앱에서 수정)"
    assert conflict["remote"]["title"] == "면담 (폰에서 수정)"
    assert "면담 (폰에서 수정)".encode() in server.resources[href][2]  # nothing merged
    assert app.get("/api/v1/settings/icloud").json()["conflicts"] == 1

    kept = app.post(
        f"/api/v1/calendar/conflicts/{conflict['id']}", json={"keep": "calendar"}
    ).json()
    assert (kept["title"], kept["starts_at"]) == ("면담 (폰에서 수정)", "2026-10-14T07:00:00Z")
    assert app.get("/api/v1/calendar/conflicts").json() == []
    assert sync(app) == {
        "created": 0,
        "updated": 0,
        "pushed": 0,
        "deleted": 0,
        "conflicts": 0,
        "failed": 0,
    }


def test_keeping_the_app_version_overwrites_the_calendar(
    app: TestClient, server: FakeCalDAV
) -> None:
    connect(app)
    course = channel_named(app, "컴퓨터구조")
    event = app.post(
        "/api/v1/events",
        json={"channel_id": course, "title": "발표", "start_date": "2026-10-16"},
    ).json()
    sync(app)
    [href] = server.in_calendar("Argos · 학업")
    argos = server.calendars_[f"{HOME}argos · 학업/"]
    server.store(
        argos,
        href.rsplit("/", 1)[1].removesuffix(".ics"),
        vevent(f"event-{event['id']}@argos", "발표 (폰)", ";VALUE=DATE:20261017"),
    )
    app.patch(f"/api/v1/events/{event['id']}", json={"title": "발표 (앱)"})
    sync(app)
    [conflict] = app.get("/api/v1/calendar/conflicts").json()
    app.post(f"/api/v1/calendar/conflicts/{conflict['id']}", json={"keep": "app"})
    assert "발표 (앱)".encode() in server.resources[href][2]
    assert b"DTSTART;VALUE=DATE:20261016" in server.resources[href][2]
    assert sync(app)["pushed"] == 0


def test_recurring_events_show_on_local_weekdays(app: TestClient, server: FakeCalDAV) -> None:
    """A Tuesday 08:00 KST class is Monday 23:00 UTC: occurrences must stay on Tuesdays."""
    school = server.calendars_[f"{HOME}학교/"]
    server.store(
        school,
        "lecture",
        vevent(
            "r1",
            "컴구 강의",
            ";TZID=Asia/Seoul:20260901T080000",
            ";TZID=Asia/Seoul:20260901T093000",
            rrule="FREQ=WEEKLY;BYDAY=TU;UNTIL=20261231T145959Z",
        ),
    )
    server.store(
        school,
        "holiday",
        vevent(
            "r2",
            "동아리 MT",
            ";VALUE=DATE:20260903",
            ";VALUE=DATE:20260905",
            rrule="FREQ=MONTHLY;UNTIL=20261203",
        ),
    )
    connect(app)
    shown = events(app, days=31)  # October 2026
    lectures = [e for e in shown if e["title"] == "컴구 강의"]
    assert [e["starts_at"] for e in lectures] == [
        f"2026-10-{day:02}T23:00:00Z" for day in (5, 12, 19, 26)
    ]
    assert all(e["read_only"] for e in lectures)
    [mt] = [e for e in shown if e["title"] == "동아리 MT"]
    assert (mt["start_date"], mt["end_date"]) == ("2026-10-03", "2026-10-05")


def test_today_counts_a_series_occurrence(app: TestClient, server: FakeCalDAV) -> None:
    today = datetime.now(UTC).astimezone(caldav_sync.ZoneInfo("Asia/Seoul")).date()
    first = today - timedelta(days=14)
    server.store(
        server.calendars_[f"{HOME}학교/"],
        "daily",
        vevent(
            "r3",
            "아침 운동",
            f";TZID=Asia/Seoul:{first:%Y%m%d}T070000",
            f";TZID=Asia/Seoul:{first:%Y%m%d}T080000",
            rrule="FREQ=DAILY",
        ),
    )
    connect(app)
    titles = [e["title"] for e in app.get("/api/v1/today").json()["events"]]
    assert titles == ["아침 운동"]


def test_channels_without_an_area_write_to_argos(app: TestClient, server: FakeCalDAV) -> None:
    connect(app)
    event_on(app, "일상", "장보기", "2026-10-24")
    assert sync(app)["pushed"] == 1
    assert len(server.in_calendar("Argos")) == 1
    assert not any(c.name.startswith("Argos ·") for c in server.calendars_.values())


def test_split_off_writes_everything_to_argos(app: TestClient, server: FakeCalDAV) -> None:
    connect(app)
    set_options(app, split_areas=False)
    event_on(app, "운영체제", "퀴즈", "2026-10-24")
    sync(app)
    assert len(server.in_calendar("Argos")) == 1
    assert app.get("/api/v1/settings/icloud").json()["split_areas"] is False


def test_events_already_in_argos_stay_there(app: TestClient, server: FakeCalDAV) -> None:
    """User decision 2026-10-22: existing Argos-calendar events are not moved."""
    connect(app)
    set_options(app, split_areas=False)
    event_on(app, "운영체제", "퀴즈", "2026-10-24")
    sync(app)
    set_options(app, split_areas=True)
    before = len(server.requests)
    assert sync(app)["pushed"] == 0
    assert len(server.in_calendar("Argos")) == 1
    assert not [r for r in server.requests[before:] if r[0] in ("PUT", "DELETE")]


def test_area_rename_renames_its_calendar(app: TestClient, server: FakeCalDAV) -> None:
    connect(app)
    event_on(app, "운영체제", "퀴즈", "2026-10-24")
    sync(app)
    app.patch(f"/api/v1/areas/{area_named(app, '학업')}", json={"name": "공부"})
    event_on(app, "운영체제", "발표", "2026-10-25")
    sync(app)
    assert len(server.in_calendar("Argos · 공부")) == 2
    assert [r for r in server.requests if r[0] == "MKCALENDAR" and "공부" in r[1]] == []
    assert any(r[0] == "PROPPATCH" and r[2] == "Argos · 공부" for r in server.requests)


def test_rename_failure_keeps_using_the_calendar(app: TestClient, server: FakeCalDAV) -> None:
    connect(app)
    event_on(app, "운영체제", "퀴즈", "2026-10-24")
    sync(app)

    async def refuse(url: str, name: str) -> None:
        raise caldav_sync.CalDAVError("iCloud가 요청을 거절했어요 (PROPPATCH 403)")

    server.rename = refuse  # type: ignore[method-assign]
    app.patch(f"/api/v1/areas/{area_named(app, '학업')}", json={"name": "공부"})
    event_on(app, "운영체제", "발표", "2026-10-25")
    sync(app)  # asserts no last_error
    assert len(server.in_calendar("Argos · 학업")) == 2
    assert "Argos · 공부" not in {c.name for c in server.calendars_.values()}


def test_kanban_deadline_reaches_the_area_calendar_once(
    app: TestClient, server: FakeCalDAV
) -> None:
    connect(app)
    task = task_on(app, "운영체제", "과제 3", "2026-10-30T14:59:00Z")
    assert sync(app)["pushed"] == 1
    [body] = deadlines_in(server, "Argos · 학업")
    assert f"UID:task-{task['id']}@argos".encode() in body
    assert "SUMMARY:과제 3\r\n".encode() in body  # the title alone, no "마감 ·" prefix
    assert sync(app)["pushed"] == 0  # twice: no duplicate
    assert len(deadlines_in(server, "Argos · 학업")) == 1
    assert events(app) == []  # a pushed deadline never comes back as an event


def test_deadline_follows_the_task(app: TestClient, server: FakeCalDAV) -> None:
    connect(app)
    task = task_on(app, "운영체제", "과제 3", "2026-10-30T14:59:00Z")
    sync(app)
    href = deadline_href(server)

    app.patch(
        f"/api/v1/tasks/{task['id']}",
        json={"title": "과제 3 (연장)", "due_at": "2026-11-02T14:59:00Z"},
    )
    assert sync(app)["pushed"] == 1
    assert "과제 3 (연장)".encode() in server.resources[href][2]

    app.post(f"/api/v1/tasks/{task['id']}/move", json={"status": "done"})
    assert sync(app)["deleted"] == 1
    assert href not in server.resources


def test_removing_the_due_date_or_task_removes_the_deadline(
    app: TestClient, server: FakeCalDAV
) -> None:
    connect(app)
    first = task_on(app, "운영체제", "읽기", "2026-10-28T14:59:00Z")
    second = task_on(app, "운영체제", "퀴즈", "2026-10-29T14:59:00Z")
    sync(app)
    app.patch(f"/api/v1/tasks/{first['id']}", json={"due_at": None})
    app.delete(f"/api/v1/tasks/{second['id']}")
    assert sync(app)["deleted"] == 2
    assert deadlines_in(server, "Argos · 학업") == []


def test_phone_edits_to_a_deadline_are_overwritten(app: TestClient, server: FakeCalDAV) -> None:
    connect(app)
    task_on(app, "운영체제", "과제 3", "2026-10-30T14:59:00Z")
    sync(app)
    href = deadline_href(server)
    cal, _, body = server.resources[href]
    server.resources[href] = (cal, '"phone"', body.replace("과제 3".encode(), "바꿈".encode()))
    assert sync(app)["pushed"] == 1
    assert "SUMMARY:과제 3".encode() in server.resources[href][2]

    del server.resources[href]  # deleted on the phone
    assert sync(app)["pushed"] == 1
    assert len(deadlines_in(server, "Argos · 학업")) == 1


def test_deleted_area_calendar_is_made_again(app: TestClient, server: FakeCalDAV) -> None:
    connect(app)
    task_on(app, "운영체제", "과제 3", "2026-10-30T14:59:00Z")
    sync(app)
    [url] = [u for u, c in server.calendars_.items() if c.name == "Argos · 학업"]
    del server.calendars_[url]
    for href in [h for h, (c, _, _) in server.resources.items() if c == url]:
        del server.resources[href]
    sync(app)
    assert len(deadlines_in(server, "Argos · 학업")) == 1


def test_moving_a_channel_to_another_area_moves_its_deadlines(
    app: TestClient, server: FakeCalDAV
) -> None:
    connect(app)
    task_on(app, "운영체제", "과제 3", "2026-10-30T14:59:00Z")
    sync(app)
    app.patch(
        f"/api/v1/channels/{channel_named(app, '운영체제')}",
        json={"area_id": area_named(app, "프로젝트")},
    )
    sync(app)
    assert deadlines_in(server, "Argos · 학업") == []
    assert len(deadlines_in(server, "Argos · 프로젝트")) == 1


def test_deadlines_outside_the_window_or_switched_off_are_not_pushed(
    app: TestClient, server: FakeCalDAV
) -> None:
    connect(app)
    task_on(app, "운영체제", "먼 일", "2028-01-01T00:00:00Z")
    task_on(app, "운영체제", "가까운 일", "2026-10-30T14:59:00Z")
    sync(app)
    assert len(deadlines_in(server, "Argos · 학업")) == 1
    set_options(app, push_tasks=False)
    sync(app)
    assert deadlines_in(server, "Argos · 학업") == []


def test_orphan_deadline_is_replaced_not_imported(app: TestClient, server: FakeCalDAV) -> None:
    connect(app)
    task = task_on(app, "운영체제", "과제 3", "2026-10-30T14:59:00Z")
    sync(app)

    async def drop() -> None:  # the link is lost (e.g. a restored backup)
        async with app.app.state.sessionmaker() as session:  # type: ignore[attr-defined]
            await session.execute(delete(SourceLink).where(SourceLink.object_id == task["id"]))
            await session.commit()

    assert app.portal is not None
    app.portal.call(drop)
    assert sync(app)["created"] == 0
    assert events(app) == []
    assert len(deadlines_in(server, "Argos · 학업")) == 1


def forget_links(app: TestClient) -> None:
    """A restored backup: the calendar keeps Argos's deadlines, the DB lost the links
    and the remembered area calendars."""

    async def drop() -> None:
        async with app.app.state.sessionmaker() as session:  # type: ignore[attr-defined]
            await session.execute(delete(SourceLink).where(SourceLink.object_type == "task"))
            await session.execute(
                delete(AppSetting).where(AppSetting.key == caldav_sync.CALENDAR_AREAS)
            )
            await session.commit()

    assert app.portal is not None
    app.portal.call(drop)


def test_area_calendar_found_by_name_keeps_its_deadlines(
    app: TestClient, server: FakeCalDAV
) -> None:
    connect(app)
    task_on(app, "운영체제", "과제 3", "2026-10-30T14:59:00Z")
    sync(app)
    forget_links(app)
    first = sync(app)
    assert (first["created"], first["failed"]) == (0, 0)
    assert events(app) == []
    assert len(deadlines_in(server, "Argos · 학업")) == 1
    assert sync(app)["failed"] == 0


def test_deadlines_of_another_argos_are_left_alone(app: TestClient, server: FakeCalDAV) -> None:
    """The desktop app and a dev server can share one iCloud account."""
    argos = server.add_calendar("Argos")
    href = server.store(
        argos,
        "theirs",
        vevent("task-not-ours@argos", "마감 · 남의 것", ":20261030T142900Z", ":20261030T145900Z"),
    )
    connect(app)
    sync(app)
    assert events(app) == []
    assert href in server.resources
    assert ("DELETE", href, None) not in [(m, h, None) for m, h, _ in server.requests]


def test_deadline_moved_to_a_personal_calendar_is_not_duplicated(
    app: TestClient, server: FakeCalDAV
) -> None:
    connect(app)
    task_on(app, "운영체제", "과제 3", "2026-10-30T14:59:00Z")
    sync(app)
    href = deadline_href(server)
    _, etag, body = server.resources.pop(href)
    personal = server.calendars_[f"{HOME}개인/"]
    server.resources[f"{personal.url}moved.ics"] = (personal.url, etag, body)
    result = sync(app)
    assert (result["created"], result["failed"]) == (0, 0)
    assert events(app) == []
    assert len(deadlines_in(server, "Argos · 학업")) == 1


def test_unreadable_deadline_still_on_the_server_is_rewritten(
    app: TestClient, server: FakeCalDAV
) -> None:
    connect(app)
    task = task_on(app, "운영체제", "과제 3", "2026-10-30T14:59:00Z")
    sync(app)
    href = deadline_href(server)
    cal, _, _ = server.resources[href]
    broken = vevent(
        f"task-{task['id']}@argos",
        "바뀜",
        ":20261030T142900Z",
        extra="RECURRENCE-ID:20261030T142900Z",
    )
    server.resources[href] = (cal, '"phone"', broken)  # parse() reads nothing from it
    assert sync(app)["failed"] == 0
    assert "SUMMARY:과제 3".encode() in server.resources[href][2]


def test_auth_error_while_pushing_fails_the_sync(app: TestClient, server: FakeCalDAV) -> None:
    connect(app)
    task_on(app, "운영체제", "과제 3", "2026-10-30T14:59:00Z")

    async def refuse(*_: Any) -> tuple[str, str | None]:
        raise AuthError("애플 ID나 앱 전용 암호가 맞지 않아요")

    server.put = refuse  # type: ignore[method-assign]
    status = app.post("/api/v1/calendar/sync").json()["status"]
    assert status["last_error"] == "애플 ID나 앱 전용 암호가 맞지 않아요"


def test_one_failed_deadline_does_not_stop_the_rest(app: TestClient, server: FakeCalDAV) -> None:
    connect(app)
    task_on(app, "운영체제", "실패", "2026-10-30T14:59:00Z")
    task_on(app, "운영체제", "성공", "2026-10-31T14:59:00Z")
    real = server.put

    async def flaky(
        calendar_url: str, uid: str, ics: bytes, href: str | None, etag: str | None
    ) -> tuple[str, str | None]:
        if "실패".encode() in ics:
            raise caldav_sync.CalDAVError("iCloud가 요청을 거절했어요 (PUT 500)")
        return await real(calendar_url, uid, ics, href, etag)

    server.put = flaky  # type: ignore[method-assign]
    result = sync(app)
    assert (result["pushed"], result["failed"]) == (1, 1)


def test_task_changes_reach_the_calendar_within_seconds(
    app: TestClient, server: FakeCalDAV
) -> None:
    connect(app)
    app.app.state.calendar_sync.debounce = 0.05  # type: ignore[attr-defined]
    task = task_on(app, "운영체제", "곧바로", "2026-10-30T14:59:00Z")
    wait_until(lambda: len(deadlines_in(server, "Argos · 학업")) == 1)
    app.post(f"/api/v1/tasks/{task['id']}/move", json={"status": "done"})
    wait_until(lambda: deadlines_in(server, "Argos · 학업") == [])


def test_a_change_during_a_sync_is_synced_right_after(app: TestClient, server: FakeCalDAV) -> None:
    """A nudge that lands while a sync runs (here: after it read the tasks, while it
    writes one) must not wait for the next poll."""
    connect(app)
    app.app.state.calendar_sync.debounce = 0.05  # type: ignore[attr-defined]
    real = server.put
    writing = threading.Event()

    async def slow(
        calendar_url: str, uid: str, ics: bytes, href: str | None, etag: str | None
    ) -> tuple[str, str | None]:
        if b"UID:task-" in ics:
            writing.set()
            await asyncio.sleep(0.3)
        return await real(calendar_url, uid, ics, href, etag)

    server.put = slow  # type: ignore[method-assign]
    task_on(app, "운영체제", "먼저", "2026-10-30T14:59:00Z")
    assert writing.wait(3)
    task_on(app, "운영체제", "도는 중에", "2026-10-31T14:59:00Z")
    wait_until(lambda: len(deadlines_in(server, "Argos · 학업")) == 2)


def test_feed_leaves_out_deadlines_that_sync(app: TestClient, server: FakeCalDAV) -> None:
    task_on(app, "운영체제", "과제 3", "2026-10-30T14:59:00Z")
    path = app.get("/api/v1/settings/calendar").json()["path"]
    assert "과제 3" in app.get(path).text  # not connected: the feed carries deadlines
    connect(app)
    assert "과제 3" not in app.get(path).text
    set_options(app, push_tasks=False)
    assert "과제 3" in app.get(path).text


def test_deadline_title_is_the_task_title_in_any_language(
    app: TestClient, server: FakeCalDAV
) -> None:
    """No "마감 · " / "Due · " prefix: in a narrow calendar column it hid the title."""
    connect(app)
    task_on(app, "운영체제", "Essay", "2026-10-30T14:59:00Z")
    sync(app)
    href = deadline_href(server)
    assert b"SUMMARY:Essay\r\n" in server.resources[href][2]

    assert app.put("/api/v1/settings/language", json={"language": "en"}).status_code == 200
    assert sync(app)["pushed"] == 0  # the language no longer changes what is written
    assert b"SUMMARY:Essay\r\n" in server.resources[href][2]
    path = app.get("/api/v1/settings/calendar").json()["path"]
    set_options(app, push_tasks=False)
    feed = app.get(path).text
    assert "SUMMARY:Essay\r\n" in feed and "Due" not in feed  # the feed says the same


def test_feed_leaves_out_synced_events(app: TestClient, server: FakeCalDAV) -> None:
    server.store(
        server.calendars_[f"{HOME}개인/"], "trip", vevent("t1", "여행", ";VALUE=DATE:20261101")
    )
    connect(app)
    feed = app.get(app.get("/api/v1/settings/calendar").json()["path"]).text
    assert "여행" not in feed  # already in Apple Calendar; no duplicate via the feed


def test_sync_error_is_reported_without_details(app: TestClient, keychain: FakeKeychain) -> None:
    connect(app)

    class Broken(FakeCalDAV):
        async def calendars(self) -> list[RemoteCalendar]:
            raise AuthError("애플 ID나 앱 전용 암호가 맞지 않아요")

    app.app.state.calendar_sync.server_factory = lambda *a: Broken()  # type: ignore[attr-defined]
    status = app.post("/api/v1/calendar/sync").json()["status"]
    assert status["last_error"] == "애플 ID나 앱 전용 암호가 맞지 않아요"


# --- CalDAV requests (canned iCloud-style responses) -----------------------------------


NS = 'xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav"'
AUTH = "Basic " + base64.b64encode(f"me@icloud.com:{PASSWORD}".encode()).decode()


def multistatus(*responses: tuple[str, str]) -> httpx2.Response:
    body = "".join(
        f"<d:response><d:href>{href}</d:href><d:propstat><d:prop>{props}</d:prop>"
        "</d:propstat></d:response>"
        for href, props in responses
    )
    return httpx2.Response(207, content=f"<d:multistatus {NS}>{body}</d:multistatus>")


def calendar_props(name: str, kind: str, component: str) -> str:
    return (
        f"<d:resourcetype><d:collection/>{kind}</d:resourcetype><d:displayname>{name}</d:displayname>"
        f'<c:supported-calendar-component-set><c:comp name="{component}"/>'
        "</c:supported-calendar-component-set>"
    )


def canned(request: httpx2.Request, seen: list[httpx2.Request]) -> httpx2.Response:
    seen.append(request)
    url, method = str(request.url), request.method
    if request.headers.get("authorization") != AUTH:
        return httpx2.Response(401)
    if method == "PROPFIND" and url == "https://caldav.icloud.com/":
        principal = (
            "<d:current-user-principal><d:href>/123/principal/</d:href></d:current-user-principal>"
        )
        return multistatus(("/", principal))
    if method == "PROPFIND" and url.endswith("/123/principal/"):
        home = f"<c:calendar-home-set><d:href>{HOME}</d:href></c:calendar-home-set>"
        return multistatus(("/123/principal/", home))
    if method == "PROPFIND" and url == HOME:
        return multistatus(
            ("/123/calendars/home/", calendar_props("개인", "<c:calendar/>", "VEVENT")),
            ("/123/calendars/tasks/", calendar_props("미리 알림", "<c:calendar/>", "VTODO")),
            ("/123/calendars/inbox/", calendar_props("", "<c:schedule-inbox/>", "VEVENT")),
        )
    if method == "REPORT":
        ics = vevent("d1", "치과", ":20261005T060000Z").decode()
        props = f'<d:getetag>"e1"</d:getetag><c:calendar-data>{ics}</c:calendar-data>'
        return multistatus(("/123/calendars/home/d1.ics", props))
    if method == "PUT":
        if request.headers.get("if-match") == '"stale"':
            return httpx2.Response(412)
        return httpx2.Response(201, headers={"ETag": '"e2"'})
    if method == "DELETE":
        return httpx2.Response(404)
    if method == "PROPPATCH":
        return multistatus((url, "<d:displayname/>"))
    return httpx2.Response(400)


@pytest.fixture
def seen() -> list[httpx2.Request]:
    return []


@pytest.fixture
def dav(seen: list[httpx2.Request]) -> CalDAVClient:
    transport = httpx2.MockTransport(lambda r: canned(r, seen))
    return CalDAVClient("https://caldav.icloud.com/", "me@icloud.com", PASSWORD, transport)


async def test_client_discovers_event_calendars(dav: CalDAVClient) -> None:
    assert await dav.calendars() == [RemoteCalendar(f"{HOME}home/", "개인")]


async def test_client_reads_items_with_etags(dav: CalDAVClient, seen: list[httpx2.Request]) -> None:
    [item] = await dav.items(
        f"{HOME}home/", datetime(2026, 9, 1, tzinfo=UTC), datetime(2026, 12, 1, tzinfo=UTC)
    )
    assert (item.href, item.etag) == (f"{HOME}home/d1.ics", '"e1"')
    parsed = caldav_sync.parse(item.ics, caldav_sync.ZoneInfo("Asia/Seoul"))
    assert parsed is not None and parsed[1].title == "치과"
    assert b'time-range start="20260901T000000Z" end="20261201T000000Z"' in seen[-1].content
    assert seen[-1].headers["depth"] == "1"


async def test_client_writes_only_what_it_saw(
    dav: CalDAVClient, seen: list[httpx2.Request]
) -> None:
    href, etag = await dav.put(f"{HOME}argos/", "event-1@argos", b"ICS", None, None)
    assert etag == '"e2"' and href.startswith(f"{HOME}argos/")
    assert seen[-1].headers["if-none-match"] == "*"  # create, never overwrite
    await dav.put(f"{HOME}argos/", "event-1@argos", b"ICS", href, '"e2"')
    assert seen[-1].headers["if-match"] == '"e2"'
    with pytest.raises(PreconditionFailed):
        await dav.put(f"{HOME}argos/", "event-1@argos", b"ICS", href, '"stale"')
    await dav.delete(href, None)  # already gone (404) is fine


async def test_client_renames_a_calendar(dav: CalDAVClient, seen: list[httpx2.Request]) -> None:
    await dav.rename(f"{HOME}home/", "Argos · <연구> & 실험")
    assert seen[-1].method == "PROPPATCH"
    assert (
        "<d:displayname>Argos · &lt;연구&gt; &amp; 실험</d:displayname>".encode()
        in seen[-1].content
    )


async def test_client_reports_bad_credentials_without_leaking_them() -> None:
    wrong = CalDAVClient(
        "https://caldav.icloud.com/",
        "me@icloud.com",
        "wrong-pass",
        httpx2.MockTransport(lambda r: canned(r, [])),
    )
    with pytest.raises(AuthError) as caught:
        await wrong.calendars()
    assert "wrong-pass" not in str(caught.value) and "me@icloud.com" not in str(caught.value)


def test_render_round_trips_through_parse() -> None:
    tz = caldav_sync.ZoneInfo("Asia/Seoul")
    fields = caldav_sync.Fields(
        title="세미나", start_date=date(2026, 11, 2), end_date=date(2026, 11, 3), location="301호"
    )
    parsed = caldav_sync.parse(caldav_sync.render("u1", fields, datetime.now(UTC)), tz)
    assert parsed == ("u1", fields)


def test_deadline_resource_matches_the_feed() -> None:
    task = Task(
        id="t1",
        channel_id="c1",
        title="보고서",
        position=1.0,
        due_at=datetime(2026, 10, 23, 14, 59, tzinfo=UTC),
    )
    task.updated_at = datetime(2026, 10, 1, tzinfo=UTC)
    body = caldav_sync.render_deadline(task, "운영체제", datetime(2026, 10, 22, tzinfo=UTC))
    [item] = Calendar.from_ical(body).events
    assert str(item["UID"]) == "task-t1@argos"
    assert caldav_sync.DEADLINE_UID.fullmatch(str(item["UID"]))
    assert str(item["SUMMARY"]) == "보고서"
    assert item.DTSTART == datetime(2026, 10, 23, 14, 29, tzinfo=UTC)
    assert item.end == datetime(2026, 10, 23, 14, 59, tzinfo=UTC)
    assert str(item["TRANSP"]) == "TRANSPARENT"
    same = caldav_sync.deadline_digest(task, "운영체제")
    assert same == caldav_sync.deadline_digest(task, "운영체제")
    assert same != caldav_sync.deadline_digest(task, "인공지능")


def test_channel_overlay_survives_resync_and_a_new_href(
    app: TestClient, server: FakeCalDAV
) -> None:
    school = server.calendars_[f"{HOME}학교/"]
    href = server.store(
        school, "class", vevent("c1", "수업", ":20261012T000000Z", ":20261012T013000Z")
    )
    connect(app)
    [event] = events(app)
    course = channel_named(app, "컴퓨터구조")
    assert (
        app.patch(f"/api/v1/events/{event['id']}", json={"channel_id": course}).status_code == 200
    )
    sync(app)
    assert [e["channel_id"] for e in events(app)] == [course]  # re-sync keeps it
    # The calendar re-files it under a new href (same UID): one event, same channel.
    ics = server.resources.pop(href)[2]
    server.store(school, "class-moved", ics)
    sync(app)
    assert [(e["title"], e["channel_id"]) for e in events(app)] == [("수업", course)]
    assert not [h for m, h, _ in server.requests if m != "GET" and "학교" in h]  # unwritten


def test_stop_waits_for_a_running_sync(app: TestClient) -> None:
    """Shutdown regression (CI hang): `stop()` used to cancel a nudged run without
    waiting, so the engine closed under the run's session ("no active connection") and
    TestClient's exit hung. Now the run is cancelled and finished before stop returns."""
    connect(app)
    sync: caldav_sync.CalendarSync = app.app.state.calendar_sync  # type: ignore[attr-defined]
    started = threading.Event()
    seen: list[str] = []
    calls = 0

    class Blocking(FakeCalDAV):
        async def calendars(self) -> list[RemoteCalendar]:
            started.set()
            try:
                await asyncio.Event().wait()  # in flight, inside the run's DB session
            except asyncio.CancelledError:
                seen.append("cancelled")
                raise
            return []

    def factory(config: Settings, username: str, password: str) -> FakeCalDAV:
        nonlocal calls
        calls += 1
        return Blocking()

    sync.server_factory = factory
    sync.debounce = 0
    portal: Any = app.portal  # BlockingPortal.call is only partly typed
    assert portal is not None
    portal.call(sync.nudge)
    assert started.wait(5), "the nudged run did not start"

    portal.call(sync.stop)
    assert seen == ["cancelled"]  # finished before stop() returned, not left dangling
    assert not sync._tasks  # pyright: ignore[reportPrivateUsage]
    assert not sync.status.running
    # Nothing new starts once stopped: no nudge timer, and run() returns at once.
    portal.call(sync.nudge)
    assert sync._soon is None  # pyright: ignore[reportPrivateUsage]
    portal.call(sync.run)
    assert calls == 1


# --- channel of an imported event: the classifier's pick ---------------------------------


class FakeClassifier:
    """Answers from a {title word: (channel name, confidence)} table; records the texts."""

    def __init__(self, picks: dict[str, tuple[str | None, float]], fail: bool = False) -> None:
        self.picks = picks
        self.fail = fail
        self.texts: list[str] = []

    async def classify(self, text: str, context: ClassifyContext) -> Suggestion:
        self.texts.append(text)
        if self.fail:
            raise ClassifierError("classifier request failed: ConnectError")
        hint, confidence = next(
            (pick for word, pick in self.picks.items() if word in text), (None, 0.9)
        )
        return Suggestion(type="idea", title=text[:20], channel_hint=hint, confidence=confidence)


def soon(days: int, hour: int = 5) -> str:
    """An iCalendar UTC stamp `days` from now: classification skips past events."""
    when = datetime.now(UTC).replace(hour=hour, minute=0, second=0, microsecond=0)
    return f":{when + timedelta(days=days):%Y%m%dT%H%M%SZ}"


def all_events(client: TestClient) -> dict[str, dict[str, Any]]:
    """Synced events by title, over the whole sync window."""
    now = datetime.now(UTC)
    return {
        e["title"]: e
        for e in client.get(
            "/api/v1/events",
            params={
                "start": (now - timedelta(days=100)).isoformat(),
                "end": (now + timedelta(days=100)).isoformat(),
            },
        ).json()
    }


def sessionmaker_of(client: TestClient) -> async_sessionmaker[AsyncSession]:
    return client.app.state.sessionmaker  # type: ignore[attr-defined]


def use_classifier(client: TestClient, classifier: FakeClassifier, **settings: Any) -> None:
    state: Any = client.app.state  # type: ignore[attr-defined]
    state.calendar_sync.classifier = lambda: classifier
    if settings:
        state.settings = state.settings.model_copy(update=settings)


def test_new_calendar_event_goes_to_the_classified_channel(
    app: TestClient, server: FakeCalDAV
) -> None:
    personal = server.calendars_[f"{HOME}개인/"]
    href = server.store(
        personal,
        "os",
        vevent("os-1", "중간고사", soon(3), soon(3, 7), extra="DESCRIPTION:운영체제 3장까지"),
    )
    server.store(personal, "lunch", vevent("lunch-1", "점심 약속", soon(4), soon(4, 6)))
    classifier = FakeClassifier({"운영체제": ("#운영체제", 0.95), "점심": ("일상", 0.95)})
    use_classifier(app, classifier)
    connect(app)
    found = all_events(app)
    assert found["중간고사"]["channel_id"] == channel_named(app, "운영체제")
    assert found["점심 약속"]["channel_id"] == channel_named(app, "일상")
    [text] = [t for t in classifier.texts if "중간고사" in t]
    assert "운영체제 3장까지" in text  # title, time and the event's notes

    # Later syncs never ask again nor move it, even when the calendar changes it ...
    asked = len(classifier.texts)
    cal, _, body = server.resources[href]
    server.resources[href] = (cal, '"phone"', body.replace("중간고사".encode(), "기말".encode()))
    assert sync(app)["updated"] == 1
    assert all_events(app)["기말"]["channel_id"] == channel_named(app, "운영체제")
    # ... or after the user moved it in Argos.
    moved = channel_named(app, "컴퓨터구조")
    event_id = all_events(app)["기말"]["id"]
    assert app.patch(f"/api/v1/events/{event_id}", json={"channel_id": moved}).status_code == 200
    server.resources[href] = (cal, '"phone2"', body.replace("중간고사".encode(), "재시험".encode()))
    sync(app)
    assert all_events(app)["재시험"]["channel_id"] == moved
    assert len(classifier.texts) == asked


def test_calendar_channel_choice_wins_over_the_classifier(
    app: TestClient, server: FakeCalDAV
) -> None:
    school = server.calendars_[f"{HOME}학교/"]
    connect(app)
    course = channel_named(app, "컴퓨터구조")
    app.put(
        "/api/v1/settings/icloud/channels", json={"calendar_url": school.url, "channel_id": course}
    )
    classifier = FakeClassifier({"": ("운영체제", 0.99)})
    use_classifier(app, classifier)
    server.store(school, "lab", vevent("lab-1", "실험", soon(2), soon(2, 7)))
    sync(app)
    assert all_events(app)["실험"]["channel_id"] == course
    assert classifier.texts == []  # never asked


def test_unsure_or_unknown_picks_and_past_events_stay_in_daily(
    app: TestClient, server: FakeCalDAV
) -> None:
    personal = server.calendars_[f"{HOME}개인/"]
    server.store(personal, "a", vevent("a", "애매한 일정", soon(2), soon(2, 6)))
    server.store(personal, "b", vevent("b", "없는 채널 일정", soon(2), soon(2, 6)))
    server.store(personal, "c", vevent("c", "지난 운영체제 수업", soon(-5), soon(-5, 6)))
    classifier = FakeClassifier(
        {"애매한": ("운영체제", 0.4), "없는": ("천문학", 0.99), "운영체제": ("운영체제", 0.99)}
    )
    use_classifier(app, classifier)
    connect(app)
    daily = channel_named(app, "일상")
    found = all_events(app)
    assert {found[t]["channel_id"] for t in ("애매한 일정", "없는 채널 일정")} == {daily}
    assert found["지난 운영체제 수업"]["channel_id"] == daily
    assert not [t for t in classifier.texts if "지난" in t]  # a past event is not asked about


def test_a_failing_classifier_never_fails_the_sync(app: TestClient, server: FakeCalDAV) -> None:
    personal = server.calendars_[f"{HOME}개인/"]
    for n in range(5):
        server.store(personal, f"e{n}", vevent(f"e{n}", f"운영체제 {n}", soon(2), soon(2, 6)))
    classifier = FakeClassifier({}, fail=True)
    use_classifier(app, classifier)
    connect(app)  # asserts no last_error
    daily = channel_named(app, "일상")
    assert {e["channel_id"] for e in all_events(app).values()} == {daily}
    assert len(classifier.texts) == caldav_sync.MAX_CLASSIFY_FAILURES  # then not asked


def test_a_slow_classifier_is_given_up_after_one_timeout(
    app: TestClient, server: FakeCalDAV
) -> None:
    personal = server.calendars_[f"{HOME}개인/"]
    for n in range(3):
        server.store(personal, f"e{n}", vevent(f"e{n}", f"운영체제 {n}", soon(2), soon(2, 6)))

    cancelled: list[str] = []

    class Slow(FakeClassifier):
        async def classify(self, text: str, context: ClassifyContext) -> Suggestion:
            self.texts.append(text)
            try:
                await asyncio.sleep(5)
            except asyncio.CancelledError:
                cancelled.append(text)  # the request is stopped, not left running
                raise
            raise AssertionError("not reached")

    classifier = Slow({})
    use_classifier(app, classifier, classifier_timeout=0.05)
    connect(app)
    assert len(all_events(app)) == 3
    assert len(classifier.texts) == 1
    assert cancelled == classifier.texts  # ended before the sync went on


def test_event_text_reads_like_an_inbox_line() -> None:
    tz = ZoneInfo("Asia/Seoul")
    fields = caldav_sync.Fields(
        title="중간고사",
        starts_at=datetime(2026, 12, 10, 5, 0, tzinfo=UTC),
        location="공학관",
    )
    assert caldav_sync.event_text(fields, "x" * 900, tz) == (
        "중간고사 · 2026-12-10 14:00 · 공학관\n" + "x" * caldav_sync.CLASSIFY_DESCRIPTION
    )
    day = caldav_sync.Fields(title="학회", start_date=date(2026, 12, 11))
    assert caldav_sync.event_text(day, None, tz) == "학회 · 2026-12-11"


def test_a_channel_deleted_while_classifying_falls_back_to_daily(
    app: TestClient, server: FakeCalDAV
) -> None:
    personal = server.calendars_[f"{HOME}개인/"]
    server.store(personal, "os", vevent("os-1", "운영체제 퀴즈", soon(2), soon(2, 6)))
    maker = sessionmaker_of(app)
    doomed = channel_named(app, "운영체제")

    class Deleting(FakeClassifier):
        async def classify(self, text: str, context: ClassifyContext) -> Suggestion:
            async with maker() as other:
                await services.delete_channel(other, doomed, "user", force=True)
            return await super().classify(text, context)

    use_classifier(app, Deleting({"운영체제": ("운영체제", 0.99)}))
    connect(app)  # asserts no last_error
    assert all_events(app)["운영체제 퀴즈"]["channel_id"] == channel_named(app, "일상")


def test_event_notes_go_only_to_a_classifier_on_this_mac(
    app: TestClient, server: FakeCalDAV, settings: Settings
) -> None:
    personal = server.calendars_[f"{HOME}개인/"]
    server.store(
        personal,
        "doc",
        vevent("doc-1", "병원", soon(2), soon(2, 6), extra="DESCRIPTION:진료 기록 비밀"),
    )
    classifier = FakeClassifier({})
    use_classifier(app, classifier, classifier_provider="hermes")
    connect(app)
    [text] = classifier.texts
    assert "병원" in text and "비밀" not in text
    remote = providers.ProviderConfig(
        "p1", "GPU box", "ollama", "https://ollama.example.com/v1", None, "cloud", True
    )
    cloud = settings.model_copy(
        update={"classifier_provider": "ollama", "model_providers": (remote,)}
    )
    assert not asyncio.run(caldav_sync.notes_stay_local(cloud))


@pytest.mark.parametrize(
    ("model", "title_model", "hosts", "local"),
    [
        ("qwen3:4b", "", {}, True),
        ("qwen3:4b", "gemma3:4b", {}, True),
        ("gpt-oss:120b-cloud", "", {}, False),  # a cloud model by name
        ("qwen3:cloud", "", {}, False),
        ("tev1", "gemma3:cloud", {}, False),  # the title model sees the text too
        ("my-copy", "", {"my-copy": "https://ollama.com:443"}, False),  # renamed copy
        ("broken", "", {"broken": RuntimeError}, False),  # cannot tell: no notes
    ],
)
def test_notes_need_models_that_run_on_this_mac(
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    model: str,
    title_model: str,
    hosts: dict[str, Any],
    local: bool,
) -> None:
    """A localhost Ollama still runs `*:cloud` / `*-cloud` models (or a copy of one under
    a local name) on ollama.com, so the endpoint alone does not keep notes private."""
    asked: list[str] = []

    async def remote_host(p: providers.ProviderConfig, name: str) -> str | None:
        asked.append(name)
        host = hosts.get(name)
        if host is RuntimeError:
            raise providers.ProviderError("cannot ask")
        return host

    monkeypatch.setattr(providers, "remote_host", remote_host)
    config = settings.model_copy(
        update={
            "classifier_provider": "ollama",
            "classifier_model": model,
            "classifier_title_model": title_model,
        }
    )
    assert asyncio.run(caldav_sync.notes_stay_local(config)) is local
    assert not [name for name in asked if providers.cloud_model_name(name)]  # by name first


def test_a_prefixed_deadline_from_before_is_rewritten_in_place(
    app: TestClient, server: FakeCalDAV
) -> None:
    """Upgrade: a deadline synced as "마감 · 과제 3" (the old title, digest and all) is
    written again once at the same href, without the prefix, and not duplicated."""
    connect(app)
    task = task_on(app, "운영체제", "과제 3", "2026-10-30T14:59:00Z")
    sync(app)
    href = deadline_href(server)
    cal, _, body = server.resources[href]
    old = body.replace("SUMMARY:과제 3".encode(), "SUMMARY:마감 · 과제 3".encode())
    server.resources[href] = (cal, '"old"', old)
    maker = sessionmaker_of(app)

    async def as_before() -> None:
        async with maker() as s:
            link = await s.scalar(select(SourceLink).where(SourceLink.object_id == task["id"]))
            assert link is not None
            old_digest = {
                "title": "마감 · 과제 3",
                "due_at": "2026-10-30T14:59:00+00:00",
                "description": None,
                "channel": "운영체제",
            }
            link.content_hash = hashlib.sha256(
                json.dumps(old_digest, sort_keys=True).encode()
            ).hexdigest()
            link.etag = '"old"'
            await s.commit()

    portal: Any = app.portal
    portal.call(as_before)
    server.requests.clear()
    assert sync(app)["pushed"] == 1
    assert [(m, h, e) for m, h, e in server.requests if m != "MKCALENDAR"] == [
        ("PUT", href, '"old"')
    ]
    [body] = deadlines_in(server, "Argos · 학업")
    assert b"SUMMARY:\xea\xb3\xbc\xec\xa0\x9c 3\r\n" in body and "마감".encode() not in body
    assert sync(app)["pushed"] == 0  # once


# --- recurring events: cancelled and moved occurrences --------------------------------

SERIES = b"""BEGIN:VCALENDAR
VERSION:2.0
PRODID:-//Apple Inc.//iPhone//EN
BEGIN:VEVENT
UID:yoga
DTSTAMP:20260901T000000Z
SUMMARY:yoga
DTSTART:20261102T100000Z
DTEND:20261102T110000Z
RRULE:FREQ=WEEKLY
EXDATE:20261109T100000Z
END:VEVENT
BEGIN:VEVENT
UID:yoga
DTSTAMP:20260901T000000Z
RECURRENCE-ID:20261116T100000Z
SUMMARY:yoga (moved)
DTSTART:20261117T100000Z
DTEND:20261117T110000Z
END:VEVENT
END:VCALENDAR
""".replace(b"\n", b"\r\n")


def test_cancelled_and_moved_occurrences_are_not_shown(app: TestClient, server: FakeCalDAV) -> None:
    tz = ZoneInfo("Asia/Seoul")
    parsed = caldav_sync.parse(SERIES, tz)
    assert parsed is not None
    _, fields = parsed
    assert fields.exdates == ["2026-11-09T10:00:00+00:00", "2026-11-16T10:00:00+00:00"]
    again = caldav_sync.parse(caldav_sync.render("yoga", fields, datetime.now(UTC)), tz)
    assert again is not None and again[1] == fields  # written back with its EXDATEs
    # No exceptions: the same hash as before `exdates` existed.
    plain = caldav_sync.Fields(title="x", start_date=date(2026, 11, 2))
    assert "exdates" not in plain.to_json()

    server.store(server.calendars_[f"{HOME}개인/"], "yoga", SERIES)
    connect(app)
    starts = [
        e["starts_at"][:10]
        for e in client_events(app, "2026-11-01T00:00:00Z", "2026-11-24T00:00:00Z")
        if e["title"] == "yoga"
    ]
    assert starts == ["2026-11-02", "2026-11-23"]  # not 11-09 (cancelled) nor 11-16 (moved)


def client_events(client: TestClient, start: str, end: str) -> list[dict[str, Any]]:
    return client.get("/api/v1/events", params={"start": start, "end": end}).json()


@pytest.mark.parametrize("calendar", ["개인", "Argos"])  # read-only, and one Argos writes
def test_a_series_linked_before_exdates_gets_them_without_a_new_etag(
    app: TestClient, server: FakeCalDAV, calendar: str
) -> None:
    """Upgrade: a series imported before Argos kept cancelled and moved occurrences has
    an unchanged ETag, so nothing looked changed. The next sync still fills them in from
    the listed resource, writing nothing to the calendar."""
    cal = server.calendars_.get(f"{HOME}{calendar.lower()}/") or server.add_calendar(calendar)
    href = server.store(cal, "yoga", SERIES)
    connect(app)
    maker = sessionmaker_of(app)

    async def as_before() -> None:
        async with maker() as s:
            link = await s.scalar(select(SourceLink).where(SourceLink.external_id == href))
            assert link is not None
            event = await s.get(Event, link.object_id)
            assert event is not None and event.exdates
            event.exdates = None
            await s.commit()
            fields = caldav_sync.Fields.of(event)
            link.content_hash = fields.digest()  # as hashed then: no exdates
            link.local_updated_at = event.updated_at
            await s.commit()

    portal: Any = app.portal
    portal.call(as_before)
    window = ("2026-11-01T00:00:00Z", "2026-11-24T00:00:00Z")
    assert len([e for e in client_events(app, *window) if e["title"] == "yoga"]) == 4
    server.requests.clear()
    result = sync(app)
    assert (result["updated"], result["pushed"]) == (0, 0)
    assert not [r for r in server.requests if r[0] in ("PUT", "DELETE")]
    starts = [e["starts_at"][:10] for e in client_events(app, *window) if e["title"] == "yoga"]
    assert starts == ["2026-11-02", "2026-11-23"]
    server.requests.clear()
    sync(app)  # settled: nothing more to do, nothing pushed
    assert not [r for r in server.requests if r[0] in ("PUT", "DELETE")]


def test_a_backfill_interrupted_after_its_commit_writes_nothing_on_retry(
    app: TestClient, server: FakeCalDAV, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The sync stops right after the backfill's commit (shutdown, a crash). The link's
    new state is in that same commit, so the retry does not mistake the event for an
    Argos-side edit and rewrite the series, which would drop its moved VEVENT."""
    cal = server.add_calendar("Argos")
    href = server.store(cal, "yoga", SERIES)
    connect(app)
    maker = sessionmaker_of(app)

    async def as_before() -> None:  # linked before Argos kept exceptions
        async with maker() as s:
            link = await s.scalar(select(SourceLink).where(SourceLink.external_id == href))
            assert link is not None
            event = await s.get(Event, link.object_id)
            assert event is not None
            event.exdates = None
            await s.commit()
            link.content_hash = caldav_sync.Fields.of(event).digest()
            link.local_updated_at = event.updated_at
            await s.commit()

    portal: Any = app.portal
    portal.call(as_before)
    update_event = services.update_event

    async def then_stop(*args: Any, **kwargs: Any) -> Any:
        await update_event(*args, **kwargs)  # committed
        raise RuntimeError("sync stopped here")

    monkeypatch.setattr(services, "update_event", then_stop)
    status = app.post("/api/v1/calendar/sync").json()["status"]
    assert status["last_error"] is not None  # interrupted
    monkeypatch.undo()

    server.requests.clear()
    sync(app)
    assert not [r for r in server.requests if r[0] in ("PUT", "DELETE")]
    body = server.resources[href][2]
    assert body == SERIES and body.count(b"BEGIN:VEVENT") == 2  # the moved one kept
    window = ("2026-11-01T00:00:00Z", "2026-11-24T00:00:00Z")
    starts = [e["starts_at"][:10] for e in client_events(app, *window) if e["title"] == "yoga"]
    assert starts == ["2026-11-02", "2026-11-23"]
