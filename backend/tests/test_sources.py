"""Walks over everything that stores a text and everything that reaches a model, so that a
new one cannot be added without sources or past the gate (privacy.py, outgoing.py). What
fails here is a list to extend on purpose, after deciding where the new text comes from.
Every other test also fails when it stores a text of unknown origin (conftest.py)."""

import ast
import json
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fakes import Factory, FakeLLM, answer
from fastapi.testclient import TestClient
from sqlalchemy import select
from test_agents import API, provider, set_router, space
from test_browser import FakeDriver
from test_os import MCP_HEADERS

import argos
from argos import outgoing, privacy, services, tools
from argos.config import Settings
from argos.db import Base
from argos.main import create_app
from argos.models import UNKNOWN, Memory, ModelProvider, Task
from argos.runtime import Msg, complete
from argos.tools import ToolContext, core_tools

SOURCE = {p.name: ast.parse(p.read_text()) for p in Path(argos.__file__).parent.glob("*.py")}

# Tables without `sources`, and why a prompt cannot get an unmarked text from them.
UNMARKED = {
    "space": "its id is the source",
    "bot": "written by the user, in no space",
    "model_provider": "no text of the user",
    "budget_policy": "numbers",
    "app_setting": "settings",
    "agent_run_step": "its run has them",
    "artifact_state": "its step's run has them; never in a prompt",
    "knowledge_source": "in one space",
    "knowledge_doc": "in one space",
    "knowledge_chunk": "its document's space",
    "source_link": "bookkeeping",
    "automation_rule": "written by the user, in one space",
    "automation_run": "ids and a status",
    "push_subscription": "keys",
    "runtime_state": "bookkeeping",
    "event_log": "snapshots, with the sources in them (automation.sources_of)",
}


def test_every_table_has_sources_or_a_reason_not_to() -> None:
    tables = {m.class_.__tablename__: m.class_ for m in Base.registry.mappers}
    marked = {name for name, model in tables.items() if hasattr(model, "sources")}
    assert set(tables) - marked == set(UNMARKED)
    for name in marked:  # said nothing: unknown, never public
        assert not tables[name].__table__.c.sources.nullable
        assert UNKNOWN in str(tables[name].__table__.c.sources.server_default.arg)


# Every tool ---------------------------------------------------------------------------------------


LATER = (datetime.now(UTC) + timedelta(hours=2)).isoformat()
# A call of each tool; {task} and so on are ids of items made from the private space.
CALLS: dict[str, dict[str, Any]] = {
    "list_spaces": {},
    "list_tasks": {},
    "create_task": {"title": "t"},
    "update_task": {"task_id": "{task}", "title": "t2"},
    "delete_task": {"id": "{task}"},
    "list_events": {},
    "create_event": {"title": "e", "start_date": "2026-12-28"},
    "update_event": {"event_id": "{event}", "title": "e2"},
    "delete_event": {"id": "{event}"},
    "ask_decision": {"question": "q", "options": ["a", "b"], "task_id": "{task}"},
    "create_draft": {"title": "d", "content": "c"},
    "propose_draft_edit": {"draft_id": "{draft}", "paragraph_index": 0, "text": "p"},
    "schedule_follow_up": {"prompt": "f", "due_at": LATER},
    "remember": {"content": "m"},
    "recall": {},
    "search_knowledge": {"query": "비밀"},
    "render_artifact": {"title": "a", "kind": "html", "code": "x"},
    "browser_open": {"url": "https://news.example"},
    "browser_read": {},
    "browser_find": {"words": "Send"},
    "browser_screenshot": {},
    "browser_back": {},
    "browser_click": {"ref": "e1"},
    "browser_type": {"ref": "e1", "text": "x"},
    "os_context": {},
}
# What only repeats the run's own words, or says that there is nothing.
QUIET = {"render_artifact", "search_knowledge"}


