"""The permission mode full_auto (전부 자동): locked until the user allows it, and only then
does a run delete without asking."""

import asyncio
import time
from collections.abc import AsyncIterator, Iterator
from typing import Any

import pytest
from fakes import Factory, FakeLLM, answer, call
from fastapi.testclient import TestClient
from pydantic import BaseModel
from test_os import rpc, tool

from argos import services
from argos.config import Settings
from argos.main import create_app
from argos.models import Bot, Space
from argos.runtime import Event, Msg, ToolSpec
from argos.tools import APPROVED, UNASKED, ToolContext, ToolDef

API = "/api/v1"
ALLOW = f"{API}/settings/full-auto"


class App:
    def __init__(self, app: Any, client: TestClient) -> None:
        self.app, self.client = app, client
        body = {"name": "local", "kind": "ollama", "model_id": "qwen3"}
        assert client.post(f"{API}/providers", json=body).status_code == 201
        client.put(f"{API}/router", json={"adapter": "rule"})
        self.space = client.post(f"{API}/spaces", json={"name": "w", "slug": "w"}).json()["id"]

    def allow(self, on: bool = True) -> None:
        assert self.client.put(ALLOW, json={"allowed": on}).json() == {"allowed": on}

    def mode(self, value: str | None, kind: str = "spaces", of: str = "") -> Any:
        """Saves a mode the way the screen does."""
        body = {"permission_mode": value}
        return self.client.patch(f"{API}/{kind}/{of or self.space}", json=body)

    def store(self, model: type[Space] | type[Bot], item: str) -> None:
        """A full_auto saved before there was a lock."""
        app = self.app

        async def go() -> None:
            async with app.state.sessionmaker() as session:
                changes = {"permission_mode": "full_auto"}
                await services.update(session, app.state.hub, model, item, changes, "user")

        assert self.client.portal is not None
        self.client.portal.call(go)

    def bot(self, **body: Any) -> str:
        made = self.client.post(f"{API}/bots", json={"name": "b", "display_name": "B", **body})
        assert made.status_code == 201, made.text
        return made.json()["id"]

    def task(self, title: str = "우유") -> str:
        body = {"space_id": self.space, "title": title}
        return self.client.post(f"{API}/tasks", json=body).json()["id"]

    def titles(self) -> list[str]:
        return [t["title"] for t in self.client.get(f"{API}/tasks").json()]

    def script(self, *turns: Any) -> FakeLLM:
        llm = FakeLLM(*turns, answer("했어요"))
        self.app.state.llm_factory = Factory(llm)
        return llm

    def ask(self, bot: str | None = None) -> str:
        body = {"body": "지워 줘", "bot_id": bot, "new_thread": True}
        posted = self.client.post(f"{API}/spaces/{self.space}/messages", json=body)
        assert posted.status_code == 201, posted.text
        return posted.json()["run"]["id"]

    def wait(self, run_id: str, *also: str) -> dict[str, Any]:
        run: dict[str, Any] = {}
        for _ in range(500):
            run = next(r for r in self.client.get(f"{API}/runs").json() if r["id"] == run_id)
            if run["status"] in ("done", "error", "cancelled", *also):
                return run
            time.sleep(0.01)
        raise AssertionError(f"run stayed {run['status']}")

    def asks(self, run_id: str) -> dict[str, Any]:
        """The run waits for the user, and nothing was deleted."""
        run = self.wait(run_id, "waiting_approval")
        assert run["status"] == "waiting_approval", run
        return run


@pytest.fixture
def desk(settings: Settings) -> Iterator[App]:
    settings.automation_tick = 3600
    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        yield App(app, client)


def test_while_locked_it_cannot_be_saved(desk: App) -> None:
    assert desk.client.get(ALLOW).json() == {"allowed": False}
    bot = desk.bot()
    body = {"name": "x", "slug": "x", "permission_mode": "full_auto"}
    named = {"name": "c", "display_name": "C", "permission_mode": "full_auto"}
    for refused in (
        desk.mode("full_auto"),
        desk.mode("full_auto", "bots", bot),
        desk.client.post(f"{API}/spaces", json=body),
        desk.client.post(f"{API}/bots", json=named),
    ):
        assert (refused.status_code, refused.json()["code"]) == (409, "full_auto_locked")
    assert desk.mode("ask").json()["permission_mode"] == "ask"


