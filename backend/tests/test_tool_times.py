"""Times a tool returns to an agent are in the user's timezone, and mean the same moment when
the agent passes them back."""

import re
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from test_agents import API, space
from test_images import app_client  # noqa: F401  # pyright: ignore[reportUnusedImport]
from test_os import portal, tool

from argos.harness import Finished, check_call, run_tool
from argos.models import utcnow
from argos.runtime import ToolCall
from argos.tools import ToolContext, core_tools, local_times

UTC_TIME = re.compile(r"\d{4}-\d\d-\d\dT[\d:.]+(Z|\+00:00)")


def runs(app: Any, client: Any, target: str, zone: str, **more: Any) -> Any:
    state = app.state
    ctx = ToolContext(state.sessionmaker, state.hub, "agent:t", target, timezone=zone, **more)
    tools = core_tools()

    def run(name: str, **args: Any) -> Any:
        definition = tools.get(name)
        assert definition is not None
        return portal(client).call(lambda: run_tool(definition, ToolCall("1", name, args), ctx))

    return run


@pytest.mark.parametrize(
    ("zone", "stored", "told"),
    [
        ("Asia/Seoul", "2027-01-01T22:30:00Z", "2027-01-02T07:30:00+09:00"),
        ("Asia/Kolkata", "2027-01-01T22:30:00Z", "2027-01-02T04:00:00+05:30"),
        ("America/New_York", "2027-03-14T06:30:00Z", "2027-03-14T01:30:00-05:00"),
        ("America/New_York", "2027-03-14T07:30:00Z", "2027-03-14T03:30:00-04:00"),
        # Clocks go back: 01:30 comes twice, and the offset tells which.
        ("America/New_York", "2027-11-07T05:30:00Z", "2027-11-07T01:30:00-04:00"),
        ("America/New_York", "2027-11-07T06:30:00Z", "2027-11-07T01:30:00-05:00"),
    ],
)
def test_a_time_is_the_users_and_passed_back_changes_nothing(
    app_client: Any,  # noqa: F811
    zone: str,
    stored: str,
    told: str,
) -> None:
    app, client = app_client
    target = space(client, "times")["id"]
    run = runs(app, client, target, zone)
    end = (datetime.fromisoformat(stored) + timedelta(minutes=20)).isoformat()
    day = told[:10]

    made = run("create_event", title="study", starts_at=stored, ends_at=end)
    assert made["starts_at"] == told
    (event,) = run("list_events", start=day, end=day)
    assert event["starts_at"] == told and datetime.fromisoformat(event["ends_at"]) == (
        datetime.fromisoformat(end)
    )
    task = run("create_task", title="report", due_at=stored)
    assert task["due_at"] == told and run("list_tasks")[0]["due_at"] == told

    # Stored in UTC, and the same moment again is no change: nothing in the log.
    assert client.get(f"{API}/events").json()[0]["starts_at"] == stored
    log = len(client.get(f"{API}/events-log").json())
    times = {k: event[k] for k in ("starts_at", "ends_at")}
    assert run("update_event", event_id=event["id"], **times)["starts_at"] == told
    assert run("update_task", task_id=task["id"], due_at=told)["due_at"] == told
    assert len(client.get(f"{API}/events-log").json()) == log
    assert client.get(f"{API}/events").json()[0]["starts_at"] == stored
    assert client.get(f"{API}/tasks").json()[0]["due_at"] == stored


def test_a_time_as_told_is_a_repeat_of_the_same_call(app_client: Any) -> None:  # noqa: F811
    app, client = app_client
    target = space(client, "times")["id"]
    ctx = ToolContext(app.state.sessionmaker, app.state.hub, "agent:t", target)
    create, finished = core_tools().get("create_event"), Finished()
    assert create is not None

    async def work() -> Any:
        first = ToolCall("1", "create_event", {"title": "a", "starts_at": "2027-01-01T22:30:00Z"})
        made = await run_tool(create, first, ctx)
        await finished.add(first, create, ctx, made)
        again = ToolCall("2", "create_event", {"title": "a", "starts_at": made["starts_at"]})
        return await finished.find(again, create, ctx)

    assert "already_done" in portal(client).call(work)


