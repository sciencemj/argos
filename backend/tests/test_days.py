"""A date from the model means a day where the user lives, not a UTC day."""

from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from test_agents import API, space
from test_images import app_client  # noqa: F401  # pyright: ignore[reportUnusedImport]
from test_os import portal, tool

from argos.caldav_sync import _in_window  # pyright: ignore[reportPrivateUsage]
from argos.models import Event
from argos.tools import ListEventsArgs, ToolContext, list_events


@pytest.mark.parametrize(
    ("zone", "day", "hours"),
    [
        ("Asia/Seoul", date(2026, 6, 10), 24),
        ("America/Los_Angeles", date(2026, 6, 10), 24),
        ("America/New_York", date(2026, 3, 8), 23),  # clocks go forward
        ("America/New_York", date(2026, 11, 1), 25),  # and back
    ],
)
def test_events_of_a_day_are_those_of_the_users_day(
    app_client: Any,  # noqa: F811
    zone: str,
    day: date,
    hours: int,
) -> None:
    app, client = app_client
    target, tz = space(client, "days")["id"], ZoneInfo(zone)

    def add(title: str, **fields: Any) -> None:
        body = {"space_id": target, "title": title, **fields}
        assert client.post(f"{API}/events", json=body).status_code == 201

    def at(clock: str, days: int = 0) -> str:
        moment = datetime.fromisoformat(f"{day + timedelta(days)}T{clock}")
        return moment.replace(tzinfo=tz).isoformat()

    inside = ["00:00", "08:59", "09:00", "23:59"]
    for clock in inside:
        add(clock, starts_at=at(clock))
    add("yesterday 23:59", starts_at=at("23:59", -1))
    add("tomorrow 00:00", starts_at=at("00:00", 1))
    add("tomorrow 08:59", starts_at=at("08:59", 1))
    add("overnight", starts_at=at("22:00", -1), ends_at=at("01:00"))
    add("until midnight", starts_at=at("22:00", -1), ends_at=at("00:00"))
    add("all day", start_date=str(day), end_date=str(day + timedelta(1)))
    add("trip", start_date=str(day - timedelta(2)), end_date=str(day + timedelta(1)))
    add("ended", start_date=str(day - timedelta(2)), end_date=str(day))
    add("all day, no end", start_date=str(day))
    add("tomorrow, all day", start_date=str(day + timedelta(1)))

    async def titles(**args: Any) -> set[str]:
        ctx = ToolContext(app.state.sessionmaker, app.state.hub, "agent:t", target, timezone=zone)
        found = await list_events(ctx, ListEventsArgs(space_id=target, **args))
        return {e["title"] for e in found}

    ask = portal(client).call
    today = {*inside, "overnight", "all day", "trip", "all day, no end"}
    later = {"tomorrow 00:00", "tomorrow 08:59", "tomorrow, all day"}
    before = {"yesterday 23:59", "until midnight", "ended"}
    assert ask(lambda: titles(start=day, end=day)) == today
    assert ask(lambda: titles(start=day)) == today | later
    assert ask(lambda: titles(end=day)) == today | before
    # The whole day, however long it is.
    midnight = datetime(day.year, day.month, day.day, tzinfo=tz).astimezone(UTC)
    add("last minute", starts_at=(midnight + timedelta(hours=hours, minutes=-1)).isoformat())
    add("next minute", starts_at=(midnight + timedelta(hours=hours)).isoformat())
    assert ask(lambda: titles(start=day, end=day)) == today | {"last minute"}


def test_an_outside_agent_gets_the_users_day_too(app_client: Any) -> None:  # noqa: F811
    app, client = app_client
    app.state.settings.timezone = "America/Los_Angeles"  # not the default, Asia/Seoul
    target = space(client, "days")["id"]
    for title, moment in (
        ("in", "2026-06-10T23:59:00-07:00"),
        ("out", "2026-06-11T00:00:00-07:00"),
    ):
        body = {"space_id": target, "title": title, "starts_at": moment}
        assert client.post(f"{API}/events", json=body).status_code == 201
    _, found = tool(client, "list_events", {"start": "2026-06-10", "end": "2026-06-10"})
    assert [e["title"] for e in found] == ["in"]


def test_an_all_day_event_at_the_edge_of_the_sync_window_is_not_taken_for_deleted() -> None:
    start, end = datetime(2026, 1, 10, 3, tzinfo=UTC), datetime(2026, 6, 10, 3, tzinfo=UTC)

    def inside(first: date, after: date | None = None) -> bool:
        return _in_window(Event(start_date=first, end_date=after), start, end)

    assert not inside(date(2026, 1, 9), date(2026, 1, 10))  # over before the window
    assert not inside(date(2026, 6, 10))  # west of UTC it starts after it
    assert inside(date(2026, 1, 11)) and inside(date(2026, 6, 9))