@pytest.mark.parametrize("source", ["space", "bot", "environment"])
def test_a_saved_full_auto_works_as_auto_edit_while_locked(settings: Settings, source: str) -> None:
    settings.permission_mode = "full_auto" if source == "environment" else "auto_edit"
    with TestClient(create_app(settings)) as client:
        desk = App(client.app, client)
        bot = desk.bot()
        if source == "space":
            desk.store(Space, desk.space)
        if source == "bot":
            desk.store(Bot, bot)
        task = desk.task()
        llm = desk.script(call("create_task", {"title": "빵"}), call("delete_task", {"id": task}))
        run = desk.asks(desk.ask(bot if source == "bot" else None))
        assert run["permission_mode"] == "auto_edit"
        assert desk.titles() == ["우유", "빵"]
        [told] = [t.description for t in llm.tools[0] if t.name == "delete_task"]
        assert told.endswith(APPROVED)
        if source == "environment":  # nobody chose it for this space, also once it is allowed
            desk.allow()
            desk.script(call("delete_task", {"id": task}))
            assert desk.asks(desk.ask())["permission_mode"] == "auto_edit"
            return
        kind = {"space": "spaces", "bot": "bots"}[source]
        rows = {r["id"]: r["permission_mode"] for r in client.get(f"{API}/{kind}").json()}
        assert rows[desk.space if source == "space" else bot] == "auto_edit"


def test_allowing_it_does_not_wake_old_choices(desk: App) -> None:
    bot = desk.bot()
    desk.store(Space, desk.space)
    desk.store(Bot, bot)
    desk.allow()
    client = desk.client
    assert {s["permission_mode"] for s in client.get(f"{API}/spaces").json()} == {None, "auto_edit"}
    assert client.get(f"{API}/bots").json()[0]["permission_mode"] == "auto_edit"
    log = client.get(f"{API}/events-log").json()[:3]
    assert {(e["object_type"], e["actor"]) for e in log} == {
        ("app_setting", "user"),
        ("space", "system"),
        ("bot", "system"),
    }
    # Saved again while on, nothing chosen since is taken back.
    assert desk.mode("full_auto").json()["permission_mode"] == "full_auto"
    desk.allow()
    assert desk.mode(None, "bots", bot).status_code == 200
    spaces = {s["id"]: s["permission_mode"] for s in client.get(f"{API}/spaces").json()}
    assert spaces[desk.space] == "full_auto"
    # Off and on again: chosen anew.
    desk.allow(False)
    desk.allow()
    spaces = {s["id"]: s["permission_mode"] for s in client.get(f"{API}/spaces").json()}
    assert spaces[desk.space] == "auto_edit"


def test_undo_neither_allows_it_nor_chooses_it(desk: App) -> None:
    client = desk.client

    def undo(kind: str, entry: str = "object.updated") -> Any:
        log = client.get(f"{API}/events-log", params={"object_type": kind}).json()
        newest = next(e for e in log if e["kind"] == entry)
        return client.post(f"{API}/events-log/{newest['id']}/undo")

    def now(kind: str, of: str) -> str | None:
        rows = {r["id"]: r["permission_mode"] for r in client.get(f"{API}/{kind}").json()}
        return rows[of]

    bot = desk.bot()
    desk.store(Space, desk.space)
    desk.store(Bot, bot)
    client.delete(f"{API}/bots/{bot}")
    desk.allow()
    assert undo("space").status_code == 200 and now("spaces", desk.space) == "auto_edit"
    assert undo("bot", "object.deleted").status_code == 200 and now("bots", bot) == "auto_edit"
    desk.allow(False)
    refused = undo("app_setting")
    assert (refused.status_code, refused.json()["code"]) == (422, "undo_full_auto")
    assert client.get(ALLOW).json() == {"allowed": False}
    # Another change of a space in this mode is undone as ever.
    desk.allow()
    desk.mode("full_auto")
    client.patch(f"{API}/spaces/{desk.space}", json={"name": "새 이름"})
    assert undo("space").status_code == 200 and now("spaces", desk.space) == "full_auto"


def test_allowed_and_chosen_it_deletes_at_once_and_can_be_undone(desk: App) -> None:
    desk.allow()
    desk.mode("full_auto")
    client = desk.client
    task = desk.task()
    body = {"space_id": desk.space, "title": "회의", "starts_at": "2027-01-02T09:00:00+09:00"}
    client.post(f"{API}/events", json=body)
    [event] = client.get(f"{API}/events").json()
    before = client.get(f"{API}/tasks").json()
    llm = desk.script(
        call("delete_task", {"id": task}), call("delete_event", {"id": event["id"]}, "c2")
    )
    run = desk.wait(desk.ask())
    assert (run["status"], run["permission_mode"]) == ("done", "full_auto")
    assert client.get(f"{API}/approvals").json() == []
    results = [s["result_json"] for s in run["steps"] if s["kind"] == "tool_result"]
    assert results == [
        {"deleted": task, "title": "우유"},
        {"deleted": event["id"], "title": "회의"},
    ]
    told = [t.description for t in llm.tools[0] if t.name.startswith("delete_")]
    assert len(told) == 2 and all(t.endswith(UNASKED) for t in told)
    assert desk.titles() == [] and client.get(f"{API}/events").json() == []
    log = client.get(f"{API}/events-log").json()
    for entry in [e for e in log if e["kind"] == "object.deleted"]:
        assert entry["actor"] == "agent:argos"
        assert client.post(f"{API}/events-log/{entry['id']}/undo").status_code == 200

    def same(row: dict[str, Any]) -> dict[str, Any]:
        return {k: v for k, v in row.items() if k != "updated_at"}

    assert list(map(same, client.get(f"{API}/tasks").json())) == list(map(same, before))
    assert list(map(same, client.get(f"{API}/events").json())) == [same(event)]


