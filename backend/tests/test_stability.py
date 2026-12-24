import asyncio
import gc
import weakref
from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient

from argos import services, tools
from argos.automation import Automations
from argos.config import Settings
from argos.main import create_app
from argos.models import AgentRun, AgentRunStep, AutomationRule, AutomationRun, Event, utcnow
from argos.runtime import MlxLocalRuntime
from argos.supervisor import restarting


async def test_a_failing_timer_is_started_again() -> None:
    calls: list[int] = []

    async def timer() -> None:
        calls.append(1)
        if len(calls) < 3:
            raise RuntimeError("database is locked")

    await asyncio.wait_for(restarting(timer, retry=0), 1)
    assert len(calls) == 3


async def test_unload_frees_a_model_held_by_a_reference_cycle() -> None:
    class Model:
        def __init__(self) -> None:
            self.me = self

    runtime = MlxLocalRuntime(lambda _id: Model())  # type: ignore[arg-type, return-value]
    gc.disable()  # an automatic collection would hide the leak
    try:
        held: weakref.ref[Model] = await runtime.run("a", weakref.ref)
        runtime.unload()
        assert held() is None
    finally:
        gc.enable()


@pytest.mark.unknown_sources
def test_list_events_keeps_upcoming_events_past_the_limit(settings: Settings) -> None:
    app: Any = create_app(settings)
    with TestClient(app) as client:
        space = client.get("/api/v1/spaces").json()[0]["id"]

        async def scenario() -> list[list[str]]:
            async with app.state.sessionmaker() as session, services.write_lock(session):
                base = datetime(2025, 1, 1, tzinfo=UTC)
                session.add_all(
                    Event(space_id=space, title=f"old{i}", starts_at=base + timedelta(hours=i))
                    for i in range(205)
                )
                session.add(Event(space_id=space, title="next", start_date=date(2027, 1, 1)))
            ctx = tools.ToolContext(app.state.sessionmaker, app.state.hub, "agent:t", space)
            out: list[list[str]] = []
            for args in (tools.ListEventsArgs(), tools.ListEventsArgs(start=date(2026, 1, 1))):
                out.append([e["title"] for e in await tools.list_events(ctx, args)])
            return out

        everything, upcoming = client.portal.call(scenario)  # pyright: ignore[reportOptionalMemberAccess]
        assert everything[-1] == "next" and len(everything) == 200
        assert upcoming == ["next"]


def test_the_automation_loop_prunes_old_runs(settings: Settings) -> None:
    app: Any = create_app(settings)
    with TestClient(app) as client:
        space = client.get("/api/v1/spaces").json()[0]["id"]

        async def scenario() -> int:
            automations: Automations = app.state.automations
            async with app.state.sessionmaker() as session, services.write_lock(session):
                rule = AutomationRule(
                    name="r",
                    trigger_kind="cron",
                    cron_expr="0 0 1 1 *",
                    space_id=space,
                    prompt_template="p",
                )
                session.add(rule)
                await session.flush()
                old = AutomationRun(
                    rule_id=rule.id,
                    trigger="cron",
                    event_seq=1,
                    status="done",
                    created_at=utcnow() - timedelta(days=40),
                )
                session.add(old)
                await session.flush()
                old_id = old.id
            timer = asyncio.create_task(automations.loop())
            left = 1
            for _ in range(100):
                async with app.state.sessionmaker() as session:
                    left = 0 if await session.get(AutomationRun, old_id) is None else 1
                if not left:
                    break
                await asyncio.sleep(0.02)
            timer.cancel()
            return left

        assert client.portal.call(scenario) == 0  # pyright: ignore[reportOptionalMemberAccess]


@pytest.mark.unknown_sources
def test_the_run_list_can_leave_the_steps_out(settings: Settings) -> None:
    app: Any = create_app(settings)
    with TestClient(app) as client:

        async def scenario() -> None:
            async with app.state.sessionmaker() as session, services.write_lock(session):
                run = AgentRun(status="done")
                session.add(run)
                await session.flush()
                session.add(AgentRunStep(run_id=run.id, seq=1, kind="status"))

        client.portal.call(scenario)  # pyright: ignore[reportOptionalMemberAccess]
        assert len(client.get("/api/v1/runs").json()[0]["steps"]) == 1
        assert client.get("/api/v1/runs", params={"steps": False}).json()[0]["steps"] == []
