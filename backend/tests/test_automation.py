"""Automation engine: cron rules, event rules on the durable event_log, loop guards,
private-space boundaries and the approval gate. Models are fakes."""

import asyncio
import time
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from fakes import Factory, FakeLLM, answer, call
from fastapi.testclient import TestClient
from sqlalchemy import select

from argos import services
from argos.automation import Automations, next_run, parse_cron
from argos.config import Settings
from argos.main import create_app
from argos.models import AutomationRule, AutomationRun

API = "/api/v1"
SEOUL = ZoneInfo("Asia/Seoul")


class Starts:
    """Stands in for begin_turn: records (rule id, prompt)."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []
        self.sources: list[set[str]] = []

    async def __call__(
        self, session: Any, rule: AutomationRule, body: str, message_id: str, sources: set[str]
    ) -> tuple[str, str]:
        self.calls.append((rule.id, body))
        self.sources.append(sources)
        return message_id, "r"


@pytest.fixture
def app(settings: Settings) -> Iterator[tuple[Any, TestClient, Starts]]:
    settings.automation_tick = 3600  # the background pass runs once; tests tick by hand
    application = create_app(settings)
    with TestClient(application) as client:
        starts = Starts()
        application.state.automations.starter = starts
        yield application, client, starts


def tick(application: Any, client: TestClient, now: datetime | None = None) -> None:
    client.portal.call(application.state.automations.tick, now or datetime.now(UTC))  # pyright: ignore[reportOptionalMemberAccess]


def rule(client: TestClient, **body: Any) -> dict[str, Any]:
    personal = next(s for s in client.get(f"{API}/spaces").json() if s["kind"] == "personal")
    data = {"name": "규칙", "space_id": personal["id"], "prompt_template": "{title} 정리해 줘"}
    response = client.post(f"{API}/automations", json={**data, **body})
    assert response.status_code == 201, response.text
    return response.json()


# Cron ------------------------------------------------------------------------------------


def test_cron_fields_lists_ranges_and_steps() -> None:
    cron = parse_cron("*/15 9-18 * * 1-5")
    assert cron.matches(datetime(2026, 12, 7, 9, 30, tzinfo=SEOUL))  # Monday
    assert not cron.matches(datetime(2026, 12, 7, 9, 31, tzinfo=SEOUL))
    assert not cron.matches(datetime(2026, 12, 6, 9, 30, tzinfo=SEOUL))  # Sunday
    sunday = parse_cron("0 8 * * 7")
    assert sunday.matches(datetime(2026, 12, 6, 8, 0, tzinfo=SEOUL))
    # Day of month and day of week both set: either one (standard cron).
    either = parse_cron("0 0 1 * 1")
    assert either.matches(datetime(2026, 12, 7, 0, 0, tzinfo=SEOUL))  # a Monday
    assert either.matches(datetime(2026, 12, 1, 0, 0, tzinfo=SEOUL))  # the 1st
    for bad in ["* * * *", "60 * * * *", "*/0 * * * *", "a * * * *", "5-1 * * * *"]:
        with pytest.raises(services.InvalidError):
            parse_cron(bad)


def test_next_run_is_the_next_matching_minute() -> None:
    after = datetime(2026, 12, 6, 8, 0, tzinfo=SEOUL)  # Sunday 08:00
    assert next_run("0 8 * * *", after, SEOUL) == datetime(2026, 12, 7, 8, 0, tzinfo=SEOUL)
    assert next_run("30 9 * * 1-5", after, SEOUL) == datetime(2026, 12, 7, 9, 30, tzinfo=SEOUL)
    assert next_run("0 0 29 2 *", after, SEOUL) is None  # no Feb 29 within a year


def test_a_cron_rule_fires_once_in_its_minute(app: tuple[Any, TestClient, Starts]) -> None:
    application, client, starts = app
    made = rule(client, trigger_kind="cron", cron_expr="0  8 * * *")
    assert made["cron_expr"] == "0 8 * * *" and made["next_run_at"] is not None
    eight = datetime(2026, 12, 7, 8, 0, 5, tzinfo=SEOUL)
    tick(application, client, eight - timedelta(minutes=1))
    tick(application, client, eight)
    tick(application, client, eight + timedelta(seconds=30))
    assert [rule_id for rule_id, _ in starts.calls] == [made["id"]]
    assert starts.calls[0][1].startswith("[자동화 · 규칙]\n")
    client.patch(f"{API}/automations/{made['id']}", json={"enabled": False})
    tick(application, client, eight + timedelta(days=1))
    assert len(starts.calls) == 1


# Event rules -----------------------------------------------------------------------------


def test_an_event_rule_fires_on_matching_entries_once(
    app: tuple[Any, TestClient, Starts],
) -> None:
    application, client, starts = app
    made = rule(
        client, trigger_kind="event", event_filter={"object_type": "task", "kind": "created"}
    )
    personal = made["space_id"]
    task = client.post(f"{API}/tasks", json={"space_id": personal, "title": "보고서"}).json()
    client.patch(f"{API}/tasks/{task['id']}", json={"title": "보고서 2"})  # updated: no match
    tick(application, client)
    tick(application, client)
    assert starts.calls == [(made["id"], "[자동화 · 규칙]\n보고서 정리해 줘")]
    runs = client.get(f"{API}/automations/{made['id']}/runs").json()
    assert [(r["trigger"], r["status"]) for r in runs] == [("event", "started")]
    assert client.get(f"{API}/automations").json()[0]["last_run"]["status"] == "started"


def test_events_written_while_closed_are_seen_after_a_restart(
    app: tuple[Any, TestClient, Starts],
) -> None:
    application, client, starts = app
    made = rule(client, trigger_kind="event", event_filter={"object_type": "task"})
    tick(application, client)
    client.post(f"{API}/tasks", json={"space_id": made["space_id"], "title": "밤사이"})
    # A new engine (the next start) continues from the stored cursor.
    later = Automations(
        application.state.sessionmaker, application.state.hub, application.state.settings, starts
    )
    client.portal.call(later.tick, datetime.now(UTC))  # pyright: ignore[reportOptionalMemberAccess]
    assert [body for _, body in starts.calls] == ["[자동화 · 규칙]\n밤사이 정리해 줘"]


@pytest.mark.unknown_sources
def test_loop_guards_and_cooldown(app: tuple[Any, TestClient, Starts]) -> None:
    application, client, starts = app
    bot = client.post(f"{API}/bots", json={"name": "helper", "display_name": "도우미"}).json()
    made = rule(
        client,
        trigger_kind="event",
        event_filter={"object_type": "task"},
        bot_id=bot["id"],
    )
    space_id = made["space_id"]

    async def as_actor(actor: str, title: str) -> None:
        from argos.models import Task

        async with application.state.sessionmaker() as session:
            await services.create(
                session, application.state.hub, Task, {"space_id": space_id, "title": title}, actor
            )

    client.portal.call(as_actor, "agent:helper", "봇이 만든 것")  # pyright: ignore[reportOptionalMemberAccess]
    client.portal.call(as_actor, f"automation:{made['id']}", "자동화 메시지")  # pyright: ignore[reportOptionalMemberAccess]
    tick(application, client)
    assert starts.calls == []
    client.post(f"{API}/tasks", json={"space_id": space_id, "title": "하나"})
    client.post(f"{API}/tasks", json={"space_id": space_id, "title": "둘"})
    tick(application, client)
    assert len(starts.calls) == 1  # the second is within the cooldown
    runs = client.get(f"{API}/automations/{made['id']}/runs").json()
    assert sorted(r["status"] for r in runs) == ["skipped", "started"]


def test_private_space_events_only_fire_rules_in_that_space(
    app: tuple[Any, TestClient, Starts],
) -> None:
    application, client, starts = app
    secret = client.post(
        f"{API}/spaces", json={"name": "일기", "slug": "diary", "private": True}
    ).json()
    outside = rule(client, trigger_kind="event", event_filter={"object_type": "task"})
    inside = rule(
        client,
        trigger_kind="event",
        event_filter={"object_type": "task"},
        space_id=secret["id"],
        name="안쪽",
    )
    tick(application, client)
    client.post(f"{API}/tasks", json={"space_id": secret["id"], "title": "비밀"})
    tick(application, client)
    assert [rule_id for rule_id, _ in starts.calls] == [inside["id"]]
    assert outside["id"] not in {rule_id for rule_id, _ in starts.calls}


def test_rules_are_checked(app: tuple[Any, TestClient, Starts]) -> None:
    _, client, _ = app
    personal = next(s for s in client.get(f"{API}/spaces").json() if s["kind"] == "personal")
    base = {"name": "x", "space_id": personal["id"], "prompt_template": "p"}
    bad_cron = client.post(
        f"{API}/automations", json={**base, "trigger_kind": "cron", "cron_expr": "every day"}
    )
    assert bad_cron.status_code == 422 and bad_cron.json()["code"] == "cron_expr"
    no_filter = client.post(f"{API}/automations", json={**base, "trigger_kind": "event"})
    assert no_filter.status_code == 422 and no_filter.json()["code"] == "automation_filter"
    loop = client.post(
        f"{API}/automations",
        json={**base, "trigger_kind": "event", "event_filter": {"object_type": "automation_rule"}},
    )
    assert loop.status_code == 422
    made = client.post(
        f"{API}/automations", json={**base, "trigger_kind": "cron", "cron_expr": "0 9 * * *"}
    ).json()
    assert client.delete(f"{API}/automations/{made['id']}").status_code == 204
    assert client.get(f"{API}/automations").json() == []


# The approval gate, end to end ------------------------------------------------------------


def wait_run(client: TestClient, run_id: str, *status: str) -> dict[str, Any]:
    wanted = status or ("done", "error", "cancelled")
    run: dict[str, Any] = {}
    for _ in range(300):
        run = next(r for r in client.get(f"{API}/runs").json() if r["id"] == run_id)
        if run["status"] in wanted:
            return run
        time.sleep(0.01)
    raise AssertionError(f"run stayed {run['status']}")


def test_a_fired_rule_drafts_and_its_writes_wait_for_approval(settings: Settings) -> None:
    settings.automation_tick = 3600
    application = create_app(settings)
    with TestClient(application) as client:
        provider = {"name": "local", "kind": "ollama", "model_id": "qwen3"}
        assert client.post(f"{API}/providers", json=provider).status_code == 201
        client.put(f"{API}/router", json={"adapter": "rule"})
        llm = FakeLLM(call("create_task", {"title": "복습하기"}), answer("초안을 만들었어요"))
        application.state.llm_factory = Factory(llm)
        made = rule(client, trigger_kind="cron", cron_expr="0 8 * * *", prompt_template="복습 계획")
        fired = client.post(f"{API}/automations/{made['id']}/run")
        assert fired.status_code == 200, fired.text
        result = fired.json()
        assert result["status"] == "started" and result["trigger"] == "test"
        run = wait_run(client, result["run_id"], "waiting_approval")
        assert run["permission_mode"] == "ask"
        assert run["id"] not in application.state.runner.attended  # it asks about no loop
        pending = client.get(f"{API}/approvals", params={"status": "pending"}).json()
        assert [p["payload_json"]["tool"] for p in pending] == ["create_task"]
        assert client.get(f"{API}/tasks").json() == []  # nothing written yet
        log = client.get(f"{API}/events-log", params={"object_type": "message"}).json()
        assert log[-1]["actor"] == f"automation:{made['id']}"
        client.post(f"{API}/approvals/{pending[0]['id']}/resolve", json={"approve": False})
        assert wait_run(client, result["run_id"])["status"] == "done"
        assert client.get(f"{API}/tasks").json() == []

        # The rule keeps one conversation: its next turn reads the last one.
        llm.turns.append(answer("어제 초안을 이었어요"))
        again = client.post(f"{API}/automations/{made['id']}/run").json()
        assert wait_run(client, again["run_id"])["status"] == "done"
        [thread] = client.get(f"{API}/spaces/{made['space_id']}/threads").json()
        assert thread["id"] == result["message_id"]
        assert "초안을 만들었어요" in str(llm.calls[-1])

        # A rule that runs less often than run records are kept still finds it.
        async def age(days: int) -> int:
            async with application.state.sessionmaker() as session:
                for row in await session.scalars(select(AutomationRun)):
                    row.created_at -= timedelta(days=days)
                await session.commit()
            await application.state.automations.prune()
            async with application.state.sessionmaker() as session:
                return len(list(await session.scalars(select(AutomationRun))))

        portal: Any = client.portal
        assert portal.call(age, 40) == 1  # the older of the two is gone
        llm.turns.append(answer("한 달 만이에요"))
        later = client.post(f"{API}/automations/{made['id']}/run").json()
        assert wait_run(client, later["run_id"])["status"] == "done"
        threads = client.get(f"{API}/spaces/{made['space_id']}/threads").json()
        assert [t["id"] for t in threads] == [result["message_id"]]

        # Nothing is kept for a rule that is gone.
        assert client.delete(f"{API}/automations/{made['id']}").is_success
        assert portal.call(age, 40) == 0


def test_a_rule_whose_turn_cannot_start_records_why(app: tuple[Any, TestClient, Starts]) -> None:
    application, client, _ = app

    async def refuse(
        session: Any, rule_row: AutomationRule, body: str, message_id: str, sources: set[str]
    ) -> tuple[str, str]:
        raise services.InvalidError("no model", "no_provider")

    application.state.automations.starter = refuse
    made = rule(client, trigger_kind="cron", cron_expr="0 8 * * *")
    result = client.post(f"{API}/automations/{made['id']}/run").json()
    assert (result["status"], result["error"]) == ("error", "no_provider")


# Privacy, checked when matched and again when started ----------------------------------------


@pytest.mark.unknown_sources
def test_events_that_touch_a_private_space_never_reach_another_space(
    app: tuple[Any, TestClient, Starts],
) -> None:
    application, client, starts = app
    secret = client.post(
        f"{API}/spaces", json={"name": "일기", "slug": "diary", "private": True}
    ).json()
    public = rule(client, trigger_kind="event", event_filter={"object_type": "task"})
    tick(application, client)
    # Moved out of the private space: the old space is still in the entry.
    task = client.post(f"{API}/tasks", json={"space_id": secret["id"], "title": "비밀"}).json()
    client.patch(f"{API}/tasks/{task['id']}", json={"space_id": public["space_id"]})
    # A private space that is gone: its events are not public either.
    gone = client.post(
        f"{API}/spaces", json={"name": "옛 일기", "slug": "old-diary", "private": True}
    ).json()
    other = client.post(f"{API}/tasks", json={"space_id": gone["id"], "title": "옛 비밀"}).json()
    client.delete(f"{API}/tasks/{other['id']}")
    client.delete(f"{API}/spaces/{gone['id']}")
    tick(application, client)
    assert starts.calls == []
    # Approvals asked by a run in the private space stay there too.
    any_rule = rule(client, trigger_kind="event", event_filter={"object_type": "approval"})

    async def private_approval() -> None:
        from argos.models import AgentRun, Approval

        async with application.state.sessionmaker() as session:
            run = AgentRun(space_id=secret["id"], status="waiting_approval")
            session.add(run)
            await session.commit()
            await services.create(
                session,
                application.state.hub,
                Approval,
                {"action": "tool", "run_id": run.id, "payload_json": {"tool": "x"}},
                "agent:argos",
            )

    client.portal.call(private_approval)  # pyright: ignore[reportOptionalMemberAccess]
    tick(application, client)
    assert any_rule["id"] not in {rule_id for rule_id, _ in starts.calls}
    assert starts.calls == []
    # A main memory said in the private space carries that space too.
    rule(client, trigger_kind="event", event_filter={"object_type": "memory"})

    async def private_memory() -> None:
        from argos.models import Memory

        async with application.state.sessionmaker() as session:
            data = {"scope": "main", "content": "비밀 취향", "source_space_id": secret["id"]}
            await services.create(session, application.state.hub, Memory, data, "user")

    client.portal.call(private_memory)  # pyright: ignore[reportOptionalMemberAccess]
    tick(application, client)
    assert starts.calls == []


def test_a_space_made_private_before_the_start_stops_the_rule(
    app: tuple[Any, TestClient, Starts],
) -> None:
    application, client, starts = app
    work = client.post(f"{API}/spaces", json={"name": "일", "slug": "work"}).json()
    made = rule(client, trigger_kind="event", event_filter={"object_type": "task"})
    tick(application, client)
    client.post(f"{API}/tasks", json={"space_id": work["id"], "title": "곧 비밀"})
    engine = application.state.automations
    client.portal.call(engine._events)  # pyright: ignore[reportOptionalMemberAccess, reportPrivateUsage]
    client.patch(f"{API}/spaces/{work['id']}", json={"private": True})
    tick(application, client)
    assert starts.calls == []
    runs = client.get(f"{API}/automations/{made['id']}/runs").json()
    assert [(r["status"], r["error"]) for r in runs] == [("skipped", "private_space")]


# Restarts neither drop nor repeat a firing ----------------------------------------------------


def test_matches_survive_a_crash_after_the_cursor_moved(
    app: tuple[Any, TestClient, Starts],
) -> None:
    application, client, starts = app
    made = rule(client, trigger_kind="event", event_filter={"object_type": "task"})
    tick(application, client)
    client.post(f"{API}/tasks", json={"space_id": made["space_id"], "title": "한 번만"})
    engine = application.state.automations
    client.portal.call(engine._events)  # pyright: ignore[reportOptionalMemberAccess, reportPrivateUsage]
    assert starts.calls == []  # "crashed" before starting anything
    later = Automations(
        application.state.sessionmaker, application.state.hub, application.state.settings, starts
    )
    client.portal.call(later.tick, datetime.now(UTC))  # pyright: ignore[reportOptionalMemberAccess]
    client.portal.call(later.tick, datetime.now(UTC))  # pyright: ignore[reportOptionalMemberAccess]
    assert [body for _, body in starts.calls] == ["[자동화 · 규칙]\n한 번만 정리해 줘"]


def interrupted(application: Any, client: TestClient, made: dict[str, Any], stage: str) -> str:
    """A "starting" row as a crash leaves it: nothing posted, a message only, or a
    message and its run. Returns the message id."""

    async def leave() -> str:
        from argos.models import AgentRun, AutomationRun, Message, new_id

        message_id = new_id()
        async with application.state.sessionmaker() as session:
            if stage in {"message", "run"}:
                await services.create(
                    session,
                    application.state.hub,
                    Message,
                    {"id": message_id, "space_id": made["space_id"], "role": "user", "body": "b"},
                    f"automation:{made['id']}",
                )
            if stage == "run":
                session.add(AgentRun(space_id=made["space_id"], message_id=message_id))
            session.add(
                AutomationRun(
                    rule_id=made["id"], trigger="test", status="starting", message_id=message_id
                )
            )
            await session.commit()
        return message_id

    return client.portal.call(leave)  # pyright: ignore[reportOptionalMemberAccess]


def messages(client: TestClient, space_id: str) -> list[str]:
    return [m["body"] for m in client.get(f"{API}/spaces/{space_id}/messages").json()]


@pytest.mark.unknown_sources
def test_a_start_interrupted_after_its_run_began_is_not_repeated(
    app: tuple[Any, TestClient, Starts],
) -> None:
    application, client, starts = app
    made = rule(client, trigger_kind="cron", cron_expr="0 8 * * *")
    interrupted(application, client, made, "run")
    tick(application, client)
    assert starts.calls == []  # its run is there: it did start
    interrupted(application, client, made, "nothing")
    tick(application, client)
    tick(application, client)
    assert len(starts.calls) == 1  # never posted: started now, once
    statuses = [r["status"] for r in client.get(f"{API}/automations/{made['id']}/runs").json()]
    assert statuses == ["started", "started"]


@pytest.mark.unknown_sources
def test_a_message_posted_without_its_run_is_taken_back_and_started_again(
    app: tuple[Any, TestClient, Starts],
) -> None:
    application, client, starts = app
    made = rule(client, trigger_kind="cron", cron_expr="0 8 * * *")
    interrupted(application, client, made, "message")
    assert messages(client, made["space_id"]) == ["b"]
    tick(application, client)
    tick(application, client)
    assert len(starts.calls) == 1  # the rule runs, once
    assert messages(client, made["space_id"]) == []  # no dead message left behind
    (row,) = client.get(f"{API}/automations/{made['id']}/runs").json()
    assert row["status"] == "started"


def test_a_pass_never_starts_a_live_manual_run_again(
    app: tuple[Any, TestClient, Starts],
) -> None:
    application, client, _ = app
    made = rule(client, trigger_kind="cron", cron_expr="0 8 * * *")
    calls: list[str] = []
    gate: dict[str, asyncio.Event] = {}

    async def slow(
        session: Any, rule_row: AutomationRule, body: str, message_id: str, sources: set[str]
    ) -> tuple[str, str]:
        calls.append(message_id)
        if len(calls) == 1:  # the manual run: still routing its turn
            gate.setdefault("started", asyncio.Event()).set()
            await gate.setdefault("go", asyncio.Event()).wait()
        return message_id, "r"

    engine = application.state.automations
    engine.starter = slow
    portal = client.portal
    assert portal is not None
    manual = portal.start_task_soon(engine.fire, made["id"], "test", None, datetime.now(UTC))

    async def wait_started() -> None:
        await gate.setdefault("started", asyncio.Event()).wait()

    portal.call(wait_started)
    tick(application, client)  # sees the row "starting", but it is live
    tick(application, client)

    async def release() -> None:
        gate.setdefault("go", asyncio.Event()).set()

    portal.call(release)
    assert manual.result(timeout=5).status == "started"
    tick(application, client)
    assert len(calls) == 1


def test_a_cron_minute_fires_once_across_a_restart(app: tuple[Any, TestClient, Starts]) -> None:
    application, client, starts = app
    made = rule(client, trigger_kind="cron", cron_expr="0 8 * * *")
    eight = datetime(2026, 12, 7, 8, 0, 5, tzinfo=SEOUL)
    tick(application, client, eight)
    later = Automations(
        application.state.sessionmaker, application.state.hub, application.state.settings, starts
    )
    client.portal.call(later.tick, eight + timedelta(seconds=40))  # pyright: ignore[reportOptionalMemberAccess]
    assert [rule_id for rule_id, _ in starts.calls] == [made["id"]]


def test_a_manual_run_whose_row_was_never_saved_is_not_left_claimed(
    app: tuple[Any, TestClient, Starts],
) -> None:
    application, client, starts = app
    made = rule(client, trigger_kind="cron", cron_expr="0 8 * * *")
    engine = application.state.automations
    real = engine.sessionmaker

    def failing() -> Any:
        session = real()

        async def commit() -> None:
            raise OSError("disk full")

        session.commit = commit
        return session

    engine.sessionmaker = failing
    with pytest.raises(OSError):
        client.portal.call(engine.fire, made["id"], "test", None, datetime.now(UTC))  # pyright: ignore[reportOptionalMemberAccess]
    assert engine._active == set()  # pyright: ignore[reportPrivateUsage]
    engine.sessionmaker = real
    assert client.post(f"{API}/automations/{made['id']}/run").json()["status"] == "started"
    assert len(starts.calls) == 1


def test_cursors_are_seeded_before_the_first_request(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Startup seeds the event cursors itself: an event written by the very first
    request is seen even when no background pass ran before it."""
    from argos.push import Notifier

    async def idle(self: Any) -> None:
        await asyncio.Event().wait()

    monkeypatch.setattr(Automations, "loop", idle)
    monkeypatch.setattr(Notifier, "loop", idle)
    application = create_app(settings)
    with TestClient(application) as client:
        starts = Starts()
        application.state.automations.starter = starts
        made = rule(client, trigger_kind="event", event_filter={"object_type": "task"})
        client.post(f"{API}/tasks", json={"space_id": made["space_id"], "title": "첫 요청"})
        tick(application, client)
        assert [body for _, body in starts.calls] == ["[자동화 · 규칙]\n첫 요청 정리해 줘"]