@pytest.mark.parametrize("change", ["off", "off and on again", "another mode"])
def test_a_change_counts_for_a_run_already_going(desk: App, change: str) -> None:
    desk.allow()
    desk.mode("full_auto")
    first, second = desk.task("하나"), desk.task("둘")
    changed = asyncio.Event()

    class Slow(FakeLLM):
        async def stream(self, messages: list[Msg], tools: list[ToolSpec]) -> AsyncIterator[Event]:
            if len(self.calls) == 1:  # after the first deletion
                await changed.wait()
            async for event in super().stream(messages, tools):
                yield event

    desk.app.state.llm_factory = Factory(
        Slow(call("delete_task", {"id": first}), call("delete_task", {"id": second}, "c2"))
    )
    run = desk.ask()
    for _ in range(500):
        if desk.titles() == ["둘"]:
            break
        time.sleep(0.01)
    if change == "another mode":
        desk.mode("ask")
    else:
        desk.allow(False)
    if change == "off and on again":
        desk.allow()
    assert desk.client.portal is not None
    desk.client.portal.call(changed.set)
    desk.asks(run)
    assert desk.titles() == ["둘"]


def test_the_stricter_of_space_and_bot_wins(desk: App) -> None:
    desk.allow()
    task = desk.task()
    bot = desk.bot(permission_mode="full_auto")
    for space_mode, bot_mode, runs_as in (
        (None, "full_auto", "auto_edit"),
        ("ask", "full_auto", "ask"),
        ("full_auto", "auto_edit", "auto_edit"),
        ("full_auto", "ask", "ask"),
    ):
        desk.mode(space_mode)
        desk.mode(bot_mode, "bots", bot)
        desk.script(call("delete_task", {"id": task}))
        assert desk.asks(desk.ask(bot))["permission_mode"] == runs_as
    desk.mode("full_auto", "bots", bot)
    desk.script(call("delete_task", {"id": task}))
    assert desk.wait(desk.ask(bot))["permission_mode"] == "full_auto" and desk.titles() == []


@pytest.mark.parametrize("gate", [True, False])
def test_what_the_user_did_not_start_still_asks(desk: App, gate: bool) -> None:
    desk.allow()
    desk.mode("full_auto")
    task = desk.task()
    desk.script(call("delete_task", {"id": task}))
    rule = {"name": "정리", "space_id": desk.space, "prompt_template": "지워 줘"}
    rule |= {"trigger_kind": "cron", "cron_expr": "0 8 * * *", "require_approval": gate}
    made = desk.client.post(f"{API}/automations", json=rule)
    assert made.status_code == 201, made.text
    fired = desk.client.post(f"{API}/automations/{made.json()['id']}/run").json()
    run = desk.asks(fired["run_id"])
    assert run["permission_mode"] == ("ask" if gate else "auto_edit") and desk.titles() == ["우유"]


def test_a_website_is_always_asked_about(desk: App) -> None:
    desk.allow()
    desk.mode("full_auto")
    pressed: list[str] = []

    class Args(BaseModel):
        ref: str
        target: str | None = None

    async def press(ctx: ToolContext, args: Args) -> dict[str, str]:
        ctx.came()
        pressed.append(args.ref)
        return {}

    async def label(ctx: ToolContext, args: dict[str, Any]) -> str:
        return "삭제"

    tools = desk.app.state.runner.registry.tools
    tools["press"] = ToolDef("press", "Press.", "write", Args, press, confirm=label)
    desk.script(call("press", {"ref": "e1"}))
    desk.asks(desk.ask())
    assert pressed == []


def test_agents_from_outside_file_an_approval(desk: App) -> None:
    desk.allow()
    desk.mode("full_auto")
    error, asked = tool(desk.client, "delete_task", {"id": desk.task()}, agent="codex")
    assert not error and asked["approval_id"] and desk.titles() == ["우유"]


def test_no_tool_changes_the_setting_or_a_mode(desk: App) -> None:
    desk.store(Space, desk.space)
    listed = rpc(desk.client, "tools/list", {})["result"]["tools"]
    tools = desk.app.state.runner.registry.tools
    fields = {f for t in tools.values() for f in t.params.model_fields}
    fields |= {f for t in listed for f in t["inputSchema"].get("properties", {})}
    assert not {"permission_mode", "allowed"} & fields
    _, spaces = tool(desk.client, "list_spaces", {})
    assert "full_auto" not in str(spaces)
