"""Random edits, moves and deletions on both sides of the calendar sync, some syncs with
wrong answers. After every quiet period: no edit is lost without a conflict, both sides are
equal, and one more sync sends nothing. CALDAV_SEEDS=100 tries more histories."""

import os
import random
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import httpx2
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from test_caldav import API, NOW, connect, events, resolve, sync
from test_caldav_safety import WRONG, DavServer, Desk, app, conflicts, desk, server

from argos.caldav_sync import Fields, RemoteItem, parse, render, uid_of
from argos.models import Event, SourceLink

# ruff: noqa: F401, F811 (fixtures of test_caldav_safety)
# pyright: reportUnusedImport=false

SEEDS = range(int(os.environ.get("CALDAV_SEEDS", "5")))
UTC_ZONE = ZoneInfo("UTC")
MINE = ("Argos", "Argos · Work")


def settled(fields: Fields) -> Fields:
    """As a calendar gives it back."""
    parsed = parse(render("", fields, NOW), UTC_ZONE)
    assert parsed is not None
    return parsed[1]


def random_time(r: random.Random, fields: Fields) -> Fields:
    """Another time, all-day or not, repeating or not, with or without skipped days."""
    day = (NOW + timedelta(days=r.randint(1, 200))).date()
    new = Fields(title=fields.title, location=fields.location)
    if r.random() < 0.5:
        new.start_date, new.end_date = day, day + timedelta(days=r.choice([1, 1, 3]))
    else:
        new.starts_at = datetime(day.year, day.month, day.day, r.randint(0, 23), tzinfo=UTC)
        if r.random() < 0.8:
            new.ends_at = new.starts_at + timedelta(minutes=r.choice([0, 30, 1500]))
    if r.random() < 0.5:
        new.rrule = r.choice(["FREQ=DAILY", "FREQ=DAILY;COUNT=9", "FREQ=WEEKLY;INTERVAL=2"])
        new = skip_days(r, new)
    return new


def skip_days(r: random.Random, fields: Fields) -> Fields:
    if not fields.rrule:
        return fields
    step = 14 if "WEEKLY" in fields.rrule else 1
    days = [timedelta(days=step * n) for n in r.sample(range(1, 6), r.randint(0, 3))]  # unsorted
    first = fields.start_date or fields.starts_at
    assert first is not None
    return replace(fields, exdates=[(first + d).isoformat() for d in days] or None)


def random_edit(r: random.Random, fields: Fields) -> Fields:
    mark = f"{r.randrange(10**6):06d}"
    kind = r.choice(["title", "location", "no location", "time", "days", "days"])
    if kind == "title":
        return replace(fields, title=f"일정 {mark}")
    if kind == "location":
        return replace(fields, location=f"{mark}호, 2층; 끝\\방")
    if kind == "no location":
        return replace(fields, location=None)
    if kind == "days" and fields.rrule:
        return skip_days(r, fields)
    return random_time(r, fields)


@dataclass
class Row:
    """One event as both sides have it, and as both last had it."""

    id: str
    here: Fields | None
    there: Fields | None
    href: str | None
    waits: bool