def test_a_promise_made_again_with_the_time_as_told_is_kept_once(
    app_client: Any,  # noqa: F811
) -> None:
    app, client = app_client
    run = runs(app, client, space(client, "times")["id"], "America/New_York")
    due = (utcnow() + timedelta(days=2)).replace(microsecond=0)
    first = run("schedule_follow_up", prompt="How did it go?", due_at=due.isoformat())
    assert first["due_at"] == due.astimezone(ZoneInfo("America/New_York")).isoformat()
    again = run("schedule_follow_up", prompt="How did it go?", due_at=first["due_at"])
    assert again["duplicate"] and again["id"] == first["id"]


def test_all_day_events_stay_dates(app_client: Any) -> None:  # noqa: F811
    app, client = app_client
    run = runs(app, client, space(client, "times")["id"], "America/New_York")
    days = {"start_date": "2027-01-02", "end_date": "2027-01-03", "exdates": ["2027-01-09"]}
    run("create_event", title="trip", rrule="FREQ=WEEKLY", **days)
    (event,) = run("list_events")
    assert {k: event[k] for k in days} == days and event["starts_at"] is None
    log = len(client.get(f"{API}/events-log").json())
    run("update_event", event_id=event["id"], **{k: event[k] for k in days})
    assert len(client.get(f"{API}/events-log").json()) == log


def test_the_skipped_times_of_a_series_go_both_ways(app_client: Any) -> None:  # noqa: F811
    app, client = app_client
    run = runs(app, client, space(client, "times")["id"], "Asia/Seoul")
    made = run(
        "create_event",
        title="class",
        starts_at="2027-01-01T22:30:00Z",
        rrule="FREQ=WEEKLY",
        exdates=["2027-01-08T22:30:00Z"],
    )
    assert made["exdates"] == ["2027-01-09T07:30:00+09:00"]
    log = len(client.get(f"{API}/events-log").json())
    run("update_event", event_id=made["id"], exdates=made["exdates"])
    assert len(client.get(f"{API}/events-log").json()) == log
    assert client.get(f"{API}/events").json()[0]["exdates"] == ["2027-01-08T22:30:00+00:00"]


def test_a_time_without_an_offset_is_still_refused() -> None:
    for name, field in (("create_event", "starts_at"), ("create_task", "due_at")):
        definition = core_tools().get(name)
        assert definition is not None
        for clock, fine in (("2027-01-02T07:30:00", False), ("2027-01-02T07:30:00+09:00", True)):
            wrong = check_call(definition, ToolCall("1", name, {"title": "a", field: clock}))
            assert (wrong is None) == fine


def test_an_outside_agent_gets_the_setting_too(app_client: Any) -> None:  # noqa: F811
    app, client = app_client
    app.state.settings.timezone = "America/Los_Angeles"  # not the default
    target = space(client, "times")["id"]
    given = {"space_id": target, "title": "call", "starts_at": "2027-06-10T18:00:00Z"}
    told = "2027-06-10T11:00:00-07:00"
    _, made = tool(client, "create_event", given)
    _, found = tool(client, "list_events", {"space_id": target})
    assert made["starts_at"] == told and found[0]["starts_at"] == told
    memory = tool(client, "remember", {"content": "likes tea", "space_id": target})[1]
    for said in (made, found, memory, tool(client, "list_spaces", {})[1]):
        assert "_at" in str(said) and not UTC_TIME.search(str(said))


def test_only_times_are_touched() -> None:
    utc = "2027-01-01T22:30:00Z"
    given = {
        "title": utc,
        "rrule": "FREQ=DAILY;UNTIL=20270201T000000Z",
        "due_at": None,
        "taken_at": "07:30",
        "at": "2027-01-01T22:30:00+00:00",
        "ends_at": "0001-01-01T00:00:00Z",  # no such time west of UTC
        "due_day": "2027-01-01",
    }
    told = local_times(given, ZoneInfo("America/New_York"))
    assert told == given | {"at": "2027-01-01T17:30:00-05:00"}


def test_an_unknown_id_says_where_the_ids_are(app_client: Any) -> None:  # noqa: F811
    app, client = app_client
    run = runs(app, client, space(client, "times")["id"], "Asia/Seoul")
    assert (
        "list_tasks gives the ids" in run("update_task", task_id="report", status="done")["error"]
    )
    assert "list_events gives the ids" in run("update_event", event_id="x", title="y")["error"]