class Home:
    """A public space with one item of each kind, all made from a private one."""

    def __init__(self, app: Any, client: TestClient) -> None:
        self.app, self.client = app, client
        self.work = space(client, "work")["id"]
        self.diary = space(client, "diary", private=True)["id"]
        browser = app.state.browser
        (browser.browsers / "chromium_headless_shell-1" / "INSTALLATION_COMPLETE").mkdir(
            parents=True, exist_ok=True
        )
        browser.make_driver = lambda _path: FakeDriver()  # pyright: ignore[reportUnknownLambdaType]
        ctx = self.context({self.diary})
        self.ids = {
            "{task}": self.run(ctx, "create_task", title="비밀 할 일")["id"],
            "{event}": self.run(ctx, "create_event", title="비밀", start_date="2026-12-28")["id"],
            "{draft}": self.run(ctx, "create_draft", title="비밀", content="비밀 글")["id"],
        }
        self.run(ctx, "remember", content="비밀 기억")
        self.run(ctx, "browser_open", url="https://clinic.example")

    def context(self, sources: set[str], cloud: bool = False) -> ToolContext:
        state = self.app.state
        return ToolContext(
            state.sessionmaker,
            state.hub,
            "agent:argos",
            self.work,
            cloud=cloud,
            browser=state.browser,
            sources=sources,
        )

    def run(self, ctx: ToolContext, name: str, **given: Any) -> Any:
        tool = core_tools().tools[name]
        assert self.client.portal is not None
        given = {k: self.ids.get(v, v) if isinstance(v, str) else v for k, v in given.items()}
        return self.client.portal.call(tool.call, ctx, tool.params.model_validate(given))

    ids: dict[str, str] = {}

    def rows(self) -> dict[tuple[str, str], tuple[str, set[str]]]:
        """Every stored text: (its fields, its sources)."""

        async def read() -> Any:
            found: dict[tuple[str, str], tuple[str, set[str]]] = {}
            async with self.app.state.sessionmaker() as session:
                for mapper in Base.registry.mappers:
                    if hasattr(mapper.class_, "sources"):
                        for row in await session.scalars(select(mapper.class_)):
                            state = json.dumps(services.snapshot(row), default=str)
                            key = (mapper.class_.__tablename__, row.id)
                            found[key] = (state, set(row.sources))
            return found

        assert self.client.portal is not None
        return self.client.portal.call(read)


@pytest.fixture
def home(settings: Settings) -> Iterator[Home]:
    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        yield Home(app, client)


def test_the_calls_cover_every_tool() -> None:
    assert set(CALLS) == set(core_tools().tools)


@pytest.mark.parametrize("name", sorted(CALLS))
def test_what_a_tool_writes_has_the_sources_of_its_run(home: Home, name: str) -> None:
    before = home.rows()
    home.run(home.context({home.diary, privacy.LOCAL}), name, **CALLS[name])
    changed = {k: v for k, v in home.rows().items() if before.get(k) != v}
    writes = core_tools().tools[name].kind == "write" and not name.startswith("browser_")
    assert bool(changed) == (writes or name == "ask_decision")
    for (table, _), (state, sources) in changed.items():
        if table == "task" and name == "ask_decision":
            continue  # it only waits now
        assert {home.diary, privacy.LOCAL, home.work} >= sources, state
        assert {home.diary, privacy.LOCAL} <= sources, state


@pytest.mark.parametrize("name", sorted(CALLS))
def test_what_a_tool_shows_brings_its_sources(home: Home, name: str) -> None:
    """To a local run, which gets them; to a cloud run, nothing private is shown."""
    ctx = home.context(set(), cloud=True)
    try:
        shown = home.run(ctx, name, **CALLS[name])
    except services.ForbiddenError:
        shown = None
    assert "비밀" not in json.dumps(shown, ensure_ascii=False)
    assert "clinic" not in json.dumps(shown)
    assert home.diary not in ctx.sources
    ctx = home.context(set())
    home.run(ctx, name, **CALLS[name])
    made = {"create_task", "create_event", "create_draft", "remember", "schedule_follow_up"}
    if name in made | QUIET:
        assert ctx.sources <= {home.work}
    elif name == "os_context":
        assert ctx.sources == {privacy.LOCAL}
    elif name == "browser_open":  # a new browser, rather than one with a private history
        assert ctx.sources == set()
    else:
        assert home.diary in ctx.sources, name
    assert UNKNOWN not in ctx.sources