class World:
    def __init__(self, desk: Desk, server: DavServer, r: random.Random) -> None:
        self.desk, self.client, self.server, self.r = desk, desk.client, server, r
        self.agreed: dict[str, Fields] = {}  # by UID

    def rows(self) -> dict[str, Row]:
        async def read(session: Any) -> dict[str, tuple[str, bool]]:
            links = await session.scalars(select(SourceLink))
            return {
                x.uid: (x.object_id, x.conflict is not None)
                for x in links
                if x.object_type == "event"
            }

        links = self.desk.write(read)
        here = {e["id"]: Fields.from_json(e) for e in events(self.client)}
        found: dict[str, Row] = {}
        for uid, (event_id, waits) in links.items():
            found[uid] = Row(event_id, here.pop(event_id, None), None, None, waits)
        for event_id, fields in here.items():  # not in a calendar yet
            found[f"event-{event_id}@argos"] = Row(event_id, fields, None, None, False)
        for href, (_, etag, ics) in self.server.resources.items():
            uid, parsed = uid_of(RemoteItem(href, etag, ics)), parse(ics, UTC_ZONE)
            assert uid and parsed
            row = found.setdefault(uid, Row("", None, None, None, False))
            assert row.there is None, "two copies"
            row.there, row.href = parsed[1], href
        return found

    def add_here(self) -> None:
        body = random_time(self.r, Fields(f"일정 {self.r.randrange(10**6)}")).to_json()
        body = {k: v for k, v in body.items() if v is not None}
        made = self.client.post(f"{API}/events", json={**body, "space_id": self.desk.work})
        assert made.status_code == 201, made.text

    def store(self, uid: str, fields: Fields, calendar: str, href: str | None = None) -> None:
        cal = next(c for c in self.server.calendars_.values() if c.name == calendar)
        name = f"{self.r.randrange(10**9)}"
        if href is not None:  # moved: the same name, or another
            old = href.rpartition("/")[2].removesuffix(".ics")
            del self.server.resources[href]
            name = old if self.r.random() < 0.5 else name
        self.server.store(cal, name, render(uid, fields, NOW))

    def calendar_of(self, href: str) -> str:
        return self.server.calendars_[self.server.resources[href][0]].name

    def edit(self) -> None:
        """One random thing the user does, on either side."""
        r, rows = self.r, self.rows()
        what = r.choice(
            ["new here", "new there", "move", "move", "delete here", "delete there"]
            + ["here"] * 6
            + ["there"] * 5
            + ["notes", "touch"]
        )
        if what == "new here":
            return self.add_here()
        if what == "new there":
            fields = random_time(r, Fields(f"폰 {r.randrange(10**6)}"))
            return self.store(f"p{r.randrange(10**9)}", fields, r.choice(["Home", "Other"]))
        uid = r.choice(sorted(rows)) if rows else None
        row = rows[uid] if uid else None
        if uid is None or row is None:
            return None
        if what in ("here", "notes") and row.here is not None:
            new: dict[str, Any] = (
                {"notes": "메모"} if what == "notes" else random_edit(r, row.here).to_json()
            )
            if what == "here":
                new.setdefault("exdates", None)
            done = self.client.patch(f"{API}/events/{row.id}", json=new)
            assert done.status_code == 200, done.text
        elif what == "delete here" and row.here is not None:
            self.client.delete(f"{API}/events/{row.id}")
        elif row.there is not None and row.href is not None:
            if what == "there":
                there = settled(random_edit(r, row.there))
                self.server.resources[row.href] = (
                    self.server.resources[row.href][0],
                    f'"{r.randrange(10**9)}"',
                    render(uid, there, NOW),
                )
            elif what == "touch":  # saved again as it was
                url, _, ics = self.server.resources[row.href]
                self.server.resources[row.href] = (url, f'"{r.randrange(10**9)}"', ics)
            elif what == "move":
                names = [c.name for c in self.server.calendars_.values()]
                self.store(uid, row.there, r.choice(names), row.href)
            elif what == "delete there":
                del self.server.resources[row.href]
        return None

    def bad_sync(self) -> None:
        r, share = self.r, self.r.choice([0.1, 0.4, 1])
        methods = r.choice([("PUT", "DELETE"), ("REPORT",), ("PROPFIND",), ("GET",), ("PUT",)])
        kinds = [k for k in WRONG if methods != ("GET",) or k not in ("404", "410")]
        self.server.login = r.choice([200, 404])
        self.server.wrong = WRONG[r.choice(kinds)]
        self.server.when = lambda q: q.method in methods and r.random() < share
        sync(self.client)
        self.server.wrong = None

    def quiet(self, before: dict[str, Row]) -> None:
        """Nobody touches anything: the sides settle, or wait for the user."""
        for _ in range(2):
            assert sync(self.client)["status"]["state"] == "ok"
        self.server.requests.clear()
        shown = [(e["id"], e["updated_at"]) for e in events(self.client)]
        assert sync(self.client)["status"]["state"] == "ok"
        assert self.server.requests == [], "a sync without changes sent something"
        assert shown == [(e["id"], e["updated_at"]) for e in events(self.client)]
        rows = self.rows()
        for uid, was in before.items():
            self.check(uid, was, rows.get(uid, Row("", None, None, None, False)))
        for uid, row in rows.items():
            if not row.waits:
                assert row.here and row.there and settled(row.here) == settled(row.there), uid
                self.agreed[uid] = settled(row.here)

    def check(self, uid: str, was: Row, now: Row) -> None:
        agreed = self.agreed.get(uid)
        here, there = (f and settled(f) for f in (was.here, was.there))
        now_here, now_there = (f and settled(f) for f in (now.here, now.there))
        story = f"{uid}\n  agreed {agreed}\n  here {here}\n  there {there}\n  now {now}"
        if now.waits:  # both versions are still there to choose from
            assert (now_here, now_there) == (here, there), story
            assert here != there and here != agreed or there is None, story
        elif here is not None and there is not None:
            assert now_here is not None and now_here == now_there, story
            if here != agreed:
                assert now_here == here, story  # the edit made here won: nothing else was
                assert there in (agreed, here), story
            else:
                assert now_here == there, story
        elif here is not None:  # new here, or deleted there without an edit made here
            assert agreed in (None, here) and now_here in (None, here), story
            assert agreed is not None or now_there == here, story
        elif there is not None:  # new there, or deleted here
            assert now_there in (None, there) and (now_there or agreed == there), story

    def decide(self) -> None:
        """The user picks for every conflict; what was picked is what both sides get."""
        listed = conflicts(self.client)
        if not listed or self.r.random() < 0.4:
            return
        rows = {row.id: (uid, row) for uid, row in self.rows().items()}
        ids = self.ids_of([c["id"] for c in listed])
        for c in listed:
            uid, row = rows[ids[c["id"]]]
            keep = self.r.choice(["app", "calendar"])
            known = {e["id"] for e in events(self.client)}
            assert resolve(self.client, keep, [c]) == {"done": 1, "kept": 0}, (keep, c, row)
            now = {e["id"]: Fields.from_json(e) for e in events(self.client)}
            assert row.here is not None
            if keep == "app" and c["read_only"] and not c["gone"]:
                [copy] = set(now) - known
                assert settled(now[copy]) == settled(row.here) and now[row.id] == row.there
            elif keep == "app":
                assert now[row.id] == row.here
            elif c["gone"]:
                assert row.id not in now
            else:
                assert now[row.id] == row.there
            if keep == "app" and c["gone"]:
                self.agreed.pop(uid, None)
        before = self.rows()
        for uid, row in before.items():
            if not row.waits and row.here and row.there:
                self.agreed[uid] = settled(row.there)
        self.quiet(before)

    def ids_of(self, links: list[str]) -> dict[str, str]:
        async def read(session: Any) -> dict[str, str]:
            found = await session.scalars(select(SourceLink).where(SourceLink.id.in_(links)))
            return {x.id: x.object_id for x in found}

        return self.desk.write(read)


@pytest.mark.parametrize("seed", SEEDS)
def test_no_edit_is_lost_and_both_sides_agree(desk: Desk, server: DavServer, seed: int) -> None:
    r = random.Random(seed)
    server.add_calendar("Home")
    server.add_calendar("Other")
    world = World(desk, server, r)
    for _ in range(4):
        world.add_here()
    connect(desk.client)
    world.quiet({})
    for _ in range(12):
        server.etags = r.random() < 0.8
        for _ in range(r.randint(1, 6)):
            world.edit()
        before = world.rows()
        if r.random() < 0.3:
            world.bad_sync()
        world.quiet(before)
        world.decide()