def test_a_tool_that_does_not_say_where_its_result_came_from(home: Home) -> None:
    async def silent(_ctx: ToolContext, _args: Any) -> str:
        return "?"

    tool = tools.ToolDef("new", "", "read", tools.NoArgs, silent)
    ctx = home.context(set())
    assert home.client.portal is not None
    home.client.portal.call(tool.call, ctx, tools.NoArgs())
    assert ctx.sources == {UNKNOWN}


# Every way out ------------------------------------------------------------------------------------


def _calls(tree: ast.AST) -> Iterator[tuple[str, ast.Call]]:
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            f = node.func
            yield (f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", "")), node


def _users(*names: str) -> set[str]:
    return {file for file, tree in SOURCE.items() for name, _ in _calls(tree) if name in names}


# main.py hands app.state.llm_factory on to those who call `connect`.
FACTORY = {"outgoing.py", "main.py"}


def test_only_the_gate_makes_a_model() -> None:
    assert _users("llm_factory", "factory", "default_llm_factory") == FACTORY
    adapters = ("OpenAIChatLLM", "AnthropicLLM", "ClaudeCodeAdapter", "CodexAdapter", "MlxChatLLM")
    assert _users(*adapters) == {"providers.py"}
    assert _users("connect") >= {
        "dreaming.py",
        "review.py",
        "router.py",
        "runner.py",
        "voice_polish.py",
    }
    # Who sends a request to a model at all; each gets what `connect` returned.
    assert _users("complete", "run_loop") == {
        "dreaming.py",
        "review.py",
        "router.py",
        "runner.py",
        "voice_polish.py",
    }


# Every module that can reach the network, and what it sends.
NETWORK = {
    "agent_browser.py": "websites, through browser_proxy",
    "ant_login.py": "the sign-in",
    "caldav_sync.py": "the user's calendar",
    "connectors.py": "GET only, for the LMS and GitHub connectors too",
    "context_window.py": "a model's name",
    "mlx_embed.py": "downloads",
    "mlx_models.py": "downloads",
    "mlx_voice.py": "downloads",
    "model_list.py": "asks for model names",
    "perception.py": "runs macOS commands",
    "providers.py": "makes the adapters",
    "push.py": "counts only",
    "router.py": "/v1/systemone, which passes the gate by hand",
    "runtime.py": "the adapters",
    "knowledge.py": "embeddings, never to a cloud model",
    "browser_proxy.py": "what the browser asks for",
}


def test_every_module_that_reaches_the_network_is_known() -> None:
    clients = {"httpx2", "httpx", "openai", "anthropic", "socket", "urllib.request", "playwright"}
    clients |= {"requests", "aiohttp", "http.client", "smtplib", "websockets"}
    found: set[str] = set()
    for file, tree in SOURCE.items():
        for node in ast.walk(tree):
            names = [a.name for a in node.names] if isinstance(node, ast.Import) else []
            names += [node.module or ""] if isinstance(node, ast.ImportFrom) else []
            if any(n == c or n.startswith(c + ".") for n in names for c in clients):
                found.add(file)
        if any(n == "create_subprocess_exec" for n, _ in _calls(tree)):
            found.add(file)
    assert found == set(NETWORK)


def test_every_message_to_a_model_says_where_it_came_from() -> None:
    """One that does not is unknown at the gate; here, a mistake."""
    for file, tree in SOURCE.items():
        for function in ast.walk(tree):
            if not isinstance(function, ast.FunctionDef | ast.AsyncFunctionDef):
                continue
            if function.name == "_history_msg":  # `told` sets them
                continue
            for name, node in _calls(function):
                if name == "Msg" and file != "runtime.py":
                    assert "sources" in {k.arg for k in node.keywords}, f"{file}:{node.lineno}"


def test_thoughts_have_few_readers_and_never_leave(home: Home) -> None:
    """What Qwen4 thought (thoughts.py). A new module here could show or export it."""
    readers = {
        file
        for file, tree in SOURCE.items()
        for node in ast.walk(tree)
        if isinstance(node, ast.Name | ast.ClassDef)
        and "MessageThoughts" in (getattr(node, "id", ""), getattr(node, "name", ""))
    }
    # The table, its reader and writer, and the two that delete from it.
    assert readers == {"models.py", "thoughts.py", "perception.py", "api_agents.py"}
    assert _users("recall") == {"runner.py"}
    said = Msg("assistant", "답", thoughts="생각", sources={home.work})  # about nothing private
    for leaves in (True, False):
        llm = FakeLLM(answer("ok"))
        gate = outgoing.Outgoing(
            llm, lambda cloud=leaves: cloud, home.app.state.sessionmaker, (), None
        )
        assert home.client.portal is not None
        home.client.portal.call(complete, gate, [said])
        assert [m.thoughts for m in llm.calls[0]] == ["" if leaves else "생각"]


@pytest.mark.parametrize("came", [None, {privacy.LOCAL}, {"a space that is gone"}, "diary"])
def test_the_gate_refuses(home: Home, came: Any) -> None:
    sources = {home.diary} if came == "diary" else came
    llm = FakeLLM(answer("ok"), answer("ok"))
    cloud = ModelProvider(id="p", name="p", kind="anthropic", model_id="m", locality="cloud")

    async def ask(*messages: Msg) -> None:
        state = home.app.state
        gated = await outgoing.connect(Factory(llm), cloud, "m", state.locality, state.sessionmaker)
        await complete(gated, list(messages))

    assert home.client.portal is not None
    public = Msg("user", "안녕", sources={home.work})
    with pytest.raises(services.ForbiddenError):
        home.client.portal.call(ask, public, Msg("user", "비밀", sources=sources))
    assert not llm.calls
    home.client.portal.call(ask, public)
    assert len(llm.calls) == 1


def test_the_router_and_an_outside_agent_pass_the_gate(
    home: Home, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The two that are no chat request of a run."""
    client = home.client
    asked: list[set[str]] = []

    async def allow(_maker: Any, sources: Any) -> None:
        asked.append(set(sources))
        raise services.ForbiddenError("closed", "private_cloud_blocked")

    monkeypatch.setattr(outgoing, "allow", allow)
    call_tool: dict[str, Any] = {"name": "list_spaces", "arguments": {}}
    body: dict[str, Any] = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": call_tool}
    out = client.post("/mcp?agent=claude", json=body, headers=MCP_HEADERS).json()["result"]
    assert out["isError"] and home.work in asked[0]
    provider(client, "ollama", "qwen3")
    cloud = provider(client, "anthropic", "claude-opus-5-5", api_key="k")
    model = FakeLLM(answer("{}"))
    home.app.state.llm_factory = Factory(FakeLLM(answer("네")), claude_opus_5_5=model)
    for config in (
        {"adapter": "custom_model", "provider_id": cloud["id"]},
        {"adapter": "tev", "provider_id": cloud["id"]},
        {
            "adapter": "tev",
            "provider_id": provider(client, "ollama", "tev1:0.8b", base_url="http://t.example/v1")[
                "id"
            ],
        },
    ):
        asked.clear()
        set_router(client, **config)
        client.post(f"{API}/spaces/{home.work}/messages", json={"body": "안녕"})
        assert asked and asked[0] == {home.work}, config
    assert not model.calls


@pytest.mark.unknown_sources
def test_a_write_by_a_run_cannot_forget_its_sources(home: Home) -> None:
    """Through its sessions, whatever the code that writes says."""

    async def write() -> list[set[str]]:
        state = home.app.state
        async with home.context({home.diary}).sessionmaker() as session:
            data = {"space_id": home.work, "title": "x"}
            made = await services.create(session, state.hub, Task, data, "agent:argos")
        async with state.sessionmaker() as session:  # nobody's: unknown
            lost = await services.create(session, state.hub, Task, data, "agent:argos")
        async with home.context({home.diary}).sessionmaker() as session:
            told = {"content": "y"}
            kept = await services.create(session, state.hub, Memory, told, "agent:argos")
        return [set(r.sources) for r in (made, lost, kept)]

    assert home.client.portal is not None
    made, lost, kept = home.client.portal.call(write)
    assert made == {home.work, home.diary} and kept == {home.diary}
    assert UNKNOWN in lost
